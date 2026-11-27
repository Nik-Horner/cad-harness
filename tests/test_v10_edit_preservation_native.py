"""Constructed OCCT preservation cases; no benchmark inputs."""
import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
bd = pytest.importorskip("build123d")
from cadai.v10.edit_preservation import compare


def intended_hole():
    return [{"id": "requested-hole", "min": [2.5, 2.5, -1], "max": [7.5, 7.5, 9],
             "source": {"sheet": "edit_instruction", "view": "top",
                        "callout": "add a diameter 4 through bore at (5,5)"}}]


def parts():
    block = bd.Solid.make_box(20, 10, 8)
    baseline = block.fillet(1, block.edges().filter_by(bd.Axis.Z))
    drill = bd.Solid.make_cylinder(2, 12, plane=bd.Plane(origin=(5, 5, -2)))
    return block, baseline, drill


def test_requested_bore_preserves_remote_blends_and_expected_removed_volume():
    _, baseline, drill = parts()
    report = compare(baseline, baseline.cut(drill), intended_hole(), frame="unchanged_input")
    assert report["status"] == "consistent", report
    assert report["removed_mm3"] == pytest.approx(math.pi * 2 ** 2 * 8, abs=1e-6)
    assert report["added_mm3"] == pytest.approx(0, abs=1e-6)
    assert report["changed_outside_mm3"] <= report["volume_tolerance_mm3"]


def test_lost_blends_are_material_added_outside_the_requested_hole():
    block, baseline, drill = parts()
    report = compare(baseline, block.cut(drill), intended_hole(), frame="unchanged_input")
    assert report["status"] == "contradicted", report
    assert report["added_outside_mm3"] > 1
    assert report["removed_mm3"] > 1


def test_receipt_style_step_round_trip_still_localizes_the_edit(tmp_path):
    _, baseline, drill = parts()
    path = tmp_path / "own-synthetic-candidate.step"
    bd.export_step(baseline.cut(drill), path)
    saved = bd.import_step(path)
    report = compare(baseline, saved, intended_hole(), frame="unchanged_input")
    assert report["status"] == "consistent", report
    assert report["material_change_detected"] is True


def test_same_volume_bore_at_wrong_position_cannot_hide_a_relocation():
    block = bd.Solid.make_box(20, 10, 8)
    first = bd.Solid.make_cylinder(2, 12, plane=bd.Plane(origin=(5, 5, -2)))
    second = bd.Solid.make_cylinder(2, 12, plane=bd.Plane(origin=(15, 5, -2)))
    baseline, candidate = block.cut(first), block.cut(second)
    assert baseline.volume == pytest.approx(candidate.volume, abs=1e-6)
    report = compare(baseline, candidate, intended_hole(), frame="unchanged_input")
    assert report["status"] == "contradicted", report
    assert report["added_mm3"] == pytest.approx(report["removed_mm3"], abs=1e-6)
    assert report["removed_outside_mm3"] > 1


@pytest.mark.parametrize("scale,round_trip,status", [
    (1, False, "consistent"), (1, True, "consistent"),
    (10, False, "unknown"), (10, True, "unknown")])
def test_adaptive_measurement_resolves_only_loft_cuts_within_unchanged_tolerance(
        tmp_path, scale, round_trip, status):
    wires = [bd.Wire.make_circle(radius*scale, plane=bd.Plane(origin=(x*scale, y*scale, z*scale)))
             for radius, x, y, z in [(10, 0, 0, 0), (12, 2, 1, 4),
                                    (8, -1, 1, 12), (11, 0, 0, 20)]]
    baseline = bd.Solid.make_loft(wires)
    drill = bd.Solid.make_cylinder(1.4*scale, 40*scale,
                                  plane=bd.Plane(origin=(2*scale, 8*scale, -10*scale)))
    candidate = baseline.cut(drill)
    if round_trip:
        path = tmp_path / "own-loft-candidate.step"
        bd.export_step(candidate, path)
        candidate = bd.import_step(path)
    regions = [{"id": "bore", "min": [.5*scale, 6.5*scale, -scale],
                "max": [3.5*scale, 9.5*scale, 21*scale],
                "source": {"sheet": "edit_instruction", "view": "constructed input datum",
                           "callout": "cut a vertical through bore at the specified center"}}]
    report = compare(baseline, candidate, regions, frame="unchanged_constructed_input")
    assert report["status"] == status, report
    assert report["volume_tolerance_mm3"] == 1e-6
    assert all(item["precision_achieved"] for item in report["volume_measurements"])
    margin = abs(report["reconciliation_residual_mm3"]) + report["reconciliation_estimated_absolute_error_mm3"]
    if status == "consistent":
        assert margin <= 1e-6
        assert report["changed_outside_mm3"] == 0
    else:
        assert margin > 1e-6 and "do not reconcile" in report["reason"]
        assert report["removed_mm3"] > 0 and report["baseline_volume_mm3"] > 0


def test_valid_loose_face_cannot_hide_beside_the_input_solid():
    _, baseline, drill = parts()
    extra = bd.Face.make_rect(5, 5, plane=bd.Plane(origin=(100, 0, 0)))
    baseline = bd.Compound([baseline, extra])
    assert baseline.is_valid and len(baseline.solids()) == 1
    report = compare(baseline, baseline.cut(drill), intended_hole(), frame="unchanged_input")
    assert report["status"] == "unknown"
    assert "loose" in report["reason"]


@pytest.mark.parametrize("shift", [1e-8, 2e-7])
def test_empty_native_differences_with_changed_envelopes_cannot_approve_preservation(shift):
    baseline = bd.Solid.make_box(20, 16, 8)
    candidate = baseline.moved(bd.Location((shift, 0, 0)))
    regions = [{"id": "interior", "min": [1, 1, 1], "max": [2, 2, 2],
                "source": {"sheet": "edit_instruction", "view": "constructed datum",
                           "callout": "change only a local interior feature"}}]
    # Exact box geometry has 2*16*8*shift symmetric-difference volume. Native
    # cuts nevertheless return empty near their linear tolerance.
    assert 2*16*8*shift > 1e-6
    report = compare(baseline, candidate, regions, frame="unchanged_input")
    assert report["status"] == "unknown", report
    assert report["removed_mm3"] == report["added_mm3"] == 0
    assert "envelopes differ" in report["reason"]
    assert report["zero_difference_envelopes"]["coordinate_deltas_mm"][0] == pytest.approx(shift, abs=1e-16)


def test_unchanged_native_solid_keeps_a_resolved_zero_difference():
    import copy
    baseline = bd.Solid.make_box(20, 16, 8)
    report = compare(baseline, copy.deepcopy(baseline), intended_hole(), frame="unchanged_input")
    assert report["status"] == "consistent", report
    assert report["material_change_detected"] is False
    assert report["zero_difference_envelopes"]["coordinate_deltas_mm"] == [0]*6
