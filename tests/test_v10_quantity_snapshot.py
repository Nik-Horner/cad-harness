"""Batch reuse controls on authored evidence, with no benchmark fixtures."""
import copy

import pytest

from cadai.v10 import dimension_quantities as quantities
from cadai.v10 import feature_witness, section_witness
from cadai.v10.dimension_coverage import verified_coverage
from cadai.v10.dimension_measurement import evaluate_measurement
from test_v10_dimension_quantities import feature_evidence, feature_ref, section_evidence, section_ref


def binding(reference, *, unit="mm", tolerance=.01):
    return {"expression": reference, "unit": unit, "tolerance": tolerance}


def inventory(size=32, repeats=8):
    facts = {"feature_ledger": {"schema_version": 1, "frame": "source-world", "protected_points": [], "features": []},
             "feature_report": {"frame": "source-world", "status": "sampled_consistent", "protected_points": [], "features": []},
             "section_ledger": {"schema_version": 1, "frame": "source-world", "sections": []},
             "section_report": {"frame": "source-world", "status": "consistent", "sections": []}}
    readings, owners = [], []
    for index in range(size):
        for kind in ("feature", "section"):
            plural = kind + "s"
            if kind == "feature":
                subtype = "material_span" if index % 2 else "envelope"
                own = feature_evidence(subtype)
                source = copy.deepcopy(own["feature_ledger"][plural][0])
                report = copy.deepcopy(own["feature_report"][plural][0])
                member = source["members"][0]
                detail = report["members"][0]["dimensional_check"]
                if subtype == "envelope":
                    for key in ("min", "max"):
                        member[key][0] += 100 * index
                        detail["expected"][key][0] += 100 * index
                        detail["observed"][key][0] += 100 * index
                    for row in detail["extremum_precision_checks"]:
                        if row["axis"] == "x":
                            row["expected_mm"] += 100 * index
                            row["observed_mm"] += 100 * index
                    reference, value = feature_ref(axis="x"), 20
                else:
                    member["origin"][0] += 100 * index
                    detail["expected"]["origin"][0] += 100 * index
                    reference, value = feature_ref("interval_length", subtype, index=0), 8
            else:
                subtype = "arc" if index % 2 else "line"
                own = section_evidence(subtype)
                source = copy.deepcopy(own["section_ledger"][plural][0])
                report = copy.deepcopy(own["section_report"][plural][0])
                source["plane"]["origin"][1] += 100 * index
                report["plane"] = copy.deepcopy(source["plane"])
                reference, value = section_ref("diameter" if subtype == "arc" else "length"), 4 if subtype == "arc" else 5
            identity = f"own-{kind}-{index}"
            source["id"] = report["id"] = reference["id"] = identity
            facts[kind + "_ledger"][plural].append(source)
            facts[kind + "_report"][plural].append(report)
            check = {"kind": kind, "id": identity}
            ids = [f"{identity}-reading-{repeat}" for repeat in range(repeats)]
            readings.extend({"id": rid, "v": value, "source": {"sheet": 1, "view": identity, "callout": "Own dimension"},
                             "measurement": binding(reference)} for rid in ids)
            owners.append({"id": identity, "dimension_ids": ids, "status": "checked", "checks": [check],
                           "verification": {"status": "consistent"}})
    return facts, readings, owners


def test_large_coverage_validates_each_inventory_once_and_resolves_each_unique_selector_once(monkeypatch):
    facts, readings, owners = inventory()
    calls = {}
    def count(module, name, key):
        original = getattr(module, name)
        def counted(*args, **kwargs):
            calls[key] = calls.get(key, 0) + 1
            return original(*args, **kwargs)
        monkeypatch.setattr(module, name, counted)
    for module, kind in ((feature_witness, "feature"), (section_witness, "section")):
        count(module, "validate_ledger", kind + "_validate")
        count(module, "report_covers_inventory", kind + "_coverage")
        count(quantities, "_" + kind + "_quantity", kind + "_quantity")
    before = copy.deepcopy((facts, readings, owners))
    report = verified_coverage(readings, owners, **facts)
    assert report["status"] == "consistent", report
    assert report["counts"]["total"] == 512
    assert calls == {"feature_validate": 1, "feature_coverage": 1, "feature_quantity": 32,
                     "section_validate": 1, "section_coverage": 1, "section_quantity": 32}
    assert (facts, readings, owners) == before
    assert all(row["quantity_verification"]["checks"] for row in report["readings"])


def test_large_coverage_keeps_the_entire_uncached_report_including_failure_diagnostics(monkeypatch):
    facts, readings, owners = inventory()
    readings[7]["v"] = 999
    owners[-1]["checks"] = []
    cached = verified_coverage(readings, owners, **facts)
    monkeypatch.setattr(quantities, "_QuantitySnapshot", lambda **current:
                        lambda reference: quantities.resolve_quantity(reference, **current))
    uncached = verified_coverage(readings, owners, **facts)
    assert cached == uncached
    assert cached["counts"]["contradicted"] == 1
    assert cached["counts"]["unknown"] == 8


@pytest.mark.parametrize("reference,facts", [
    *[(feature_ref(metric, axis=axis), feature_evidence()) for metric in ("extent", "minimum", "maximum") for axis in "xyz"],
    (feature_ref("position", point="max"), feature_evidence()),
    ({"kind": "feature", "id": "body-check", "metric": "member_count"}, feature_evidence()),
    *[(feature_ref(metric, "material_span", index=0), feature_evidence("material_span"))
      for metric in ("interval_length", "gap_length", "interval_start", "interval_end")],
    (feature_ref("position", "material_span", index=1, point="end"), feature_evidence("material_span")),
    *[(section_ref(metric), section_evidence("arc")) for metric in ("length", "radius", "diameter", "sweep")],
    (section_ref("vector"), section_evidence(reverse=True)),
    (section_ref("position", point="end"), section_evidence(reverse=True)),
    *[(section_ref("coordinate", point="center", axis=axis), section_evidence("arc", full_circle=True)) for axis in "xyz"],
])
def test_snapshot_quantities_match_uncached_source_and_precision_checks(reference, facts):
    before = copy.deepcopy(facts)
    expected = quantities.resolve_quantity(reference, **facts)
    snapshot = quantities._QuantitySnapshot(**facts)
    actual = snapshot(reference)
    assert actual == expected
    actual["check"]["id"] = "caller mutation"
    if isinstance(actual["observed"], list):
        actual["observed"][0] = 999
    assert snapshot(reference) == expected
    assert facts == before


def test_shared_leaf_never_bypasses_each_readings_owner_or_source_value():
    facts, readings, owners = inventory(size=1, repeats=3)
    readings[1]["v"] = 999
    owners[0]["dimension_ids"].remove(readings[2]["id"])
    owners.append({"id": "unrelated-owner", "dimension_ids": [readings[2]["id"]], "status": "checked",
                   "checks": [{"kind": "section", "id": "own-section-0"}], "verification": {"status": "consistent"}})
    report = verified_coverage(readings, owners, **facts)
    assert [row["status"] for row in report["readings"][:3]] == ["consistent", "contradicted", "unknown"]
    assert "allowed check" in report["readings"][2]["reason"]


@pytest.mark.parametrize("damage", ["inventory", "source", "status", "precision", "expected", "duplicate"])
@pytest.mark.parametrize("kind", ["feature", "section"])
def test_a_new_coverage_check_never_reuses_positive_facts_after_evidence_changes(kind, damage):
    facts, readings, owners = inventory(size=1)
    assert verified_coverage(readings, owners, **facts)["status"] == "consistent"
    rows = facts[kind + "_report"][kind + "s"]
    actual = rows[0]
    if damage == "inventory":
        rows.clear()
    elif damage == "source":
        actual["source"] = {**actual["source"], "callout": "Changed source"}
    elif damage == "status":
        actual["status"] = "unknown"
    elif damage == "duplicate":
        rows.append(copy.deepcopy(actual))
    elif kind == "feature":
        detail = actual["members"][0]["dimensional_check"]
        if damage == "expected":
            detail["expected"]["max"][0] += 1
        else:
            detail["extremum_precision_checks"][0]["native_resolution_mm"] = 1
    elif damage == "expected":
        actual["primitives"][0]["expected"]["end"][0] += 1
    else:
        actual["observed_curves"][0]["native_resolution_mm"] = 1
        actual["primitives"][0]["observed"] = copy.deepcopy(actual["observed_curves"][0])
    report = verified_coverage(readings, owners, **facts)
    affected = [row for row in report["readings"] if row["id"].startswith("own-" + kind)]
    assert all(row["status"] == "unknown" for row in affected), report
    assert all("observed_value" not in row["quantity_verification"] for row in affected)
    unaffected = [row for row in report["readings"] if not row["id"].startswith("own-" + kind)]
    assert all(row["status"] == "consistent" for row in unaffected)


def test_bad_inventory_is_checked_once_and_does_not_hide_another_kind(monkeypatch):
    facts, readings, owners = inventory(size=1, repeats=128)
    facts["feature_report"]["features"].clear()
    original = feature_witness.report_covers_inventory
    calls = []
    def covers(*args):
        calls.append(1)
        return original(*args)
    monkeypatch.setattr(feature_witness, "report_covers_inventory", covers)
    result = verified_coverage(readings, owners, **facts)
    assert len(calls) == 1
    assert result["counts"]["unknown"] == result["counts"]["consistent"] == 128


def test_snapshot_isolated_from_caller_mutation_but_next_snapshot_reads_new_facts():
    facts = section_evidence()
    facts["section_report"] = copy.deepcopy(facts["section_report"])
    reference = section_ref()
    snapshot = quantities._QuantitySnapshot(**facts)
    before = snapshot(reference)
    facts["section_report"]["sections"][0]["source"]["callout"] = "Changed source"
    assert snapshot(reference) == before
    with pytest.raises(ValueError, match="source-bound"):
        quantities._QuantitySnapshot(**facts)(reference)


def test_repeated_expression_leaves_still_emit_every_owned_check_and_propagate_precision():
    facts = section_evidence()
    reference = section_ref()
    expression = {"op": "add", "args": [reference, reference]}
    options = {"allowed_checks": [{"kind": "section", "id": "section-check"}], **facts}
    uncached = evaluate_measurement(binding(expression), 10, **options)
    cached = evaluate_measurement(binding(expression), 10, **options,
                                  _quantity_snapshot=quantities._QuantitySnapshot(**facts))
    assert cached == uncached and cached["status"] == "consistent"
    assert len(cached["checks"]) == 2 and cached["native_resolution"] >= .0004
