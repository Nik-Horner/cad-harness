"""Fixture fidelity and MCP evidence paths without importing a CAD kernel."""
import base64
import copy
import hashlib
import json
import math
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from mcp.types import ImageContent, TextContent

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import cadai
import harness_v10
from completion_report import write_saved_checks
from scripts.fixture_inputs_v10 import fixture_inputs


def _server(tmp_path, mode="gen", drawings=()):
    srv = harness_v10.Server.__new__(harness_v10.Server)
    srv.work = tmp_path
    srv.mode = mode
    srv.drawings = [str(path) for path in drawings]
    for path in map(Path, srv.drawings):
        if not path.exists():
            path.write_bytes(b"own declared drawing")
    srv.png = srv.drawings[0] if srv.drawings else None
    srv._read_sheets = set()
    srv.input_step = None
    srv.out = str(tmp_path / "output.step")
    srv.dims = []
    srv.looks = 0
    srv._bd = None
    srv.hobby = False
    srv.tools = []
    return srv


def _requirement(identity, status="pending", evidence=""):
    return {"id": identity, "source": {"sheet": 1, "view": "section"},
            "requirement": "Specified cavity retains its floor", "status": status,
            "evidence": evidence}


def test_wrapper_source_changes_refresh_cached_tool_descriptions(monkeypatch, tmp_path):
    monkeypatch.setattr(harness_v10, "ROOT", tmp_path)
    package = tmp_path / "vendor_v10" / "build123d_mcp"
    package.mkdir(parents=True)
    (package / "server.py").write_text("pinned tool source")
    wrapper = tmp_path / "harness-source.py"
    wrapper.write_text("first wrapper revision")
    monkeypatch.setattr(harness_v10, "__file__", str(wrapper))
    srv = _server(tmp_path)
    builds = []

    def tools():
        builds.append(1)
        return {"compare": SimpleNamespace(description="upstream", parameters={})}

    monkeypatch.setattr(srv, "_bd_tools", tools)
    first = srv._build_tools()
    assert "magnitude_method" in next(t["description"] for t in first if t["name"] == "compare")
    assert srv._build_tools() == first and len(builds) == 1
    wrapper.write_text("second wrapper revision")
    srv._build_tools()
    assert len(builds) == 2


def test_requirements_keep_omissions_and_make_checks_stale(tmp_path):
    srv = _server(tmp_path, drawings=[tmp_path / "drawing.png"])
    srv._build_n = 3
    srv._record_requirements([_requirement("cavity"), _requirement("outline")])
    report = srv._record_requirements([_requirement("cavity", "checked", "Section measurement confirms floor")])
    assert report["unresolved"] == ["cavity", "outline"]
    assert report["entries"][0]["status"] == "unverified"
    assert len(report["entries"]) == 2
    srv._build_n += 1
    report = srv._completion_status()
    assert report["entries"][0]["status"] == "stale"
    assert report["unresolved"] == ["cavity", "outline"]


def test_requirement_updates_are_atomic_and_need_check_evidence(tmp_path):
    srv = _server(tmp_path, drawings=[tmp_path / "drawing.png"])
    srv._record_requirements([_requirement("existing")])
    before = (tmp_path / "requirements.json").read_bytes()
    response = srv._record_requirements([_requirement("new"), _requirement("bad", "checked")])
    assert "error" in response
    assert (tmp_path / "requirements.json").read_bytes() == before
    assert srv._completion_status()["unresolved"] == ["existing"]


def test_new_session_cannot_reuse_reported_checks(tmp_path):
    drawing = tmp_path / "drawing.png"
    srv = _server(tmp_path, drawings=[drawing])
    srv._record_requirements([_requirement("cavity", "checked", "Measured section")])
    restarted = _server(tmp_path, drawings=[drawing])
    assert restarted._completion_status()["entries"][0]["status"] == "stale"


def test_recovery_refuses_changed_candidate_before_loading_cad(tmp_path):
    srv = _server(tmp_path)
    Path(srv.out).write_bytes(b"changed")
    (tmp_path / "bank-receipt.json").write_text(json.dumps({
        "output_path": srv.out, "sha256": hashlib.sha256(b"banked").hexdigest()}))
    assert "differs" in srv._call_ours("recover_candidate", {})["error"]


def _checked_output_server(tmp_path):
    srv = _server(tmp_path, drawings=[tmp_path / "drawing.png"])
    srv._build_n = 3
    srv._read_sheets.add(1)
    _record_feature_reading(srv, _feature_ledger())
    Path(srv.out).write_bytes(b"banked STEP")
    srv._banked_revision = 3
    srv._banked_sha256 = hashlib.sha256(Path(srv.out).read_bytes()).hexdigest()
    (srv.work / "bank-receipt.json").write_text(json.dumps({
        "output_path": str(Path(srv.out).resolve()), "sha256": srv._banked_sha256}))
    return srv


def _record_feature_reading(srv, ledger, *, corrected=False):
    args = {"ledger": ledger, "baseline_frame": ledger["frame"]}
    if corrected:
        args["correction"] = {"reason": "The detail specifies the complete members and retained material",
                              "source": {"sheet": 1, "view": "section", "callout": "Member and wall detail"}}
    response = srv._call_ours("record_features", args)
    assert "error" not in response
    entry = _requirement("cavity", "checked", "Measured the recorded witnesses")
    entry["checks"] = ([{"kind": "feature", "id": feature["id"]} for feature in srv.features["features"]]
                       + [{"kind": "protected_point", "id": point["id"]} for point in srv.features["protected_points"]])
    previous = getattr(srv, "_requirements", {}).get("cavity")
    if previous and previous.get("checks", []) != sorted(entry["checks"], key=lambda check: (check["kind"], check["id"])):
        corrected_entry = dict(entry, status="pending", evidence="",
                               correction="Bind the corrected member and retained-material readings")
        assert "error" not in srv._record_requirements([corrected_entry])
    completion = srv._record_requirements([entry])
    assert completion["status"] == "unresolved"


def _banked_check(srv, status="sampled_consistent"):
    assert srv._read_feature_inventory()["ledger"] == srv.features
    report = {"schema_version": 1, "geometry_revision": srv._build_n, "session_epoch": srv._requirement_epoch,
            "output_sha256": srv._banked_sha256,
            "ledger_sha256": srv._feature_ledger_hash(), "scope": {"all_features": True},
            "frame": srv.features["frame"], "status": status,
            "features": [{"id": feature["id"], "quantity": feature["quantity"], "status": status,
                          "members": [{"id": member["id"], "status": status}
                                      for member in feature["members"]]}
                         for feature in srv.features["features"]],
            "protected_points": [{"id": point["id"], "status": status}
                                 for point in srv.features["protected_points"]]}
    (srv.work / "feature-checks.json").write_text(json.dumps(report))
    return report


def test_live_check_cannot_approve_an_unchecked_saved_candidate(tmp_path):
    srv = _checked_output_server(tmp_path)
    srv._feature_checks = _banked_check(srv)
    report = srv._write_verification_bar()
    assert report["passed"] is False
    assert any("verify_banked_features" in reason for reason in report["reasons"])


def test_live_check_cannot_replace_a_contradicted_saved_candidate_check(tmp_path):
    srv = _checked_output_server(tmp_path)
    srv._feature_checks = _banked_check(srv)
    srv._banked_feature_checks = _banked_check(srv, "contradicted")
    report = srv._write_verification_bar()
    assert report["passed"] is False
    assert "Resolve contradicted or unknown feature witnesses." in report["reasons"]


def test_saved_output_or_expectation_change_invalidates_the_bar(tmp_path):
    srv = _checked_output_server(tmp_path)
    srv._banked_feature_checks = _banked_check(srv)
    assert srv._write_verification_bar()["passed"] is True
    Path(srv.out).write_bytes(b"externally changed STEP")
    assert srv._write_verification_bar()["passed"] is False
    Path(srv.out).write_bytes(b"banked STEP")
    srv.features["features"][0]["members"][0]["diameter"] = 3
    assert srv._write_verification_bar()["passed"] is False


def test_complete_witness_inventory_can_pass_independent_of_report_order(tmp_path):
    srv = _checked_output_server(tmp_path)
    ledger = copy.deepcopy(srv.features)
    feature = ledger["features"][0]
    second = copy.deepcopy(feature["members"][0])
    second.update(id="second", entry=[5, 0, 0])
    feature["members"].append(second)
    feature["quantity"] = 2
    ledger["protected_points"] = [
        {"id": "left-wall", "datum": ledger["frame"],
         "point": [1, 2, 3], "expected": "material"},
        {"id": "right-wall", "datum": ledger["frame"],
         "point": [4, 2, 3], "expected": "material"}]
    _record_feature_reading(srv, ledger, corrected=True)
    checks = _banked_check(srv)
    checks["features"][0]["members"].reverse()
    checks["protected_points"].reverse()
    srv._banked_feature_checks = checks
    write_saved_checks(srv)
    assert srv._write_verification_bar()["passed"] is True


@pytest.mark.parametrize("damage", ["missing_family", "missing_member", "duplicate_member",
                                    "wrong_member", "wrong_quantity", "missing_points",
                                    "duplicate_point", "wrong_frame", "malformed"])
def test_incomplete_or_malformed_witness_report_cannot_pass(tmp_path, damage):
    srv = _checked_output_server(tmp_path)
    ledger = copy.deepcopy(srv.features)
    ledger["protected_points"] = [
        {"id": "retained-wall", "datum": ledger["frame"],
         "point": [1, 2, 3], "expected": "material"}]
    _record_feature_reading(srv, ledger, corrected=True)
    checks = _banked_check(srv)
    assert srv._write_verification_bar()["passed"] is False
    srv._banked_feature_checks = copy.deepcopy(checks)
    assert srv._write_verification_bar()["passed"] is True
    if damage == "missing_family":
        checks["features"] = []
    elif damage == "missing_member":
        checks["features"][0]["members"] = []
    elif damage == "duplicate_member":
        checks["features"][0]["members"] *= 2
    elif damage == "wrong_member":
        checks["features"][0]["members"][0]["id"] = "unrecorded"
    elif damage == "wrong_quantity":
        checks["features"][0]["quantity"] += 1
    elif damage == "missing_points":
        checks["protected_points"] = []
    elif damage == "duplicate_point":
        checks["protected_points"] *= 2
    elif damage == "wrong_frame":
        checks["frame"] = "other-datum"
    else:
        checks["features"] = [None]
    srv._banked_feature_checks = checks
    write_saved_checks(srv)
    report = srv._write_verification_bar()
    assert report["passed"] is False
    assert any("does not cover every" in reason for reason in report["reasons"])


@pytest.mark.parametrize("level", ["report", "feature", "member", "point"])
def test_missing_witness_status_cannot_pass(tmp_path, level):
    srv = _checked_output_server(tmp_path)
    ledger = copy.deepcopy(srv.features)
    ledger["protected_points"] = [{"id": "wall", "datum": ledger["frame"],
                                    "point": [1, 2, 3], "expected": "material"}]
    _record_feature_reading(srv, ledger, corrected=True)
    checks = _banked_check(srv)
    srv._banked_feature_checks = copy.deepcopy(checks)
    assert srv._write_verification_bar()["passed"] is True
    targets = {"report": checks, "feature": checks["features"][0],
               "member": checks["features"][0]["members"][0],
               "point": checks["protected_points"][0]}
    targets[level].pop("status")
    srv._banked_feature_checks = checks
    write_saved_checks(srv)
    assert "Resolve contradicted or unknown feature witnesses." in srv._write_verification_bar()["reasons"]


def test_banked_witnesses_use_reimported_bytes_and_ignore_live_objects(monkeypatch, tmp_path):
    from cadai.v10 import feature_witness
    srv = _server(tmp_path, mode="edit")
    original, banked = object(), object()
    srv._original_baseline = original
    ledger = {"schema_version": 1, "frame": "input_datum", "features": [],
              "protected_points": [{"id": "material", "datum": "input_datum",
                                    "point": [1, 2, 3], "expected": "material"}]}
    srv._call_ours("record_features", {"ledger": ledger, "baseline_frame": "input_datum"})
    monkeypatch.setattr(srv, "_read_banked_shape", lambda: (banked, "own-output-hash"))
    evaluate = feature_witness.evaluate
    queried = []

    def classify(shape, point, tolerance):
        queried.append(shape)
        return "material"

    monkeypatch.setattr(feature_witness, "evaluate_inventory", lambda shape, ledger, **kwargs:
                        evaluate(shape, ledger, classifier=classify, **kwargs))
    report = srv._verify_features(banked=True)
    assert queried == [original, banked]
    assert report["object_name"] == "<banked STEP>"
    assert report["output_sha256"] == "own-output-hash"
    assert srv._banked_feature_checks["status"] == "sampled_consistent"


def test_description_yaml_keeps_all_declared_sheets_in_order(tmp_path):
    (tmp_path / "description.yaml").write_text(
        "task_type: generation\n"
        "description: Reproduce every declared sheet.\n"
        "input_files:\n"
        "  - detail.jpg\n"
        "  - input.png\n"
        "  - input2.png\n", encoding="utf-8")
    for name in ("detail.jpg", "input.png", "input2.png", "input99.png"):
        (tmp_path / name).write_bytes(b"drawing")

    drawings, _, instruction, is_edit = fixture_inputs(tmp_path)

    assert drawings == [tmp_path / name for name in
                        ("detail.jpg", "input.png", "input2.png")]
    assert instruction == "Reproduce every declared sheet."
    assert not is_edit


def test_description_yaml_supplies_edit_text_without_legacy_file(tmp_path):
    (tmp_path / "description.yaml").write_text(
        "task_type: editing\n"
        "description: |\n"
        "  Increase rib thickness by 2 mm.\n"
        "  Keep the rest of the part unchanged.\n"
        "input_files:\n"
        "  - supplied.stp\n", encoding="utf-8")
    (tmp_path / "supplied.stp").write_text("STEP", encoding="utf-8")

    drawings, step, instruction, is_edit = fixture_inputs(tmp_path)

    assert drawings == []
    assert step == tmp_path / "supplied.stp"
    assert instruction == ("Increase rib thickness by 2 mm.\n"
                           "Keep the rest of the part unchanged.")
    assert is_edit
    assert not (tmp_path / "edit_description.txt").exists()


@pytest.mark.parametrize("kind", ["traversal", "absolute", "symlink"])
def test_declared_inputs_cannot_escape_fixture(tmp_path, kind):
    fixture = tmp_path / "fixture"
    fixture.mkdir()
    outside = tmp_path / "outside.png"
    outside.write_bytes(b"outside")
    if kind == "traversal":
        name = "../outside.png"
    elif kind == "absolute":
        name = str(outside)
    else:
        (fixture / "linked.png").symlink_to(outside)
        name = "linked.png"
    # JSON is valid YAML, and quotes absolute paths without platform escaping.
    (fixture / "description.yaml").write_text(
        json.dumps({"task_type": "generation", "input_files": [name]}),
        encoding="utf-8")

    with pytest.raises(ValueError, match="relative file name|outside fixture"):
        fixture_inputs(fixture)


def test_missing_declared_sheet_is_not_silently_replaced(tmp_path):
    (tmp_path / "description.yaml").write_text(
        "task_type: generation\ninput_files: [input.png, input2.png]\n",
        encoding="utf-8")
    (tmp_path / "input.png").write_bytes(b"first sheet")
    (tmp_path / "input99.png").write_bytes(b"unrelated sheet")

    with pytest.raises(ValueError, match="missing declared input: input2.png"):
        fixture_inputs(tmp_path)


def test_mcp_list_preserves_actual_image_content(tmp_path):
    srv = _server(tmp_path)
    encoded = base64.b64encode(b"render pixels").decode("ascii")
    blocks = srv.to_content([
        ImageContent(type="image", data=encoded, mimeType="image/png"),
        TextContent(type="text", text="Measured after this render."),
    ])

    assert [block["type"] for block in blocks] == ["image", "text"]
    assert blocks[0]["data"] == encoded
    assert blocks[0]["mimeType"] == "image/png"
    assert blocks[1]["text"] == "Measured after this render."
    assert encoded not in blocks[1]["text"]


@pytest.mark.parametrize("label,box", [
    ("part_box", [80, 90, 200, 300]),
    ("part_box", [-0.1, 0, 0.9, 1]),
    ("part_box", [0, 0, 1.1, 1]),
    ("part_box", [0.8, 0, 0.2, 1]),
    ("part_box", [0.5, 0, 0.5, 1]),
    ("part_box", [0, 0, float("nan"), 1]),
    ("part_box", [False, 0, 1, 1]),
    ("part_box", None),
    ("region", [20, 30, 200, 300]),
    ("region", [0, 0.5, 1, 0.5]),
])
def test_projection_bad_box_cannot_export_or_compare(monkeypatch, tmp_path, label, box):
    srv = _server(tmp_path, drawings=[tmp_path / "drawing.png"])

    def forbidden(*args, **kwargs):
        raise AssertionError("Malformed crop must be refused before CAD work")

    srv._bd = SimpleNamespace(_resolve_session=forbidden)
    monkeypatch.setattr(cadai, "see", SimpleNamespace(project_diff=forbidden), raising=False)
    args = {"region": [0, 0, 1, 1], "part_box": [0.1, 0.1, 0.9, 0.9],
            "axis": "top", "mm_wide": 40, "mm_tall": 40, label: box}
    report = srv._call_ours("project_diff", args)

    assert label in report["error"]
    assert "fractions" in report["error"]
    assert "cropped region" in report["coordinate_frame"]
    assert not (tmp_path / "_pd.step").exists()
    assert not hasattr(srv, "_project_diff")


def test_projection_valid_crop_keeps_its_declared_coordinate_frame(monkeypatch, tmp_path):
    srv = _server(tmp_path, drawings=[tmp_path / "drawing.png"])
    srv._build_n = 7

    def export(path, kind):
        assert kind == "step"
        Path(path).write_bytes(b"own candidate")

    def compare(step, png, region, axis, width, height, box, include_filter_diagnostics=False):
        assert include_filter_diagnostics is True
        assert Path(step).read_bytes() == b"own candidate"
        assert png == srv.drawings[0]
        assert region == [0.2, 0.1, 0.8, 0.9]
        assert box == [0.1, 0.2, 0.9, 0.8]
        assert (axis, width, height) == ("front", 40, 30)
        return {"coverage": 1, "excess": 0, "outer_excess": 0, "clusters_mm": []}

    srv._bd = SimpleNamespace(_resolve_session=lambda: SimpleNamespace(export_file=export))
    monkeypatch.setattr(cadai, "see", SimpleNamespace(project_diff=compare), raising=False)
    report = srv._call_ours("project_diff", {"region": [0.2, 0.1, 0.8, 0.9],
        "part_box": [0.1, 0.2, 0.9, 0.8], "axis": "front", "mm_wide": 40, "mm_tall": 30})

    assert report["coverage"] == 1
    assert srv._project_diff["built_at"] == 7
    assert srv._project_diff["sheet"] == 1
    assert srv._project_diff["part_box"] == [0.1, 0.2, 0.9, 0.8]


def test_dimensions_keep_distinct_features_with_the_same_value(monkeypatch, tmp_path):
    monkeypatch.setattr(cadai, "see", SimpleNamespace(), raising=False)
    srv = _server(tmp_path)
    readings = [{"v": 10, "labels": "hole diameter", "quantity": 4},
                {"v": 10, "labels": "wall thickness"}]

    assert "error" not in srv._call_ours("record_dimensions", {"dims": readings})
    assert "error" not in srv._call_ours("record_dimensions", {"dims": [readings[0]]})

    assert srv.dims == readings
    assert json.loads((tmp_path / "dims.json").read_text()) == readings


def test_dimensions_refine_explicit_id_without_losing_other_features(monkeypatch, tmp_path):
    monkeypatch.setattr(cadai, "see", SimpleNamespace(), raising=False)
    srv = _server(tmp_path, drawings=[tmp_path / "drawing.png"])
    assert "error" not in srv._call_ours("record_dimensions", {"dims": [
        {"id": "mounting-holes", "v": 10, "quantity": 4,
         "labels": "mounting hole diameter"},
        {"id": "wall", "v": 10, "labels": "wall thickness"},
    ]})

    assert "error" not in srv._call_ours("record_dimensions", {"dims": [
        {"id": "mounting-holes", "v": 8, "quantity": 6},
    ], "correction": {
        "reason": "Re-read the mounting callout and its repetition count",
        "source": {"sheet": 1, "view": "front", "callout": "mounting hole diameter and count"},
    }})

    assert srv.dims == [
        {"id": "mounting-holes", "v": 8, "quantity": 6,
         "labels": "mounting hole diameter"},
        {"id": "wall", "v": 10, "labels": "wall thickness"},
    ]
    assert json.loads((tmp_path / "dims.json").read_text()) == srv.dims


def test_execute_requires_every_sheet_before_reaching_upstream(monkeypatch, tmp_path):
    srv = _server(tmp_path, drawings=[tmp_path / "input.png",
                                     tmp_path / "input2.png"])
    srv.dims = [{"v": 10, "labels": "wall thickness"}]
    srv._read_sheets = {1}
    srv._sheet_asked = srv._schedule_asked = srv._ink_asked = True
    calls = []

    def execute(**args):
        calls.append(args)
        return "built"

    monkeypatch.setattr(srv, "_bd_tools", lambda: {
        "execute": SimpleNamespace(fn=execute),
    })
    blocked = srv.call("execute", {"code": "part = 'built'"})

    assert blocked["unread_sheets"] == [2]
    assert calls == []
    srv._read_sheets.add(2)
    assert srv.call("execute", {"code": "part = 'built'"}) == "built"
    assert calls == [{"code": "part = 'built'"}]


@pytest.mark.parametrize("banked", [False, True])
def test_first_read_of_each_sheet_survives_exhausted_picture_caps(monkeypatch, tmp_path, banked):
    srv = _server(tmp_path, drawings=[tmp_path / "input.png",
                                     tmp_path / "input2.png"])
    if banked:
        srv.dims = [{"v": 10, "labels": "wall thickness"}]
    srv.looks = 14
    srv.looks_total = 16
    srv.looks_since_build = 10
    srv.built_once = False
    called = []

    def read_sheet(name, args):
        assert name == "see_drawing"
        called.append(args["sheet"])
        srv._read_sheets.add(args["sheet"])
        return {"_image": "pixels"}

    monkeypatch.setattr(srv, "_call_ours", read_sheet)
    for sheet in (1, 2):
        assert srv.call("see_drawing", {"sheet": sheet}) == {"_image": "pixels"}

    assert called == [1, 2]
    assert srv._read_sheets == {1, 2}
    assert (srv.looks, srv.looks_total, srv.looks_since_build) == (14, 16, 10)
    # Reading a declared sheet once is mandatory; repeated crops still count.
    assert "error" in srv.call("see_drawing", {"sheet": 1})
    assert called == [1, 2]


def test_failed_sheet_read_does_not_satisfy_the_all_sheet_gate(monkeypatch, tmp_path):
    srv = _server(tmp_path, drawings=[tmp_path / "input.png",
                                     tmp_path / "input2.png"])
    responses = iter([{"error": "Unreadable image"}, {"_image": "pixels"}])
    monkeypatch.setattr(cadai, "see", SimpleNamespace(
        crop=lambda *args: next(responses)), raising=False)

    assert "error" in srv._call_ours("see_drawing", {"sheet": 2})
    assert srv._read_sheets == set()
    assert srv._call_ours("see_drawing", {"sheet": 2}) == {"_image": "pixels"}
    assert srv._read_sheets == {2}


def test_load_input_preserves_original_and_repeated_load_keeps_edits(tmp_path):
    srv = _server(tmp_path, mode="edit")
    srv.input_step = str(tmp_path / "input.step")
    Path(srv.input_step).write_bytes(b"declared input for the mocked importer")
    session = SimpleNamespace(objects={}, namespace={})
    imports = []

    class Shape:
        def __init__(self):
            self.thickness = 10

    original = Shape()

    def import_cad_file(path, name):
        imports.append((path, name))
        session.objects[name] = original
        return {"loaded": name}

    srv._bd = SimpleNamespace(
        import_cad_file=import_cad_file,
        _resolve_session=lambda: SimpleNamespace(_session=session))

    assert srv.call("load_input", {}) == {"loaded": "original"}
    part = session.namespace["part"]
    assert session.namespace["original"] is original
    assert part is not original
    part.thickness = 12
    assert original.thickness == 10

    repeated = srv.call("load_input", {})

    assert repeated["loaded"] == "original"
    assert session.namespace["part"] is part
    assert part.thickness == 12
    assert imports == [(str(Path(srv.input_step).resolve()), "original")]
    assert srv._original_baseline is not original
    assert srv._original_baseline is not part
    assert srv._original_baseline.thickness == 10
    assert srv._original_baseline is not original
    assert srv._original_baseline.thickness == 10
    assert srv._build_n == 1


def test_tool_trace_retains_arguments_error_and_image_artifact(monkeypatch, tmp_path):
    srv = _server(tmp_path)
    raw = b"render evidence bytes"
    encoded = base64.b64encode(raw).decode("ascii")
    args = {"sheet": 2, "region": [0.1, 0.2, 0.5, 0.7]}
    monkeypatch.setattr(srv, "call", lambda name, arguments: {
        "_image": encoded, "error": "Inspection reported a mismatch"})
    monkeypatch.setattr(harness_v10, "die_if_wedged", lambda context: None)

    response = srv.handle({"id": 1, "method": "tools/call", "params": {
        "name": "see_drawing", "arguments": args,
    }})

    assert response["isError"] is True
    assert response["content"][0]["data"] == encoded
    records = (tmp_path / "tools.jsonl").read_text().splitlines()
    assert len(records) == 1
    record = json.loads(records[0])
    assert record["name"] == "see_drawing"
    assert record["arguments"] == args
    assert record["response"]["isError"] is True
    saved = record["response"]["content"][0]
    assert saved["type"] == "image"
    assert "data" not in saved
    assert saved["sha256"] == hashlib.sha256(raw).hexdigest()
    assert (tmp_path / saved["artifact"]).read_bytes() == raw
    assert record["response"]["content"][1]["type"] == "text"
    assert "Inspection reported a mismatch" in record["response"]["content"][1]["text"]


def test_explicit_generation_task_wins_over_step_and_description(tmp_path):
    (tmp_path / "description.yaml").write_text(
        "task_type: generation\n"
        "description: Build the part from its drawing.\n"
        "input_files: [input.png, auxiliary.step]\n", encoding="utf-8")
    (tmp_path / "input.png").write_bytes(b"drawing")
    (tmp_path / "auxiliary.step").write_text("STEP", encoding="utf-8")

    drawings, step, instruction, is_edit = fixture_inputs(tmp_path)

    assert drawings == [tmp_path / "input.png"]
    assert step == tmp_path / "auxiliary.step"
    assert instruction == "Build the part from its drawing."
    assert not is_edit


def test_execute_file_uses_all_sheet_and_dimension_preconditions(monkeypatch, tmp_path):
    srv = _server(tmp_path, drawings=[tmp_path / "input.png",
                                     tmp_path / "input2.png"])
    source = tmp_path / "build.py"
    source.write_text("part = 'built'\n", encoding="utf-8")
    srv._read_sheets = {1}
    srv._sheet_asked = srv._schedule_asked = srv._ink_asked = True
    calls = []

    def execute_file(**args):
        calls.append(args)
        return "built"

    monkeypatch.setattr(srv, "_bd_tools", lambda: {
        "execute_file": SimpleNamespace(fn=execute_file),
    })
    args = {"path": str(source)}

    assert srv.call("execute_file", args)["unread_sheets"] == [2]
    srv._read_sheets.add(2)
    assert "record_dimensions" in srv.call("execute_file", args)["error"]
    assert calls == []
    srv.dims = [{"v": 10, "labels": "wall thickness"}]
    assert srv.call("execute_file", args) == "built"
    assert calls == [args]
    assert srv._build_n == 1


@pytest.mark.parametrize("code", [
    "source = '/tmp/forbidden.step'\npart = import_step(source)",
    "from build123d import import_step as read_geometry\n"
    "source = '/tmp/forbidden.step'\npart = read_geometry(source)",
    "import build123d as bd\npart = bd.import_brep(source)",
    "loader = import_stl\npart = loader(source)",
])
def test_geometry_loader_ast_rejects_variable_paths_and_aliases(code):
    rejected = harness_v10.Server._refuse_file_load(code)

    assert "CLEAN ROOM" in rejected["error"]
    assert "load_input" in rejected["error"]


def test_geometry_loader_ast_allows_code_that_builds_geometry():
    assert harness_v10.Server._refuse_file_load(
        "from build123d import Box\npart = Box(12, 14, 16)\n") is None


@pytest.mark.parametrize("name, argument", [
    ("verify_spec", "spec_path"),
    ("inspect_drawing", "svg_path"),
    ("lint_drawing", "svg_path"),
    ("render_drawing", "svg_path"),
    ("prepare_drawing", "image_path"),
    ("crop_drawing", "image_path"),
])
def test_upstream_read_tools_only_accept_declared_inputs_or_current_work(monkeypatch, tmp_path,
                                                                       name, argument):
    work = tmp_path / "current-run"
    work.mkdir()
    declared = tmp_path / "input.png"
    declared.write_bytes(b"declared drawing")
    outside = tmp_path / "other-run.svg"
    outside.write_text("unrelated artifact", encoding="utf-8")
    generated = work / "generated.svg"
    generated.write_text("this run's artifact", encoding="utf-8")
    srv = _server(work, drawings=[declared])
    calls = []

    def inspect(**args):
        calls.append(args)
        return {"inspected": True}

    monkeypatch.setattr(srv, "_bd_tools", lambda: {
        name: SimpleNamespace(fn=inspect),
    })

    rejected = srv.call(name, {argument: str(outside)})
    assert "CLEAN ROOM" in rejected["error"]
    assert calls == []
    for allowed in (declared, generated):
        assert srv.call(name, {argument: str(allowed)}) == {"inspected": True}
    expected = [{argument: str(path.resolve())} for path in (declared, generated)]
    if name == "prepare_drawing":
        for args in expected:
            args["output_dir"] = str((work / "drawing_regions").resolve())
    elif name == "crop_drawing":
        for args in expected:
            args["output_path"] = str((work / "drawing_crop.png").resolve())
    assert calls == expected


@pytest.mark.parametrize("fails", [False, True])
def test_declared_external_file_is_pinned_without_granting_its_directory(monkeypatch, tmp_path, fails):
    from build123d_mcp.tools import _paths
    work = tmp_path / "current-run"
    work.mkdir()
    declared = tmp_path / "input.png"
    declared.write_bytes(b"authored drawing")
    sibling = tmp_path / "unrelated.step"
    sibling.write_bytes(b"unrelated bytes")
    srv = _server(work, drawings=[declared])
    # Remove the test machine's broad temp root to exercise the real boundary.
    monkeypatch.setattr(_paths, "_allowed_roots", lambda:
                        [str(work)] + ([_paths._root_var.get()] if _paths._root_var.get() else []))
    def inspect(**args):
        assert _paths.safe_input_path(args["svg_path"]) == str(declared)
        with pytest.raises(ValueError, match="outside"):
            _paths.safe_input_path(str(sibling))
        with pytest.raises(ValueError, match="outside"):
            _paths.safe_output_path(str(sibling))
        if fails:
            raise RuntimeError("authored tool failure")
        return {"inspected": True}
    monkeypatch.setattr(srv, "_bd_tools", lambda: {"inspect_drawing": SimpleNamespace(fn=inspect)})
    token = _paths._root_var.set(None)
    try:
        if fails:
            with pytest.raises(RuntimeError, match="authored tool failure"):
                srv.call("inspect_drawing", {"svg_path": str(declared)})
        else:
            assert srv.call("inspect_drawing", {"svg_path": str(declared)}) == {"inspected": True}
        assert _paths._root_var.get() is None
        with pytest.raises(ValueError, match="outside"):
            _paths.safe_input_path(str(declared))
    finally:
        _paths._root_var.reset(token)


def test_sequential_edit_features_get_distinct_names_and_preserve_original(monkeypatch, tmp_path):
    srv = _server(tmp_path, mode="edit")
    original = object()
    session = SimpleNamespace(objects={"original": original,
                                       "candidate_1": object()})
    srv._bd = SimpleNamespace(
        _resolve_session=lambda: SimpleNamespace(_session=session))
    calls = []

    def edit_feature(**args):
        calls.append(args)
        session.objects[args["result_name"]] = object()
        return {"created": args["result_name"]}

    monkeypatch.setattr(srv, "_bd_tools", lambda: {
        "edit_feature": SimpleNamespace(fn=edit_feature),
    })
    first_args = {}
    assert srv.call("edit_feature", first_args) == {"created": "candidate_2"}
    assert first_args == {}
    assert srv.call("edit_feature", {}) == {"created": "candidate_3"}
    assert [call["result_name"] for call in calls] == ["candidate_2", "candidate_3"]

    rejected = srv.call("edit_feature", {"result_name": "original"})
    assert "Preserve original" in rejected["error"]
    assert len(calls) == 2
    assert session.objects["original"] is original


@pytest.mark.parametrize("json_result", [False, True])
def test_scored_export_banks_candidate_and_failed_bank_keeps_floor(monkeypatch, tmp_path,
                                                                  json_result):
    monkeypatch.setenv("V7_PERSIST", "0")
    srv = _server(tmp_path)
    floor = b"previously banked valid STEP"
    Path(srv.out).write_bytes(floor)
    srv.dims = [{"v": 10, "labels": "wall thickness"}]
    monkeypatch.setattr(srv, "_census_gate", lambda: ([], None))
    for name in ("_topology_complaint", "_orphan_complaint", "_source_complaint",
                 "_silhouette_complaint", "_plan_bind_complaint"):
        monkeypatch.setattr(srv, name, lambda: None)

    def must_not_run(*args, **kwargs):
        raise AssertionError("A failed bank must not export or report reconciliation success")

    monkeypatch.setattr(srv, "_face_census", must_not_run)
    monkeypatch.setattr(srv, "_hole_reconcile", must_not_run)
    failure = {"banked": False, "error": "Candidate is not watertight"}
    returned = json.dumps(failure) if json_result else failure
    calls = []

    def bank_candidate(**args):
        calls.append(args)
        return returned

    monkeypatch.setattr(srv, "_bd_tools", lambda: {
        "bank_candidate": SimpleNamespace(fn=bank_candidate),
        "export": SimpleNamespace(fn=must_not_run),
    })

    result = srv.call("export", {"filename": srv.out, "format": "step",
                                 "object_name": "candidate_2"})

    assert result == returned
    assert calls == [{"filename": srv.out, "object_name": "candidate_2"}]
    assert Path(srv.out).read_bytes() == floor
    assert "EXPORTED" not in str(result)
    assert "reconcile" not in str(result)


def test_through_hole_census_honors_explicit_quantity():
    dims = [{"v": 4, "labels": "Ø4 THRU", "quantity": 3}]
    hole = {"diameter": 4, "bottom": "through"}

    complaints = harness_v10.Server.thru_blind_complaints(dims, [hole])

    assert len(complaints) == 1
    assert "3x Ø4.0 THRU" in complaints[0]
    assert "only 1 through hole" in complaints[0]
    assert harness_v10.Server.thru_blind_complaints(dims, [dict(hole) for _ in range(3)]) == []


def _feature_ledger():
    return {"schema_version": 1, "frame": "part_datum", "features": [{
        "id": "side-drills", "source": {"sheet": 1, "view": "side", "callout": "plain through bores"},
        "datum": "part_datum", "kind": "plain_bore", "quantity": 1,
        "members": [{"id": "first", "entry": [0, 0, 0], "axis": [0, 0, 1],
                     "diameter": 2, "opening": "through", "depth": 10,
                     "witnesses": [{"point": [2, 0, 5], "expected": "material"}]}],
    }]}


def test_feature_record_rejects_undeclared_sheet_without_replacing_prior_ledger(tmp_path):
    srv = _server(tmp_path, drawings=[tmp_path / "input.png"])
    srv._call_ours("record_features", {"ledger": _feature_ledger()})
    recorded = (tmp_path / "features.json").read_bytes()
    invalid = _feature_ledger()
    invalid["features"][0]["source"]["sheet"] = 2

    rejected = srv._call_ours("record_features", {"ledger": invalid})

    assert "declared drawing sheet" in rejected["error"]
    assert (tmp_path / "features.json").read_bytes() == recorded
    assert srv.features["features"][0]["source"]["sheet"] == 1


def test_protected_feature_checks_use_private_input_and_selected_candidate(monkeypatch, tmp_path):
    from cadai.v10 import feature_witness

    srv = _server(tmp_path, mode="edit")
    original, overwritten_name, current, selected = (object() for _ in range(4))
    srv._original_baseline = original
    srv._build_n = 3
    ledger = {"schema_version": 1, "frame": "input_datum", "features": [],
              "protected_points": [{"id": "blend-material", "datum": "input_datum",
                                    "point": [1, 2, 3], "expected": "material"}]}
    srv._call_ours("record_features", {"ledger": ledger, "baseline_frame": "input_datum"})
    session = SimpleNamespace(objects={"original": overwritten_name, "chosen": selected},
                              current_shape=current)
    srv._bd = SimpleNamespace(_resolve_session=lambda: SimpleNamespace(_session=session))
    evaluate = feature_witness.evaluate
    queries = []

    def classify(shape, point, tolerance):
        queries.append(shape)
        return "material" if shape is original else "void"

    monkeypatch.setattr(feature_witness, "evaluate", lambda shape, ledger, **kwargs:
                        evaluate(shape, ledger, classifier=classify, **kwargs))

    report = srv._verify_features("chosen")

    assert queries == [original, selected]
    assert report["status"] == "contradicted"
    assert report["geometry_revision"] == 3
    assert report["object_name"] == "chosen"
    assert report["point_issues"][0]["object"] == "candidate"
    saved = json.loads((tmp_path / "feature-live-checks.json").read_text())
    assert saved["protected_points"][0]["checks"][0]["observed"] == "material"
    assert saved["protected_points"][0]["checks"][1]["observed"] == "void"


def test_targeted_family_has_fresh_budget_and_preserves_both_complete_reports(monkeypatch, tmp_path):
    from cadai.v10 import feature_witness

    srv = _server(tmp_path, drawings=[tmp_path / "input.png"])
    ledger = _feature_ledger()
    first = ledger["features"][0]
    first["members"][0].update(entry=[-2, 0, 0],
                               witnesses=[{"point": [-2, 2, 5], "expected": "material"}])
    second = copy.deepcopy(first)
    second["id"] = "second-family"
    second["members"][0].update(entry=[2, 0, 0],
                                witnesses=[{"point": [2, 2, 5], "expected": "material"}])
    ledger["features"].append(second)
    srv._call_ours("record_features", {"ledger": ledger})
    session = SimpleNamespace(objects={}, current_shape=object())
    srv._bd = SimpleNamespace(_resolve_session=lambda: SimpleNamespace(_session=session))
    evaluate = feature_witness.evaluate

    def classify(shape, point, tolerance):
        x, y, z = point
        if not (-5 < x < 5 and -5 < y < 5 and 0 < z < 10):
            return "void"
        return "void" if any(math.hypot(x - center, y) < 1 for center in (-2, 2)) else "material"

    monkeypatch.setattr(feature_witness, "evaluate", lambda shape, ledger, **kwargs:
                        evaluate(shape, ledger, classifier=classify, **kwargs))
    whole = srv._verify_features(probe_budget=18)
    prior_path = Path(whole["evidence_file"])
    prior_bytes = prior_path.read_bytes()
    assert whole["features"][1]["members"][0]["status"] == "unknown"

    targeted = srv._verify_features(probe_budget=18, feature_id="second-family")

    assert targeted["status"] == "sampled_consistent"
    assert targeted["scope"] == {"recorded_features": 2, "checked_features": ["second-family"],
                                  "protected_points_included": True, "all_features": False}
    assert whole["ledger_sha256"] == targeted["ledger_sha256"]
    assert len(srv.features["features"]) == 2
    assert prior_path != Path(targeted["evidence_file"])
    assert prior_path.read_bytes() == prior_bytes
    assert json.loads(Path(targeted["evidence_file"]).read_text())["scope"]["all_features"] is False
    assert json.loads((tmp_path / "feature-live-checks.json").read_text())["scope"] == targeted["scope"]


@pytest.mark.parametrize("name, key", [("prepare_drawing", "overview"), ("crop_drawing", "crop")])
def test_drawing_helper_returns_real_pixels_and_preserves_coordinate_metadata(tmp_path, name, key):
    srv = _server(tmp_path)
    image = tmp_path / "overview.png" if name == "prepare_drawing" else tmp_path / "selected.png"
    image.write_bytes(b"generated PNG pixels")
    args = {"output_dir": str(tmp_path)} if name == "prepare_drawing" else {"output_path": str(image)}
    metadata = {key: str(image), "coordinate_mapping": {"crop_to_source": [[1, 0, 42], [0, 1, 9], [0, 0, 1]]}}

    result = srv._drawing_image(name, args, json.dumps(metadata))
    blocks = srv.to_content(result)

    assert blocks[0]["type"] == "image"
    assert base64.b64decode(blocks[0]["data"]) == image.read_bytes()
    assert json.loads(blocks[1]["text"])["coordinate_mapping"] == metadata["coordinate_mapping"]
    assert "_image" not in json.loads(blocks[1]["text"])


def test_drawing_helper_cannot_attach_foreign_returned_image(tmp_path):
    work = tmp_path / "run"
    work.mkdir()
    srv = _server(work)
    foreign = tmp_path / "foreign.png"
    foreign.write_bytes(b"foreign pixels")

    result = srv._drawing_image("crop_drawing", {"output_path": str(work / "selected.png")},
                               {"crop": str(foreign)})

    assert "outside its declared output" in result["error"]
    assert "_image" not in result


def test_multi_format_diagnostics_keep_upstream_base_and_scored_extension_is_banked(monkeypatch, tmp_path):
    srv = _server(tmp_path, mode="edit")
    calls = []

    def export(**args):
        calls.append(("export", args))
        return "diagnostic output"

    def bank(**args):
        calls.append(("bank", args))
        Path(args["filename"]).write_text("synthetic saved output", encoding="utf-8")
        return {"banked": True}

    monkeypatch.setattr(srv, "_bd_tools", lambda: {
        "export": SimpleNamespace(fn=export), "bank_candidate": SimpleNamespace(fn=bank)})

    assert srv.call("export", {"filename": "diagnostic", "format": "step, stl"}) == "diagnostic output"
    assert calls[0] == ("export", {"filename": str(tmp_path / "diagnostic"), "format": "step, stl"})
    result = srv.call("export", {"filename": "output", "format": " step "})
    assert result["banked"] is True and "requirements" in result
    assert calls[1] == ("bank", {"filename": srv.out, "object_name": ""})


def test_gate_error_detection_distinguishes_advice_from_actual_export_failure():
    warning = "Exported to diagnostic.step\n⚠ VALIDITY GATE FAIL — invalid solid"

    assert harness_v10.Server._tool_error(warning, "export")
    assert harness_v10.Server._tool_error({"export_report": warning}, "export")
    assert not harness_v10.Server._tool_error(json.dumps({"snippet": warning}), "execute")
    assert not harness_v10.Server._tool_error(warning, "repair_advice")
    assert harness_v10.Server._tool_error("render_drawing error: invalid svg", "render_drawing")


def test_explicit_empty_drawing_list_cannot_fall_back_to_undeclared_png(monkeypatch, tmp_path):
    monkeypatch.setenv("HARNESS_WORK", str(tmp_path))
    monkeypatch.setenv("HARNESS_PNG", str(tmp_path / "undeclared.png"))
    monkeypatch.setenv("HARNESS_DRAWINGS", "[]")
    monkeypatch.setattr(harness_v10.Server, "_build_tools", lambda self: [])

    srv = harness_v10.Server()

    assert srv.drawings == []
    assert srv.png is None


def test_script_cannot_truncate_banked_scored_output(monkeypatch, tmp_path):
    srv = _server(tmp_path, mode="edit")
    floor = b"valid banked floor"
    Path(srv.out).write_bytes(floor)

    def must_not_run(**args):
        raise AssertionError("script must not overwrite the scored STEP")

    monkeypatch.setattr(srv, "_bd_tools", lambda: {"script": SimpleNamespace(fn=must_not_run)})

    rejected = srv.call("script", {"save_to": srv.out})

    assert "reserved for bank_candidate" in rejected["error"]
    assert Path(srv.out).read_bytes() == floor
