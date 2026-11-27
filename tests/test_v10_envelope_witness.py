"""Own native envelope controls; no benchmark, model or drawing inputs."""
import copy
import math

import pytest

bd = pytest.importorskip("build123d")

from cadai.v10.defeature_trial import content_sha256
from cadai.v10 import envelope_witness
from cadai.v10.section_witness import evaluate as evaluate_section

ALIGN = (bd.Align.MIN, bd.Align.MIN, bd.Align.MIN)


def member(*, low=(0, 0, 0), high=(20, 12, 10), tolerance=.01):
    return {"id": "own-body", "min": list(low), "max": list(high), "tolerance_mm": tolerance}


def box():
    return bd.Box(20, 12, 10, align=ALIGN)


def check(shape, reading, **options):
    before_shape, before_reading = content_sha256(shape), copy.deepcopy(reading)
    report = envelope_witness.evaluate_member(shape, reading, **options)
    assert content_sha256(shape) == before_shape
    assert reading == before_reading
    assert report["checks"] == []
    assert report["status"] == report["dimensional_check"]["status"]
    return report


def test_native_exact_envelope_accepts_one_solid_compound_wrapper():
    shape = box()
    report = check(shape, member())
    assert report["status"] == "sampled_consistent", report
    assert report["probes_used"] == 1 and report["budget_exhausted"] is False
    detail = report["dimensional_check"]
    assert detail["expected"] == {"min": [0., 0., 0.], "max": [20., 12., 10.], "tolerance_mm": .01}
    assert detail["observed"]["min"] == pytest.approx([0, 0, 0])
    assert detail["observed"]["max"] == pytest.approx([20, 12, 10])
    assert "optimal bounds" in detail["observed"]["method"]
    assert detail["deviations_mm"] == {"min": [0, 0, 0], "max": [0, 0, 0]}
    assert len(detail["extremum_precision_checks"]) == 6
    assert {(row["extremum"], row["axis"]) for row in detail["extremum_precision_checks"]} == {
        (extremum, axis) for extremum in ("min", "max") for axis in ("x", "y", "z")}
    assert all(row["status"] == "consistent" and row["absolute_error_mm"] == 0
               and row["native_resolution_mm"] == pytest.approx(1e-6)
               for row in detail["extremum_precision_checks"])
    assert "not certified error bounds" in report["limits"]


@pytest.mark.parametrize("dimensions", [(22, 12, 10), (20, 12, 13), (20, 11, 10)])
def test_native_wrong_width_height_or_depth_is_contradicted(dimensions):
    report = check(bd.Box(*dimensions, align=ALIGN), member())
    assert report["status"] == "contradicted", report
    assert any(abs(value) > .01 for value in report["dimensional_check"]["deviations_mm"]["max"])


@pytest.mark.parametrize("width,status", [
    (20.005, "sampled_consistent"),
    (20.0099995, "unknown"),
    (20.01, "unknown"),
    (20.0100005, "unknown"),
    (20.0101, "contradicted"),
])
def test_native_source_tolerance_boundary_requires_resolved_numerical_margin(width, status):
    report = check(bd.Box(width, 12, 10, align=ALIGN), member())
    assert report["status"] == status, report
    detail = report["dimensional_check"]
    row = next(row for row in detail["extremum_precision_checks"]
               if row["extremum"] == "max" and row["axis"] == "x")
    assert row["expected_mm"] == 20
    assert row["observed_mm"] == pytest.approx(width)
    assert row["absolute_error_mm"] == pytest.approx(abs(width - 20))
    assert row["native_resolution_mm"] == pytest.approx(1e-6)
    assert row["status"] == ("consistent" if status == "sampled_consistent" else status)
    assert detail["deviations_mm"]["max"][0] == pytest.approx(width - 20)
    assert all(other["status"] == "consistent" for other in detail["extremum_precision_checks"] if other is not row)
    if status == "unknown":
        assert "straddles" in report["reason"]


def midsection():
    points = [(0, 0), (20, 0), (20, 12), (0, 12)]
    return {"schema_version": 1, "frame": "own-world", "sections": [{
        "id": "own-middle", "source": {"sheet": 1, "view": "own section", "callout": "20 by 12 body"},
        "plane": {"origin": [0, 0, 5], "normal": [0, 0, 1], "x_direction": [1, 0, 0]},
        "tolerance": {"linear_mm": .01, "angular_deg": .1}, "topology_policy": "single_edge",
        "primitives": [{"id": f"side-{i}", "kind": "line", "start": list(point),
                        "end": list(points[(i + 1) % 4])} for i, point in enumerate(points)],
        "tangencies": []}]}


def test_attached_tab_outside_recorded_plane_changes_envelope_but_not_middle_section():
    baseline = box()
    source = content_sha256(baseline)
    changed = baseline + bd.Pos(19, 4, 8) * bd.Box(5, 4, 2, align=ALIGN)
    assert changed.is_valid and len(changed.solids()) == 1
    assert content_sha256(baseline) == source
    assert evaluate_section(baseline, midsection())["status"] == "consistent"
    assert evaluate_section(changed, midsection())["status"] == "consistent"
    report = check(changed, member())
    assert report["status"] == "contradicted", report
    assert report["dimensional_check"]["observed"]["max"] == pytest.approx([24, 12, 10])


def test_hollow_and_filled_bodies_with_equal_bounds_both_pass_with_explicit_limit():
    filled = box()
    hollow = filled - bd.Pos(2, 2, 2) * bd.Box(16, 8, 10, align=ALIGN)
    assert hollow.is_valid and len(hollow.solids()) == 1 and hollow.volume < filled.volume
    for shape in (filled, hollow):
        report = check(shape, member())
        assert report["status"] == "sampled_consistent", report
        assert "do not prove interior material" in report["limits"]
        assert "wall thickness" in report["dimensional_check"]["limits"]


def test_rotated_translated_bounds_use_declared_world_coordinates_without_alignment():
    shape = bd.Box(10, 20, 30, align=ALIGN).moved(bd.Location((40, -8, 5), (0, 0, 90)))
    report = check(shape, member(low=(20, -8, 5), high=(40, 2, 35)))
    assert report["status"] == "sampled_consistent", report
    unaligned = check(shape, member(high=(10, 20, 30)))
    assert unaligned["status"] == "contradicted"


def test_native_step_export_reimport_keeps_the_world_envelope(tmp_path):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
    shape = box().moved(bd.Location((11, -7, 3)))
    before = content_sha256(shape)
    path = tmp_path / "own-constructed.step"
    export_shape = bd.Compound.cast(BRepBuilderAPI_Copy(shape.wrapped, True, False).Shape())
    assert bd.export_step(export_shape, path)
    restored = bd.import_step(path)
    report = check(restored, member(low=(11, -7, 3), high=(31, 5, 13)))
    assert report["status"] == "sampled_consistent", report
    assert content_sha256(shape) == before


@pytest.mark.parametrize("geometry", ["missing", "empty", "multiple", "extra_edge", "face"])
def test_invalid_or_extra_geometry_is_unknown(geometry):
    if geometry == "missing":
        shape = None
    elif geometry == "empty":
        shape = bd.Compound(children=[])
    elif geometry == "multiple":
        shape = bd.Compound(children=[box(), bd.Pos(40, 0, 0) * box()])
    elif geometry == "extra_edge":
        shape = bd.Compound(children=[box(), bd.Edge.make_line((0, 0, 30), (10, 0, 30))])
    else:
        shape = bd.Rectangle(20, 12).faces()[0]
    report = envelope_witness.evaluate_member(shape, member())
    assert report["status"] == "unknown", report
    assert report["probes_used"] == 1
    assert report["dimensional_check"]["observed"] is None


def test_zero_query_budget_reads_no_native_geometry(monkeypatch):
    def forbidden(*args):
        raise AssertionError("zero budget must not enter native geometry")
    monkeypatch.setattr(envelope_witness, "_valid_solid", forbidden)
    monkeypatch.setattr(envelope_witness, "envelope", forbidden)
    report = envelope_witness.evaluate_member(object(), member(), query_budget=0)
    assert report["status"] == "unknown" and report["budget_exhausted"] is True
    assert report["probes_used"] == 0


@pytest.mark.parametrize("source_tolerance", [1e-6, 4e-6])
def test_source_tolerance_at_or_below_classifier_resolution_is_unknown_without_query(source_tolerance, monkeypatch):
    def forbidden(*args):
        raise AssertionError("unresolvable source tolerance must not query native geometry")
    monkeypatch.setattr(envelope_witness, "_valid_solid", forbidden)
    report = envelope_witness.evaluate_member(object(), member(tolerance=source_tolerance))
    assert report["status"] == "unknown" and report["probes_used"] == 0
    assert "classifier resolution" in report["reason"]


@pytest.mark.parametrize("kind", ["face", "edge", "vertex"])
def test_native_precision_beyond_source_allowance_is_unknown(kind):
    from OCP.BRep import BRep_Builder
    shape = box()
    builder = BRep_Builder()
    item = getattr(shape, "vertices" if kind == "vertex" else kind + "s")()[0]
    getattr(builder, "Update" + kind.title())(item.wrapped, .003)
    report = check(shape, member())
    assert report["status"] == "unknown", report
    assert "precision exceeds" in report["reason"]
    assert report["dimensional_check"]["native_tolerances_mm"][kind] == pytest.approx(.003)


def test_native_tolerance_above_classifier_resolution_can_meet_source_allowance():
    from OCP.BRep import BRep_Builder
    shape = box()
    BRep_Builder().UpdateFace(shape.faces()[0].wrapped, .001)
    report = check(shape, member())
    assert report["status"] == "sampled_consistent", report
    assert report["dimensional_check"]["native_tolerances_mm"]["face"] == pytest.approx(.001)


@pytest.mark.parametrize("kind", ["face", "edge", "vertex"])
def test_native_topology_precision_near_source_boundary_is_unknown(kind):
    from OCP.BRep import BRep_Builder
    shape = bd.Box(20.0095, 12, 10, align=ALIGN)
    item = getattr(shape, "vertices" if kind == "vertex" else kind + "s")()[0]
    getattr(BRep_Builder(), "Update" + kind.title())(item.wrapped, .001)
    report = check(shape, member())
    assert report["status"] == "unknown", report
    detail = report["dimensional_check"]
    assert detail["native_tolerances_mm"][kind] == pytest.approx(.001)
    row = next(row for row in detail["extremum_precision_checks"]
               if row["extremum"] == "max" and row["axis"] == "x")
    assert row["absolute_error_mm"] == pytest.approx(.0095)
    assert row["native_resolution_mm"] == pytest.approx(.001)
    assert row["status"] == "unknown"


@pytest.mark.parametrize("width,status", [(20.008, "sampled_consistent"), (20.012, "contradicted")])
def test_native_topology_precision_keeps_comfortably_inside_and_outside_decisions(width, status):
    from OCP.BRep import BRep_Builder
    shape = bd.Box(width, 12, 10, align=ALIGN)
    BRep_Builder().UpdateFace(shape.faces()[0].wrapped, .001)
    report = check(shape, member())
    assert report["status"] == status, report
    row = next(row for row in report["dimensional_check"]["extremum_precision_checks"]
               if row["extremum"] == "max" and row["axis"] == "x")
    assert row["native_resolution_mm"] == pytest.approx(.001)
    assert row["status"] == ("consistent" if status == "sampled_consistent" else status)


def test_source_coordinate_representability_is_unknown_without_native_query(monkeypatch):
    def forbidden(*args):
        raise AssertionError("unrepresentable source coordinates must not query native geometry")
    monkeypatch.setattr(envelope_witness, "_valid_solid", forbidden)
    report = envelope_witness.evaluate_member(object(), member(
        low=(1e12, 0, 0), high=(1e12 + 20, 12, 10), tolerance=.0002))
    assert report["status"] == "unknown" and report["probes_used"] == 0
    assert "cannot resolve" in report["reason"]


def test_native_coordinate_representability_is_unknown(monkeypatch):
    monkeypatch.setattr(envelope_witness, "envelope", lambda shape: {
        "min": [1e12, 0, 0], "max": [1e12 + 20, 12, 10], "method": "own synthetic envelope"})
    report = check(box(), member(tolerance=1e-5))
    assert report["status"] == "unknown", report
    assert "cannot resolve" in report["reason"]
    assert report["dimensional_check"]["coordinate_resolution_mm"] == math.ulp(1e12)


@pytest.mark.parametrize("failure", [ValueError("own native failure"), RuntimeError("own native failure")])
def test_native_envelope_failure_stays_unknown(monkeypatch, failure):
    def failed(shape):
        raise failure
    monkeypatch.setattr(envelope_witness, "envelope", failed)
    report = check(box(), member())
    assert report["status"] == "unknown" and "own native failure" in report["reason"]


def test_native_memory_error_propagates(monkeypatch):
    def failed(shape):
        raise MemoryError("own allocation failure")
    monkeypatch.setattr(envelope_witness, "envelope", failed)
    with pytest.raises(MemoryError, match="own allocation failure"):
        envelope_witness.evaluate_member(box(), member())


@pytest.mark.parametrize("budget", [True, -1, .5, 513])
def test_invalid_query_budget_is_rejected(budget):
    with pytest.raises(ValueError, match="query_budget"):
        envelope_witness.evaluate_member(None, member(), query_budget=budget)


@pytest.mark.parametrize("tolerance", [True, 0, -1, float("inf"), float("nan")])
def test_invalid_classifier_tolerance_is_rejected(tolerance):
    with pytest.raises(ValueError, match="classifier tolerance"):
        envelope_witness.evaluate_member(None, member(), tolerance=tolerance)
