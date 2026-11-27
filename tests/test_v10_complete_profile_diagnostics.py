"""Pure complete-profile feedback controls; no CAD, fixtures, files or models."""
import copy
import json
import math
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from cadai.v10.repair_diagnostics import diagnostic_page
from cadai.v10.section_profile_coverage import evaluate_coverage
from cadai.v10.section_witness import evaluate


def profile_data():
    points = [[0, 0], [10, 0], [10, 8], [0, 8]]
    primitives = [{"id": f"side-{index}", "kind": "line", "start": point,
                   "end": points[(index + 1) % 4]} for index, point in enumerate(points)]
    ids = [row["id"] for row in primitives]
    reading = {"id": "body", "coverage": "complete_profile", "source": {
        "sheet": 1, "view": "body section", "callout": "whole boundary"},
        "plane": {"origin": [0, 0, 5], "normal": [0, 0, 1], "x_direction": [1, 0, 0]},
        "tolerance": {"linear_mm": .01, "angular_deg": .1}, "topology_policy": "single_edge",
        "primitives": primitives, "tangencies": [], "loops": [{"id": "outer", "primitives": ids}]}
    joins = [{"first": first, "second": second, "first_endpoint": "end", "second_endpoint": "start",
              "endpoint_gap_mm": 0, "native_join_tolerance_mm": 1e-7, "native_resolution_mm": 1e-7,
              "source_linear_tolerance_mm": .01, "native_vertex_ids": [index, index],
              "shared_vertex": True, "connection_method": "native_shared_vertex", "status": "consistent"}
             for index, (first, second) in enumerate(zip(ids, ids[1:] + ids[:1]))]
    curves = [dict(row, index=index, start_vertex=index, end_vertex=(index + 1) % 4)
              for index, row in enumerate(primitives)]
    section = {"id": "body", "status": "consistent", "section_status": "resolved",
        "primitives": [dict(row, status="consistent", edge_index=index)
                       for index, row in enumerate(primitives)], "tangencies": [], "observed_curves": curves,
        "profile_coverage": {"schema_version": 1, "mode": "complete_profile", "status": "consistent",
            "expected_edge_count": 4, "observed_edge_count": 4, "matched_edge_count": 4,
            "unmatched_edge_indices": [], "loops": [{"id": "outer", "primitives": ids,
                "edge_indices": list(range(4)), "status": "consistent", "joins": joins}]}}
    report = {"status": "consistent", "sections": [section], "output_sha256": "a" * 64,
              "ledger_sha256": "b" * 64, "geometry_revision": 3, "session_epoch": 7}
    return {"sections": [reading]}, report


def requirement(identity="whole-body", target="body"):
    return {"id": identity, "status": "checked", "requirement": "Build the recorded complete boundary",
            "checks": [{"kind": "section", "id": target}]}


def page(ledger, report, entries=None, **kwargs):
    return diagnostic_page({"status": "reported_checked", "entries": entries or [requirement()], "unresolved": []},
                           section_ledger=ledger, section_report=report, **kwargs)


def profile_issue(ledger, report, **kwargs):
    return next(row for row in page(ledger, report, **kwargs)["issues"] if row["kind"] == "section_profile")


def extra_edges(report, number=1, status="contradicted"):
    section = report["sections"][0]
    section["status"] = report["status"] = status
    profile = section["profile_coverage"]
    profile.update(status=status, observed_edge_count=4 + number,
                   unmatched_edge_indices=list(range(4, 4 + number)), reason="Unaccounted section boundary edges")
    section["observed_curves"].extend({"index": index, "kind": "line", "start": [index, 20],
        "end": [index, 21], "start_vertex": index * 2, "end_vertex": index * 2 + 1}
        for index in range(4, 4 + number))


def test_complete_profile_success_and_legacy_local_sections_have_no_new_issue():
    ledger, report = profile_data()
    assert page(ledger, report)["total_issues"] == 0
    ledger["sections"][0].pop("coverage")
    ledger["sections"][0].pop("loops")
    report["sections"][0].pop("profile_coverage")
    assert page(ledger, report)["total_issues"] == 0


def test_extra_boundary_has_separate_issue_even_when_all_primitives_pass():
    ledger, report = profile_data()
    extra_edges(report)
    before = copy.deepcopy((ledger, report))
    result = page(ledger, report)
    issue = next(row for row in result["issues"] if row["kind"] == "section_profile")
    assert issue["status"] == "contradicted" and issue["identifiers"] == {"section_id": "body"}
    assert issue["source"]["callout"] == "whole boundary"
    assert issue["expected"]["plane"]["origin"] == [0, 0, 5]
    assert issue["expected"]["loops"] == ledger["sections"][0]["loops"]
    assert issue["linked_requirements"] == ["whole-body"]
    edge = next(row for row in issue["observations"] if row["kind"] == "profile_unmatched_edge")
    assert edge["edge_index"] == 4 and edge["observed"]["start"] == [4, 20]
    assert edge["observed"]["start_vertex"] == 8
    assert not any(row["kind"] in ("section_primitive", "section_tangency") for row in result["issues"])
    assert result["bindings"]["section"]["output_sha256"] == "a" * 64
    assert (ledger, report) == before


def test_failed_loop_join_retains_actual_precision_and_native_vertex_evidence():
    ledger, report = profile_data()
    section = report["sections"][0]
    section["status"] = report["status"] = "contradicted"
    profile = section["profile_coverage"]
    profile["status"] = profile["loops"][0]["status"] = "contradicted"
    join = profile["loops"][0]["joins"][2]
    join.update(status="contradicted", endpoint_gap_mm=.0002, native_vertex_ids=[3, 9],
                shared_vertex=False, connection_method="strict_endpoint_coordinates",
                reason="Native endpoints are disconnected")
    issue = profile_issue(ledger, report)
    observation = next(row for row in issue["observations"] if row["kind"] == "profile_loop_join")
    assert observation["status"] == "contradicted"
    assert observation["loop_id"] == "outer" and observation["join_index"] == 2
    assert observation["expected"] == {"first": "side-2", "second": "side-3"}
    for key in ("first_endpoint", "second_endpoint", "endpoint_gap_mm", "native_join_tolerance_mm",
                "native_resolution_mm", "source_linear_tolerance_mm", "native_vertex_ids", "shared_vertex",
                "connection_method", "reason"):
        assert observation[key] == join[key]


def test_unsupported_or_truncated_coverage_stays_unknown_despite_unmatched_edges():
    ledger, report = profile_data()
    extra_edges(report, status="unknown")
    profile = report["sections"][0]["profile_coverage"]
    profile["unsupported_edge_indices"] = [4]
    report["sections"][0]["observed_curves"][-1]["kind"] = "unsupported"
    issue = profile_issue(ledger, report)
    assert issue["status"] == "unknown"
    assert {row["kind"] for row in issue["observations"]} == {
        "profile_coverage", "profile_unmatched_edge", "profile_unsupported_edge"}
    assert all(row["status"] == "unknown" for row in issue["observations"])
    report["sections"][0]["section_status"] = "unknown"
    profile["status"] = "contradicted"
    assert profile_issue(ledger, report)["status"] == "unknown"


@pytest.mark.parametrize("report_value", [None, "malformed", {"status": "consistent", "sections": []}])
def test_unavailable_or_missing_section_reports_have_source_expectations_only(report_value):
    ledger, _ = profile_data()
    issue = profile_issue(ledger, report_value)
    assert issue["status"] == "unknown" and issue["observations"] == []
    assert issue["expected"]["coverage"] == "complete_profile"
    assert issue["expected"]["loops"][0]["primitives"] == [f"side-{index}" for index in range(4)]


@pytest.mark.parametrize("coverage", [None, "malformed", [], {}])
def test_missing_or_malformed_coverage_cannot_be_hidden_by_passing_primitives(coverage):
    ledger, report = profile_data()
    report["sections"][0]["profile_coverage"] = coverage
    issue = profile_issue(ledger, report)
    assert issue["status"] == "unknown" and "malformed" in issue["reason"].lower()
    assert not any(row.get("observed", {}).get("start") for row in issue["observations"])


@pytest.mark.parametrize("key,value", [("schema_version", True), ("schema_version", 2),
    ("mode", "local"), ("status", "success"),
    ("expected_edge_count", True), ("observed_edge_count", -1), ("matched_edge_count", 10 ** 1000),
    ("unmatched_edge_indices", [True]), ("unmatched_edge_indices", [4, 4]),
    ("unsupported_edge_indices", "bad"), ("loops", None), ("loops", [])])
def test_malformed_profile_fields_are_unknown_and_json_safe(key, value):
    ledger, report = profile_data()
    report["sections"][0]["profile_coverage"][key] = value
    issue = profile_issue(ledger, report)
    assert issue["status"] == "unknown" and "Malformed" in issue["reason"]
    json.dumps(issue, allow_nan=False)


@pytest.mark.parametrize("field,value", [("primitives", ["side-1", "side-0", "side-2", "side-3"]),
    ("edge_indices", [0, 0, 2, 3]), ("edge_indices", [0, 1, 2]), ("edge_indices", [0, 1, 2, None]),
    ("edge_indices", "bad"), ("joins", []), ("joins", None), ("status", "success")])
def test_malformed_or_incomplete_loop_reports_cannot_claim_consistency(field, value):
    ledger, report = profile_data()
    report["sections"][0]["profile_coverage"]["loops"][0][field] = value
    assert profile_issue(ledger, report)["status"] == "unknown"


@pytest.mark.parametrize("join", [None, {}, {"first": "side-3", "second": "side-0", "status": "consistent"},
                                  {"first": "side-0", "second": "side-1", "status": "success"}])
def test_malformed_join_reports_remain_visible(join):
    ledger, report = profile_data()
    report["sections"][0]["profile_coverage"]["loops"][0]["joins"][0] = join
    issue = profile_issue(ledger, report)
    assert issue["status"] == "unknown"
    assert any(row["kind"] == "profile_loop_join" and row["status"] == "unknown" for row in issue["observations"])


@pytest.mark.parametrize("field,value", [("first_endpoint", "middle"), ("second_endpoint", None),
    ("endpoint_gap_mm", float("nan")), ("native_resolution_mm", True), ("native_vertex_ids", [0]),
    ("shared_vertex", "true"), ("connection_method", "")])
def test_positive_join_requires_finite_native_evidence(field, value):
    ledger, report = profile_data()
    report["sections"][0]["profile_coverage"]["loops"][0]["joins"][0][field] = value
    issue = profile_issue(ledger, report)
    assert issue["status"] == "unknown"
    json.dumps(issue, allow_nan=False)


def test_all_unmatched_curves_and_join_failures_are_independently_pageable():
    ledger, report = profile_data()
    extra_edges(report, 37)
    loop = report["sections"][0]["profile_coverage"]["loops"][0]
    loop["status"] = "contradicted"
    for index, join in enumerate(loop["joins"]):
        join.update(status="contradicted", endpoint_gap_mm=index + 1, reason=f"Disconnected join {index}")
    observations, offset = [], 0
    while offset is not None:
        issue = profile_issue(ledger, report, observations_offset=offset, observations_limit=3)
        observations.extend(issue["observations"])
        offset = issue["observations_next_offset"]
    edges = [row["edge_index"] for row in observations if row["kind"] == "profile_unmatched_edge"]
    joins = [row["join_index"] for row in observations if row["kind"] == "profile_loop_join"]
    assert edges == list(range(4, 41)) and joins == list(range(4))
    assert len(observations) == 42 and issue["observations_total"] == 42
    assert issue["observations_omitted"] == 39


def test_many_section_profiles_and_all_linked_requirements_remain_reachable():
    ledger, report = profile_data()
    extra_edges(report)
    source, result = ledger["sections"][0], report["sections"][0]
    ledger["sections"] = [dict(copy.deepcopy(source), id=f"section-{index}") for index in range(23)]
    report["sections"] = [dict(copy.deepcopy(result), id=f"section-{index}") for index in range(23)]
    entries = [requirement(f"req-{index}", f"section-{index}") for index in range(23)]
    ids, offset = [], 0
    while offset is not None:
        result = page(ledger, report, entries, offset=offset, limit=7)
        ids.extend(row["identifiers"]["section_id"] for row in result["issues"] if row["kind"] == "section_profile")
        offset = result["next_offset"]
    assert ids == [f"section-{index}" for index in range(23)]
    filtered = page(ledger, report, entries, requirement_id="req-22")
    assert next(row for row in filtered["issues"] if row["kind"] == "section_profile")["identifiers"] == {
        "section_id": "section-22"}


def test_full_link_filter_uses_entries_beyond_the_preview_and_skips_unrelated_readings():
    ledger, report = profile_data()
    extra_edges(report)
    entries = [requirement(f"req-{index}") for index in range(25)] + [requirement("other", "other-body")]
    issue = profile_issue(ledger, report, entries=entries, requirement_id="req-24")
    assert issue["linked_requirements_total"] == 25 and issue["linked_requirements_omitted"] == 9
    assert len(issue["linked_requirements"]) == 16
    assert not any(row["kind"] == "section_profile" for row in page(ledger, report, entries,
                                                                  requirement_id="other")["issues"])


def test_source_expectation_is_not_replaced_by_report_claims_and_paths_are_omitted():
    ledger, report = profile_data()
    extra_edges(report)
    profile = report["sections"][0]["profile_coverage"]
    profile.update(plane={"origin": [999, 999, 999]}, loops=[dict(profile["loops"][0], expected="invented")],
                   evidence_path="/tmp/untrusted.json")
    report["sections"][0]["observed_curves"][-1]["evidence_path"] = "/tmp/untrusted.step"
    issue = profile_issue(ledger, report)
    assert issue["expected"]["plane"] == ledger["sections"][0]["plane"]
    assert "untrusted" not in json.dumps(issue)
    assert "invented" not in json.dumps(issue)


def test_missing_or_duplicate_native_curve_does_not_invent_geometry():
    ledger, report = profile_data()
    extra_edges(report)
    report["sections"][0]["observed_curves"][-1]["index"] = 0
    issue = profile_issue(ledger, report)
    edge = next(row for row in issue["observations"] if row["kind"] == "profile_unmatched_edge")
    assert edge["status"] == "unknown" and edge["observed"] == {} and edge["edge_index"] == 4


def test_contradicted_profile_is_prioritized_over_earlier_unknown_readings():
    ledger, report = profile_data()
    extra_edges(report)
    unknown = copy.deepcopy(ledger["sections"][0])
    unknown["id"] = "unknown-body"
    ledger["sections"].insert(0, unknown)
    entries = [requirement("unknown", "unknown-body"), requirement()]
    result = page(ledger, report, entries, limit=1)
    assert result["issues"][0]["kind"] == "section_profile"
    assert result["issues"][0]["status"] == "contradicted"
    assert result["issues"][0]["identifiers"]["section_id"] == "body"


def test_malformed_source_loops_stay_unknown_without_crashing():
    ledger, report = profile_data()
    ledger["sections"][0]["loops"][0]["primitives"] = 7
    assert profile_issue(ledger, report)["status"] == "unknown"


def test_actual_pure_coverage_producer_positive_and_extra_edge_feedback_shape():
    ledger, report = profile_data()
    reading, section = ledger["sections"][0], report["sections"][0]
    curves = section["observed_curves"]
    for curve in curves:
        curve.update(midpoint=[(a + b) / 2 for a, b in zip(curve["start"], curve["end"])],
                     length_mm=10 if curve["index"] % 2 == 0 else 8,
                     native_resolution_mm=1e-7, transverse_status="consistent")
    mapped = {primitive["id"]: curve for primitive, curve in zip(reading["primitives"], curves)}
    native = {"status": "resolved", "truncated": False, "edges": curves}
    section["profile_coverage"] = evaluate_coverage(reading, native, section["primitives"], mapped)
    assert section["profile_coverage"]["status"] == "consistent"
    assert page(ledger, report)["total_issues"] == 0
    curves.append({"index": 4, "kind": "line", "start": [3, 3], "end": [4, 3], "midpoint": [3.5, 3],
                   "start_vertex": 6, "end_vertex": 7, "length_mm": 1,
                   "native_resolution_mm": 1e-7, "transverse_status": "consistent"})
    section["profile_coverage"] = evaluate_coverage(reading, native, section["primitives"], mapped)
    section["status"] = report["status"] = section["profile_coverage"]["status"]
    assert section["status"] == "contradicted"
    issue = profile_issue(ledger, report)
    edge = next(row for row in issue["observations"] if row["kind"] == "profile_unmatched_edge")
    assert issue["status"] == "contradicted" and edge["observed"]["midpoint"] == [3.5, 3]
    assert edge["observed"]["native_resolution_mm"] == 1e-7


@pytest.mark.parametrize("angle_deg,status", [(1e-5, "unknown"), (1.5e-5, "contradicted")])
def test_actual_tangent_precision_failure_preserves_evidence_without_profile_failure(angle_deg, status):
    ledger, _ = profile_data()
    ledger.update(schema_version=1, frame="part")
    reading = ledger["sections"][0]
    points = [[0, 0], [10, 0], [20, 0], [20, 10], [0, 10]]
    reading["primitives"] = [{"id": f"side-{index}", "kind": "line", "start": point,
        "end": points[(index + 1) % len(points)]} for index, point in enumerate(points)]
    reading["loops"] = [{"id": "outer", "primitives": [row["id"] for row in reading["primitives"]]}]
    reading["tolerance"]["angular_deg"] = 1e-5
    reading["tangencies"] = [{"id": "smooth", "first": "side-0", "second": "side-1", "point": [10, 0]}]
    actual_points = copy.deepcopy(points)
    actual_points[2][1] = 10 * math.tan(math.radians(angle_deg))
    curves = [{"index": index, "kind": "line", "start": point,
        "end": actual_points[(index + 1) % len(points)], "start_vertex": index,
        "end_vertex": (index + 1) % len(points), "native_resolution_mm": 1e-7,
        "transverse_status": "consistent"} for index, point in enumerate(actual_points)]
    for curve in curves:
        curve["midpoint"] = [(a + b) / 2 for a, b in zip(curve["start"], curve["end"])]
        curve["length_mm"] = math.dist(curve["start"], curve["end"])
    wrapped = SimpleNamespace(ShapeType=lambda: SimpleNamespace(name="TopAbs_SOLID"))
    solid = SimpleNamespace(wrapped=wrapped)
    shape = SimpleNamespace(is_valid=True, volume=1, solids=lambda: [solid], get_top_level_shapes=lambda: [solid])
    report = evaluate(shape, ledger, section_reader=lambda shape, plane: {
        "status": "resolved", "truncated": False, "edges": curves})
    section = report["sections"][0]
    assert section["profile_coverage"]["status"] == "consistent"
    tangent = section["tangencies"][0]
    assert tangent["status"] == report["status"] == status
    result = page(ledger, report)
    assert not any(row["kind"] == "section_profile" for row in result["issues"])
    issue = next(row for row in result["issues"] if row["kind"] == "section_tangency")
    assert issue["status"] == status and issue["identifiers"]["tangency_id"] == "smooth"
    observation = issue["observations"][0]
    assert observation["tangent_angle_deg"] == pytest.approx(angle_deg)
    assert observation["native_angular_resolution_deg"] == tangent["native_angular_resolution_deg"] > 0
    assert observation["source_angular_tolerance_deg"] == tangent["source_angular_tolerance_deg"] == 1e-5
    assert observation["endpoint_gap_mm"] == 0 and observation["native_vertex_ids"] == [1, 1]
    assert observation["shared_vertex"] is True
