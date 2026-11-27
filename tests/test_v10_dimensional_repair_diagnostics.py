"""Pure repair feedback for dimensional readings; no CAD, files or models."""
import copy
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from cadai.v10.dimensional_reading import compare_intervals, normalize_member
from cadai.v10.repair_diagnostics import diagnostic_page


def span_member(**changes):
    raw = {"id": "wall", "origin": [10, 20, 30], "axis": [1, 0, 0],
           "range": [-2, 14], "material_intervals": [[0, 2], [10, 12]], "tolerance_mm": .01}
    raw.update(changes)
    return normalize_member("material_span", raw)


def envelope_member():
    return normalize_member("envelope", {"id": "body", "min": [0, 0, 0],
        "max": [20, 12, 10], "tolerance_mm": .01})


def native_hit(station, *, resolution=1e-6):
    return {"station": station, "point": [10 + station, 20, 30], "face_state": "TopAbs_IN",
            "transition": "IntCurveSurface_Out", "normal_dot_axis": 1,
            "face_tolerance_mm": 1e-7, "station_resolution_mm": resolution}


def native_interval(start, end, state="material"):
    station = (start + end) / 2
    return {"start": start, "end": end, "state": state,
            "classifications": [{"station": station, "point": [10 + station, 20, 30], "observed": state}]}


def span_detail(member, actual=None, *, status="contradicted", reason=None):
    actual = [[0, 3], [9.5, 12]] if actual is None else actual
    observed = {"status": "resolved", "native_max_tolerance_mm": 1e-7,
                "classifier_tolerance_mm": 1e-6, "effective_query_tolerance_mm": 1e-6,
                "hit_budget": 128, "query_budget": 256, "native_hit_count": len(actual) * 2,
                "hits": [native_hit(station) for interval in actual for station in interval],
                "intervals": [native_interval(*interval) for interval in actual],
                "material_intervals": actual}
    return {"kind": "material_span", "status": status, "expected": copy.deepcopy(member), "observed": observed,
            "comparison": compare_intervals(member["material_intervals"],
                {"status": "resolved", "material_intervals": actual}, member["tolerance_mm"]),
            "reason": reason or "resolved material intervals disagree with independent source stations",
            "limits": "A finite located line reading does not establish full three-dimensional fidelity."}


def envelope_detail(member, *, status="contradicted", observed=None):
    observed = {"min": [-.5, 0, 0], "max": [20, 12, 9], "method": "native optimal bounds"} \
        if observed is None else observed
    return {"kind": "envelope", "status": status,
            "expected": {key: copy.deepcopy(member[key]) for key in ("min", "max", "tolerance_mm")},
            "observed": observed,
            "deviations_mm": {"min": [-.5, 0, 0], "max": [0, 0, -1]},
            "native_tolerances_mm": {"face": 1e-7, "edge": 1e-7, "vertex": 1e-7},
            "classifier_tolerance_mm": 1e-6, "coordinate_resolution_mm": 3.6e-15,
            "reason": "Native envelope extrema disagree with the recorded source bounds",
            "limits": "Equal extrema do not establish interior material or full drawing fidelity."}


def fixture(kind, member, detail, *, member_status=None, linked=True):
    status = detail.get("status", "unknown") if isinstance(detail, dict) else "unknown"
    status = status if status in ("sampled_consistent", "contradicted", "unknown") else "unknown"
    row = {"id": member["id"], "status": status if member_status is None else member_status,
           "checks": [], "dimensional_check": detail}
    if isinstance(detail, dict) and "reason" in detail:
        row["reason"] = detail["reason"]
    ledger = {"frame": "part", "features": [{"id": "dimensions", "kind": kind, "quantity": 1,
              "source": {"sheet": 2, "view": "independent section", "callout": "located wall and body dimensions"},
              "members": [member]}], "protected_points": []}
    report = {"status": status, "output_sha256": "a" * 64, "ledger_sha256": "b" * 64,
              "geometry_revision": 7, "session_epoch": 42,
              "features": [{"id": "dimensions", "kind": kind, "quantity": 1, "status": status, "members": [row]}],
              "protected_points": []}
    entries = [{"id": "source-dimensions", "status": "checked", "source": {"sheet": 2, "view": "independent section"},
                "requirement": "Build the independently recorded body and wall dimensions",
                "checks": [{"kind": "feature", "id": "dimensions"}]}] if linked else []
    completion = {"status": "reported_checked" if status == "sampled_consistent" else "unresolved", "entries": entries}
    return completion, {"feature_ledger": ledger, "feature_report": report}


def member_issue(page):
    return next(row for row in page["issues"] if row["kind"] == "feature_member")


def observation_pages(completion, kwargs, *, limit=16):
    result, offset = [], 0
    while offset is not None:
        issue = member_issue(diagnostic_page(completion, observations_offset=offset,
                                             observations_limit=limit, **kwargs))
        assert issue["observations_offset"] == offset
        assert issue["observations_omitted"] == issue["observations_total"] - len(issue["observations"])
        result.extend(issue["observations"])
        previous = offset
        offset = issue["observations_next_offset"]
        assert offset is None or offset > previous
    assert len(result) == issue["observations_total"]
    return result


def test_span_disagreement_retains_source_and_signed_errors_with_native_context():
    member = span_member()
    detail = span_detail(member)
    detail["endpoint_precision_checks"] = [
        {"observed_mm": 0, "expected_mm": 0, "absolute_error_mm": 0,
         "native_station_resolution_mm": 1e-6, "status": "consistent"},
        {"observed_mm": 3, "expected_mm": 2, "absolute_error_mm": 1,
         "native_station_resolution_mm": 1e-6, "status": "contradicted"}]
    completion, kwargs = fixture("material_span", member, detail)
    before = copy.deepcopy((completion, kwargs))
    page = diagnostic_page(completion, observations_limit=16, **kwargs)
    issue = member_issue(page)
    assert issue["status"] == "contradicted"
    assert issue["expected"] == {"feature_kind": "material_span", **{key: value for key, value in member.items() if key != "id"}}
    assert issue["source"]["sheet"] == 2 and issue["source"]["view"] == "independent section"
    assert issue["linked_requirements"] == ["source-dimensions"]
    main = issue["observations"][0]
    assert main["kind"] == "material_span" and main["status"] == "contradicted"
    assert main["comparison"]["endpoint_errors"][0]["end_error_mm"] == 1
    assert main["comparison"]["endpoint_errors"][1]["start_error_mm"] == -.5
    assert main["comparison"]["expected_count"] == main["comparison"]["observed_count"] == 2
    assert main["observed"]["effective_query_tolerance_mm"] == 1e-6
    endpoint = next(row for row in issue["observations"] if row.get("kind") == "material_span_endpoint")
    assert endpoint == {"observed_mm": 3, "expected_mm": 2, "absolute_error_mm": 1,
                        "native_station_resolution_mm": 1e-6, "kind": "material_span_endpoint", "status": "contradicted"}
    hit = next(row for row in issue["observations"] if row.get("kind") == "material_span_hits")
    assert hit["observed"]["point"] == [10, 20, 30] and hit["observed"]["station_resolution_mm"] == 1e-6
    assert hit["status"] == "unknown" and "not an independently matched substitute" in hit["relation"]
    interval = next(row for row in issue["observations"] if row.get("kind") == "material_span_intervals")
    assert interval["observed"]["classifications"] == [{"station": 1.5, "point": [11.5, 20, 30], "observed": "material"}]
    assert page["bindings"]["feature"] == {"output_sha256": "a" * 64, "ledger_sha256": "b" * 64,
        "geometry_revision": 7, "session_epoch": 42}
    assert (completion, kwargs) == before


def test_unresolved_span_has_source_expectations_and_partial_native_context_without_invented_intervals():
    member = span_member()
    detail = span_detail(member, status="unknown", reason="interval classifications are unresolved or inconsistent")
    detail["observed"].update(status="unknown", hits=[native_hit(0)],
        intervals=[native_interval(-2, 0, "void"), native_interval(0, 14, "unknown")])
    detail["observed"].pop("material_intervals")
    detail.pop("comparison")
    completion, kwargs = fixture("material_span", member, detail)
    issue = member_issue(diagnostic_page(completion, observations_limit=16, **kwargs))
    assert issue["status"] == "unknown" and "unresolved" in issue["reason"]
    assert issue["expected"]["material_intervals"] == [[0, 2], [10, 12]]
    main = issue["observations"][0]
    assert main["observed"]["status"] == "unknown" and "material_intervals" not in main["observed"]
    assert "comparison" not in main
    assert all(row["status"] == "unknown" for row in issue["observations"])
    intervals = [row for row in issue["observations"] if row.get("kind") == "material_span_intervals"]
    assert [row["observed"]["state"] for row in intervals] == ["void", "unknown"]


def test_endpoint_precision_unknown_is_not_presented_as_an_arithmetic_contradiction():
    member = span_member()
    reason = "endpoint disagreement straddles source tolerance at native resolution"
    detail = span_detail(member, [[0, 2.01], [10, 12]], status="unknown", reason=reason)
    detail["endpoint_precision_checks"] = [{"observed_mm": 2.01, "expected_mm": 2,
        "absolute_error_mm": .01, "native_station_resolution_mm": 1e-6, "status": "unknown"}]
    completion, kwargs = fixture("material_span", member, detail)
    issue = member_issue(diagnostic_page(completion, observations_limit=16, **kwargs))
    assert issue["status"] == "unknown" and issue["reason"] == reason
    assert issue["observations"][0]["comparison"]["status"] == "consistent"
    endpoint = next(row for row in issue["observations"] if row.get("kind") == "material_span_endpoint")
    assert endpoint["status"] == "unknown" and endpoint["native_station_resolution_mm"] == 1e-6


def test_more_than_sixteen_hits_and_intervals_remain_retrievable_as_individual_context():
    member = span_member(range=[-1, 40], material_intervals=[[0, 39]])
    actual = [[index, index + 1] for index in range(0, 40, 2)]
    detail = span_detail(member, actual)
    detail["observed"]["hits"] = [native_hit(index) for index in range(40)]
    bounds = [-1, *range(40), 40]
    detail["observed"]["intervals"] = [native_interval(start, end, "void" if index % 2 == 0 else "material")
        for index, (start, end) in enumerate(zip(bounds, bounds[1:]))]
    completion, kwargs = fixture("material_span", member, detail)
    first = member_issue(diagnostic_page(completion, observations_limit=16, **kwargs))
    assert first["observations_total"] == 82 and first["observations_next_offset"] == 16
    assert first["observations"][0]["observed"]["hits"][-1] == {"items_omitted": 24}
    assert first["observations"][0]["observed"]["intervals"][-1] == {"items_omitted": 25}
    rows = observation_pages(completion, kwargs)
    hits = [row["observed"]["station"] for row in rows if row.get("kind") == "material_span_hits"]
    intervals = [(row["observed"]["start"], row["observed"]["end"]) for row in rows if row.get("kind") == "material_span_intervals"]
    assert hits == list(range(40)) and len(set(hits)) == 40
    assert intervals == list(zip(bounds, bounds[1:])) and len(set(intervals)) == 41


def test_more_than_sixteen_unresolved_endpoints_are_pageable_and_late_contradiction_has_priority():
    intervals = [[2 * index + .2, 2 * index + 1.2] for index in range(16)]
    member = span_member(range=[-1, 33], material_intervals=intervals)
    actual = [[start + .01, end + (.1 if index == 15 else .01)] for index, (start, end) in enumerate(intervals)]
    detail = span_detail(member, actual)
    detail["endpoint_precision_checks"] = [{"observed_mm": station + (.1 if index == 31 else .01), "expected_mm": station,
        "absolute_error_mm": .1 if index == 31 else .01, "native_station_resolution_mm": 1e-6,
        "status": "contradicted" if index == 31 else "unknown"}
        for index, station in enumerate(endpoint for interval in intervals for endpoint in interval)]
    detail["observed"].update(hits=[], intervals=[])
    completion, kwargs = fixture("material_span", member, detail)
    first = member_issue(diagnostic_page(completion, observations_limit=4, **kwargs))
    assert first["observations_total"] == 33
    assert first["observations"][1]["kind"] == "material_span_endpoint"
    assert first["observations"][1]["expected_mm"] == intervals[-1][-1]
    assert first["observations"][1]["status"] == "contradicted"
    assert first["observations"][0]["endpoint_precision_checks"][-1] == {"items_omitted": 16}
    rows = observation_pages(completion, kwargs, limit=7)
    endpoints = [row for row in rows if row.get("kind") == "material_span_endpoint"]
    expected = [station for interval in intervals for station in interval]
    assert len(endpoints) == 32 and sorted(row["expected_mm"] for row in endpoints) == expected
    assert len({row["expected_mm"] for row in endpoints}) == 32


@pytest.mark.parametrize("detail", [True, [], "malformed", {},
    {"kind": "bore", "status": "contradicted"}, {"kind": True, "status": "contradicted"},
    {"kind": "material_span", "status": True}, {"kind": "material_span", "status": []},
    {"kind": "envelope", "status": "consistent"}, {"kind": "envelope"}])
def test_malformed_dimensional_kind_or_status_remains_unknown_even_with_positive_member_headline(detail):
    completion, kwargs = fixture("material_span", span_member(), detail, member_status="sampled_consistent", linked=False)
    completion["status"] = "reported_checked"
    issue = member_issue(diagnostic_page(completion, **kwargs))
    assert issue["status"] == "unknown"
    assert issue["observations"] == [{"status": "unknown", "reason": "Malformed dimensional comparison", "malformed": True}]


@pytest.mark.parametrize("kind", ["material_span", "envelope"])
def test_consistent_dimension_report_has_no_repair_issue_or_unsuccessful_native_context(kind):
    member = span_member() if kind == "material_span" else envelope_member()
    detail = span_detail(member, member["material_intervals"], status="sampled_consistent") \
        if kind == "material_span" else envelope_detail(member, status="sampled_consistent", observed={"min": [0, 0, 0], "max": [20, 12, 10]})
    if kind == "envelope":
        detail["deviations_mm"] = {"min": [0, 0, 0], "max": [0, 0, 0]}
    completion, kwargs = fixture(kind, member, detail)
    page = diagnostic_page(completion, **kwargs)
    assert page["total_issues"] == page["returned_issues"] == 0
    assert page["issues"] == [] and page["next_offset"] is None
    assert page["counts"] == {"contradicted": 0, "unknown": 0, "by_kind": {}}


def test_envelope_source_extrema_negative_deviations_and_native_precision_are_preserved():
    member = envelope_member()
    detail = envelope_detail(member)
    detail["extremum_precision_checks"] = [{"extremum": "max", "axis": "z",
        "expected_mm": 10, "observed_mm": 9, "absolute_error_mm": 1,
        "native_resolution_mm": 1e-6, "status": "contradicted"}]
    completion, kwargs = fixture("envelope", member, detail)
    issue = member_issue(diagnostic_page(completion, **kwargs))
    assert issue["expected"] == {"feature_kind": "envelope", "min": [0, 0, 0], "max": [20, 12, 10], "tolerance_mm": .01}
    observed = issue["observations"][0]
    assert observed["kind"] == "envelope" and observed["status"] == "contradicted"
    assert observed["observed"]["min"] == [-.5, 0, 0] and observed["observed"]["max"] == [20, 12, 9]
    assert observed["deviations_mm"] == {"min": [-.5, 0, 0], "max": [0, 0, -1]}
    assert observed["native_tolerances_mm"] == {"face": 1e-7, "edge": 1e-7, "vertex": 1e-7}
    assert observed["classifier_tolerance_mm"] == 1e-6 and observed["coordinate_resolution_mm"] == 3.6e-15
    assert observed["extremum_precision_checks"] == detail["extremum_precision_checks"]
    assert "interior material" in observed["limits"]


def test_unknown_envelope_keeps_independent_extrema_without_claiming_native_bounds():
    member = envelope_member()
    detail = {"kind": "envelope", "status": "unknown", "expected": {"min": [0, 0, 0], "max": [20, 12, 10], "tolerance_mm": .01},
              "observed": None, "reason": "Native face, edge or vertex precision exceeds a quarter of the source envelope tolerance",
              "native_tolerances_mm": {"face": .004, "edge": 1e-7, "vertex": 1e-7}, "classifier_tolerance_mm": 1e-6,
              "limits": "Equal extrema do not establish interior material."}
    completion, kwargs = fixture("envelope", member, detail)
    issue = member_issue(diagnostic_page(completion, **kwargs))
    assert issue["status"] == "unknown" and issue["expected"]["max"] == [20, 12, 10]
    main = issue["observations"][0]
    assert main["status"] == "unknown" and main["observed"] is None
    assert "deviations_mm" not in main and main["native_tolerances_mm"]["face"] == .004


@pytest.mark.parametrize("kind", ["material_span", "envelope"])
def test_expected_dimensions_come_from_current_ledger_even_if_report_expected_values_differ(kind):
    member = span_member() if kind == "material_span" else envelope_member()
    detail = span_detail(member) if kind == "material_span" else envelope_detail(member)
    detail["expected"] = {"min": [-999, -999, -999], "material_intervals": [[-999, 999]], "tolerance_mm": 999}
    completion, kwargs = fixture(kind, member, detail)
    issue = member_issue(diagnostic_page(completion, **kwargs))
    assert issue["expected"]["tolerance_mm"] == .01
    assert issue["expected"]["material_intervals" if kind == "material_span" else "min"] == \
        ([[0, 2], [10, 12]] if kind == "material_span" else [0, 0, 0])


def test_negative_dimensional_context_remains_scoped_to_bound_requirement():
    completion, kwargs = fixture("material_span", span_member(), span_detail(span_member()))
    completion["entries"].append({"id": "unrelated", "status": "pending", "requirement": "A different reading", "checks": []})
    page = diagnostic_page(completion, requirement_id="source-dimensions", **kwargs)
    assert page["total_issues"] == 2
    assert {row["kind"] for row in page["issues"]} == {"feature_member", "requirement"}
    assert all(row["linked_requirements"] == ["source-dimensions"] for row in page["issues"])
    other = diagnostic_page(completion, requirement_id="unrelated", **kwargs)
    assert other["total_issues"] == 1 and other["issues"][0]["kind"] == "requirement"
