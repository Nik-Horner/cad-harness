"""Independent analytic source loops; no CAD, model or benchmark data."""
import copy
import math

import pytest

from cadai.v10.section_profile import normalize_profile, source_join_tolerance_mm, source_joins


def line(identity, start, end):
    return {"id": identity, "kind": "line", "start": list(start), "end": list(end)}


def arc(identity, center, radius, start_angle, sweep):
    def point(angle):
        theta = math.radians(angle)
        return [center[0] + radius * math.cos(theta), center[1] + radius * math.sin(theta)]
    return {"id": identity, "kind": "arc", "center": list(center), "radius_mm": radius,
            "start": point(start_angle), "midpoint": point(start_angle + sweep / 2),
            "end": point(start_angle + sweep), "sweep_deg": abs(sweep)}


def polygon(points, prefix="edge"):
    return [line(prefix + str(index), first, second)
            for index, (first, second) in enumerate(zip(points, points[1:] + points[:1]))]


def rectangle(x=0, y=0, width=20, height=12, prefix="edge"):
    return polygon([[x, y], [x + width, y], [x + width, y + height], [x, y + height]], prefix)


def reading(*groups):
    return {"coverage": "complete_profile", "loops": [
        {"id": "loop" + str(index), "primitives": [curve["id"] for curve in group]}
        for index, group in enumerate(groups)]}


def flatten(groups):
    return [curve for group in groups for curve in group]


def rounded_rectangle():
    return [line("bottom", [2, 0], [18, 0]), arc("br", [18, 2], 2, -90, 90),
            line("right", [20, 2], [20, 10]), arc("tr", [18, 10], 2, 0, 90),
            line("top", [18, 12], [2, 12]), arc("tl", [2, 10], 2, 90, 90),
            line("left", [0, 10], [0, 2]), arc("bl", [2, 2], 2, 180, 90)]


def test_omitted_and_explicit_located_details_preserve_existing_contract():
    assert normalize_profile({}, []) == {}
    assert normalize_profile({"coverage": "located_details", "source": "unrelated"}, []) == {}
    with pytest.raises(ValueError, match="explicit"):
        normalize_profile({"loops": []}, [])


@pytest.mark.parametrize("coverage", [None, "complete", "", 1, True, []])
def test_unsupported_coverage_is_not_silently_dropped(coverage):
    with pytest.raises(ValueError):
        normalize_profile({"coverage": coverage}, rectangle())


def test_rectangle_and_its_ordered_source_joins_are_independent_and_immutable():
    curves = rectangle()
    raw = reading(curves)
    before = copy.deepcopy((raw, curves))
    result = normalize_profile(raw, curves)
    assert result == raw
    joins = source_joins(result, curves)
    assert len(joins) == 4 and joins[0] == {
        "loop_id": "loop0", "first": "edge0", "first_endpoint": "end",
        "second": "edge1", "second_endpoint": "start", "point": [20, 0]}
    assert (raw, curves) == before


@pytest.mark.parametrize("points", [
    [[0, 0], [7, 2], [5, 9], [-2, 5]],
    [[0, 0], [9, 0], [9, 3], [4, 3], [4, 8], [0, 8]],
    [[0, 0], [0, 12], [20, 12], [20, 0]],
    [[0, 0], [5, 0], [20, 0], [20, 12], [0, 12]],
])
def test_general_convex_concave_clockwise_and_collinear_nonoverlapping_loops(points):
    curves = polygon(points)
    assert normalize_profile(reading(curves), curves)["coverage"] == "complete_profile"


@pytest.mark.parametrize("reverse", [False, True])
def test_exact_collinear_contact_does_not_gain_a_projection_roundoff_overlap(reverse):
    points = [[6, 4], [-7, -1], [2, -4], [8, -6]]
    if reverse:
        points.reverse()
    curves = polygon(points)
    assert normalize_profile(reading(curves), curves)["coverage"] == "complete_profile"


def test_collinear_shared_endpoint_backtracking_is_still_an_actual_overlap():
    curves = polygon([[6, 4], [-7, -1], [2, -4], [-1, -3], [8, -6]])
    with pytest.raises(ValueError, match="overlap"):
        normalize_profile(reading(curves), curves)


def test_nonexact_under_resolved_collinear_overlap_is_not_promoted_to_contact():
    curves = polygon([[6, 4], [-7, -1], [2, -4], [8, -6]])
    curves[2]["start"] = [2 - 3e-13, -4 + 1e-13]
    with pytest.raises(ValueError):
        normalize_profile(reading(curves), curves)


@pytest.mark.parametrize("degrees", [17, 37, 83])
def test_rotated_and_translated_line_profiles_are_supported(degrees):
    angle = math.radians(degrees)
    points = [[1000 + x * math.cos(angle) - y * math.sin(angle),
               -400 + x * math.sin(angle) + y * math.cos(angle)]
              for x, y in ([0, 0], [20, 0], [20, 12], [0, 12])]
    curves = polygon(points)
    assert normalize_profile(reading(curves), curves)["coverage"] == "complete_profile"


def test_multiple_disjoint_nested_loops_and_standalone_circle():
    groups = [rectangle(), rectangle(4, 4, 3, 2, "inner"), [arc("round", [14, 6], 2, 17, 360)]]
    result = normalize_profile(reading(*groups), flatten(groups))
    assert len(result["loops"]) == 3
    assert len(source_joins(result, flatten(groups))) == 8


@pytest.mark.parametrize("phase", [0, 17, 83, 173, 270])
def test_full_circle_loop_has_no_parameter_seam_join_requirement(phase):
    curves = [arc("round", [10, 6], 2, phase, 360)]
    assert normalize_profile(reading(curves), curves)["loops"][0]["primitives"] == ["round"]
    assert source_joins(reading(curves), curves) == []


def test_rounded_rectangle_and_two_semicircle_loop():
    rounded = rounded_rectangle()
    assert normalize_profile(reading(rounded), rounded)["coverage"] == "complete_profile"
    circle = [arc("top", [0, 0], 3, 0, 180), arc("bottom", [0, 0], 3, 180, 180)]
    assert normalize_profile(reading(circle), circle)["coverage"] == "complete_profile"


def test_large_arc_and_line_define_a_general_closed_segment():
    curved = arc("major", [0, 0], 3, 0, 270)
    curves = [curved, line("chord", curved["end"], curved["start"])]
    assert normalize_profile(reading(curves), curves)["coverage"] == "complete_profile"


def test_two_nonconcentric_arcs_form_a_valid_closed_lens():
    angle = math.degrees(math.atan2(4, 3))
    curves = [arc("right", [0, 0], 5, -angle, 2 * angle),
              arc("left", [6, 0], 5, 180 - angle, 2 * angle)]
    assert normalize_profile(reading(curves), curves)["coverage"] == "complete_profile"
    assert len(source_joins(reading(curves), curves)) == 2


def test_clockwise_arcs_form_a_closed_analytic_profile():
    curved = arc("major", [0, 0], 3, 0, -270)
    curves = [curved, line("chord", curved["end"], curved["start"])]
    assert normalize_profile(reading(curves), curves)["coverage"] == "complete_profile"


def test_ids_are_normalized_consistently_in_the_public_join_helper():
    curves = rectangle()
    curves[0]["id"] = " edge0 "
    raw = reading(curves)
    assert normalize_profile(raw, curves)["loops"][0]["primitives"][0] == "edge0"
    assert source_joins(raw, curves)[0]["first"] == "edge0"


@pytest.mark.parametrize("damage", ["missing", "repeat", "unknown", "order", "duplicate_loop", "extra_key"])
def test_source_loop_inventory_is_exact(damage):
    curves = rectangle()
    raw = reading(curves)
    refs = raw["loops"][0]["primitives"]
    if damage == "missing":
        refs.pop()
    elif damage == "repeat":
        refs[-1] = refs[0]
    elif damage == "unknown":
        refs[-1] = "not-recorded"
    elif damage == "order":
        refs[1], refs[2] = refs[2], refs[1]
    elif damage == "duplicate_loop":
        raw["loops"].append(copy.deepcopy(raw["loops"][0]))
    else:
        raw["loops"][0]["native_edge_count"] = 4
    with pytest.raises(ValueError):
        normalize_profile(raw, curves)


def test_a_primitive_cannot_be_omitted_or_assigned_to_multiple_loops():
    outer, inner = rectangle(), rectangle(4, 4, 2, 2, "inner")
    with pytest.raises(ValueError, match="every"):
        normalize_profile(reading(outer), outer + inner)
    raw = reading(outer, inner)
    raw["loops"][1]["primitives"] = [outer[0]["id"]] + raw["loops"][1]["primitives"]
    with pytest.raises(ValueError, match="exactly one"):
        normalize_profile(raw, outer + inner)


@pytest.mark.parametrize("gap", [1e-6, .009])
def test_drawing_tolerance_cannot_bridge_a_source_gap(gap):
    curves = rectangle()
    curves[1]["start"][0] += gap
    raw = {**reading(curves), "tolerance": {"linear_mm": 1}}
    with pytest.raises(ValueError, match="open"):
        normalize_profile(raw, curves)


@pytest.mark.parametrize("scale", [1e-3, 1, 100])
def test_meaningful_scale_controls_use_numerical_not_drawing_join_tolerance(scale):
    curves = rectangle(width=20 * scale, height=12 * scale)
    assert normalize_profile(reading(curves), curves)["coverage"] == "complete_profile"
    assert source_join_tolerance_mm(curves) <= 1e-7


@pytest.mark.parametrize("coordinate", [1e8, 1e308])
def test_under_resolved_large_coordinates_fail_closed(coordinate):
    curves = rectangle(coordinate, coordinate)
    with pytest.raises(ValueError, match="under-resolved"):
        normalize_profile(reading(curves), curves)


@pytest.mark.parametrize("points", [
    [[0, 0], [10, 8], [0, 8], [10, 0]],
    [[0, 0], [6, 0], [6, 6], [3, 0], [0, 6]],
    [[0, 0], [6, 0], [3, 0], [3, 4], [0, 4]],
    [[0, 0], [5, 0], [10, 0]],
])
def test_crossing_nonadjacent_touch_overlap_and_zero_area_are_rejected(points):
    curves = polygon(points)
    with pytest.raises(ValueError):
        normalize_profile(reading(curves), curves)


@pytest.mark.parametrize("location", ["cross", "touch", "overlap"])
def test_cross_loop_intersections_and_touches_are_rejected(location):
    outer = rectangle()
    inner = rectangle(18 if location == "cross" else 20 if location == "touch" else 0,
                      3 if location != "overlap" else 0, 4, 4, "inner")
    with pytest.raises(ValueError):
        normalize_profile(reading(outer, inner), outer + inner)


def test_full_circle_may_only_occupy_its_standalone_loop():
    circle = arc("round", [0, 0], 3, 0, 360)
    extra = line("extra", circle["end"], [4, 0])
    with pytest.raises(ValueError, match="standalone"):
        normalize_profile(reading([circle, extra]), [circle, extra])
    with pytest.raises(ValueError, match="standalone"):
        normalize_profile(reading([arc("partial", [0, 0], 3, 0, 180)]),
                          [arc("partial", [0, 0], 3, 0, 180)])


@pytest.mark.parametrize("centers", [[[0, 0], [3, 0]], [[0, 0], [4, 0]], [[0, 0], [0, 0]]])
def test_circle_loop_crossing_tangency_and_duplicates_are_rejected(centers):
    groups = [[arc("circle" + str(index), center, 2, 17, 360)] for index, center in enumerate(centers)]
    with pytest.raises(ValueError):
        normalize_profile(reading(*groups), flatten(groups))


def test_contained_nonintersecting_circles_are_allowed():
    groups = [[arc("outer", [0, 0], 5, 83, 360)], [arc("inner", [0, 0], 2, 17, 360)]]
    assert len(normalize_profile(reading(*groups), flatten(groups))["loops"]) == 2


@pytest.mark.parametrize("gap", [1e-13, -1e-13])
def test_near_tangent_circle_source_arithmetic_is_not_promoted_to_success(gap):
    groups = [[arc("first", [0, 0], 2, 17, 360)], [arc("second", [4 + gap, 0], 2, 83, 360)]]
    with pytest.raises(ValueError, match="ambiguous"):
        normalize_profile(reading(*groups), flatten(groups))


def test_near_coincident_source_lines_are_not_merged_into_a_closed_loop():
    groups = [rectangle(), rectangle(0, 1e-13, 20, 12, "other")]
    with pytest.raises(ValueError):
        normalize_profile(reading(*groups), flatten(groups))


def test_a_line_arc_loop_rejects_an_extra_neighbor_intersection():
    # The chord closes this arc, but the second line crosses that arc again
    # before reaching its own declared joined endpoint.
    curved = arc("arc", [0, 0], 3, 0, 270)
    curves = [curved, line("crossing", curved["end"], [4, 1]), line("close", [4, 1], curved["start"])]
    with pytest.raises(ValueError, match="cross or touch"):
        normalize_profile(reading(curves), curves)


@pytest.mark.parametrize("damage", ["radius", "midpoint", "sweep", "nonfinite", "bool", "kind", "duplicate_id"])
def test_malformed_or_inconsistent_analytic_geometry_is_rejected(damage):
    curves = rounded_rectangle()
    if damage == "radius":
        curves[1]["radius_mm"] = 3
    elif damage == "midpoint":
        curves[1]["midpoint"][0] += .001
    elif damage == "sweep":
        curves[1]["sweep_deg"] = 89
    elif damage == "nonfinite":
        curves[0]["start"][0] = math.inf
    elif damage == "bool":
        curves[0]["start"][0] = True
    elif damage == "kind":
        curves[0]["kind"] = "spline"
    else:
        curves[1]["id"] = curves[0]["id"]
    with pytest.raises(ValueError):
        normalize_profile(reading(curves), curves)


def test_import_is_pure_and_source_budgets_are_bounded():
    curves = rectangle()
    with pytest.raises(ValueError, match="bounded"):
        normalize_profile(reading(curves), curves * 65)
    with pytest.raises(ValueError):
        normalize_profile(None, curves)
    with pytest.raises(ValueError):
        normalize_profile({"coverage": "complete_profile", "loops": []}, curves)


@pytest.mark.parametrize("malformed", [None, {}, [None], [{"id": "partial", "kind": "line"}]])
def test_complete_mode_rejects_malformed_source_primitive_lists(malformed):
    with pytest.raises(ValueError):
        normalize_profile({"coverage": "complete_profile", "loops": [{"id": "source", "primitives": ["partial"]}]},
                          malformed)


@pytest.mark.parametrize("bad_id", ["", " ", "x" * 4097, None, 2])
def test_loop_id_validation_is_bounded_and_explicit(bad_id):
    curves = rectangle()
    raw = reading(curves)
    raw["loops"][0]["id"] = bad_id
    with pytest.raises(ValueError):
        normalize_profile(raw, curves)


def test_rounded_arc_failure_names_the_section_primitive_and_arithmetic_residual():
    curves = [arc("round", [13, 7], 3, 23, 360)]
    curves[0]["midpoint"] = [round(value, 9) for value in curves[0]["midpoint"]]
    raw = dict(reading(curves), id="source-outline")
    with pytest.raises(ValueError, match="source-outline.*round.*midpoint.*residual_mm=.*arithmetic_guard_mm="):
        normalize_profile(raw, curves)
