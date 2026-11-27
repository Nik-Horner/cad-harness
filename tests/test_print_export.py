"""Print-ready export: 3MF + STL + printability report."""

import json
import struct
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

build123d = pytest.importorskip("build123d")
from build123d import Align, Box, Pos  # noqa: E402

from cadai import print_export as pe  # noqa: E402

UP = (Align.CENTER, Align.CENTER, Align.MIN)


def _t_shape():
    return Box(10, 10, 20, align=UP) + Pos(0, 0, 20) * Box(40, 10, 5, align=UP)


def test_box_report_is_clean():
    r = pe.print_report(Box(60, 40, 8, align=UP))
    assert r["size_mm"] == [60, 40, 8]
    assert r["watertight"] and r["open_edges"] == 0
    assert r["solid_count"] == 1
    assert r["fits_bed"] and not r["needs_supports"]
    assert r["volume_cm3"] == pytest.approx(19.2)
    assert r["warnings"] == []
    assert "Ready to slice" in r["summary"]


def test_t_shape_needs_supports_and_suggests_a_better_orientation():
    r = pe.print_report(_t_shape())
    assert r["needs_supports"]
    assert r["overhang_fraction"] > 0.1
    assert r["suggested_orientation"] != "as designed"
    assert any("expect supports" in w for w in r["warnings"])


def test_too_big_reports_rotation_hint():
    r = pe.print_report(Box(240, 50, 50, align=UP))
    assert not r["fits_bed"] and r["fits_bed_rotated"]
    assert "turn it on its side" in r["warnings"][0]
    r = pe.print_report(Box(300, 300, 50, align=UP))
    assert not r["fits_bed_rotated"]


def test_loose_pieces_in_one_part_are_flagged():
    r = pe.print_report(Box(10, 10, 10, align=UP) + Pos(30, 0, 0) * Box(10, 10, 10, align=UP))
    assert r["solid_count"] == 2
    assert "2 separate pieces" in r["warnings"][0]


def test_separate_parts_are_not_a_problem():
    """A multi-part (multi-colour) print is several objects on purpose."""
    V1, T1 = pe.tessellate(Box(10, 10, 5, align=UP))
    V2, T2 = pe.tessellate(Pos(0, 0, 5) * Box(4, 4, 2, align=UP))
    r = pe.report_from_parts([{"name": "plate", "vertices": V1, "triangles": T1},
                              {"name": "stripe", "vertices": V2, "triangles": T2}])
    assert [p["name"] for p in r["parts"]] == ["plate", "stripe"]
    assert not any("separate pieces" in w for w in r["warnings"])
    assert r["size_mm"] == [10, 10, 7]


def test_watertight_check_merges_face_boundaries():
    V, T = pe.tessellate(Box(5, 5, 5, align=UP))
    ok, bad = pe.is_watertight(V, T)
    assert ok and bad == 0
    # Drop one triangle → three open edges.
    ok, bad = pe.is_watertight(V, T[1:])
    assert not ok and bad == 3


def test_threemf_round_trip_keeps_names_colours_placement(tmp_path):
    from cadai.threemf import BuildItem, MeshObject, read_3mf, write_3mf

    V, T = pe.tessellate(Box(10, 10, 5, align=UP))
    obj = MeshObject("Plate", [tuple(v) for v in V.tolist()], [tuple(t) for t in T.tolist()], "#F5C518",
                     {"proto:steps": "Base plate: Extrude 5 mm"})
    move = (1, 0, 0, 0, 1, 0, 0, 0, 1, 20, 0, 0)
    write_3mf(tmp_path / "a.3mf", [obj], [BuildItem(0), BuildItem(0, move, "Plate copy")],
              title="Test", extras={"Metadata/cadai/tree.json": "{}"})
    back = read_3mf(tmp_path / "a.3mf")
    assert [o["name"] for o in back["objects"]] == ["Plate", "Plate"]
    assert back["objects"][0]["color"] == "#F5C518"
    assert back["objects"][0]["metadata"]["proto:steps"].startswith("Base plate")
    xs = [max(v[0] for v in o["vertices"]) for o in back["objects"]]
    assert xs == [5.0, 25.0]
    assert back["metadata"]["Title"] == "Test" and "Metadata/cadai/tree.json" in back["extras"]
    model = zipfile.ZipFile(tmp_path / "a.3mf").read("3D/3dmodel.model").decode()
    assert 'unit="millimeter"' in model and "<basematerials" in model
    # a third-party reader still opens it
    from build123d import Mesher

    assert len(Mesher().read(str(tmp_path / "a.3mf"))) >= 1


def test_bed_from_env():
    assert pe.bed_from_env({"PROTO_BED_MM": "256x256x256"}) == (256, 256, 256)
    assert pe.bed_from_env({"PROTO_BED_MM": "nonsense"}) == pe.DEFAULT_BED_MM
    assert pe.bed_from_env({}) == pe.DEFAULT_BED_MM
