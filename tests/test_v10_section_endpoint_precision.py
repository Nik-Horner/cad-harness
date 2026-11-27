"""Constructed native sections with controlled reported vertex uncertainty."""
import pytest

bd = pytest.importorskip("build123d")
from OCP.BRep import BRep_Tool
from OCP.gp import gp_Pnt
from OCP.TopAbs import TopAbs_VERTEX
from cadai.v10.section_witness import _native_section

PLANE = {"origin": [0, 0, 5], "normal": [0, 0, 1], "x_direction": [1, 0, 0]}


@pytest.mark.parametrize("residual,tolerance,accepted", [
    (6e-7, 1e-6, True), (7e-6, 1e-5, True), (6e-7, 1e-7, False)])
def test_endpoint_uses_its_reported_precision_without_snapping(monkeypatch, residual, tolerance, accepted):
    shape = bd.Solid.make_box(20, 12, 10)
    original_point = BRep_Tool.Pnt_s
    original_tolerance = BRep_Tool.Tolerance_s

    def point(vertex):
        p = original_point(vertex)
        return gp_Pnt(p.X() + residual, p.Y(), p.Z())

    def precision(native):
        return tolerance if native.ShapeType() == TopAbs_VERTEX else original_tolerance(native)

    monkeypatch.setattr(BRep_Tool, "Pnt_s", point)
    monkeypatch.setattr(BRep_Tool, "Tolerance_s", precision)
    report = _native_section(shape, PLANE)
    if accepted:
        assert len(report["edges"]) == 4
        for edge in report["edges"]:
            assert edge["native_resolution_mm"] >= tolerance
            assert edge["start_vertex_residual_mm"] == pytest.approx(residual, abs=1e-14)
            assert edge["start"][0] in (0, 20)
    else:
        assert report["status"] == "unknown"
        assert report["endpoint_failure"]["residual_mm"] > report["endpoint_failure"]["guard_mm"]


def test_underresolved_native_precision_cannot_approve_a_complete_profile(monkeypatch):
    from cadai.v10.section_witness import evaluate
    original = BRep_Tool.Tolerance_s
    monkeypatch.setattr(BRep_Tool, "Tolerance_s", lambda native:
                        1.0 if native.ShapeType() == TopAbs_VERTEX else original(native))
    points = [[0, 0], [20, 0], [20, 12], [0, 12]]
    curves = [{"id": str(i), "kind": "line", "start": a, "end": b}
              for i, (a, b) in enumerate(zip(points, points[1:] + points[:1]))]
    ledger = {"schema_version": 1, "frame": "own-box", "sections": [{
        "id": "own-outline", "source": {"sheet": 1, "view": "section", "callout": "20 by 12"},
        "plane": PLANE, "tolerance": {"linear_mm": .01, "angular_deg": .1},
        "topology_policy": "single_edge", "coverage": "complete_profile",
        "primitives": curves, "loops": [{"id": "outer", "primitives": [str(i) for i in range(4)]}]}]}
    assert evaluate(bd.Solid.make_box(20, 12, 10), ledger)["status"] == "unknown"


@pytest.mark.parametrize("tolerance,accepted", [(1e-6, True), (1e-7, False)])
def test_surface_uv_uses_bounded_native_uncertainty(monkeypatch, tolerance, accepted):
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.TopAbs import TopAbs_FACE
    original_value, original_tolerance = BRepAdaptor_Surface.Value, BRep_Tool.Tolerance_s
    def value(surface, u, v):
        point = original_value(surface, u, v)
        return gp_Pnt(point.X() + 6e-7, point.Y(), point.Z())
    monkeypatch.setattr(BRepAdaptor_Surface, "Value", value)
    monkeypatch.setattr(BRep_Tool, "Tolerance_s", lambda native:
                        tolerance if native.ShapeType() == TopAbs_FACE else original_tolerance(native))
    report = _native_section(bd.Solid.make_box(20, 12, 10), PLANE)
    assert (report["status"] == "resolved") is accepted
    if not accepted:
        assert any(check.get("source_surface_gap_mm", 0) > check.get("source_surface_guard_mm", 1)
                   for edge in report["edges"] for check in edge.get("transverse_checks", []))
