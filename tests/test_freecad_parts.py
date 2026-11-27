"""Real FreeCAD part files: build, inspect, edit, project versions, 3MF round trip.

Skipped when FreeCAD is not installed (CI without it still runs the rest).
"""

import json
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cadai import freecad as fc  # noqa: E402

pytestmark = pytest.mark.skipif(not fc.available(), reason="FreeCAD not installed")

RECIPE = {
    "name": "Pi case",
    "parameters": {"wall": 2, "pi_w": 85, "pi_d": 56},
    "parts": [{"id": "base", "name": "Base", "features": [
        {"id": "outline", "kind": "sketch", "name": "Outline", "inputs": {"plane": "XY"},
         "params": {"entities": [{"type": "rect", "width": "pi_w + 2*wall + 2", "height": "pi_d + 2*wall + 2", "corner_radius": 4}]}},
        {"id": "floor", "kind": "pad", "name": "Shell body", "inputs": {"sketch": "outline"}, "params": {"distance": 25}},
        {"id": "hollow", "kind": "shell", "name": "Hollow",
         "inputs": {"openings": {"type": "faces", "of": "floor", "where": ["top"]}}, "params": {"thickness": "wall"}},
        {"id": "screws", "kind": "hole", "name": "Pi screws",
         "inputs": {"face": {"type": "faces", "where": ["horizontal", ["nearest", [0, 0, 2]]]}},
         "params": {"diameter": 2.7, "points": [[-29, -24.5], [29, -24.5], [-29, 24.5], [29, 24.5]]}},
        {"id": "soften", "kind": "fillet", "name": "Soften top",
         "inputs": {"edges": {"type": "edges", "where": ["top"]}}, "params": {"radius": 0.8}},
    ]}],
}


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    d = tmp_path_factory.mktemp("fc")
    r = fc.create(RECIPE, d / "part.FCStd", d / "exp")
    return d, r


def _feats(tree):
    return {f["label"]: f for f in tree["bodies"][0]["features"]}


def test_build_makes_a_native_partdesign_tree(built):
    d, r = built
    assert r["errors"] == {}
    assert (d / "part.FCStd").stat().st_size > 0
    with zipfile.ZipFile(d / "part.FCStd") as z:  # it is a genuine FreeCAD document
        xml = z.read("Document.xml").decode()
    for t in ("PartDesign::Body", "Sketcher::SketchObject", "PartDesign::Pad", "PartDesign::Thickness",
              "PartDesign::Hole", "PartDesign::Fillet", "Spreadsheet::Sheet"):
        assert t in xml
    f = _feats(r["tree"])
    assert f["Shell body"]["type"] == "PartDesign::Pad" and f["Shell body"]["status"] == "ok"
    assert f["Outline"]["parent"] == f["Shell body"]["name"]  # sketch nests under its pad
    width = next(c for c in f["Outline"]["sketch"]["constraints"] if c["name"] == "width")
    assert width["value"] == 91 and width["expression"] == "Params.pi_w + 2 * Params.wall + 2"
    assert f["Hollow"]["props"][0]["expression"] == "Params.wall"
    assert f["Pi screws"]["summary"].startswith("4 × Ø2.7 mm hole through")
    assert r["tree"]["bodies"][0]["size_mm"] == [91.0, 62.0, 25.0]
    assert Path(r["exports"]["3mf"]).is_file() and list(r["exports"]["brep"])


def test_edits_are_real_freecad_edits(built, tmp_path):
    d, _ = built
    r = fc.edit(d / "part.FCStd", [
        {"op": "set_param", "name": "wall", "value": 3},
        {"op": "set_constraint", "sketch": "Outline", "constraint": "corner_radius", "value": 6},
        {"op": "set_prop", "feature": "floor", "prop": "Length", "value": 30},
        {"op": "suppress", "feature": "Soften top"},
        {"op": "rename", "feature": "Pi screws", "label": "Pi mounting holes"},
        {"op": "add", "after": "Pi mounting holes", "node": {
            "id": "bevel", "kind": "chamfer", "name": "Bevel base",
            "inputs": {"edges": {"type": "edges", "where": ["bottom"]}}, "params": {"size": 0.6}}},
        {"op": "set_prop", "feature": "nope", "prop": "Length", "value": 1},
    ], out_path=tmp_path / "v2.FCStd")
    ok = [x["ok"] for x in r["log"]]
    assert ok == [True, True, True, True, True, True, False]
    assert "no feature called 'nope'" in r["log"][-1]["message"]
    b = r["tree"]["bodies"][0]
    assert b["size_mm"] == [93.0, 64.0, 30.0]  # wall 3 flowed through the expression
    f = _feats(r["tree"])
    assert f["Soften top"]["status"] == "suppressed"
    assert "Pi mounting holes" in f and f["Bevel base"]["status"] == "ok"
    labels = [x["label"] for x in b["features"]]
    assert labels.index("Bevel base") == labels.index("Pi mounting holes") + 1
    # source file untouched
    assert _feats(fc.inspect(d / "part.FCStd"))["Soften top"]["status"] == "ok"


def test_broken_edit_is_reported_on_the_feature_not_fatal(built, tmp_path):
    d, _ = built
    r = fc.edit(d / "part.FCStd", [{"op": "set_prop", "feature": "Soften top", "prop": "Radius", "value": 40}],
                out_path=tmp_path / "bad.FCStd")
    f = _feats(r["tree"])
    assert f["Soften top"]["status"] == "error"
    assert f["Soften top"]["message"].startswith("Round edges:")
    assert r["tree"]["bodies"][0]["errors"]


def test_project_versions_branch_and_3mf_round_trip(tmp_path, monkeypatch):
    pytest.importorskip("build123d")
    monkeypatch.setenv("CADAI_PROJECTS", str(tmp_path / "projects"))
    from cadai import project as pj

    v1 = pj.create_project("Pi case", RECIPE, "case for a pi 4")
    pid = v1["project"]
    assert v1["state"] == "done" and v1["files"] == {"3mf": "part.3mf", "stl": "part.stl", "report": "print_report.json"}
    assert not list((tmp_path / "projects" / pid / "v1").glob("*.step"))  # no STEP anywhere
    v2 = pj.edit_version(pid, [{"op": "set_param", "name": "wall", "value": 3}], "thicker walls")
    v3 = pj.edit_version(pid, [{"op": "suppress", "feature": "Soften top"}], "sharp", parent="v1")
    p = pj.get_project(pid)
    assert [(v["id"], v["parent"]) for v in p["versions"]] == [("v1", None), ("v2", "v1"), ("v3", "v1")]
    assert p["head"] == "v3" and v2["summary"].startswith("93 × 64 × 25 mm")

    three = pj.file_path(pid, "v2", "3mf")
    with zipfile.ZipFile(three) as z:
        names = z.namelist()
        assert "3D/3dmodel.model" in names and "Metadata/cadai/part.FCStd" in names
        assert "Metadata/cadai/tree.json" in names
        assert 'Extension="FCStd"' in z.read("[Content_Types].xml").decode()
        assert json.loads(z.read("Metadata/cadai/project.json"))["version"] == "v2"
        model = z.read("3D/3dmodel.model").decode()
        assert 'name="Base"' in model and "proto:steps" in model and "Pi screws" in model
    # a slicer-side reader still sees the mesh
    from build123d import Mesher

    assert len(Mesher().read(str(three))) == 1

    back = pj.import_3mf(three)
    q = pj.get_project(back["project"])
    assert q["tree"]["parameters"][0] == {"name": "wall", "value": 3.0, "formula": None, "cell": "B1"}
    assert len(q["tree"]["bodies"][0]["features"]) == 6


def test_import_rejects_foreign_3mf(tmp_path, monkeypatch):
    monkeypatch.setenv("CADAI_PROJECTS", str(tmp_path / "projects"))
    from cadai import project as pj

    f = tmp_path / "x.3mf"
    with zipfile.ZipFile(f, "w") as z:
        z.writestr("3D/3dmodel.model", "<model/>")
    with pytest.raises(pj.ProjectError, match="no editable source"):
        pj.import_3mf(f)


def test_editing_a_parameter_bound_size_changes_the_parameter(built, tmp_path):
    d, _ = built
    r = fc.edit(d / "part.FCStd", [{"op": "set_prop", "feature": "Hollow", "prop": "Value", "value": 2.5}],
                out_path=tmp_path / "p.FCStd")
    assert r["log"][0]["message"] == "wall = 2.5 (drives Hollow.Value)"
    assert next(p for p in r["tree"]["parameters"] if p["name"] == "wall")["value"] == 2.5
    f = _feats(r["tree"])
    assert f["Hollow"]["props"][0]["expression"] == "Params.wall"
    # the outline width (pi_w + 2*wall + 2) followed
    assert r["tree"]["bodies"][0]["size_mm"][0] == 92.0
    # through-holes do not offer a meaningless depth
    assert "Depth" not in [p["prop"] for p in f["Pi screws"]["props"]]


def test_sketch_positions_follow_parameters(tmp_path):
    recipe = {
        "name": "plate", "parameters": {"width": 90, "depth": 50, "inset": 8, "hole": 4.5},
        "parts": [{"id": "p", "features": [
            {"id": "s", "kind": "sketch", "inputs": {"plane": "XY"},
             "params": {"entities": [{"type": "rect", "width": "width", "height": "depth"}]}},
            {"id": "base", "kind": "pad", "inputs": {"sketch": "s"}, "params": {"distance": 5}},
            {"id": "holes", "kind": "hole", "inputs": {"face": {"type": "faces", "where": ["top"]}},
             "params": {"diameter": "hole", "points": [["-(width / 2 - inset)", "-(depth / 2 - inset)"],
                                                     ["(width / 2 - inset)", "(depth / 2 - inset)"]]}},
        ]}],
    }
    r = fc.create(recipe, tmp_path / "a.FCStd")
    assert r["errors"] == {}
    r = fc.edit(tmp_path / "a.FCStd", [{"op": "set_param", "name": "width", "value": 120}], out_path=tmp_path / "b.FCStd")
    sk = next(f for f in r["tree"]["bodies"][0]["features"] if f["type"] == "Sketcher::SketchObject" and f["parent"] and "hole1_x" in [c["name"] for c in f["sketch"]["constraints"]])
    c = {x["name"]: x for x in sk["sketch"]["constraints"]}
    assert c["hole1_x"]["value"] == -52 and c["hole1_x"]["expression"].startswith("-(Params.width")
    assert r["tree"]["bodies"][0]["size_mm"][0] == 120


def test_round_and_organic_shapes(tmp_path):
    recipe = {"name": "knob", "parameters": {"r": 15}, "parts": [{"id": "k", "features": [
        {"id": "profile", "kind": "sketch", "inputs": {"plane": "XZ"},
         "params": {"entities": [{"type": "polygon", "points": [[0, 0], ["r", 0], ["r", 5], [8, 20], [0, 20]]}]}},
        {"id": "body", "kind": "revolve", "name": "Knob body", "inputs": {"sketch": "profile"}, "params": {}},
        {"id": "wing", "kind": "sketch", "inputs": {"plane": {"face": {"type": "faces", "where": ["top"]}}},
         "params": {"entities": [{"type": "spline", "points": [[0, -4], [6, 0], [0, 4], [-6, 0]]}]}},
        {"id": "wing_pad", "kind": "pad", "name": "Grip", "inputs": {"sketch": "wing"}, "params": {"distance": 4}},
    ]}]}
    r = fc.create(recipe, tmp_path / "k.FCStd")
    assert r["errors"] == {}
    f = _feats(r["tree"])
    assert f["Knob body"]["type"] == "PartDesign::Revolution" and f["Knob body"]["status"] == "ok"
    assert f["Grip"]["status"] == "ok"
    assert r["tree"]["bodies"][0]["size_mm"][2] == 24.0


def test_free_form_step_becomes_an_editable_base(tmp_path, monkeypatch):
    """The vision harness's free-form fallback (its board export is STEP)."""
    b3d = pytest.importorskip("build123d")
    monkeypatch.setenv("CADAI_PROJECTS", str(tmp_path / "projects"))
    from cadai import project as pj

    step = tmp_path / "free.step"
    b3d.export_step(b3d.Box(91, 62, 25, align=(b3d.Align.CENTER, b3d.Align.CENTER, b3d.Align.MIN)), str(step))
    v = pj.version_from_step(None, step, "From mock-up", name="Freeform")
    p = pj.get_project(v["project"])
    feats = p["tree"]["bodies"][0]["features"]
    assert feats[0]["type"] == "PartDesign::FeatureBase" and feats[0]["kind"] == "Imported shape"
    assert p["report"]["size_mm"] == [91.0, 62.0, 25.0]
    # a real feature can go on top of the imported shape
    v2 = pj.edit_version(v["project"], [{"op": "add", "node": {
        "id": "bevel", "kind": "chamfer", "name": "Bevel base",
        "inputs": {"edges": {"type": "edges", "where": ["bottom"]}}, "params": {"size": 0.5}}}], "bevel")
    assert v2["errors"] == [] and v2["state"] == "done"


def test_print_files_match_the_freecad_solid(tmp_path, monkeypatch):
    """No quality lost from FreeCAD to the slicer: the 3MF is FreeCAD's own mesh."""
    monkeypatch.setenv("CADAI_PROJECTS", str(tmp_path / "projects"))
    from cadai import project as pj
    from cadai.print_export import mesh_volume
    from cadai.threemf import read_3mf
    import numpy as np

    v = pj.create_project("fidelity", RECIPE)
    p = pj.get_project(v["project"])
    exact_cm3 = p["tree"]["bodies"][0]["volume_cm3"]                 # FreeCAD B-rep
    obj = read_3mf(tmp_path / "projects" / v["project"] / "v1" / "part.3mf")["objects"][0]
    mesh_cm3 = mesh_volume(np.array(obj["vertices"]), np.array(obj["triangles"])) / 1000
    assert abs(mesh_cm3 - exact_cm3) / exact_cm3 < 5e-4               # within 0.05 %
    assert p["report"]["size_mm"] == [91.0, 62.0, 25.0] and p["report"]["watertight"]


def test_multi_part_colours_become_separate_3mf_objects(tmp_path, monkeypatch):
    """E.g. a yellow switch plate with black stripes on top — one object per colour."""
    monkeypatch.setenv("CADAI_PROJECTS", str(tmp_path / "projects"))
    from cadai import project as pj
    from cadai.threemf import read_3mf

    recipe = {"name": "bee plate", "parts": [
        {"id": "plate", "name": "Plate", "color": "yellow", "features": [
            {"id": "s", "kind": "sketch", "inputs": {"plane": "XY"},
             "params": {"entities": [{"type": "rect", "width": 70, "height": 115, "corner_radius": 5}]}},
            {"id": "p", "kind": "pad", "inputs": {"sketch": "s"}, "params": {"distance": 4}}]},
        {"id": "stripe", "name": "Stripe", "color": "black", "features": [
            {"id": "s", "kind": "sketch", "inputs": {"plane": {"offset": "XY", "distance": 4}},
             "params": {"entities": [{"type": "rect", "width": 60, "height": 10, "center": [0, 20]}]}},
            {"id": "p", "kind": "pad", "inputs": {"sketch": "s"}, "params": {"distance": 1}}]},
    ]}
    v = pj.create_project("bee", recipe)
    objs = read_3mf(tmp_path / "projects" / v["project"] / "v1" / "part.3mf")["objects"]
    assert [(o["name"], o["color"]) for o in objs] == [("Plate", "#F5C518"), ("Stripe", "#1E1E1E")]
    rep = pj.get_project(v["project"])["report"]
    assert [p["name"] for p in rep["parts"]] == ["Plate", "Stripe"] and rep["size_mm"] == [70.0, 115.0, 5.0]
    assert not any("separate pieces" in w for w in rep["warnings"])
    v2 = pj.edit_version(v["project"], [{"op": "set_color", "part": "Stripe", "color": "red"}], "red stripe")
    objs = read_3mf(tmp_path / "projects" / v["project"] / v2["id"] / "part.3mf")["objects"]
    assert objs[1]["color"] == "#D64545"
