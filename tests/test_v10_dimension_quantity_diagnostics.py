"""Pure repair pages consume computed numeric coverage without granting approval.

Typed facts and evaluated owners are synthetic inputs here. The production
measurement and coverage functions produce each row before diagnostics reads
it; these controls establish feedback behavior, not CAD or report provenance.
"""
import copy
import json

import pytest

from cadai.v10 import dimension_measurement
from cadai.v10.dimension_coverage import verified_coverage
from cadai.v10.repair_diagnostics import diagnostic_page


def reference(identity="width"):
    return {"kind": "feature", "id": identity, "member_id": "own-member", "metric": "extent", "axis": "x"}


def reading(value=14, *, identity="width-callout", expression=None, tolerance=.01):
    return {"id": identity, "v": value, "labels": "Authored numeric callout",
            "source": {"sheet": 1, "view": "own side", "callout": f"Own {value} mm callout"},
            "measurement": {"unit": "mm", "tolerance": tolerance,
                            "expression": expression or reference()}}


def owner(*, identity="own-width", dimensions=None, checks=None, status="checked", verification="consistent"):
    return {"id": identity, "status": status, "requirement": "Preserve the own numeric callout",
            "source": {"sheet": 1, "view": "own side"},
            "dimension_ids": ["width-callout"] if dimensions is None else dimensions,
            "checks": [{"kind": "feature", "id": "width"}] if checks is None else checks,
            "verification": {"status": verification}}


@pytest.fixture
def facts(monkeypatch):
    records = {"width": {"expected": 12., "observed": 12.001},
               "other": {"expected": 8., "observed": 8.001},
               "third": {"expected": 4., "observed": 4.001},
               "fourth": {"expected": 6., "observed": 6.001}}

    def resolve(ref, **kwargs):
        raw = copy.deepcopy(records[ref["id"]])
        return {"unit": "mm", "frame": "own-world", "resolution": .0001, "expected_resolution": 1e-12,
                "check": {"kind": ref["kind"], "id": ref["id"]},
                "scope": "Own typed fact; synthetic feedback control", **raw}

    monkeypatch.setattr(dimension_measurement, "_resolve_quantity", resolve)
    return records


def current(rows=None, requirements=None):
    rows = [reading()] if rows is None else rows
    requirements = [owner()] if requirements is None else requirements
    coverage = verified_coverage(rows, requirements)
    return {"status": "unresolved" if coverage["unresolved"] else "reported_checked",
            "entries": requirements, "unresolved": ["dimension:" + identity for identity in coverage["unresolved"]],
            "dimension_coverage": coverage}


def report_for(requirements):
    identities = list(dict.fromkeys(check["id"] for row in requirements for check in row["checks"]
                                   if check["kind"] == "feature"))
    return {"status": "sampled_consistent", "protected_points": [], "features": [
        {"id": identity, "status": "sampled_consistent", "quantity": 1,
         "members": [{"id": "own-member", "status": "sampled_consistent", "checks": []}]}
        for identity in identities]}


def page(completion, **kwargs):
    return diagnostic_page(completion, feature_report=report_for(completion["entries"]), **kwargs)


def dimension_issue(result, identity="width-callout"):
    return next(row for row in result["issues"] if row["identifiers"].get("dimension_id") == identity)


def test_source_mismatch_reports_declared_and_observed_values_with_native_precision(facts):
    completion = current()
    before = copy.deepcopy(completion)
    result = page(completion)
    issue = dimension_issue(result)
    assert issue["status"] == "contradicted"
    assert issue["source"] == reading()["source"]
    assert issue["expected"] == {"v": 14., "labels": "Authored numeric callout", "disposition": "geometric",
                                  "measurement": reading()["measurement"]}
    summary, leaf = issue["observations"]
    assert summary["kind"] == "dimension_quantity" and summary["status"] == "contradicted"
    assert summary["source_value"] == 14 and summary["expected_value"] == 12
    assert summary["observed_value"] == 12.001 and summary["tolerance"] == .01
    assert summary["unit"] == "mm" and summary["native_resolution"] >= .0001
    assert summary["expected_error"] == 2 and summary["observed_error"] == pytest.approx(1.999)
    assert summary["expected_status"] == summary["observed_status"] == "contradicted"
    assert leaf["kind"] == "dimension_quantity_leaf" and leaf["status"] == "resolved"
    assert leaf["check"] == {"kind": "feature", "id": "width"}
    assert leaf["expected_value"] == 12 and leaf["observed_value"] == 12.001
    assert leaf["native_resolution"] == .0001 and leaf["expected_resolution"] == 1e-12
    assert "passed" not in result and "score" not in result and completion == before
    json.dumps(result, allow_nan=False)


def test_computed_expression_summary_and_every_leaf_are_retrievable_by_observation_pages(facts):
    expression = {"op": "add", "args": [
        {"op": "add", "args": [reference(), reference("other")]},
        {"op": "add", "args": [reference("third"), reference("fourth")]}]}
    requirements = [owner(checks=[{"kind": "feature", "id": identity} for identity in facts])]
    completion = current([reading(34, expression=expression)], requirements)
    offset, observations = 0, []
    while offset is not None:
        issue = dimension_issue(page(completion, observations_offset=offset, observations_limit=1))
        assert issue["observations_total"] == 5
        observations.extend(issue["observations"])
        offset = issue["observations_next_offset"]
    assert len(observations) == 5 and observations[0]["kind"] == "dimension_quantity"
    assert observations[0]["expected_value"] == 30 and observations[0]["observed_value"] == pytest.approx(30.004)
    assert [row["id"] for row in observations[1:]] == list(facts)
    assert all(row["kind"] == "dimension_quantity_leaf" and row["status"] == "resolved"
               for row in observations[1:])


@pytest.mark.parametrize("status", ["pending", "built", "blocked", "stale", "unverified"])
def test_unknown_owner_withholds_all_previously_available_numeric_observations(facts, status):
    completion = current(requirements=[owner(status=status)])
    quantity = completion["dimension_coverage"]["readings"][0]["quantity_verification"]
    assert quantity["status"] == "unknown" and quantity["checks"] == []
    assert "observed_value" not in quantity and "expected_value" not in quantity
    issue = dimension_issue(page(completion, requirement_id="own-width"))
    assert issue["status"] == "unknown" and issue["observations"] == []
    assert issue["expected"]["v"] == 14 and issue["expected"]["measurement"] == reading()["measurement"]


@pytest.mark.parametrize("status", ["unknown", "contradicted", "unbound"])
def test_owner_without_consistent_verification_withholds_numeric_facts(facts, status):
    completion = current(requirements=[owner(verification=status)])
    issue = dimension_issue(page(completion))
    assert issue["status"] == "unknown" and issue["observations_total"] == 0
    assert "observed_value" not in completion["dimension_coverage"]["readings"][0]["quantity_verification"]


def test_precision_unknown_keeps_available_numeric_facts_visible_without_positive_status(facts):
    facts["width"].update(expected=12, observed=12, resolution=.02)
    completion = current([reading(12)])
    issue = dimension_issue(page(completion))
    summary, leaf = issue["observations"]
    assert issue["status"] == summary["status"] == "unknown"
    assert summary["expected_value"] == summary["observed_value"] == summary["source_value"] == 12
    assert summary["native_resolution"] > summary["tolerance"]
    assert summary["observed_status"] == "unknown" and leaf["status"] == "resolved"
    assert summary["observed_error"] == 0 and issue["observations_total"] == 2


def test_wrong_units_keep_typed_leaf_context_without_inventing_result_value(facts):
    row = reading()
    row["measurement"]["unit"] = "deg"
    issue = dimension_issue(page(current([row])))
    assert issue["status"] == "unknown" and issue["observations_total"] == 1
    leaf = issue["observations"][0]
    assert leaf["kind"] == "dimension_quantity_leaf" and leaf["unit"] == "mm"
    assert leaf["observed_value"] == 12.001
    assert "declared unit" in issue["reason"]


def test_unowned_expression_leaf_gives_no_substitute_numeric_observation(facts):
    completion = current([reading(expression=reference("other"))])
    issue = dimension_issue(page(completion))
    assert issue["status"] == "unknown" and issue["observations"] == []
    assert "explicit allowed check" in issue["reason"]


def test_absent_binding_retains_known_source_value_and_requests_measurement(facts):
    row = reading()
    del row["measurement"]
    issue = dimension_issue(page(current([row])))
    assert issue["status"] == "unknown" and issue["observations"] == []
    assert issue["expected"]["v"] == 14 and "measurement" not in issue["expected"]
    assert "typed measurement binding" in issue["reason"]


def test_requirement_filter_keeps_only_its_linked_numeric_issue(facts):
    rows = [reading(), reading(10, identity="other-callout", expression=reference("other"))]
    requirements = [owner(), owner(identity="own-other", dimensions=["other-callout"],
                                   checks=[{"kind": "feature", "id": "other"}])]
    completion = current(rows, requirements)
    result = page(completion, requirement_id="own-other")
    assert len(result["issues"]) == 1
    issue = result["issues"][0]
    assert issue["identifiers"] == {"dimension_id": "other-callout"}
    assert issue["linked_requirements"] == ["own-other"]
    assert issue["observations"][0]["source_value"] == 10
    with pytest.raises(ValueError, match="Unknown requirement_id"):
        page(completion, requirement_id="absent")


def test_current_source_reading_recomputes_issue_instead_of_retaining_old_consistent_numbers(facts):
    positive = current([reading(12)])
    assert positive["dimension_coverage"]["status"] == "consistent"
    assert page(positive)["issues"] == []
    changed = current([reading(14)])
    issue = dimension_issue(page(changed))
    assert issue["status"] == "contradicted" and issue["observations"][0]["source_value"] == 14
    assert issue["observations"][0]["expected_value"] == 12
    assert positive["dimension_coverage"]["readings"][0]["quantity_verification"]["source_value"] == 12


def test_current_binding_change_recomputes_selected_values_instead_of_reusing_old_leaf(facts):
    requirements = [owner(checks=[{"kind": "feature", "id": "width"}, {"kind": "feature", "id": "other"}])]
    first = current([reading(12)], requirements)
    assert first["dimension_coverage"]["status"] == "consistent"
    changed = current([reading(12, expression=reference("other"))], requirements)
    issue = dimension_issue(page(changed))
    assert issue["status"] == "contradicted"
    assert issue["observations"][0]["expected_value"] == 8
    assert issue["observations"][1]["id"] == "other"


@pytest.mark.parametrize("damage", [
    {"schema_version": True}, {"status": "bad"}, {"unresolved": None}, {"readings": None},
])
def test_malformed_current_inventory_withholds_previously_computed_numeric_context(facts, damage):
    completion = current()
    completion["dimension_coverage"].update(damage)
    result = page(completion)
    issues = [row for row in result["issues"] if row["kind"] == "dimension"]
    assert issues and all(row["status"] == "unknown" and not row["observations"] for row in issues)
    assert all(row["observations_total"] == 0 for row in issues)
    json.dumps(result, allow_nan=False)


def test_negative_quantity_status_cannot_hide_behind_a_consistent_coverage_headline(facts):
    completion = current()
    completion["dimension_coverage"]["status"] = "consistent"
    issue = dimension_issue(page(completion))
    assert issue["status"] == "contradicted" and issue["observations"][0]["status"] == "contradicted"


def test_mismatched_quantity_and_reading_status_withholds_numeric_observation(facts):
    completion = current()
    completion["dimension_coverage"]["readings"][0]["status"] = "unknown"
    issue = dimension_issue(page(completion))
    assert issue["status"] == "unknown" and not issue["observations"]
