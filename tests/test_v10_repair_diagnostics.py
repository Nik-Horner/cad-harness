"""Pure repair feedback controls; no native geometry, files or models."""
import copy
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from cadai.v10.repair_diagnostics import diagnostic_page


def probe(status="contradicted", **changes):
    row = {"role": "profile_step_after[0]", "object": "candidate", "point": [24.5, 0, 5.02],
           "expected": "material", "observed": "void" if status == "contradicted" else "unknown", "status": status}
    row.update(changes)
    return row


def requirement(identity="bores", kind="feature", target="family", status="checked"):
    checks = [{"kind": kind, **({"id": target} if kind != "material_preservation" else {})}] if kind else []
    return {"id": identity, "status": status, "source": {"sheet": 1, "view": "front"},
            "requirement": "Build all recorded details", "checks": checks}


def completion(*requirements):
    return {"status": "unresolved", "entries": list(requirements), "unresolved": [row["id"] for row in requirements]}


def feature_data(members=None, protected=None):
    members = members or [{"id": "first", "status": "contradicted", "checks": [probe()]}]
    ledger = {"frame": "part", "features": [{"id": "family", "kind": "profiled_bore", "quantity": len(members),
        "source": {"sheet": 1, "view": "front", "callout": "stepped bore"},
        "members": [{"id": row["id"], "entry": [20, 0, 0], "axis": [0, 0, 1], "opening": "through", "depth": 10,
                     "radial_tolerance": .02, "axial_tolerance": .02, "wall_directions": [[1, 0, 0]],
                     "profile": [{"start_depth": 0, "end_depth": 10, "start_diameter": 2, "end_diameter": 2}],
                     "witnesses": [{"point": [30, 0, 5], "expected": "material"}] * 100} for row in members]}],
        "protected_points": [{"id": "wall", "datum": "part", "point": [9, 0, 5], "expected": "material"}] if protected else []}
    family_status = "contradicted" if any(row["status"] == "contradicted" for row in members) else \
        "unknown" if any(row["status"] == "unknown" for row in members) else "sampled_consistent"
    report = {"status": "contradicted" if protected else family_status, "output_sha256": "a" * 64, "ledger_sha256": "b" * 64,
              "geometry_revision": 7, "session_epoch": 42,
              "features": [{"id": "family", "status": family_status, "quantity": len(members), "members": members}],
              "protected_points": protected or []}
    return ledger, report


def section_data():
    primitive = {"id": "round", "kind": "arc", "start": [0, 2], "end": [2, 0], "center": [2, 2],
                 "midpoint": [.5858, .5858], "radius_mm": 2, "sweep_deg": 90}
    join = {"id": "smooth", "first": "round", "second": "line", "point": [2, 0]}
    section = {"id": "profile", "source": {"sheet": 1, "view": "side", "callout": "R2"},
               "plane": {"origin": [0, 0, 5], "normal": [0, 0, 1], "x_direction": [1, 0, 0]},
               "tolerance": {"linear_mm": .01, "angular_deg": .1}, "topology_policy": "single_edge",
               "primitives": [primitive], "tangencies": [join]}
    report = {"status": "contradicted", "output_sha256": "a" * 64, "ledger_sha256": "c" * 64,
              "geometry_revision": 7, "session_epoch": 42, "sections": [{"id": "profile", "status": "contradicted",
              "section_status": "resolved", "primitives": [{"id": "round", "kind": "arc", "status": "contradicted",
                  "reason": "no located analytic edge meets the declared curve", "expected": dict(primitive, radius_mm=999)}],
              "tangencies": [{**join, "status": "contradicted", "endpoint_gap_mm": .2, "tangent_angle_deg": 3,
                              "native_join_tolerance_mm": 1e-7, "shared_vertex": False}],
              "observed_curves": [{"index": 0, "kind": "line", "start": [0, 0], "end": [2, 0]}]}]}
    return {"sections": [section]}, report


def test_late_contradiction_is_not_hidden_by_early_unknown_members_or_probe_examples():
    members = [{"id": f"early-{index}", "status": "unknown", "checks": [probe("unknown")]} for index in range(25)]
    members.append({"id": "late", "status": "contradicted", "checks": [probe("unknown")] * 25 + [probe()]})
    ledger, report = feature_data(members)
    page = diagnostic_page(completion(requirement()), feature_report=report, feature_ledger=ledger, limit=1)
    assert page["total_issues"] == 27
    first = page["issues"][0]
    assert first["kind"] == "feature_member" and first["identifiers"]["member_id"] == "late"
    assert first["observations"][0]["observed"] == "void"
    assert first["observations"][0]["role"] == "profile_step_after[0]"
    assert first["observations_total"] == 26 and first["observations_omitted"] == 22
    assert first["observations_next_offset"] == 4
    assert page["bindings"]["feature"]["session_epoch"] == 42


def test_every_issue_and_observation_is_reachable_without_duplicates():
    members = [{"id": f"member-{index}", "status": "unknown", "checks": [probe("unknown", role=f"probe-{i}") for i in range(11)]}
               for index in range(19)]
    ledger, report = feature_data(members)
    kwargs = dict(feature_report=report, feature_ledger=ledger)
    ids, offset = [], 0
    while offset is not None:
        page = diagnostic_page(completion(requirement()), offset=offset, limit=7, **kwargs)
        ids.extend(tuple(row["identifiers"].items()) for row in page["issues"])
        offset = page["next_offset"]
    assert len(ids) == len(set(ids)) == 20
    roles, offset = [], 0
    while offset is not None:
        issue = diagnostic_page(completion(requirement()), limit=1, observations_offset=offset, observations_limit=3, **kwargs)["issues"][0]
        roles.extend(row["role"] for row in issue["observations"])
        offset = issue["observations_next_offset"]
    assert roles == [f"probe-{i}" for i in range(11)]


def test_expected_spec_and_source_come_from_current_readings_not_report_summary():
    ledger, report = feature_data()
    report["features"][0]["members"][0]["profile"] = [{"start_diameter": 999}]
    before = copy.deepcopy((ledger, report))
    issue = diagnostic_page(completion(requirement()), feature_report=report, feature_ledger=ledger)["issues"][0]
    assert issue["source"]["callout"] == "stepped bore"
    assert issue["expected"]["profile"][0]["start_diameter"] == 2
    assert issue["expected"]["entry"] == [20, 0, 0]
    assert "witnesses" not in issue["expected"] and issue["expected"]["declared_witnesses_total"] == 100
    assert (ledger, report) == before


def test_section_curve_join_and_material_metrics_retain_locations_tolerances_and_limits():
    ledger, report = section_data()
    material = {"status": "contradicted", "frame": "part", "regions": [{"id": "slot", "min": [0, 0, 0], "max": [1, 1, 1]}],
                "volume_tolerance_mm3": 1e-6, "removed_outside_mm3": 2, "added_outside_mm3": 3,
                "removed_outside_bounds_mm": {"min": [2, 3, 4], "max": [5, 6, 7]}, "policy_sha256": "d" * 64}
    page = diagnostic_page(completion(requirement("round", "section", "profile"), requirement("preserve", "material_preservation")),
                           section_report=report, section_ledger=ledger, material_report=material)
    rows = {row["kind"]: row for row in page["issues"]}
    primitive = rows["section_primitive"]
    assert primitive["expected"]["primitive"]["radius_mm"] == 2
    assert primitive["expected"]["plane"]["origin"] == [0, 0, 5]
    assert primitive["expected"]["tolerance"]["linear_mm"] == .01
    assert primitive["observations"][1]["observed"]["kind"] == "line"
    join = rows["section_tangency"]
    assert join["observations"][0]["endpoint_gap_mm"] == .2
    assert join["observations"][0]["tangent_angle_deg"] == 3
    assert rows["material"]["observations"][0]["removed_outside_mm3"] == 2
    assert "outside declared edit regions" in page["limits"]


def test_protected_point_has_distinct_baseline_and_candidate_observations():
    protected = [{"id": "wall", "status": "contradicted", "checks": [
        probe("sampled_consistent", role="protected_baseline", object="baseline", expected="material", observed="material"),
        probe(role="protected_current")]}]
    ledger, report = feature_data([{ "id": "first", "status": "sampled_consistent", "checks": []}], protected)
    page = diagnostic_page(completion(requirement("preserve-wall", "protected_point", "wall")), feature_report=report,
                           feature_ledger=ledger, requirement_id="preserve-wall")
    issue = next(row for row in page["issues"] if row["kind"] == "protected_point")
    assert issue["expected"]["point"] == [9, 0, 5]
    assert issue["observations"] == [dict(probe(role="protected_current"), reason="Point observation contradicts the recorded expectation")]


def test_requirement_filter_uses_all_bindings_even_when_link_preview_is_clipped():
    ledger, report = feature_data()
    entries = [requirement(f"req-{i}") for i in range(25)] + [requirement("other", "section", "elsewhere", "pending")]
    page = diagnostic_page(completion(*entries), feature_report=report, feature_ledger=ledger, requirement_id="req-24")
    assert {row["kind"] for row in page["issues"]} == {"feature_member", "requirement"}
    issue = page["issues"][0]
    assert len(issue["linked_requirements"]) == 16 and issue["linked_requirements_total"] == 25
    assert issue["linked_requirements_omitted"] == 9
    with pytest.raises(ValueError, match="Unknown"):
        diagnostic_page(completion(*entries), requirement_id="absent")


def test_filtered_consistent_family_does_not_inherit_an_unrelated_global_contradiction():
    ledger, report = feature_data()
    other = copy.deepcopy(ledger["features"][0])
    other["id"] = "good-family"
    ledger["features"].append(other)
    report["features"].append({"id": "good-family", "status": "sampled_consistent", "quantity": 1,
                               "members": [{"id": "first", "status": "sampled_consistent", "checks": []}]})
    page = diagnostic_page(completion(requirement(), requirement("good", "feature", "good-family")),
                           feature_report=report, feature_ledger=ledger, requirement_id="good")
    assert page["total_issues"] == 0 and page["issues"] == []


def test_requirement_references_are_reachable_through_observation_pages():
    row = requirement(status="pending")
    row["checks"] = [{"kind": "section", "id": f"section-{i}"} for i in range(64)]
    ids, offset = [], 0
    while offset is not None:
        issue = diagnostic_page(completion(row), requirement_id="bores", observations_offset=offset,
                                observations_limit=16)["issues"][0]
        ids.extend(item["id"] for item in issue["observations"])
        offset = issue["observations_next_offset"]
    assert len(ids) == len(set(ids)) == 64


def test_missing_reports_keep_expected_member_and_section_ids_with_stable_unknown_reasons():
    features, _ = feature_data()
    sections, _ = section_data()
    page = diagnostic_page(completion(requirement(), requirement("round", "section", "profile")),
                           feature_ledger=features, section_ledger=sections)
    rows = page["issues"]
    assert any(row["identifiers"].get("member_id") == "first" for row in rows)
    assert any(row["identifiers"].get("primitive_id") == "round" for row in rows)
    assert all(row["status"] == "unknown" for row in rows)
    assert any("feature report is unavailable" in row["reason"] for row in rows)
    assert any("section report is unavailable" in row["reason"] for row in rows)
    assert all(not row["observations"] for row in rows if row["kind"] != "requirement")


@pytest.mark.parametrize("name,field", [("feature_report", "features"), ("section_report", "sections")])
@pytest.mark.parametrize("status", ["unknown", "contradicted", "bad", True])
def test_negative_or_malformed_report_headline_cannot_disappear_without_leaf_rows(name, field, status):
    report = {"status": status, field: []}
    if name == "feature_report":
        report["protected_points"] = []
    page = diagnostic_page({"status": "inventory_missing", "entries": []}, **{name: report})
    assert page["total_issues"] == 2
    issue = next(row for row in page["issues"] if row["kind"] != "requirement")
    assert issue["status"] == ("contradicted" if status == "contradicted" else "unknown")


@pytest.mark.parametrize("name,field", [("feature_report", "features"), ("section_report", "sections")])
@pytest.mark.parametrize("rows", [None, {}, "malformed"])
def test_consistent_headline_cannot_hide_malformed_report_row_lists(name, field, rows):
    report = {"status": "sampled_consistent" if name == "feature_report" else "consistent", field: rows}
    page = diagnostic_page({"status": "reported_checked", "entries": []}, **{name: report})
    assert page["total_issues"] == 1 and page["issues"][0]["status"] == "unknown"
    assert "Malformed" in page["issues"][0]["reason"]


@pytest.mark.parametrize("status", ["unknown", "contradicted", "bad", True])
def test_global_negative_feature_headline_with_consistent_members_has_fallback(status):
    ledger, report = feature_data([{ "id": "first", "status": "sampled_consistent", "checks": []}])
    report["status"] = status
    page = diagnostic_page(completion(requirement()), feature_report=report, feature_ledger=ledger)
    assert page["total_issues"] == 1
    assert page["issues"][0]["kind"] == "feature"
    assert page["issues"][0]["identifiers"] == {"check": "feature_inventory"}


@pytest.mark.parametrize("status", ["unknown", "contradicted", "bad", True])
def test_global_negative_section_headline_with_consistent_details_has_fallback(status):
    ledger, report = section_data()
    report["status"] = status
    section = report["sections"][0]
    section["status"] = "consistent"
    for row in section["primitives"] + section["tangencies"]:
        row["status"] = "consistent"
    page = diagnostic_page(completion(requirement("round", "section", "profile")), section_report=report, section_ledger=ledger)
    assert page["total_issues"] == 1
    assert page["issues"][0]["kind"] == "section"
    assert page["issues"][0]["identifiers"] == {"check": "section_inventory"}


@pytest.mark.parametrize("fault", ["duplicate_member", "bad_member", "bad_status", "bad_point", "bad_check", "missing_checks", "bad_status_with_good_probe"])
def test_malformed_rows_remain_unknown_instead_of_claiming_geometry_contradiction(fault):
    ledger, report = feature_data()
    member = report["features"][0]["members"][0]
    if fault == "duplicate_member":
        report["features"][0]["members"].append(copy.deepcopy(member))
    elif fault == "bad_member":
        report["features"][0]["members"][0] = "bad"
    elif fault == "bad_status":
        member["status"] = []
        member["checks"] = []
    elif fault == "bad_status_with_good_probe":
        member["status"] = True
    elif fault == "bad_point":
        member.update(status="sampled_consistent", checks=[probe(point=[float("nan"), 0, 0])])
    elif fault == "bad_check":
        member.update(status="sampled_consistent", checks=[None])
    else:
        member.pop("checks")
        member["status"] = "sampled_consistent"
    page = diagnostic_page({"status": "inventory_missing", "entries": []}, feature_report=report, feature_ledger=ledger)
    first = next(row for row in page["issues"] if row["identifiers"].get("member_id") == "first")
    assert first["status"] == "unknown"
    json.dumps(page, allow_nan=False)


@pytest.mark.parametrize("parameter,value", [("offset", True), ("offset", -1), ("offset", .1), ("limit", False),
    ("limit", 0), ("limit", 33), ("observations_offset", True), ("observations_offset", -1),
    ("observations_limit", True), ("observations_limit", 0), ("observations_limit", 17),
    ("requirement_id", ""), ("requirement_id", 1), ("offset", 10 ** 400)])
def test_paging_parameters_reject_booleans_and_out_of_range_values(parameter, value):
    with pytest.raises(ValueError):
        diagnostic_page(completion(requirement()), **{parameter: value})


def test_bounded_strings_sources_and_expected_lists_have_explicit_omission_markers():
    ledger, report = feature_data()
    ledger["features"][0]["source"]["view"] = "v" * 800
    ledger["features"][0]["members"][0]["wall_directions"] = [[1, 0, 0]] * 20
    report["features"][0]["members"][0]["reason"] = "r" * 1500
    issue = diagnostic_page(completion(requirement()), feature_report=report, feature_ledger=ledger)["issues"][0]
    assert issue["source"]["view"].startswith("v" * 512) and "288 chars" in issue["source"]["view"]
    assert issue["reason"].startswith("r" * 1024) and "476 chars" in issue["reason"]
    assert issue["expected"]["wall_directions"][-1] == {"items_omitted": 4}


def test_unknown_keys_paths_and_report_expected_claims_are_not_copied():
    ledger, report = section_data()
    report["evidence_file"] = "/private/secret.json"
    report["sections"][0]["observed_curves"][0]["path"] = "/private/secret.json"
    report["sections"][0]["primitives"][0]["observed"] = {"kind": "line", "path": "/private/secret.json"}
    page = diagnostic_page(completion(requirement("round", "section", "profile")), section_report=report, section_ledger=ledger)
    assert "/private" not in json.dumps(page)


def test_empty_unbound_and_out_of_range_pages_have_explicit_scope_without_approval():
    empty = diagnostic_page({"status": "inventory_missing", "entries": []})
    assert empty["total_issues"] == 1 and empty["issues"][0]["status"] == "unknown" and empty["next_offset"] is None
    unbound = diagnostic_page(completion(requirement(kind=None, status="blocked")))
    assert unbound["total_issues"] == 1 and unbound["issues"][0]["status"] == "unknown"
    beyond = diagnostic_page(completion(requirement()), offset=100, observations_offset=100)
    assert beyond["issues"] == [] and beyond["next_offset"] is None
    assert empty["covers_current_readings_only"] is True and "passed" not in empty and "score" not in empty


def test_huge_malformed_numeric_fields_remain_serializable_and_unknown():
    ledger, report = feature_data()
    row = report["features"][0]["members"][0]
    row.update(status="sampled_consistent", checks=[probe(point=[10 ** 5000, 0, 0])])
    ledger["features"][0]["members"][0]["depth"] = 10 ** 5000
    page = diagnostic_page({"status": "reported_checked", "entries": []}, feature_report=report, feature_ledger=ledger)
    assert page["issues"][0]["status"] == "unknown"
    assert page["issues"][0]["expected"]["depth"] == "[nonfinite value omitted]"
    json.dumps(page, allow_nan=False)


def test_lost_requirement_inventory_preserves_known_ids_and_pending_status_is_not_promoted():
    page = diagnostic_page({"status": "inventory_unresolved", "entries": [], "unresolved": ["old-round"], "issue": "restore readings"})
    assert page["issues"][0]["identifiers"]["requirement_id"] == "old-round"
    row = requirement(status="pending")
    ledger, report = feature_data([{ "id": "first", "status": "sampled_consistent", "checks": []}])
    report["status"] = report["features"][0]["status"] = "sampled_consistent"
    page = diagnostic_page(completion(row), feature_report=report, feature_ledger=ledger)
    issue = next(issue for issue in page["issues"] if issue["kind"] == "requirement")
    assert issue["expected"]["requirement_status"] == "pending" and issue["status"] == "unknown"
