"""Complete-profile correspondence and saved-report controls, without CAD.

The injected edge records test the evidence protocol. Independently constructed
real solids and STEP roundtrips are covered in test_v10_complete_section_native.
"""
import copy
import math
from types import SimpleNamespace

import pytest

from cadai.v10.section_profile_coverage import match_status, native_issue
from cadai.v10.section_witness import evaluate, report_covers_inventory, validate_ledger


def source(*, circle=False):
    points = [[0, 0], [20, 0], [20, 12], [0, 12]]
    primitives = [{"id": str(index), "kind": "line", "start": first, "end": second}
                  for index, (first, second) in enumerate(zip(points, points[1:] + points[:1]))]
    loops = [{"id": "outer", "primitives": [row["id"] for row in primitives]}]
    if circle:
        primitives.append({"id": "hole", "kind": "arc", "start": [12, 6], "end": [12, 6],
                           "midpoint": [8, 6], "center": [10, 6], "radius_mm": 2, "sweep_deg": 360})
        loops.append({"id": "hole-loop", "primitives": ["hole"]})
    return validate_ledger({"schema_version": 1, "frame": "own-source", "sections": [{
        "id": "body", "source": {"sheet": 1, "view": "own section", "callout": "20 by 12 outline"},
        "plane": {"origin": [0, 0, 5], "normal": [0, 0, 1], "x_direction": [1, 0, 0]},
        "topology_policy": "single_edge", "tolerance": {"linear_mm": .01, "angular_deg": .1},
        "coverage": "complete_profile", "loops": loops, "primitives": primitives, "tangencies": []}]})


def observation(ledger):
    edges = []
    for index, primitive in enumerate(ledger["sections"][0]["primitives"]):
        row = copy.deepcopy(primitive)
        row.pop("id")
        row.update(index=index, start_vertex=index, end_vertex=(index + 1) % 4,
                   native_resolution_mm=1e-7, transverse_status="consistent")
        if row["kind"] == "line":
            row["midpoint"] = [(a + b) / 2 for a, b in zip(row["start"], row["end"])]
            row["length_mm"] = math.dist(row["start"], row["end"])
        else:
            row.update(start_vertex=index, end_vertex=index, length_mm=2 * math.pi * row["radius_mm"])
        edges.append(row)
    return {"status": "resolved", "truncated": False, "edges": edges}


def check(ledger, native):
    solid = SimpleNamespace(wrapped=SimpleNamespace(ShapeType=lambda: SimpleNamespace(name="TopAbs_SOLID")))
    shape = SimpleNamespace(is_valid=True, solids=lambda: [solid], volume=100,
                            get_top_level_shapes=lambda: [solid])
    report = evaluate(shape, ledger, section_reader=lambda shape, plane: native)
    assert report_covers_inventory(ledger, report), report
    return report


@pytest.mark.parametrize("reverse", [False, True])
def test_complete_contour_accepts_native_edge_direction_and_circle_seam_independently(reverse):
    ledger = source(circle=True)
    native = observation(ledger)
    if reverse:
        for row in native["edges"]:
            row["start"], row["end"] = row["end"], row["start"]
            row["start_vertex"], row["end_vertex"] = row["end_vertex"], row["start_vertex"]
    native["edges"][-1].update(start=[10, 8], end=[10, 8], midpoint=[10, 4])
    report = check(ledger, native)
    assert report["status"] == "consistent"
    coverage = report["sections"][0]["profile_coverage"]
    assert coverage["matched_edge_count"] == 5 and coverage["unmatched_edge_indices"] == []
    assert len(coverage["loops"][-1]["joins"]) == 1
    assert coverage["loops"][-1]["joins"][0]["shared_vertex"] is True


def test_unrelated_partial_circle_cannot_make_a_correct_full_circle_ambiguous():
    ledger = source(circle=True)
    native = observation(ledger)
    other = copy.deepcopy(native["edges"][-1])
    other.update(index=5, start_vertex=5, end_vertex=6, center=[40, 40], start=[42, 40],
                 midpoint=[40, 42], end=[38, 40], sweep_deg=180, length_mm=2 * math.pi)
    native["edges"].append(other)
    assert match_status(ledger["sections"][0]["primitives"][-1], other,
                        ledger["sections"][0]["tolerance"]) == "contradicted"
    report = check(ledger, native)
    assert report["status"] == "contradicted"
    assert report["sections"][0]["primitives"][-1]["status"] == "consistent"
    assert report["sections"][0]["profile_coverage"]["unmatched_edge_indices"] == [5]


def test_split_circle_is_unresolved_even_when_its_center_and_radius_are_correct():
    ledger = source(circle=True)
    native = observation(ledger)
    native["edges"][-1].update(end=[8, 6], midpoint=[10, 8], sweep_deg=180, length_mm=2 * math.pi,
                               end_vertex=5)
    other = copy.deepcopy(native["edges"][-1])
    other.update(index=5, start=[8, 6], end=[12, 6], midpoint=[10, 4], start_vertex=5, end_vertex=4)
    native["edges"].append(other)
    report = check(ledger, native)
    assert report["status"] == "unknown"
    assert report["sections"][0]["profile_coverage"]["status"] == "unknown"


def test_source_dimensional_tolerance_cannot_bridge_an_open_native_corner():
    ledger = source()
    native = observation(ledger)
    native["edges"][0].update(end=[20 - .001, 0], end_vertex=9)
    report = check(ledger, native)
    assert all(row["status"] == "consistent" for row in report["sections"][0]["primitives"])
    assert report["status"] == "contradicted"
    failed = report["sections"][0]["profile_coverage"]["loops"][0]["joins"][0]
    assert failed["endpoint_gap_mm"] == pytest.approx(.001)
    assert failed["status"] == "contradicted"


@pytest.mark.parametrize("bend,tolerance,status", [
    (0, 1e-8, "unknown"), (1e-7, 1e-8, "unknown"), (0, .1, "consistent"),
    (.002, .01, "contradicted"),
])
def test_complete_tangent_check_cannot_round_a_small_kink_to_zero(bend, tolerance, status):
    ledger = source()
    section = ledger["sections"][0]
    points = [[0, 0], [10, 0], [20, 0], [20, 12], [0, 12]]
    section["primitives"] = [{"id": str(index), "kind": "line", "start": first, "end": second}
                             for index, (first, second) in enumerate(zip(points, points[1:] + points[:1]))]
    section["loops"][0]["primitives"] = [str(index) for index in range(5)]
    section["tangencies"] = [{"id": "smooth-bottom", "first": "0", "second": "1", "point": [10, 0]}]
    section["tolerance"]["angular_deg"] = tolerance
    ledger = validate_ledger(ledger)
    native = observation(ledger)
    actual_points = copy.deepcopy(points)
    actual_points[2][1] += bend
    for index, row in enumerate(native["edges"]):
        first, second = actual_points[index], actual_points[(index + 1) % 5]
        row.update(start=first, end=second, midpoint=[(a + b) / 2 for a, b in zip(first, second)],
                   start_vertex=index, end_vertex=(index + 1) % 5, length_mm=math.dist(first, second))
    report = check(ledger, native)
    assert report["status"] == status
    assert report["sections"][0]["profile_coverage"]["status"] == "consistent"
    join = report["sections"][0]["tangencies"][0]
    assert join["status"] == status
    assert join["tangent_angle_deg"] == pytest.approx(math.degrees(math.atan2(bend, 10)), abs=1e-15)
    assert join["native_angular_resolution_deg"] > 0
    assert join["source_angular_tolerance_deg"] == tolerance


@pytest.mark.parametrize("offset,status", [(.009, "consistent"), (.01, "unknown"), (.011, "contradicted")])
def test_native_uncertainty_must_fit_inside_source_tolerance(offset, status):
    ledger = source()
    native = observation(ledger)
    for row in native["edges"]:
        for key in ("start", "end", "midpoint"):
            row[key][0] += offset
    assert check(ledger, native)["status"] == status


@pytest.mark.parametrize("field,value", [
    ("native_resolution_mm", None), ("native_resolution_mm", 0), ("native_resolution_mm", .01),
    ("native_resolution_mm", float("inf")), ("native_resolution_mm", True),
    ("native_resolution_mm", 10 ** 1000), ("start_vertex", None), ("end_vertex", -1),
    ("start", [0, float("nan")]), ("midpoint", [0, 10 ** 1000]),
    ("length_mm", 0), ("transverse_status", "unknown"), ("index", True), ("index", 3),
])
def test_missing_or_underresolved_native_data_cannot_approve_a_complete_section(field, value):
    ledger = source()
    native = observation(ledger)
    native["edges"][0][field] = value
    assert native_issue(native, ledger["sections"][0]["tolerance"])
    report = check(ledger, native)
    assert report["status"] == "unknown"
    assert report["sections"][0]["profile_coverage"]["status"] == "unknown"


@pytest.mark.parametrize("truncated", [True, None])
def test_missing_complete_native_inventory_flag_is_unknown(truncated):
    ledger = source()
    native = observation(ledger)
    native["truncated"] = truncated
    assert check(ledger, native)["status"] == "unknown"


@pytest.mark.parametrize("change", ["missing", "local", "count", "unmatched", "loop-order", "join-gap",
                                     "native-truncated", "native-shift", "native-precision"])
def test_cached_complete_evidence_cannot_lose_or_change_its_accounting(change):
    ledger = source(circle=True)
    report = check(ledger, observation(ledger))
    section = report["sections"][0]
    coverage = section["profile_coverage"]
    if change == "missing":
        del section["profile_coverage"]
    elif change == "local":
        section.pop("coverage")
        section.pop("loops")
    elif change == "count":
        coverage["observed_edge_count"] = 4
    elif change == "unmatched":
        coverage["unmatched_edge_indices"] = [4]
    elif change == "loop-order":
        coverage["loops"][0]["primitives"].reverse()
    elif change == "join-gap":
        coverage["loops"][0]["joins"][0]["endpoint_gap_mm"] = .001
    elif change == "native-truncated":
        section["native_section_truncated"] = True
    elif change == "native-shift":
        section["observed_curves"][-1]["center"] = [11, 6]
    elif change == "native-precision":
        section["observed_curves"][-1]["native_resolution_mm"] = .01
    assert not report_covers_inventory(ledger, report)


def test_boolean_zero_cannot_replace_a_measured_loop_gap_in_saved_evidence():
    ledger = source()
    report = check(ledger, observation(ledger))
    report["sections"][0]["profile_coverage"]["loops"][0]["joins"][0]["endpoint_gap_mm"] = False
    assert not report_covers_inventory(ledger, report)


def bounded_endpoint_reading():
    ledger = source()
    native = observation(ledger)
    first, second = native["edges"][:2]
    point = list(first["end"])
    first["end"][0] += 6e-7
    for row, key in ((first, "end"), (second, "start")):
        row[key + "_vertex_point"] = list(point)
        row[key + "_vertex_tolerance_mm"] = 1e-6
        row["native_resolution_mm"] = 1e-6
    return ledger, native


def test_complete_profile_resolves_exact_shared_vertex_with_bounded_curve_uncertainty():
    ledger, native = bounded_endpoint_reading()
    report = check(ledger, native)
    assert report["status"] == "consistent"
    join = report["sections"][0]["profile_coverage"]["loops"][0]["joins"][0]
    assert join["endpoint_gap_mm"] > join["native_join_tolerance_mm"]
    assert join["shared_vertex_precision_verified"] is True
    assert native["edges"][0]["end"][0] > 20  # no snapping


@pytest.mark.parametrize("damage", ["distinct", "missing", "point", "precision", "underresolved", "nonfinite"])
def test_uncertain_or_distinct_vertices_cannot_use_shared_precision(damage):
    ledger, native = bounded_endpoint_reading()
    first, second = native["edges"][:2]
    if damage == "distinct":
        second["start_vertex"] = 99
    elif damage == "missing":
        del first["end_vertex_point"]
    elif damage == "point":
        second["start_vertex_point"][0] += 1e-9
    elif damage == "precision":
        first["end_vertex_tolerance_mm"] = 1e-7
    elif damage == "underresolved":
        first["native_resolution_mm"] = .01
    else:
        first["end_vertex_tolerance_mm"] = float("nan")
    assert check(ledger, native)["status"] != "consistent"
