"""Independent pure numeric bindings, without CAD, model or fixture data."""
import copy
import math
from types import SimpleNamespace

import pytest

from cadai.v10 import dimension_measurement as dm


def ref(identity="a", metric="length", **selectors):
    return {"kind": "feature", "id": identity, "metric": metric, **selectors}


def binding(expression=None, *, unit="mm", tolerance=.01):
    return {"unit": unit, "tolerance": tolerance, "expression": expression or ref()}


def fact(expected=10, observed=10, *, unit="mm", resolution=1e-7, frame="own-world", **extra):
    return {"expected": expected, "observed": observed, "unit": unit,
            "resolution": resolution, "expected_resolution": 0,
            "frame": frame, "scope": "own typed controls", **extra}


@pytest.fixture
def facts(monkeypatch):
    records = {"a": fact(), "b": fact()}

    def resolve(reference, **kwargs):
        raw = copy.deepcopy(records[reference["id"]])
        raw.setdefault("check", {key: reference[key] for key in ("kind", "id")})
        return raw

    monkeypatch.setattr(dm, "_resolve_quantity", resolve)
    return records


def evaluate(raw=None, value=10, **kwargs):
    return dm.evaluate_measurement(raw or binding(), value,
                                  allowed_checks=kwargs.pop("allowed_checks", [
                                      {"kind": "feature", "id": "a"}, {"kind": "feature", "id": "b"}]),
                                  **kwargs)


@pytest.mark.parametrize("metric", sorted(dm.METRICS))
def test_fixed_metric_inventory_is_canonical_and_independent(metric):
    raw = binding(ref(metric=metric))
    before = copy.deepcopy(raw)
    normalized = dm.normalize_measurement(raw)
    assert normalized == before and normalized is not raw
    normalized["expression"]["id"] = "changed"
    assert raw == before


def test_selector_id_whitespace_is_canonical_without_arbitrary_path_access():
    raw = binding(ref(" a ", "position", member_id=" member ", point="center", axis="x"))
    assert dm.normalize_measurement(raw)["expression"] == ref("a", "position", member_id="member", point="center", axis="x")


@pytest.mark.parametrize("damage", [
    {"unit": "cm"}, {"unit": None}, {"unit": True}, {"tolerance": 0},
    {"tolerance": -1}, {"tolerance": 1.01}, {"tolerance": math.nan},
    {"tolerance": math.inf}, {"tolerance": True}, {"unknown": "path"},
])
def test_binding_units_tolerances_and_keys_fail_closed(damage):
    with pytest.raises(ValueError):
        dm.normalize_measurement({**binding(), **damage})


@pytest.mark.parametrize("expression", [
    None, 2, "feature.a.length", {"literal": 3},
    {"kind": "feature", "id": "a", "metric": []},
    ref(metric="__dict__"), ref(**{"path": "members[0].length"}), ref(index=True),
    ref(index=-1), ref(index=256), ref(axis="u"), ref(point="midpoint"),
    ref(primitive_id="arc"), {"kind": "section", "id": "s", "metric": "radius", "member_id": "a"},
    ref(""), ref("x" * 4097), {"op": "multiply", "args": [ref(), ref()]},
    {"op": "add", "args": [ref()]}, {"op": "norm", "args": [ref(), ref()]},
    {"op": "distance", "args": (ref(), ref())}, {"op": "norm", "args": [ref()], "code": "x"},
])
def test_expressions_are_only_typed_refs_or_bounded_operators(expression):
    with pytest.raises(ValueError):
        dm.normalize_measurement({**binding(), "expression": expression})


def test_expression_depth_and_node_budgets_are_independent():
    expression = ref()
    for _ in range(11):
        expression = {"op": "norm", "args": [expression]}
    assert dm.normalize_measurement(binding(expression))
    with pytest.raises(ValueError, match="depth"):
        dm.normalize_measurement(binding({"op": "norm", "args": [expression]}))

    def tree(depth):
        return ref() if depth == 0 else {"op": "add", "args": [tree(depth - 1), tree(depth - 1)]}

    assert dm.normalize_measurement(binding(tree(5)))  # 63 nodes
    with pytest.raises(ValueError, match="node"):
        dm.normalize_measurement(binding(tree(6)))


def test_every_leaf_must_belong_to_an_explicit_allowed_check(facts):
    result = evaluate(binding({"op": "add", "args": [ref(), ref("b")]}), 20,
                      allowed_checks=[{"kind": "feature", "id": "a"}])
    assert result["status"] == "unknown" and "allowed check" in result["reason"]
    assert evaluate(allowed_checks=[])["status"] == "unknown"
    assert evaluate(allowed_checks=[{"kind": "feature", "id": "a"}] )["status"] == "consistent"


def test_malformed_or_duplicate_allowed_checks_are_unknown(facts):
    check = {"kind": "feature", "id": "a"}
    for allowed in (None, [check, check], [{**check, "path": "anything"}]):
        assert evaluate(allowed_checks=allowed)["status"] == "unknown"


def test_owned_quantity_cannot_claim_another_check(facts):
    facts["a"]["check"] = {"kind": "feature", "id": "b"}
    assert evaluate()["status"] == "unknown"


def test_scalar_measurement_reports_both_independent_comparisons(facts):
    result = evaluate()
    assert result["status"] == result["expected_status"] == result["observed_status"] == "consistent"
    assert result["expected_value"] == result["observed_value"] == result["source_value"] == 10
    assert result["expected_error"] == result["observed_error"] == 0
    assert result["native_resolution"] >= 1e-7
    assert result["checks"][0]["check"] == {"kind": "feature", "id": "a"}


def test_expected_source_contradiction_survives_unavailable_observation(facts):
    facts["a"] = fact(expected=12, observed=None, reason="Current observation unresolved")
    result = evaluate()
    assert result["status"] == result["expected_status"] == "contradicted"
    assert result["expected_value"] == 12 and result["expected_error"] == 2
    assert result["observed_status"] == "unknown" and "observed_value" not in result


def test_a_matching_observation_cannot_hide_wrong_independent_expectation(facts):
    facts["a"] = fact(expected=12, observed=10)
    result = evaluate()
    assert result["status"] == "contradicted" and result["observed_status"] == "consistent"


def test_large_native_uncertainty_does_not_weaken_source_expectation_contradiction(facts):
    facts["a"] = fact(expected=12, observed=10, resolution=100)
    result = evaluate()
    assert result["status"] == result["expected_status"] == "contradicted"
    assert result["observed_status"] == "unknown"
    assert result["expected_resolution"] < .001 and result["native_resolution"] >= 100


def test_geometric_tolerance_cannot_excuse_a_different_nominal_source_dimension(facts):
    facts["a"] = fact(expected=13.5, observed=13.5)
    result = evaluate(binding(tolerance=.99), 14)
    assert result["status"] == result["expected_status"] == "contradicted"
    assert result["expected_error"] == .5 and result["observed_status"] == "consistent"


def test_source_operand_cancellation_guard_is_separate_from_native_resolution(facts):
    low, high = 1_000_000., 1_000_000.001
    facts["a"] = fact(expected=high - low, observed=high - low,
                      expected_resolution=32 * (math.ulp(low) + math.ulp(high)))
    result = evaluate(binding(tolerance=1e-12), .001)
    assert result["status"] == result["expected_status"] == "unknown"
    assert result["expected_error"] > result["tolerance"]
    assert result["expected_resolution"] > result["expected_error"]


def test_near_rounded_source_subtraction_can_agree_within_arithmetic_precision(facts):
    low, high = 1_000_000., 1_000_000.001
    facts["a"] = fact(expected=high - low, observed=high - low,
                      expected_resolution=32 * (math.ulp(low) + math.ulp(high)))
    result = evaluate(binding(tolerance=.01), .001)
    assert result["status"] == result["expected_status"] == "consistent"
    assert 0 < result["expected_error"] < result["expected_resolution"] < result["tolerance"]


def test_nominal_subtraction_mismatch_beyond_arithmetic_margin_is_contradicted(facts):
    low, high = 1_000_000., 1_000_000.001
    facts["a"] = fact(expected=high - low, observed=high - low,
                      expected_resolution=32 * (math.ulp(low) + math.ulp(high)))
    result = evaluate(binding(tolerance=.01), .0010002)
    assert result["status"] == result["expected_status"] == "contradicted"
    assert result["expected_resolution"] < result["expected_error"] < result["tolerance"]


def test_coarse_source_margin_does_not_hide_a_decisive_nominal_mismatch(facts):
    facts["a"] = fact(expected=12, observed=10, expected_resolution=1)
    result = evaluate()
    assert result["status"] == result["expected_status"] == "contradicted"
    assert result["expected_error"] > result["expected_resolution"] > result["tolerance"]


def test_missing_expectation_cannot_be_replaced_by_an_observation(facts):
    facts["a"] = fact(expected=None)
    result = evaluate()
    assert result["status"] == result["expected_status"] == "unknown"
    assert "expected_value" not in result and result["observed_status"] == "consistent"


@pytest.mark.parametrize("observed,status", [(10.009, "consistent"), (10.01, "unknown"), (10.0101, "contradicted")])
def test_strict_uncertainty_band_never_approves_a_straddling_margin(facts, observed, status):
    facts["a"]["observed"] = observed
    assert evaluate()["status"] == status


def test_source_arithmetic_under_resolution_remains_unknown(facts):
    facts["a"] = fact(expected=1e15, observed=1e15)
    result = evaluate(value=1e15)
    assert result["status"] == "unknown" and result["expected_resolution"] > result["tolerance"]


@pytest.mark.parametrize("source", [None, True, math.nan, math.inf, [10, 0, 0]])
def test_source_reading_is_one_finite_scalar(facts, source):
    assert evaluate(value=source)["status"] == "unknown"


@pytest.mark.parametrize("op,value", [("add", 14), ("subtract", 6)])
def test_scalar_addition_and_subtraction_propagate_resolution(facts, op, value):
    facts["b"] = fact(expected=4, observed=4, resolution=2e-7)
    result = evaluate(binding({"op": op, "args": [ref(), ref("b")]}), value)
    assert result["status"] == "consistent" and result["observed_value"] == value
    assert result["native_resolution"] >= 3e-7


def test_nested_expression_preserves_all_leaf_owners(facts):
    facts["a"] = fact(expected=[3, 4, 0], observed=[3, 4, 0])
    facts["b"] = fact(expected=[0, 0, 0], observed=[0, 0, 0])
    expression = {"op": "norm", "args": [{"op": "subtract", "args": [ref(metric="position"), ref("b", "position")]}]}
    result = evaluate(binding(expression), 5)
    assert result["status"] == "consistent" and result["observed_value"] == 5
    assert {row["id"] for row in result["checks"]} == {"a", "b"}


def test_distance_uses_three_dimensional_points(facts):
    facts["a"] = fact(expected=[1, 2, 3], observed=[1, 2, 3])
    facts["b"] = fact(expected=[4, 6, 15], observed=[4, 6, 15])
    result = evaluate(binding({"op": "distance", "args": [ref(metric="position"), ref("b", "position")]}), 13)
    assert result["status"] == "consistent" and result["observed_value"] == 13


@pytest.mark.parametrize("frame", [None, "other-world"])
def test_vector_arithmetic_and_angles_refuse_unrelated_frames(facts, frame):
    facts["a"] = fact(expected=[1, 0, 0], observed=[1, 0, 0])
    facts["b"] = fact(expected=[0, 1, 0], observed=[0, 1, 0], frame=frame)
    for op in ("add", "subtract", "distance", "angle"):
        assert evaluate(binding({"op": op, "args": [ref(), ref("b")]}), 1)["status"] == "unknown"


@pytest.mark.parametrize("op", ["add", "subtract", "distance", "norm", "angle"])
def test_unit_and_shape_mismatches_do_not_coerce_quantities(facts, op):
    facts["b"] = fact(expected=10, observed=10, unit="deg")
    expression = {"op": op, "args": [ref()] if op == "norm" else [ref(), ref("b")]}
    assert evaluate(binding(expression))["status"] == "unknown"


@pytest.mark.parametrize("expected,source,status", [(6, 6, "consistent"), (6, 5, "contradicted")])
def test_count_measurements_use_exact_integer_equality(facts, expected, source, status):
    facts["a"] = fact(expected=expected, observed=expected, unit="count", resolution=0)
    result = evaluate(binding(ref(metric="member_count"), unit="count", tolerance=0), source)
    assert result["status"] == status and result["native_resolution"] == 0


def test_count_arithmetic_keeps_exact_large_integers(facts):
    value = 2 ** 54 + 1
    facts["a"] = fact(expected=value, observed=value, unit="count", resolution=0)
    facts["b"] = fact(expected=1, observed=1, unit="count", resolution=0)
    raw = binding({"op": "subtract", "args": [ref(), ref("b")]}, unit="count", tolerance=0)
    result = evaluate(raw, value - 1)
    assert result["status"] == "consistent" and result["expected_value"] == value - 1


def test_one_giant_integer_count_discrepancy_cannot_disappear_into_float_rounding(facts):
    value = 2 ** 54 + 1
    facts["a"] = fact(expected=value, observed=value, unit="count", resolution=0)
    result = evaluate(binding(ref(metric="member_count"), unit="count", tolerance=0), value - 1)
    assert result["status"] == "contradicted" and result["expected_error"] == result["observed_error"] == 1


@pytest.mark.parametrize("field,value", [
    ("resolution", -1), ("resolution", math.inf), ("resolution", math.nan),
    ("expected_resolution", -1), ("expected_resolution", math.inf),
    ("expected_resolution", None), ("expected", math.nan), ("observed", math.inf),
    ("unit", "cm"), ("frame", None), ("scope", None),
])
def test_malformed_typed_fact_numbers_and_scope_fail_closed(facts, field, value):
    facts["a"][field] = value
    assert evaluate()["status"] == "unknown"


@pytest.mark.parametrize("field", ["resolution", "expected_resolution"])
def test_finite_input_resolution_cannot_overflow_into_nonfinite_report_data(facts, field):
    facts["a"] = fact(expected=1e308, observed=1e308, **{field: float.fromhex("0x1.fffffffffffffp+1023")})
    result = evaluate(value=1e308)
    assert result["status"] == "unknown"
    assert "expected_resolution" not in result and "native_resolution" not in result


@pytest.mark.parametrize("damage", [{"tolerance": .001}, {"tolerance": -1}])
def test_counts_cannot_add_a_tolerance(damage):
    with pytest.raises(ValueError):
        dm.normalize_measurement({**binding(unit="count", tolerance=0), **damage})


@pytest.mark.parametrize("source,resolution", [(6.5, 0), (6, 1e-7)])
def test_noninteger_or_uncertain_counts_remain_unknown(facts, source, resolution):
    facts["a"] = fact(expected=6, observed=6, unit="count", resolution=resolution)
    assert evaluate(binding(unit="count", tolerance=0), source)["status"] == "unknown"


@pytest.mark.parametrize("degrees", [0, 90, 180])
def test_angle_uses_stable_vector_geometry_and_degree_units(facts, degrees):
    angle = math.radians(degrees)
    facts["a"] = fact(expected=[1, 0, 0], observed=[1, 0, 0], unit="dimensionless", resolution=1e-9)
    facts["b"] = fact(expected=[math.cos(angle), math.sin(angle), 0], observed=[math.cos(angle), math.sin(angle), 0], unit="dimensionless", resolution=1e-9)
    result = evaluate(binding({"op": "angle", "args": [ref(metric="vector"), ref("b", "vector")]}, unit="deg", tolerance=.001), degrees)
    assert result["status"] == "consistent" and result["observed_value"] == pytest.approx(degrees)


def test_small_real_angle_does_not_round_to_a_passing_zero(facts):
    facts["a"] = fact(expected=[1, 0, 0], observed=[1, 0, 0], resolution=1e-12)
    facts["b"] = fact(expected=[1, 0, 0], observed=[1, 1e-8, 0], resolution=1e-12)
    raw = binding({"op": "angle", "args": [ref(metric="vector"), ref("b", "vector")]}, unit="deg", tolerance=1e-8)
    result = evaluate(raw, 0)
    assert result["status"] == result["observed_status"] == "contradicted"
    assert result["observed_value"] == pytest.approx(math.degrees(math.atan2(1e-8, 1)))


def test_native_angular_uncertainty_can_prevent_a_positive_certificate(facts):
    facts["a"] = fact(expected=[1, 0, 0], observed=[1, 0, 0], resolution=1e-7)
    facts["b"] = fact(expected=[1, 0, 0], observed=[1, 0, 0], resolution=1e-7)
    raw = binding({"op": "angle", "args": [ref(), ref("b")]}, unit="deg", tolerance=1e-8)
    assert evaluate(raw, 0)["status"] == "unknown"


@pytest.mark.parametrize("observed", [[0, 0, 0], [1e-8, 0, 0]])
def test_zero_or_under_resolved_native_directions_stay_unknown(facts, observed):
    facts["a"] = fact(expected=[1, 0, 0], observed=[1, 0, 0])
    facts["b"] = fact(expected=[1, 0, 0], observed=observed)
    raw = binding({"op": "angle", "args": [ref(), ref("b")]}, unit="deg", tolerance=.01)
    result = evaluate(raw, 0)
    assert result["status"] == "unknown" and "observed_value" not in result


def test_expected_angle_contradiction_survives_bad_native_direction(facts):
    facts["a"] = fact(expected=[1, 0, 0], observed=[1, 0, 0])
    facts["b"] = fact(expected=[0, 1, 0], observed=[0, 0, 0])
    raw = binding({"op": "angle", "args": [ref(), ref("b")]}, unit="deg", tolerance=.01)
    result = evaluate(raw, 0)
    assert result["status"] == "contradicted" and result["expected_value"] == 90
    assert result["observed_status"] == "unknown"


def test_fact_ledgers_and_reports_are_forwarded_without_mutation(monkeypatch):
    arguments = {key: {"independent": key} for key in ("feature_ledger", "section_ledger", "feature_report", "section_report")}
    before = copy.deepcopy(arguments)

    def resolve(reference, **kwargs):
        assert kwargs == before
        return fact(check={"kind": "feature", "id": "a"})

    monkeypatch.setattr(dm, "_resolve_quantity", resolve)
    assert evaluate(**arguments)["status"] == "consistent"
    assert arguments == before


def own_section_facts():
    from cadai.v10.section_witness import evaluate as evaluate_section, validate_ledger

    ledger = validate_ledger({"schema_version": 1, "frame": "own-world", "sections": [{
        "id": "own-section", "source": {"sheet": "edit_instruction", "view": "own control",
                                            "callout": "20 mm located straight edge"},
        "plane": {"origin": [3, -4, 5], "normal": [0, 0, 1], "x_direction": [1, 0, 0]},
        "tolerance": {"linear_mm": .01, "angular_deg": .1}, "topology_policy": "single_edge",
        "primitives": [{"id": "own-line", "kind": "line", "start": [0, 0], "end": [20, 0]}],
        "tangencies": []}]})
    edge = {"index": 0, "kind": "line", "start": [0., 0.], "midpoint": [10., 0.], "end": [20., 0.],
            "length_mm": 20., "native_resolution_mm": 1e-7}
    solid = SimpleNamespace(wrapped=SimpleNamespace(ShapeType=lambda: SimpleNamespace(name="TopAbs_SOLID")))
    shape = SimpleNamespace(is_valid=True, volume=100, solids=lambda: [solid], get_top_level_shapes=lambda: [solid])
    report = evaluate_section(shape, ledger, section_reader=lambda *args: {
        "status": "resolved", "truncated": False, "edges": [edge]})
    assert report["status"] == "consistent"
    return ledger, report


def test_actual_fact_adapter_parity_uses_owned_source_and_located_report():
    ledger, report = own_section_facts()
    reference = {"kind": "section", "id": "own-section", "metric": "length", "primitive_id": "own-line"}
    options = {"allowed_checks": [{"kind": "section", "id": "own-section"}],
               "section_ledger": ledger, "section_report": report}
    before = copy.deepcopy((ledger, report))
    result = dm.evaluate_measurement(binding(reference), 20, **options)
    assert result["status"] == "consistent", result
    assert result["expected_value"] == result["observed_value"] == 20
    assert dm.evaluate_measurement(binding(reference), 10, **options)["status"] == "contradicted"
    assert (ledger, report) == before


def test_actual_fact_adapter_missing_or_unresolved_report_stays_unknown():
    ledger, report = own_section_facts()
    reference = {"kind": "section", "id": "own-section", "metric": "length", "primitive_id": "own-line"}
    for current in (None, {**report, "sections": []}):
        result = dm.evaluate_measurement(binding(reference), 20,
            allowed_checks=[{"kind": "section", "id": "own-section"}],
            section_ledger=ledger, section_report=current)
        assert result["status"] == "unknown" and "observed_value" not in result


def test_actual_fact_adapter_nominal_mismatch_cannot_use_the_geometric_window():
    ledger, report = own_section_facts()
    reference = {"kind": "section", "id": "own-section", "metric": "length", "primitive_id": "own-line"}
    result = dm.evaluate_measurement(binding(reference, tolerance=.99), 20.5,
        allowed_checks=[{"kind": "section", "id": "own-section"}],
        section_ledger=ledger, section_report=report)
    assert result["status"] == result["expected_status"] == "contradicted", result
    assert result["observed_status"] == "consistent" and result["expected_error"] == .5


def test_actual_world_position_subtraction_and_norm_bind_one_source_dimension():
    ledger, report = own_section_facts()
    def position(point):
        return {"kind": "section", "id": "own-section", "metric": "position",
                "primitive_id": "own-line", "point": point}
    expression = {"op": "norm", "args": [{"op": "subtract", "args": [position("end"), position("start")]}]}
    result = dm.evaluate_measurement(binding(expression), 20,
        allowed_checks=[{"kind": "section", "id": "own-section"}],
        section_ledger=ledger, section_report=report)
    assert result["status"] == "consistent", result
    assert result["expected_value"] == result["observed_value"] == 20
    assert len(result["checks"]) == 2
