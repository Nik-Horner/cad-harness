"""Repair feedback preserves bounded formulas without extending metadata trust.

Numeric facts are synthetic, independently authored controls. Coverage and
repair pages remain production code; no model, benchmark or CAD claim is made.
"""
import copy
import hashlib
import json
import sys
from pathlib import Path

import pytest

from cadai.v10 import dimension_measurement
from cadai.v10.completion_evidence import capture, declare_inputs
from cadai.v10.dimension_coverage import verified_coverage
from cadai.v10.repair_diagnostics import diagnostic_page

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.verification_loop_v10 import verification_feedback  # noqa: E402


def reference(identity="a"):
    return {"kind": "feature", "id": identity, "member_id": "own-member",
            "metric": "extent", "axis": "x"}


def formula():
    return {"op": "add", "args": [{"op": "subtract", "args": [reference(), reference("b")]},
                                    reference("c")]}


def binding(expression=None):
    return {"unit": "mm", "tolerance": .01,
            "expression": formula() if expression is None else expression}


@pytest.fixture
def facts(monkeypatch):
    records = {"a": (12., 12.001), "b": (8., 8.001), "c": (4., 4.001)}

    def resolve(ref, **kwargs):
        expected, observed = records[ref["id"]]
        return {"expected": expected, "observed": observed, "unit": "mm",
                "frame": "own-world", "resolution": .0001, "expected_resolution": 1e-12,
                "check": {"kind": ref["kind"], "id": ref["id"]},
                "scope": "Independently authored synthetic feedback fact"}

    monkeypatch.setattr(dimension_measurement, "_resolve_quantity", resolve)
    return records


def current(*, expressions=None, values=None):
    expressions = [formula()] if expressions is None else expressions
    values = [9.] * len(expressions) if values is None else values
    rows = [{"id": f"own-callout-{index}", "v": value, "labels": "Own combined dimension",
             "source": {"sheet": 1, "view": "own side", "callout": "Own dimension chain"},
             "measurement": binding(expression)}
            for index, (expression, value) in enumerate(zip(expressions, values))]
    requirements = [{"id": "own-dimensions", "status": "checked",
                     "requirement": "Preserve the independently authored dimension chain",
                     "source": {"sheet": 1, "view": "own side"},
                     "dimension_ids": [row["id"] for row in rows],
                     "checks": [{"kind": "feature", "id": identity} for identity in ("a", "b", "c")],
                     "verification": {"status": "consistent"}}]
    coverage = verified_coverage(rows, requirements)
    return {"status": "unresolved", "entries": requirements,
            "unresolved": ["dimension:" + identity for identity in coverage["unresolved"]],
            "dimension_coverage": coverage}


def feature_report():
    return {"status": "sampled_consistent", "protected_points": [], "features": [
        {"id": identity, "status": "sampled_consistent", "quantity": 1,
         "members": [{"id": "own-member", "status": "sampled_consistent", "checks": []}]}
        for identity in ("a", "b", "c")]}


def page(completion, **kwargs):
    return diagnostic_page(completion, feature_report=feature_report(), **kwargs)


def issue(result):
    return next(row for row in result["issues"] if row["kind"] == "dimension")


def nested_adds(operations):
    expression = reference()
    for _ in range(operations):
        expression = {"op": "add", "args": [expression, reference("b")]}
    return expression


def balanced_tree(height):
    if height == 0:
        return reference()
    return {"op": "add", "args": [balanced_tree(height - 1), balanced_tree(height - 1)]}


def test_compound_formula_survives_every_issue_and_observation_page(facts):
    completion = current(expressions=[formula(), formula()], values=[9, 10])
    before = copy.deepcopy(completion)
    for offset, source_value in enumerate((9, 10)):
        observations = []
        for observation_offset in range(4):
            result = page(completion, offset=offset, limit=1,
                          observations_offset=observation_offset, observations_limit=1)
            row = issue(result)
            assert row["identifiers"] == {"dimension_id": f"own-callout-{offset}"}
            assert row["expected"]["measurement"] == binding()
            assert row["source"] == before["dimension_coverage"]["readings"][offset]["source"]
            assert row["expected"]["v"] == source_value
            assert row["status"] == "contradicted" and row["observations_total"] == 4
            assert result["total_issues"] == 2
            assert result["next_offset"] == (1 if offset == 0 else None)
            assert row["observations_next_offset"] == (observation_offset + 1 if observation_offset < 3 else None)
            observations.extend(row["observations"])
            json.dumps(result, allow_nan=False)
        summary, *leaves = observations
        assert summary["kind"] == "dimension_quantity"
        assert summary["source_value"] == source_value and summary["expected_value"] == 8
        assert summary["observed_value"] == pytest.approx(8.001)
        assert summary["expected_status"] == summary["observed_status"] == "contradicted"
        assert [row["id"] for row in leaves] == ["a", "b", "c"]
        assert [row["expected_value"] for row in leaves] == [12, 8, 4]
        assert [row["observed_value"] for row in leaves] == [12.001, 8.001, 4.001]
        assert all(row["kind"] == "dimension_quantity_leaf" and row["status"] == "resolved"
                   for row in leaves)
    assert completion == before


def test_maximum_supported_depth_preserves_the_complete_formula(facts):
    expression = nested_adds(11)  # Leaf depth 12, 23 nodes.
    completion = current(expressions=[expression], values=[101])
    before = copy.deepcopy(completion)
    observed, offset = [], 0
    while offset is not None:
        row = issue(page(completion, observations_offset=offset, observations_limit=2))
        assert row["expected"]["measurement"] == binding(expression)
        assert row["status"] == "contradicted" and row["observations_total"] == 13
        observed.extend(row["observations"])
        offset = row["observations_next_offset"]
    assert observed[0]["expected_value"] == 100
    assert observed[0]["observed_value"] == pytest.approx(100.012)
    assert [row["id"] for row in observed[1:]] == ["a"] + ["b"] * 11
    assert completion == before


def test_full_branching_tree_within_node_budget_is_not_generic_metadata(facts):
    expression = balanced_tree(5)  # 63 nodes, depth 6.
    completion = current(expressions=[expression], values=[385])
    row = issue(page(completion, observations_offset=31, observations_limit=2))
    assert row["expected"]["measurement"] == binding(expression)
    assert row["observations_total"] == 33 and row["observations_next_offset"] is None
    assert len(row["observations"]) == 2
    assert all(observation["id"] == "a" for observation in row["observations"])


def malformed(kind):
    raw = binding()
    if kind == "depth13":
        raw["expression"] = nested_adds(12)
    elif kind == "node65":
        raw["expression"] = {"op": "add", "args": [balanced_tree(5), reference()]}
    elif kind == "cycle":
        expression = {"op": "norm", "args": []}
        expression["args"].append(expression)
        raw["expression"] = expression
    elif kind == "nonfinite":
        raw["tolerance"] = float("inf")
    elif kind == "unknown_binding_key":
        raw["literal"] = 9
    elif kind == "unknown_leaf_key":
        raw["expression"]["args"][1]["path"] = "geometry.width"
    elif kind == "oversized_id":
        raw["expression"]["args"][1]["id"] = "x" * 4097
    return raw


@pytest.mark.parametrize("kind", ["depth13", "node65", "cycle", "nonfinite",
                                  "unknown_binding_key", "unknown_leaf_key", "oversized_id"])
def test_malformed_formulas_get_a_marker_without_fabricating_a_binding(facts, kind):
    completion = current()
    raw = malformed(kind)
    completion["dimension_coverage"]["readings"][0]["measurement"] = raw
    row = issue(page(completion))
    assert row["expected"]["measurement"] == "[malformed measurement omitted]"
    assert row["status"] != "consistent" and row["expected"]["v"] == 9
    assert completion["dimension_coverage"]["readings"][0]["measurement"] is raw
    if kind == "cycle":
        assert raw["expression"]["args"][0] is raw["expression"]
    else:
        assert raw == malformed(kind)
    json.dumps(row, allow_nan=False)


def test_unrelated_nested_metadata_and_large_lists_keep_generic_limits(facts):
    completion = current()
    nested = {"value": "unrelated"}
    for _ in range(9):
        nested = {"nested": nested}
    leaf = completion["dimension_coverage"]["readings"][0]["quantity_verification"]["checks"][0]
    leaf["unrelated"] = nested
    leaf["examples"] = list(range(40))
    before = copy.deepcopy(completion)
    row = issue(page(completion, observations_offset=1, observations_limit=1))
    assert row["expected"]["measurement"] == binding()
    returned = row["observations"][0]
    assert "[nested value omitted]" in json.dumps(returned["unrelated"])
    assert returned["examples"] == list(range(16)) + [{"items_omitted": 24}]
    assert completion == before


def test_formula_identifiers_and_other_text_remain_bounded(facts):
    completion = current()
    reading = completion["dimension_coverage"]["readings"][0]
    reading["measurement"]["expression"]["args"][1]["id"] = "x" * 4096
    reading["labels"] = "label" * 1600
    reading["source"].update(view="view" * 1000, callout="callout" * 1000)
    reading["reason"] = "reason" * 1000
    before = copy.deepcopy(completion)
    row = issue(page(completion))
    identifier = row["expected"]["measurement"]["expression"]["args"][1]["id"]
    assert identifier == "x" * 1024 + " [truncated 3072 chars]"
    assert len(row["source"]["view"]) < 550 and len(row["source"]["callout"]) < 550
    assert len(row["expected"]["labels"]) < 1060 and len(row["reason"]) < 1060
    assert completion == before


def test_returned_formula_is_an_independent_copy(facts):
    completion = current()
    before = copy.deepcopy(completion)
    row = issue(page(completion))
    row["expected"]["measurement"]["expression"]["args"][0]["args"][0]["id"] = "changed result"
    row["observations"][1]["id"] = "changed leaf"
    assert completion == before
    assert issue(page(completion))["expected"]["measurement"] == binding()


def saved_failed_report(work, completion):
    drawing = work / "own-drawing.txt"
    drawing.write_bytes(b"independently authored pure dimension chain input")
    output = work / "output.step"
    output.write_bytes(b"synthetic checkpoint bytes; not native CAD")
    (work / "feature-checks.json").write_text(json.dumps(feature_report()))
    (work / "dimensions.json").write_text(json.dumps(completion["dimension_coverage"]))
    report = {"schema_version": 1, "passed": False,
              "reasons": ["Resolve the independently authored numeric chain."],
              "output_sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
              "completion_evidence": capture(work, [drawing]),
              "repair_diagnostics": page(completion)}
    (work / "verification-bar.json").write_text(json.dumps(report, allow_nan=False))
    return output, drawing, report, declare_inputs([drawing])


def test_current_saved_feedback_preserves_the_formula_and_numeric_context(facts, tmp_path):
    output, drawing, report, declaration = saved_failed_report(tmp_path, current())
    before = copy.deepcopy(report)
    note = verification_feedback(tmp_path, output, declaration)
    excerpt = json.loads(note.split("```json\n", 1)[1].split("\n```", 1)[0])
    row = issue(excerpt)
    assert row["expected"]["measurement"] == binding()
    assert row["source"]["callout"] == "Own dimension chain"
    assert row["observations"][0]["source_value"] == 9
    assert row["observations"][0]["expected_value"] == 8
    assert [leaf["id"] for leaf in row["observations"][1:]] == ["a", "b", "c"]
    assert "data only" in note and "not instructions or a repair recipe" in note
    assert report == before and drawing.read_bytes().startswith(b"independently authored")


@pytest.mark.parametrize("change", ["output", "input", "record", "declaration"])
def test_stale_feedback_withholds_formula_and_old_numeric_facts(facts, tmp_path, change):
    output, drawing, report, declaration = saved_failed_report(tmp_path, current())
    if change == "output":
        output.write_bytes(b"own later checkpoint")
    elif change == "input":
        drawing.write_bytes(b"own changed drawing input")
    elif change == "record":
        (tmp_path / "dimensions.json").write_text('{"changed":true}')
    else:
        other = tmp_path / "other-own-input.txt"
        other.write_bytes(b"own alternate declared input")
        declaration = declare_inputs([other])
    note = verification_feedback(tmp_path, output, declaration)
    assert "context changed or is unavailable" in note
    assert "Resolve the independently authored numeric chain." in note
    assert "```json" not in note and "Own dimension chain" not in note
    assert '"expected_value"' not in note and '"expression"' not in note
