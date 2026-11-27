"""Piecewise bore probes against an independent analytic solid oracle; no CAD."""
import copy
import json
import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from cadai.v10.bore_profile import normalize_profile, profile_probes


def segment(start, end, first, last=None):
    return {"start_depth": start, "end_depth": end,
            "start_diameter": first, "end_diameter": first if last is None else last}


def member(profile=None, **changes):
    result = {"entry": [0., 0., 0.], "axis": [0., 0., 1.], "opening": "through", "depth": 10.,
              "profile": profile or [segment(0, 3, 6), segment(3, 10, 2)],
              "radial_tolerance": .02, "axial_tolerance": .02,
              "wall_directions": [[1., 0., 0.], [0., 1., 0.]], "witnesses": []}
    result.update(changes)
    return result


def classify(spec, point, tolerance):
    """A cylindrical block minus an independently declared piecewise bore."""
    delta = [p - e for p, e in zip(point, spec.get("entry", [0., 0., 0.]))]
    axis = spec.get("axis", [0., 0., 1.])
    station = sum(d * a for d, a in zip(delta, axis))
    radius = math.hypot(*(d - station * a for d, a in zip(delta, axis)))
    body_depth = spec.get("body_depth", 10.)
    body_radius = spec.get("body_radius", 12.)
    if station < -tolerance or station > body_depth + tolerance or radius > body_radius + tolerance:
        return "void"
    for start, end, first, last in spec["cuts"]:
        if start <= station <= end:
            expected_radius = first + (last - first) * (station - start) / (end - start)
            if radius < expected_radius - tolerance:
                return "void"
            if abs(radius - expected_radius) <= tolerance:
                return "boundary"
    if abs(station) <= tolerance or abs(station - body_depth) <= tolerance or abs(radius - body_radius) <= tolerance:
        return "boundary"
    return "material"


def observations(declaration, spec, tolerance=1e-6):
    probes, reason = profile_probes(declaration, tolerance)
    assert reason is None, reason
    return [(role, expected, classify(spec, point, tolerance)) for role, point, expected in probes]


def test_profile_normalization_preserves_order_and_radius_jumps_without_mutation():
    profile = [segment(0, 3, 6, 4), segment(3, 10, 2)]
    before = copy.deepcopy(profile)
    normalized = normalize_profile(profile, 10)
    assert normalized == before and profile == before
    assert normalize_profile(normalized, 10) == normalized
    assert json.loads(json.dumps(normalized, allow_nan=False)) == normalized
    assert all(type(value) is float for row in normalized for value in row.values())


@pytest.mark.parametrize("value", [None, [], {}, (), [None], [[]],
    [dict(segment(0, 10, 2), id="extra")],
    [dict(segment(0, 10, 2), end_diameter=None)],
    [segment(1, 10, 2)], [segment(0, 3, 2), segment(4, 10, 2)],
    [segment(0, 4, 2), segment(3, 10, 2)], [segment(0, 10, 2), segment(10, 11, 2)],
    [segment(0, 0, 2), segment(0, 10, 2)], [segment(0, -1, 2)],
    [segment(0, 9, 2)], [segment(0, 11, 2)]])
def test_missing_ambiguous_or_noncontiguous_profiles_are_refused(value):
    with pytest.raises(ValueError):
        normalize_profile(value, 10)


@pytest.mark.parametrize("field", ["start_depth", "end_depth", "start_diameter", "end_diameter"])
@pytest.mark.parametrize("value", [True, False, float("nan"), float("inf"), -float("inf"), "2"])
def test_profile_fields_are_finite_numeric_values_without_booleans(field, value):
    profile = [segment(0, 10, 2)]
    profile[0][field] = value
    with pytest.raises(ValueError):
        normalize_profile(profile, 10)


@pytest.mark.parametrize("field", ["start_diameter", "end_diameter"])
@pytest.mark.parametrize("value", [0, -1])
def test_profile_diameters_must_be_positive(field, value):
    profile = [segment(0, 10, 2)]
    profile[0][field] = value
    with pytest.raises(ValueError):
        normalize_profile(profile, 10)


@pytest.mark.parametrize("depth", [0, -1, True, float("nan"), float("inf"), "10"])
def test_declared_depth_is_positive_and_finite(depth):
    with pytest.raises(ValueError):
        normalize_profile([segment(0, 10, 2)], depth)


def test_final_endpoint_has_only_an_absolute_numerical_roundoff_allowance():
    assert normalize_profile([segment(0, 10 + 5e-10, 2)], 10)[0]["end_depth"] == 10
    with pytest.raises(ValueError):
        normalize_profile([segment(0, 10 + 2e-9, 2)], 10)
    with pytest.raises(ValueError):
        normalize_profile([segment(0, 5 + 1e-12, 2), segment(5, 10, 2)], 10)
    with pytest.raises(ValueError):
        normalize_profile([segment(0, 1e6 + 1e-4, 2)], 1e6)


def test_segment_count_is_bounded_and_roundoff_cannot_collapse_a_segment():
    assert len(normalize_profile([segment(i, i + 1, 2) for i in range(16)], 16)) == 16
    with pytest.raises(ValueError):
        normalize_profile([segment(i, i + 1, 2) for i in range(17)], 17)
    with pytest.raises(ValueError):
        normalize_profile([segment(0, 10, 2), segment(10, 10 + 1e-10, 2)], 10)


@pytest.mark.parametrize("raw_end", [0, -1e-10])
def test_roundoff_allowance_cannot_turn_a_nonpositive_declared_length_positive(raw_end):
    with pytest.raises(ValueError, match="positive length before"):
        normalize_profile([segment(0, raw_end, 2)], 1e-10)


@pytest.mark.parametrize("profile,cuts", [
    ([segment(0, 3, 6), segment(3, 10, 2)], [(0, 3, 3, 3), (3, 10, 1, 1)]),
    ([segment(0, 2, 6, 2), segment(2, 10, 2)], [(0, 2, 3, 1), (2, 10, 1, 1)]),
    ([segment(0, 3, 2), segment(3, 10, 6)], [(0, 3, 1, 1), (3, 10, 3, 3)]),
    ([segment(0, 2, 6, 4), segment(2, 7, 4), segment(7, 10, 2, 4)],
     [(0, 2, 3, 2), (2, 7, 2, 2), (7, 10, 1, 2)]),
])
def test_correct_stepped_countersunk_and_reverse_profiles_agree(profile, cuts):
    checks = observations(member(profile), {"cuts": cuts})
    assert all(expected == observed for _, expected, observed in checks)
    assert any(role.startswith("profile_wall_outer") and observed == "material"
               for role, _, observed in checks)


@pytest.mark.parametrize("cuts", [
    [(0, 1, 3, 3), (1, 10, 1, 1)],
    [(0, 5, 3, 3), (5, 10, 1, 1)],
    [(0, 3, 1, 1), (3, 10, 3, 3)],
    [(0, 10, 1, 1)], [(0, 10, 3, 3)],
    [(0, 3, 2.9, 2.9), (3, 10, 1, 1)],
    [(0, 3, 3.1, 3.1), (3, 10, 1, 1)],
])
def test_wrong_step_depth_side_missing_step_and_wrong_diameter_are_contradicted(cuts):
    checks = observations(member(), {"cuts": cuts})
    assert any(observed in ("material", "void") and observed != expected
               for _, expected, observed in checks)


@pytest.mark.parametrize("cuts", [
    [(0, 2, 3, 3), (2, 10, 1, 1)], [(0, 10, 1, 1)],
    [(0, 3, 3, 1), (3, 10, 1, 1)], [(0, 1, 3, 1), (1, 10, 1, 1)],
    [(0, 2, 3.1, 1), (2, 10, 1, 1)],
])
def test_countersink_replaced_by_cylinder_wrong_slope_or_wrong_depth_is_contradicted(cuts):
    declaration = member([segment(0, 2, 6, 2), segment(2, 10, 2)])
    checks = observations(declaration, {"cuts": cuts})
    assert any(observed in ("material", "void") and observed != expected
               for _, expected, observed in checks)


def test_every_segment_requires_its_own_material_backing():
    probes, reason = profile_probes(member(), 1e-6)
    assert reason is None
    assert {role for role, _, expected in probes if expected == "material"} >= {
        "profile_wall_outer[0]", "profile_wall_outer[1]"}
    checks = observations(member(), {"cuts": [(0, 10, 8, 8)]})
    assert any(role.startswith("profile_wall_outer") and observed == "void"
               for role, _, observed in checks)
    # A displaced or absent block is void at every sample, including its walls.
    assert any(expected == "material" for _, _, expected in probes)


def test_blind_floor_uses_the_final_profile_radius_and_rejects_a_through_cut():
    declaration = member([segment(0, 3, 6), segment(3, 8, 2)],
                         opening="blind", depth=8, floor_thickness=2)
    checks = observations(declaration, {"cuts": [(0, 3, 3, 3), (3, 8, 1, 1)]})
    assert all(expected == observed for _, expected, observed in checks)
    probes, reason = profile_probes(declaration, 1e-6)
    assert reason is None
    floor_points = [point for role, point, expected in probes if role == "blind_floor"]
    assert max(math.hypot(point[0], point[1]) for point in floor_points) < 1
    wrong = observations(declaration, {"cuts": [(0, 3, 3, 3), (3, 10, 1, 1)]})
    assert any(role in ("blind_depth_after", "blind_floor") and observed == "void"
               for role, expected, observed in wrong if expected == "material")


def test_translation_and_arbitrary_normalized_axis_keep_the_declared_location():
    axis = [2 / 3, -1 / 3, 2 / 3]
    u = [1 / math.sqrt(5), 2 / math.sqrt(5), 0]
    declaration = member(entry=[7, -4, 2], axis=axis, wall_directions=[u])
    spec = {"cuts": [(0, 3, 3, 3), (3, 10, 1, 1)], "entry": [7, -4, 2], "axis": axis}
    assert all(expected == observed for _, expected, observed in observations(declaration, spec))
    wrong = dict(spec, entry=[8, -4, 2])
    assert any(expected != observed for _, expected, observed in observations(declaration, wrong))


def test_roundoff_in_accepted_wall_direction_cannot_shift_axial_stations():
    direction = [1 / math.hypot(1, 1e-7), 0, 1e-7 / math.hypot(1, 1e-7)]
    declaration = member([segment(0, 10, 2e8)], wall_directions=[direction])
    checks = observations(declaration, {"cuts": [(0, 10, 1e8, 1e8)], "body_radius": 1e8 + 10})
    assert all(expected == observed for _, expected, observed in checks)
    probes, reason = profile_probes(declaration, 1e-6)
    assert reason is None
    stations = {round(point[2], 8) for role, point, _ in probes if "wall" in role}
    assert stations == {.02, 5., 9.98}


def test_wall_directions_distinct_only_by_axial_roundoff_are_not_independent():
    declaration = member(wall_directions=[[1, 0, 1e-8], [1, 0, -1e-8]])
    probes, reason = profile_probes(declaration, 1e-6)
    assert probes == [] and "distinct" in reason


@pytest.mark.parametrize("changes", [
    {"diameter": 2}, {"radial_tolerance": None}, {"radial_tolerance": 1},
    {"radial_tolerance": 4e-6}, {"axial_tolerance": None}, {"axial_tolerance": 4e-6},
    {"axial_tolerance": .75}, {"wall_directions": []}, {"wall_directions": [[0, 0, 1]]},
    {"wall_directions": [[1, 0, 0], [1, 0, 0]]}, {"axis": [0, 0, 0]},
    {"axis": [0, 0, 5]}, {"entry": [float("inf"), 0, 0]},
    {"opening": "unknown"}, {"floor_thickness": 1},
])
def test_malformed_or_unresolvable_members_return_unknown_without_probes(changes):
    probes, reason = profile_probes(member(**changes), 1e-6)
    assert probes == [] and reason


def test_steep_taper_radial_brackets_use_distance_normal_to_the_wall():
    declaration = member([segment(0, 1, 202, 2)], depth=1)
    probes, reason = profile_probes(declaration, 1e-4)
    assert probes == [] and "normal to the taper" in reason


def test_step_shelf_needs_separation_after_axial_offsets_and_normal_clearance():
    declaration = member([segment(0, 1, 4, 2), segment(1, 2, 2.01, 1.01)],
                         depth=2, radial_tolerance=.01, axial_tolerance=.02)
    probes, reason = profile_probes(declaration, 1e-6)
    assert probes == [] and "cannot be resolved" in reason
    narrow_jump = member([segment(0, 3, 2), segment(3, 10, 2 + 1e-6)])
    probes, reason = profile_probes(narrow_jump, 1e-6)
    assert probes == [] and "step shelf" in reason


def test_overlapping_radial_bands_cannot_prove_a_step_shelf():
    declaration = member([segment(0, 3, 2), segment(3, 10, 2.04)])
    # Both actual radii lie within the declared .02 bands. The nominal annular
    # midpoint is void before the join, despite the nominal material claim.
    actual = {"cuts": [(0, 3, 1.015, 1.015), (3, 10, 1.005, 1.005)]}
    assert classify(actual, [1.01, 0, 2.98], 1e-6) == "void"
    probes, reason = profile_probes(declaration, 1e-6)
    assert probes == [] and "allowed wall band" in reason


@pytest.mark.parametrize("sign", [-1, 1])
@pytest.mark.parametrize("profile,cuts", [
    ([segment(0, 3, 6), segment(3, 10, 2)], [(0, 3, 3, 3), (3, 10, 1, 1)]),
    ([segment(0, 2, 6, 2), segment(2, 10, 2)], [(0, 2, 3, 1), (2, 10, 1, 1)]),
])
def test_step_and_taper_probes_allow_independent_radius_variation_within_bands(sign, profile, cuts):
    actual = [(start, end, first + sign * .016, last - sign * .016)
              for start, end, first, last in cuts]
    checks = observations(member(profile), {"cuts": actual})
    assert all(expected == observed for _, expected, observed in checks)


def test_continuous_cone_cylinder_join_does_not_claim_a_shelf_or_tangency():
    probes, reason = profile_probes(member([segment(0, 2, 6, 2), segment(2, 10, 2)]), 1e-6)
    assert reason is None
    assert not any(role.startswith("profile_step") for role, _, _ in probes)
    assert not any("tangent" in role for role, _, _ in probes)


def test_core_samples_do_not_contradict_an_allowed_radial_band():
    declaration = member([segment(0, 10, 2)], radial_tolerance=.3)
    checks = observations(declaration, {"cuts": [(0, 10, .8, .8)]})
    assert all(expected == observed for _, expected, observed in checks)


@pytest.mark.parametrize("floor", [None, .04, .08])
def test_blind_depth_brackets_need_resolution_inside_the_declared_floor(floor):
    declaration = member(opening="blind", floor_thickness=floor)
    probes, reason = profile_probes(declaration, 1e-6)
    assert probes == [] and reason


def test_nonfinite_derived_slope_or_coordinates_never_reach_a_classifier():
    declaration = member([segment(0, 1e-300, 1, 1e308)], depth=1e-300,
                         axial_tolerance=1e-302, radial_tolerance=.01)
    probes, reason = profile_probes(declaration, 1e-305)
    assert probes == [] and reason
    depth = math.ldexp(3., 1022)
    declaration = member([segment(0, depth, 2)], depth=depth,
                         axial_tolerance=math.ldexp(1., 1019), opening="blind", floor_thickness=depth)
    probes, reason = profile_probes(declaration, 1e-6)
    assert probes == [] and "coordinates" in reason


@pytest.mark.parametrize("entry", [[1e20, 0, 0], [0, 0, 1e20]])
def test_finite_datums_that_erase_probe_displacements_remain_unknown(entry):
    probes, reason = profile_probes(member(entry=entry), 1e-6)
    assert probes == [] and "cannot be represented" in reason


def test_finite_depths_that_erase_axial_brackets_remain_unknown():
    declaration = member([segment(0, 1e20, 2), segment(1e20, 2e20, 2)], depth=2e20)
    probes, reason = profile_probes(declaration, 1e-6)
    assert probes == [] and "axial probe stations cannot be represented" in reason


def test_declared_witnesses_are_retained_and_generation_has_no_query_budget():
    declaration = member(witnesses=[{"point": [5, 0, 5], "expected": "material"}])
    before = copy.deepcopy(declaration)
    probes, reason = profile_probes(declaration, 1e-6)
    assert reason is None and probes[-1] == ("declared_witness", [5., 0., 5.], "material")
    assert declaration == before
    declaration = member([segment(i, i + 1, 2) for i in range(16)], depth=16,
                         wall_directions=[[math.cos(i * math.pi / 4), math.sin(i * math.pi / 4), 0]
                                          for i in range(8)])
    probes, reason = profile_probes(declaration, 1e-6)
    assert reason is None and len(probes) > 512
    json.dumps(probes, allow_nan=False)
