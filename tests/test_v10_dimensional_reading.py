"""Independent dimensional arithmetic controls; no geometry runtime or I/O."""
import copy
import json
import math
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from cadai.v10.dimensional_reading import compare_intervals, normalize_member


def span(**changes):
    value = {"id": " wall ", "origin": [0, 0, 0], "axis": [0, 0, 5], "range": [-1, 10],
             "material_intervals": [[0, 2], [5, 7]], "tolerance_mm": .01}
    value.update(changes)
    return value


def envelope(**changes):
    value = {"id": " body ", "min": [0, 0, 0], "max": [10, 20, 30], "tolerance_mm": .01}
    value.update(changes)
    return value


def test_source_member_is_canonical_independent_json_data_without_mutation():
    source = span()
    before = copy.deepcopy(source)
    normalized = normalize_member("material_span", source)
    assert source == before
    assert normalized["id"] == "wall" and normalized["axis"] == [0., 0., 1.]
    assert all(type(value) is float for interval in normalized["material_intervals"] for value in interval)
    assert json.loads(json.dumps(normalized, allow_nan=False)) == normalized
    normalized["material_intervals"][0][0] = 1
    assert source == before


@pytest.mark.parametrize("axis", [[3, 4, 0], [2, -1, 2], [2, 3, 4], [1e308, 1e308, 1e308], [1e-300, 0, 0]])
def test_axis_normalizes_scale_without_overflow_and_is_stable_on_readback(axis):
    normalized = normalize_member("material_span", span(axis=axis))
    assert math.isclose(math.hypot(*normalized["axis"]), 1, rel_tol=0, abs_tol=1e-15)
    assert normalize_member("material_span", normalized) == normalized


def test_negative_zero_and_stripped_ids_have_stable_canonical_values():
    normalized = normalize_member("material_span", span(axis=[-0., 0., -3], origin=[-0., 0, 0]))
    assert normalized["axis"] == [0., 0., -1.]
    assert math.copysign(1, normalized["origin"][0]) == 1


@pytest.mark.parametrize("kind,source", [("bore", span()), (None, span()), ([], span()),
    ("material_span", None), ("material_span", []), ("envelope", span()), ("material_span", envelope())])
def test_unsupported_kind_wrong_shape_and_bore_shaped_members_are_refused(kind, source):
    with pytest.raises(ValueError):
        normalize_member(kind, source)


@pytest.mark.parametrize("kind,factory,field", [
    ("material_span", span, "origin"), ("material_span", span, "axis"), ("material_span", span, "range"),
    ("material_span", span, "material_intervals"), ("material_span", span, "tolerance_mm"),
    ("envelope", envelope, "min"), ("envelope", envelope, "max"), ("envelope", envelope, "tolerance_mm")])
def test_exact_fields_require_missing_fields_and_reject_extra_candidate_fields(kind, factory, field):
    source = factory()
    source.pop(field)
    with pytest.raises(ValueError, match="exactly"):
        normalize_member(kind, source)
    source = factory()
    source["diameter"] = 2
    with pytest.raises(ValueError, match="exactly"):
        normalize_member(kind, source)


@pytest.mark.parametrize("identity", [None, 1, True, "", "   ", "x" * 4097])
@pytest.mark.parametrize("kind,factory", [("material_span", span), ("envelope", envelope)])
def test_identity_is_nonempty_and_bounded(kind, factory, identity):
    with pytest.raises(ValueError):
        normalize_member(kind, factory(id=identity))


@pytest.mark.parametrize("value", [True, False, None, "1", float("nan"), float("inf"), -float("inf"),
                                  pytest.param(10 ** 5000, id="overflowing-integer")])
@pytest.mark.parametrize("field", ["origin", "axis", "range", "material_intervals", "tolerance_mm"])
def test_nonfinite_or_nonnumeric_span_values_never_enter_a_reading(field, value):
    source = span()
    if field == "tolerance_mm":
        source[field] = value
    elif field == "material_intervals":
        source[field][0][0] = value
    else:
        source[field][0] = value
    with pytest.raises(ValueError):
        normalize_member("material_span", source)


@pytest.mark.parametrize("value", [True, None, "1", float("nan"), float("inf"),
                                  pytest.param(10 ** 5000, id="overflowing-integer")])
@pytest.mark.parametrize("field", ["min", "max", "tolerance_mm"])
def test_nonfinite_or_nonnumeric_envelope_values_are_refused(field, value):
    source = envelope()
    if field == "tolerance_mm":
        source[field] = value
    else:
        source[field][0] = value
    with pytest.raises(ValueError):
        normalize_member("envelope", source)


@pytest.mark.parametrize("changes", [
    {"axis": [0, 0, 0]}, {"axis": [1, 2]}, {"origin": [1, 2]}, {"range": [1, 1]}, {"range": [10, -1]},
    {"range": [-1e308, 1e308]}, {"material_intervals": [[0, 0]]}, {"material_intervals": [[2, 0]]},
    {"material_intervals": [[5, 7], [0, 2]]}, {"material_intervals": [[0, 3], [2, 4]]},
    {"material_intervals": [[0, 2], [2, 4]]}, {"material_intervals": [[-2, 2]]},
    {"material_intervals": [[0, 11]]}, {"material_intervals": [[0]]}, {"material_intervals": None},
    {"material_intervals": [[-.96, 2]]}, {"material_intervals": [[0, .04]]},
    {"material_intervals": [[0, 2], [2.04, 5]]}, {"material_intervals": [[0, 9.96]]},
    {"tolerance_mm": 0}, {"tolerance_mm": -1}, {"tolerance_mm": 1e308},
])
def test_unordered_ambiguous_unbracketed_or_unresolvable_spans_are_refused(changes):
    with pytest.raises(ValueError):
        normalize_member("material_span", span(**changes))


def test_strict_margin_rules_apply_to_both_outer_boundaries_and_each_gap():
    assert normalize_member("material_span", span(material_intervals=[[0, 2], [2.041, 5]]))
    with pytest.raises(ValueError):
        normalize_member("material_span", span(material_intervals=[[0, 2], [2.039, 5]]))
    # Binary-exact values make the strict four-tolerance boundary independent
    # of decimal subtraction roundoff.
    with pytest.raises(ValueError):
        normalize_member("material_span", span(range=[-1, 10], tolerance_mm=.125, material_intervals=[[-.5, 2]]))


def test_void_ranges_and_sixteen_distinct_material_intervals_are_supported():
    assert normalize_member("material_span", span(material_intervals=[]))["material_intervals"] == []
    intervals = [[3 * i, 3 * i + 1] for i in range(1, 17)]
    assert len(normalize_member("material_span", span(range=[0, 50], material_intervals=intervals))["material_intervals"]) == 16
    with pytest.raises(ValueError):
        normalize_member("material_span", span(range=[0, 60], material_intervals=intervals + [[51, 52]]))


@pytest.mark.parametrize("changes", [{"max": [0, 20, 30]}, {"max": [-1, 20, 30]},
    {"min": [0, 0]}, {"max": [10, 20]}, {"min": [-1e308, 0, 0], "max": [1e308, 20, 30]},
    {"tolerance_mm": 2.5}, {"tolerance_mm": 0}, {"tolerance_mm": -1}])
def test_envelope_extents_and_tolerance_are_resolvable(changes):
    with pytest.raises(ValueError):
        normalize_member("envelope", envelope(**changes))


def test_envelope_canonical_values_keep_absolute_datum_location():
    source = envelope(min=[-30, 40, 5], max=[-20, 60, 35])
    before = copy.deepcopy(source)
    assert normalize_member("envelope", source) == {"id": "body", "min": [-30., 40., 5.],
                                                    "max": [-20., 60., 35.], "tolerance_mm": .01}
    assert source == before


@pytest.mark.parametrize("kind,source", [
    ("material_span", span(origin=[1e20, 0, 0])),
    ("material_span", span(range=[1e20, 2e20], material_intervals=[])),
    ("envelope", envelope(min=[1e20, 0, 0], max=[1e20 + 1e6, 20, 30])),
])
def test_finite_coordinates_that_cannot_express_requested_precision_are_refused(kind, source):
    with pytest.raises(ValueError, match="represented"):
        normalize_member(kind, source)


def test_nonfinite_derived_line_coordinates_and_tolerance_brackets_are_refused():
    with pytest.raises(ValueError):
        normalize_member("material_span", span(origin=[1.5e308, 0, 0], axis=[1, 0, 0],
                         range=[1e307, 4e307], tolerance_mm=1e294, material_intervals=[]))
    with pytest.raises(ValueError):
        normalize_member("envelope", envelope(min=[1e308] * 3, max=[1.7e308] * 3, tolerance_mm=1e307))


def test_complete_interval_comparison_preserves_signed_endpoint_errors_without_mutation():
    expected, actual = [[0, 2], [5, 7]], [[.001, 1.999], [5.002, 7.003]]
    before = copy.deepcopy((expected, actual))
    report = compare_intervals(expected, actual, .01)
    assert report["status"] == "consistent" and report["expected_count"] == report["observed_count"] == 2
    assert report["endpoint_errors"][0]["start_error_mm"] == .001
    assert report["endpoint_errors"][0]["end_error_mm"] == pytest.approx(-.001)
    assert report["endpoint_errors"][1]["max_absolute_error_mm"] == pytest.approx(.003)
    assert (expected, actual) == before


def test_exact_inclusive_tolerance_endpoints_and_next_float_outside_are_distinguished():
    report = compare_intervals([[1, 2]], [[1.1, 1.9]], .1)
    assert report["status"] == "consistent" and report["endpoint_errors"][0]["within_tolerance"]
    assert compare_intervals([[1, 2]], [[math.nextafter(1.1, math.inf), 1.9]], .1)["status"] == "contradicted"
    assert compare_intervals([[1, 2]], [[1.1, math.nextafter(1.9, -math.inf)]], .1)["status"] == "contradicted"


@pytest.mark.parametrize("actual", [[[0, 2]], [[0, 2], [5, 7], [9, 10]], [], [[0, 7]]])
def test_missing_additional_and_merged_material_intervals_contradict(actual):
    report = compare_intervals([[0, 2], [5, 7]], actual, .01)
    assert report["status"] == "contradicted" and "count differs" in report["reason"]


def test_more_than_sixteen_complete_actual_intervals_are_count_contradictions_not_malformed():
    report = compare_intervals([[0, 1]], [[i * 2, i * 2 + 1] for i in range(20)], .01)
    assert report["status"] == "contradicted" and report["observed_count"] == 20


@pytest.mark.parametrize("actual", [[[.1, 2], [5, 7]], [[0, 2], [5, 7.1]], [[1, 3], [6, 8]]])
def test_wrong_thickness_depth_or_translation_contradicts_endpoint_readings(actual):
    report = compare_intervals([[0, 2], [5, 7]], actual, .01)
    assert report["status"] == "contradicted" and "endpoints exceed" in report["reason"]


@pytest.mark.parametrize("actual", [None, {}, "missing", [None], [[0]], [[0, None]], [[0, True]],
    [[0, float("nan")]], [[0, float("inf")]], [[0, 0]], [[2, 0]],
    [[0, 2], [1, 3]], [[5, 7], [0, 2]], [[0, 2], [2, 4]],
    {"status": "unknown", "material_intervals": [[0, 2]]},
    {"status": "resolved", "material_intervals": [[0, 2]], "truncated": True},
    {"status": "resolved"}, {"status": True, "material_intervals": [[0, 2]]}])
def test_unresolved_partial_or_malformed_actual_stays_unknown(actual):
    report = compare_intervals([[0, 2]], actual, .01)
    assert report["status"] == "unknown" and report["endpoint_errors"] == []
    json.dumps(report, allow_nan=False)


@pytest.mark.parametrize("expected,tolerance", [([[0]], .01), ([[0, 0]], .01), (None, .01),
    ([[0, 2]], 0), ([[0, 2]], True), ([[0, 2]], float("nan")),
    pytest.param([[0, 2]], 10 ** 5000, id="overflowing-tolerance")])
def test_invalid_expected_or_tolerance_stays_unknown(expected, tolerance):
    assert compare_intervals(expected, [[0, 2]], tolerance)["status"] == "unknown"


def test_explicit_complete_native_wrapper_and_void_ranges_have_clear_count_semantics():
    assert compare_intervals([[0, 2]], {"status": "resolved", "material_intervals": [[0, 2]]}, .01)["status"] == "consistent"
    assert compare_intervals([], [], .01)["status"] == "consistent"
    assert compare_intervals([], [[0, 2]], .01)["status"] == "contradicted"
    assert compare_intervals([], None, .01)["status"] == "unknown"


def test_nonfinite_or_unrepresentable_comparison_differences_do_not_become_contradictions():
    report = compare_intervals([[1e308, 1.1e308]], [[-1.1e308, -1e308]], 1e294)
    assert report["status"] == "unknown" and "not finite" in report["reason"]
    assert compare_intervals([[0, 2]], [[1e20, 1e20 + 1e6]], .01)["status"] == "unknown"
