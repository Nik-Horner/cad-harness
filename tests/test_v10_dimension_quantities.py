"""Fixed quantities from synthetic source ledgers and saved-report structures."""
import copy
import json
import math

import pytest

from cadai.v10.dimension_quantities import resolve_quantity
from cadai.v10.feature_witness import validate_ledger as features
from cadai.v10.section_witness import validate_ledger as sections


def feature_evidence(kind="envelope"):
    member = ({"id": "body", "min": [1, 2, 3], "max": [21, 14, 13], "tolerance_mm": .01}
              if kind == "envelope" else
              {"id": "wall", "origin": [10, 20, 30], "axis": [0, 0, -1], "range": [-1, 21],
               "material_intervals": [[0, 8], [12, 20]], "tolerance_mm": .01})
    ledger = features({"schema_version": 1, "frame": "source-world", "protected_points": [],
                       "features": [{"id": "body-check", "source": {"sheet": 1, "view": "section", "callout": "own dimensions"},
                                     "datum": "source-world", "kind": kind, "quantity": 1, "members": [member]}]})
    feature = ledger["features"][0]
    member = feature["members"][0]
    if kind == "envelope":
        expected = {key: member[key] for key in ("min", "max", "tolerance_mm")}
        observed = {"min": [1.001, 2, 3], "max": [21.002, 14, 13], "method": "synthetic optimal bounds"}
        precision = [{"extremum": key, "axis": axis, "expected_mm": expected[key][index],
                      "observed_mm": observed[key][index], "native_resolution_mm": .0001 * (index + 1),
                      "status": "consistent"} for key in ("min", "max") for index, axis in enumerate("xyz")]
        detail = {"kind": kind, "status": "sampled_consistent", "expected": expected,
                  "observed": observed, "extremum_precision_checks": precision}
    else:
        observed = {"status": "resolved", "material_intervals": [[.001, 8.002], [12.003, 20.004]]}
        precision = [{"expected_mm": wanted, "observed_mm": actual, "status": "consistent",
                      "native_station_resolution_mm": .0001 * (index + 1)}
                     for index, (wanted, actual) in enumerate(zip(
                         [value for row in member["material_intervals"] for value in row],
                         [value for row in observed["material_intervals"] for value in row]))]
        detail = {"kind": kind, "status": "sampled_consistent", "expected": copy.deepcopy(member),
                  "observed": observed, "endpoint_precision_checks": precision}
    report = {"frame": ledger["frame"], "status": "sampled_consistent", "protected_points": [],
              "features": [{**{key: feature[key] for key in ("id", "source", "datum", "kind", "quantity")},
                            "status": "sampled_consistent", "members": [{"id": member["id"], "checks": [],
                                                                          "status": "sampled_consistent", "dimensional_check": detail}]}]}
    return {"feature_ledger": ledger, "feature_report": report}


def feature_ref(metric="extent", kind="envelope", **fields):
    return {"kind": "feature", "id": "body-check", "member_id": "body" if kind == "envelope" else "wall",
            "metric": metric, **fields}


def section_evidence(kind="line", *, reverse=False, full_circle=False):
    primitive = ({"id": "edge", "kind": "line", "start": [0, 0], "end": [4, 3]} if kind == "line" else
                 {"id": "edge", "kind": "arc", "center": [0, 0], "radius_mm": 2,
                  "start": [2, 0], "midpoint": [-2, 0] if full_circle else [math.sqrt(2), math.sqrt(2)],
                  "end": [2, 0] if full_circle else [0, 2], "sweep_deg": 360 if full_circle else 90})
    ledger = sections({"schema_version": 1, "frame": "source-world", "sections": [{
        "id": "section-check", "source": {"sheet": 1, "view": "own-section", "callout": "own line and radius"},
        "plane": {"origin": [10, 20, 30], "normal": [0, 1, 0], "x_direction": [1, 0, 0]},
        "tolerance": {"linear_mm": .01, "angular_deg": .1}, "topology_policy": "single_edge",
        "primitives": [primitive], "tangencies": []}]})
    source = ledger["sections"][0]
    primitive = source["primitives"][0]
    curve = {key: copy.deepcopy(value) for key, value in primitive.items() if key != "id"}
    if kind == "line":
        curve["midpoint"] = [2, 1.5]
        curve["length_mm"] = 5.
    else:
        curve["length_mm"] = 2 * math.radians(curve["sweep_deg"])
    curve.update(index=0, native_resolution_mm=.0001)
    if reverse:
        curve["start"], curve["end"] = curve["end"], curve["start"]
    report = {"frame": ledger["frame"], "status": "consistent", "sections": [{
        **{key: source[key] for key in ("id", "source", "plane", "tolerance", "topology_policy")},
        "status": "consistent", "section_status": "resolved", "observed_curves": [copy.deepcopy(curve)],
        "primitives": [{"id": "edge", "kind": kind, "expected": copy.deepcopy(primitive),
                        "observed": copy.deepcopy(curve), "edge_index": 0, "status": "consistent"}], "tangencies": []}]}
    return {"section_ledger": ledger, "section_report": report}


def section_ref(metric="length", **fields):
    return {"kind": "section", "id": "section-check", "primitive_id": "edge", "metric": metric, **fields}


@pytest.mark.parametrize("metric,axis,expected,observed,minimum_q", [
    ("extent", "x", 20, 20.001, .0002), ("extent", "y", 12, 12, .0004),
    ("minimum", "x", 1, 1.001, .0001), ("maximum", "z", 13, 13, .0003),
])
def test_envelope_scalars_expose_source_and_native_values_with_endpoint_resolution(metric, axis, expected, observed, minimum_q):
    result = resolve_quantity(feature_ref(metric, axis=axis), **feature_evidence())
    assert result["expected"] == expected and result["observed"] == pytest.approx(observed)
    assert result["resolution"] >= minimum_q
    assert result["unit"] == "mm" and result["frame"] == "source-world"
    assert result["check"] == {"kind": "feature", "id": "body-check"}


def test_envelope_position_has_world_coordinates_and_vector_error_radius():
    result = resolve_quantity(feature_ref("position", point="max"), **feature_evidence())
    assert result["expected"] == [21, 14, 13]
    assert result["observed"] == [21.002, 14, 13]
    assert result["resolution"] >= math.hypot(.0001, .0002, .0003)


@pytest.mark.parametrize("metric,index,wanted,measured,q", [
    ("interval_length", 0, 8, 8.001, .0003), ("gap_length", 0, 4, 4.001, .0005),
    ("interval_start", 1, 12, 12.003, .0003), ("interval_end", 1, 20, 20.004, .0004),
])
def test_material_station_selectors_propagate_both_crossings(metric, index, wanted, measured, q):
    result = resolve_quantity(feature_ref(metric, "material_span", index=index), **feature_evidence("material_span"))
    assert result["expected"] == wanted and result["observed"] == pytest.approx(measured)
    assert result["resolution"] >= q and result["unit"] == "mm"


def test_material_boundary_positions_use_declared_origin_and_signed_axis():
    result = resolve_quantity(feature_ref("position", "material_span", index=1, point="start"), **feature_evidence("material_span"))
    assert result["expected"] == [10, 20, 18]
    assert result["observed"] == pytest.approx([10, 20, 17.997])
    assert result["resolution"] >= .0003


def test_count_is_positive_recorded_member_evidence_and_never_claims_native_census():
    result = resolve_quantity({"kind": "feature", "id": "body-check", "metric": "member_count"}, **feature_evidence())
    assert result["expected"] == result["observed"] == 1
    assert result["unit"] == "count" and result["resolution"] == 0
    assert type(result["expected"]) is int and result["expected_resolution"] == 0
    assert "not a native feature census" in result["scope"]


@pytest.mark.parametrize("reverse", [False, True])
def test_line_endpoints_and_vectors_follow_source_orientation_in_world_frame(reverse):
    evidence = section_evidence(reverse=reverse)
    position = resolve_quantity(section_ref("position", point="end"), **evidence)
    vector = resolve_quantity(section_ref("vector"), **evidence)
    assert position["expected"] == position["observed"] == [14, 20, 27]
    assert vector["expected"] == vector["observed"] == [4, 0, -3]
    assert vector["resolution"] >= 2 * .0001 * math.sqrt(2)
    assert resolve_quantity(section_ref(), **evidence)["resolution"] >= .0002


@pytest.mark.parametrize("metric,wanted,unit,min_q", [
    ("radius", 2, "mm", .0001), ("diameter", 4, "mm", .0002),
    ("sweep", 90, "deg", math.degrees(.0001 / 2)),
    ("length", math.pi, "mm", .0001 * math.pi / 2 + .0001),
])
def test_arc_scalars_use_analytic_quantities_and_scaled_resolution(metric, wanted, unit, min_q):
    result = resolve_quantity(section_ref(metric), **section_evidence("arc"))
    assert result["expected"] == pytest.approx(wanted) and result["observed"] == pytest.approx(wanted)
    assert result["unit"] == unit and result["resolution"] >= min_q


def test_arc_center_is_world_position_including_full_circle():
    result = resolve_quantity(section_ref("position", point="center"), **section_evidence("arc", full_circle=True))
    assert result["expected"] == result["observed"] == [10, 20, 30]
    assert resolve_quantity(section_ref("length"), **section_evidence("arc", full_circle=True))["observed"] == pytest.approx(4 * math.pi)


@pytest.mark.parametrize("axis,wanted", [("x", 10), ("y", 20), ("z", 30)])
def test_arc_center_coordinate_uses_existing_verified_position_precision(axis, wanted):
    facts = section_evidence("arc", full_circle=True)
    vector = resolve_quantity(section_ref("position", point="center"), **facts)
    result = resolve_quantity(section_ref("coordinate", point="center", axis=axis), **facts)
    assert result["expected"] == result["observed"] == wanted
    assert result["resolution"] == vector["resolution"]
    assert result["expected_resolution"] == vector["expected_resolution"]
    assert result["check"] == {"kind": "section", "id": "section-check"}


@pytest.mark.parametrize("reverse", [False, True])
def test_section_endpoint_coordinate_retains_source_orientation(reverse):
    result = resolve_quantity(section_ref("coordinate", point="end", axis="z"),
                              **section_evidence(reverse=reverse))
    assert result["expected"] == result["observed"] == 27


@pytest.mark.parametrize("damage", ["axis", "point", "report", "native-center"])
def test_coordinate_cannot_bypass_evidence_or_select_arbitrary_fields(damage):
    facts = section_evidence("arc")
    ref = section_ref("coordinate", point="center", axis="x")
    if damage in ("axis", "point"):
        ref[damage] = "untrusted-path"
    elif damage == "report":
        facts["section_report"]["sections"][0]["status"] = "unknown"
    else:
        facts["section_report"]["sections"][0]["observed_curves"][0]["center"][0] = 999
    with pytest.raises(ValueError):
        resolve_quantity(ref, **facts)


@pytest.mark.parametrize("ref", [section_ref("position", point="start"), section_ref("position", point="end"), section_ref("vector")])
def test_full_circle_endpoint_phase_is_not_a_location(ref):
    with pytest.raises(ValueError, match="phase"):
        resolve_quantity(ref, **section_evidence("arc", full_circle=True))


def test_nearly_full_arc_with_two_endpoint_orientations_is_ambiguous():
    evidence = section_evidence("arc", full_circle=True)
    source = evidence["section_ledger"]["sections"][0]["primitives"][0]
    source.update(sweep_deg=359.9, end=[2 * math.cos(math.radians(359.9)), 2 * math.sin(math.radians(359.9))],
                  midpoint=[2 * math.cos(math.radians(359.9 / 2)), 2 * math.sin(math.radians(359.9 / 2))])
    checked = evidence["section_report"]["sections"][0]["primitives"][0]
    checked["expected"] = copy.deepcopy(source)
    curve = checked["observed"]
    curve.update({key: source[key] for key in ("start", "end", "midpoint", "sweep_deg")})
    curve["length_mm"] = 2 * math.radians(359.9)
    evidence["section_report"]["sections"][0]["observed_curves"][0] = copy.deepcopy(curve)
    with pytest.raises(ValueError, match="ambiguous"):
        resolve_quantity(section_ref("position", point="start"), **evidence)


@pytest.mark.parametrize("ref", [
    None, {}, {"kind": True, "id": "x", "metric": "extent"}, feature_ref(axis="x", path="anything"),
    feature_ref(axis="x", tolerance_mm=10), feature_ref(axis=True), feature_ref(axis="bad"),
    feature_ref("native_resolution_mm", axis="x"), feature_ref("position", axis="x", point="max"),
    feature_ref("interval_length", "material_span", index=True), feature_ref("interval_length", "material_span", index=-1),
    feature_ref("gap_length", "material_span", index=1), feature_ref("position", "material_span", index=0, point="center"),
])
def test_selectors_reject_arbitrary_paths_metadata_tolerances_and_invalid_indices(ref):
    evidence = feature_evidence("material_span" if isinstance(ref, dict) and ref.get("member_id") == "wall" else "envelope")
    with pytest.raises(ValueError):
        resolve_quantity(ref, **evidence)


@pytest.mark.parametrize("metric", ["radius", "diameter", "sweep", "angle", "native_resolution_mm"])
def test_line_has_no_arc_or_arbitrary_angle_quantity(metric):
    with pytest.raises(ValueError):
        resolve_quantity(section_ref(metric), **section_evidence())


@pytest.mark.parametrize("kind", ["envelope", "material_span"])
def test_expected_numeric_body_must_agree_with_sealed_source_ledger(kind):
    evidence = feature_evidence(kind)
    detail = evidence["feature_report"]["features"][0]["members"][0]["dimensional_check"]
    if kind == "envelope":
        detail["expected"]["max"] = [22, 14, 13]
        ref = feature_ref(axis="x")
    else:
        detail["expected"]["material_intervals"] = [[0, 3], [12, 20]]
        ref = feature_ref("interval_length", kind, index=0)
    with pytest.raises(ValueError, match="source ledger"):
        resolve_quantity(ref, **evidence)


@pytest.mark.parametrize("mutation", ["unknown", "wrong_expected", "wrong_observed", "duplicate_index", "nan", "bool", "negative", "wrong_length", "missing_q"])
def test_section_rejects_changed_or_malformed_numeric_evidence(mutation):
    evidence = section_evidence()
    row = evidence["section_report"]["sections"][0]
    checked, curve = row["primitives"][0], row["observed_curves"][0]
    if mutation == "unknown":
        checked["status"] = "unknown"
    elif mutation == "wrong_expected":
        checked["expected"]["end"][0] = 4.001
    elif mutation == "wrong_observed":
        checked["observed"]["end"][0] = 4.001
    elif mutation == "duplicate_index":
        row["observed_curves"].append(copy.deepcopy(curve))
    else:
        if mutation == "missing_q":
            curve.pop("native_resolution_mm")
        elif mutation == "wrong_length":
            curve["length_mm"] = 4.99
        else:
            curve["native_resolution_mm"] = {"nan": math.nan, "bool": True, "negative": -.1}[mutation]
        checked["observed"] = copy.deepcopy(curve)
    with pytest.raises(ValueError):
        resolve_quantity(section_ref(), **evidence)


@pytest.mark.parametrize("kind", ["plain_bore", "profiled_bore"])
def test_bore_material_void_probes_do_not_become_measured_diameters(kind):
    member = {"id": "bore", "entry": [0, 0, 0], "axis": [0, 0, 1], "opening": "blind", "depth": 10,
              "floor_thickness": 2, "witnesses": [], "diameter": 2}
    if kind == "profiled_bore":
        member.pop("diameter")
        member.update(profile=[{"start_depth": 0, "end_depth": 10, "start_diameter": 2, "end_diameter": 4}],
                      radial_tolerance=.01, axial_tolerance=.01, wall_directions=[[1, 0, 0]])
    ledger = features({"schema_version": 1, "frame": "source-world", "protected_points": [], "features": [{
        "id": "bore-check", "kind": kind, "datum": "source-world", "source": {"sheet": 1, "view": "section", "callout": "bore"},
        "quantity": 1, "members": [member]}]})
    source = ledger["features"][0]
    report = {"frame": ledger["frame"], "status": "sampled_consistent", "protected_points": [], "features": [{
        **{key: source[key] for key in ("id", "kind", "datum", "source", "quantity")}, "status": "sampled_consistent",
        "members": [{"id": "bore", "status": "sampled_consistent", "checks": [{"expected": "void", "observed": "void"}]}]}]}
    with pytest.raises(ValueError, match="numeric"):
        resolve_quantity({"kind": "feature", "id": "bore-check", "member_id": "bore", "metric": "diameter"},
                         feature_ledger=ledger, feature_report=report)


def test_world_lift_adds_guard_for_large_finite_origin_and_rejects_overflow():
    evidence = section_evidence()
    for container in (evidence["section_ledger"], evidence["section_report"]):
        container["sections"][0]["plane"]["origin"] = [1e15, 20, 30]
    result = resolve_quantity(section_ref("position", point="end"), **evidence)
    assert result["resolution"] >= math.ulp(1e15)
    for container in (evidence["section_ledger"], evidence["section_report"]):
        container["sections"][0]["plane"]["origin"] = [1.7976931348623157e308, 20, 30]
    source = evidence["section_ledger"]["sections"][0]["primitives"][0]
    source["end"] = [1e308, 3]
    row = evidence["section_report"]["sections"][0]
    row["primitives"][0]["expected"] = copy.deepcopy(source)
    curve = row["observed_curves"][0]
    curve.update(end=[1e308, 3], midpoint=[5e307, 1.5], length_mm=1e308)
    row["primitives"][0]["observed"] = copy.deepcopy(curve)
    with pytest.raises(ValueError):
        resolve_quantity(section_ref("position", point="end"), **evidence)


def test_resolution_outputs_are_finite_json_and_inputs_remain_unchanged():
    evidence = section_evidence("arc", reverse=True)
    before = copy.deepcopy(evidence)
    for ref in (section_ref("diameter"), section_ref("sweep"), section_ref("position", point="start"), section_ref("vector")):
        result = resolve_quantity(ref, **evidence)
        json.dumps(result, allow_nan=False)
        assert math.isfinite(result["resolution"]) and result["resolution"] >= 0
        assert math.isfinite(result["expected_resolution"]) and result["expected_resolution"] >= 0
    assert evidence == before


def test_absent_report_or_selected_identity_never_produces_a_measurement():
    evidence = feature_evidence()
    with pytest.raises(ValueError):
        resolve_quantity(feature_ref(axis="x"), feature_ledger=evidence["feature_ledger"])
    with pytest.raises(ValueError):
        resolve_quantity({**feature_ref(axis="x"), "member_id": "unrecorded"}, **evidence)


def test_source_extent_cancellation_has_separate_source_only_resolution():
    evidence = feature_evidence()
    member = evidence["feature_ledger"]["features"][0]["members"][0]
    detail = evidence["feature_report"]["features"][0]["members"][0]["dimensional_check"]
    member["min"][0], member["max"][0] = 1_000_000., 1_000_000.001
    member["tolerance_mm"] = .0001
    detail["expected"] = {key: copy.deepcopy(member[key]) for key in ("min", "max", "tolerance_mm")}
    detail["observed"]["min"][0], detail["observed"]["max"][0] = member["min"][0], member["max"][0]
    for row in detail["extremum_precision_checks"]:
        row["native_resolution_mm"] = .000001
        if row["axis"] == "x":
            row["expected_mm"] = row["observed_mm"] = member[row["extremum"]][0]
    first = resolve_quantity(feature_ref(axis="x"), **evidence)
    assert first["expected"] != .001
    assert first["expected_resolution"] >= 2 * math.ulp(1_000_000.)
    for row in detail["extremum_precision_checks"]:
        row["native_resolution_mm"] = .00001
    second = resolve_quantity(feature_ref(axis="x"), **evidence)
    assert second["resolution"] > first["resolution"]
    assert second["expected_resolution"] == first["expected_resolution"]


@pytest.mark.parametrize("kind", ["envelope", "material_span"])
def test_positive_label_cannot_mask_unresolved_native_precision(kind):
    evidence = feature_evidence(kind)
    detail = evidence["feature_report"]["features"][0]["members"][0]["dimensional_check"]
    if kind == "envelope":
        detail["extremum_precision_checks"][0]["native_resolution_mm"] = .01
        ref = feature_ref(axis="x")
    else:
        detail["endpoint_precision_checks"][0]["native_station_resolution_mm"] = .01
        ref = feature_ref("interval_length", kind, index=0)
    with pytest.raises(ValueError, match="precision"):
        resolve_quantity(ref, **evidence)


def test_boolean_equal_to_source_zero_is_still_malformed_numeric_evidence():
    evidence = section_evidence()
    evidence["section_report"]["sections"][0]["primitives"][0]["expected"]["start"][0] = False
    with pytest.raises(ValueError, match="numeric"):
        resolve_quantity(section_ref(), **evidence)
