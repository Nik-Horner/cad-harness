"""Pure callout coverage feedback controls; no files, CAD or model draws."""
import copy
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from cadai.v10.repair_diagnostics import diagnostic_page


def reading(identity="offset", *, status="unknown", links=(), **changes):
    row = {"id": identity, "v": 2.5, "labels": "side opening offset",
           "source": {"sheet": 2, "view": "side", "callout": "2.5 offset"},
           "disposition": "geometric", "linked_requirements": list(links),
           "status": status, "reason": "Callout has no resolved requirement assignment"}
    row.update(changes)
    return row


def requirement(identity="opening", status="pending"):
    return {"id": identity, "status": status, "source": {"sheet": 2, "view": "side"},
            "requirement": "Build the located opening", "checks": []}


def completion(*rows, requirements=(), status="unknown", unresolved=None):
    unresolved = [row["id"] for row in rows if isinstance(row, dict) and row.get("status") == "unknown"] \
        if unresolved is None else unresolved
    return {"status": "reported_checked", "entries": list(requirements),
            "unresolved": ["dimension:" + identity for identity in unresolved if isinstance(identity, str)],
            "dimension_coverage": {"schema_version": 1, "status": status, "readings": list(rows),
                                   "unresolved": unresolved}}


def dimensions(page):
    return [row for row in page["issues"] if row["kind"] == "dimension"]


def test_unknown_unassigned_callout_retains_source_values_without_geometry_observations():
    current = completion(reading())
    before = copy.deepcopy(current)
    page = diagnostic_page(current)
    assert page["total_issues"] == 1 and page["counts"]["by_kind"] == {"dimension": 1}
    issue = page["issues"][0]
    assert issue["kind"] == "dimension" and issue["status"] == "unknown"
    assert issue["identifiers"] == {"dimension_id": "offset"}
    assert issue["source"] == {"sheet": 2, "view": "side", "callout": "2.5 offset"}
    assert issue["expected"] == {"v": 2.5, "labels": "side opening offset", "disposition": "geometric"}
    assert issue["reason"] == "Callout has no resolved requirement assignment"
    assert issue["observations"] == [] and issue["observations_total"] == 0
    assert issue["observations_omitted"] == 0 and issue["observations_next_offset"] is None
    assert issue["linked_requirements"] == [] and issue["linked_requirements_total"] == 0
    assert "typed quantities from current validated reports" in page["limits"]
    assert current == before


def test_legacy_completion_without_coverage_adds_no_dimension_issue():
    page = diagnostic_page({"status": "reported_checked", "entries": []})
    assert page["total_issues"] == 0 and page["issues"] == []


@pytest.mark.parametrize("disposition", ["geometric", "annotation"])
def test_consistent_callout_coverage_has_no_repair_issue_or_approval(disposition):
    page = diagnostic_page(completion(reading(status="consistent", disposition=disposition,
                                              links=["opening"] if disposition == "geometric" else []), status="consistent"))
    assert page["total_issues"] == 0 and page["issues"] == []
    assert "passed" not in page and "score" not in page


@pytest.mark.parametrize("status", ["pending", "built", "blocked", "stale", "unverified"])
def test_linked_unresolved_requirement_keeps_its_callout_in_filtered_feedback(status):
    current = completion(reading(links=["opening"], reason="Linked requirement remains " + status),
                         requirements=[requirement(status=status)])
    page = diagnostic_page(current, requirement_id="opening")
    issue = dimensions(page)[0]
    assert issue["linked_requirements"] == ["opening"]
    assert issue["reason"] == "Linked requirement remains " + status
    assert issue["status"] == "unknown" and issue["observations"] == []
    assert not any(row["identifiers"].get("requirement_id") == "dimension:offset" for row in page["issues"])


def test_unassigned_reading_is_unfiltered_only_and_unrelated_reading_does_not_leak():
    current = completion(reading("assigned", links=["opening"]), reading("other", links=["other-opening"]),
                         reading("unassigned"), requirements=[requirement(), requirement("other-opening")])
    own = diagnostic_page(current, requirement_id="opening")
    assert [row["identifiers"]["dimension_id"] for row in dimensions(own)] == ["assigned"]
    other = diagnostic_page(current, requirement_id="other-opening")
    assert [row["identifiers"]["dimension_id"] for row in dimensions(other)] == ["other"]
    assert {row["identifiers"]["dimension_id"] for row in dimensions(diagnostic_page(current))} == {
        "assigned", "other", "unassigned"}


def test_more_than_sixteen_readings_are_retrievable_without_duplicate_synthetic_requirements():
    current = completion(*(reading(f"callout-{index}", v=index + .25) for index in range(25)))
    ids, values, offset = [], [], 0
    while offset is not None:
        page = diagnostic_page(current, offset=offset, limit=7)
        assert page["total_issues"] == 25
        assert all(row["kind"] == "dimension" for row in page["issues"])
        ids.extend(row["identifiers"]["dimension_id"] for row in page["issues"])
        values.extend(row["expected"]["v"] for row in page["issues"])
        offset = page["next_offset"]
    assert ids == [f"callout-{index}" for index in range(25)] and len(ids) == len(set(ids))
    assert values == [index + .25 for index in range(25)]


def test_requirement_filter_uses_full_link_set_before_bounded_preview():
    ids = [f"requirement-{index}" for index in range(25)]
    current = completion(reading(links=ids), requirements=[requirement(identity) for identity in ids])
    issue = dimensions(diagnostic_page(current, requirement_id=ids[-1]))[0]
    assert issue["linked_requirements"] == ids[:16]
    assert issue["linked_requirements_total"] == 25 and issue["linked_requirements_omitted"] == 9


def test_existing_geometry_contradiction_still_precedes_unknown_callout_coverage():
    report = {"status": "contradicted", "features": [{"id": "family", "status": "contradicted", "members": [
        {"id": "member", "status": "contradicted", "reason": "Required wall is missing", "checks": [
            {"role": "wall", "object": "candidate", "point": [1, 2, 3], "expected": "material",
             "observed": "void", "status": "contradicted"}]}]}], "protected_points": []}
    page = diagnostic_page(completion(reading()), feature_report=report, limit=1)
    assert page["issues"][0]["kind"] == "feature_member" and page["issues"][0]["status"] == "contradicted"
    assert page["next_offset"] == 1 and page["counts"] == {
        "contradicted": 1, "unknown": 1, "by_kind": {"dimension": 1, "feature_member": 1}}


@pytest.mark.parametrize("coverage", [None, True, [], "bad", {},
    {"schema_version": True, "status": "consistent", "readings": [], "unresolved": []},
    {"schema_version": 2, "status": "consistent", "readings": [], "unresolved": []},
    {"schema_version": 1, "status": [], "readings": [], "unresolved": []},
    {"schema_version": 1, "status": "consistent", "readings": {}, "unresolved": []},
    {"schema_version": 1, "status": "consistent", "readings": [], "unresolved": None},
    {"schema_version": 1, "status": "consistent", "readings": [], "unresolved": [None]}])
def test_malformed_coverage_cannot_disappear_behind_positive_completion(coverage):
    current = {"status": "reported_checked", "entries": [], "dimension_coverage": coverage}
    page = diagnostic_page(current)
    assert len(dimensions(page)) == 1
    assert dimensions(page)[0]["identifiers"] == {"check": "dimension_coverage"}
    assert dimensions(page)[0]["status"] == "unknown" and dimensions(page)[0]["observations"] == []
    assert "Malformed" in dimensions(page)[0]["reason"]
    json.dumps(page, allow_nan=False)


@pytest.mark.parametrize("raw", [None, "bad", {}, reading(" spaced ", status="consistent"),
    reading(status="consistent", v=True), reading(status="consistent", v=float("nan")),
    reading(status="consistent", v=10 ** 400), reading(status="consistent", labels={}),
    reading(status=[]), reading(status=True), reading(status="consistent", linked_requirements=None),
    reading(status="consistent", linked_requirements=[{}]), reading(status="consistent", linked_requirements=[""]),
    reading(status="consistent", linked_requirements=["same", "same"]),
    reading(status="consistent", disposition="bad"), reading(status="consistent", source="bad"),
    reading(status="consistent", source={"sheet": True, "view": "side", "callout": "offset"}),
    reading(status="consistent", source={"sheet": 2, "view": "", "callout": "offset"}),
    reading(status="consistent", reason=True), reading(status="consistent", linked_requirements=[])])
def test_malformed_reading_cannot_disappear_behind_consistent_coverage(raw):
    page = diagnostic_page(completion(raw, status="consistent", unresolved=[]))
    assert len(dimensions(page)) == 1
    issue = dimensions(page)[0]
    assert issue["status"] == "unknown" and issue["observations"] == []
    assert "Malformed" in issue["reason"]
    json.dumps(page, allow_nan=False)


def test_duplicate_reading_identity_remains_unknown():
    page = diagnostic_page(completion(reading(status="consistent"), reading(status="consistent"),
                                     status="consistent", unresolved=[]))
    assert len(dimensions(page)) == 1
    assert dimensions(page)[0]["reason"] == "Duplicate dimension id"


def test_unknown_coverage_headline_cannot_disappear_with_consistent_rows():
    current = completion(reading(status="consistent", links=["opening"]), requirements=[requirement()], unresolved=[])
    issue = dimensions(diagnostic_page(current, requirement_id="opening"))[0]
    assert issue["identifiers"] == {"check": "dimension_coverage"} and issue["status"] == "unknown"
    assert issue["observations"] == []


@pytest.mark.parametrize("origin", ["coverage", "completion"])
def test_unresolved_identity_overrides_consistent_row_without_synthetic_requirement_duplicate(origin):
    current = completion(reading(status="consistent", links=["opening"]), status="consistent", unresolved=[])
    if origin == "coverage":
        current["dimension_coverage"]["unresolved"] = ["offset"]
    else:
        current["unresolved"] = ["dimension:offset"]
    page = diagnostic_page(current)
    assert page["total_issues"] == 1 and page["issues"][0]["kind"] == "dimension"
    assert page["issues"][0]["status"] == "unknown"
    assert page["issues"][0]["reason"] == "Callout coverage marks this reading unresolved"


def test_missing_matching_reading_keeps_existing_unresolved_requirement_fallback():
    current = completion(status="unknown", unresolved=["missing"])
    page = diagnostic_page(current)
    assert any(row["kind"] == "requirement" and row["identifiers"] == {"requirement_id": "dimension:missing"}
               for row in page["issues"])
    assert dimensions(page)[0]["identifiers"] == {"check": "dimension_coverage"}


def test_anonymous_reading_identity_and_optional_source_are_preserved():
    identity = "reading:" + "a" * 64
    row = reading(identity)
    row.pop("source")
    page = diagnostic_page(completion(row))
    assert page["total_issues"] == 1 and dimensions(page)[0]["identifiers"] == {"dimension_id": identity}
    assert dimensions(page)[0]["source"] == {}


def test_real_coverage_schema_keeps_stale_owner_reason_and_source_expectation():
    from cadai.v10.dimension_coverage import coverage
    source = {"id": "offset", "v": 2.5, "labels": "side opening offset",
              "source": {"sheet": 2, "view": "side", "callout": "2.5 offset"}}
    owner = dict(requirement(status="stale"), dimension_ids=["offset"], verification={"status": "unknown"})
    mapped = coverage([source], [owner])
    current = {"status": "unresolved", "entries": [owner], "unresolved": ["opening", "dimension:offset"],
               "dimension_coverage": mapped}
    issue = dimensions(diagnostic_page(current, requirement_id="opening"))[0]
    assert issue["source"] == source["source"]
    assert issue["expected"] == {"v": 2.5, "labels": "side opening offset", "disposition": "geometric"}
    assert issue["reason"] == "Linked requirement owners lack consistent current checks: opening"
    assert issue["linked_requirements"] == ["opening"] and issue["observations"] == []


def test_real_invalid_coverage_keeps_concrete_top_level_reason():
    from cadai.v10.dimension_coverage import coverage
    mapped = coverage([{"v": True}], [])
    current = {"status": "reported_checked", "entries": [], "dimension_coverage": mapped}
    issue = dimensions(diagnostic_page(current))[0]
    assert issue["identifiers"] == {"check": "dimension_coverage"}
    assert "Invalid dimension readings" in issue["reason"] and "finite numeric" in issue["reason"]
    assert issue["observations"] == []


def test_callout_rows_do_not_invent_supplied_geometry_observations_and_bound_text():
    row = reading(labels="x" * 5000, observed={"point": [1, 2, 3], "observed": "material"},
                  observations=[{"status": "sampled_consistent"}])
    issue = dimensions(diagnostic_page(completion(row)))[0]
    assert "truncated" in issue["expected"]["labels"] and len(issue["expected"]["labels"]) < 1100
    assert "observed" not in issue["expected"] and issue["observations"] == []
