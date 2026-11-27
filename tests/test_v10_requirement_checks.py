"""Pure requirement references and constructed check reports; no CAD or model calls."""
import copy
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from cadai.v10.requirement_checks import normalize_checks, status_for_checks


def feature_report():
    return {"status": "sampled_consistent", "features": [{
        "id": "family", "quantity": 2, "status": "sampled_consistent", "members": [
            {"id": "first", "status": "sampled_consistent"},
            {"id": "second", "status": "sampled_consistent"}]}],
        "protected_points": [{"id": "protected", "status": "sampled_consistent"}]}


def section_report():
    return {"status": "consistent", "sections": [{
        "id": "profile", "status": "consistent", "section_status": "resolved",
        "primitives": [{"id": "line", "status": "consistent"},
                       {"id": "arc", "status": "consistent"}],
        "tangencies": [{"id": "join", "status": "consistent"}]}]}


def checked(kind, **reports):
    identity = {"feature": "family", "section": "profile", "protected_point": "protected"}
    reference = {"kind": kind, **({"id": identity[kind]} if kind in identity else {})}
    return status_for_checks([reference], **reports)


def test_canonical_bindings_are_order_independent_and_do_not_mutate_the_caller():
    references = [{"kind": "section", "id": " profile "},
                  {"kind": "material_preservation"},
                  {"kind": "feature", "id": "family"},
                  {"kind": "protected_point", "id": "protected"}]
    before = copy.deepcopy(references)
    canonical = normalize_checks(references)
    assert canonical == [{"kind": "feature", "id": "family"},
                         {"kind": "material_preservation"},
                         {"kind": "protected_point", "id": "protected"},
                         {"kind": "section", "id": "profile"}]
    assert canonical == normalize_checks(list(reversed(references)))
    assert canonical == normalize_checks(canonical)
    assert references == before


@pytest.mark.parametrize("value", [None, {}, "checked", (), [None], [[]],
    [{"kind": []}], [{"kind": "unknown", "id": "x"}], [{"kind": "feature"}],
    [{"kind": "feature", "id": ""}], [{"kind": "feature", "id": "  "}],
    [{"kind": "feature", "id": 1}], [{"kind": "feature", "id": True}],
    [{"kind": "feature", "id": "x" * 4097}],
    [{"kind": "feature", "id": "x", "evidence": "I checked it"}],
    [{"kind": "material_preservation", "id": "region"}],
    [{"kind": "section", "id": "x", "primitive_ids": []}],
    [{"kind": "feature", "id": "x"}] * 2,
    [{"kind": "feature", "id": "x"}, {"kind": "feature", "id": " x "}],
    [{"kind": "material_preservation"}] * 2])
def test_malformed_unknown_or_duplicate_bindings_fail_closed(value):
    with pytest.raises(ValueError):
        normalize_checks(value)
    result = status_for_checks(value)
    assert result["status"] == "unknown" and result["reason"]


def test_maximum_binding_count_and_distinct_namespaces():
    references = [{"kind": "feature", "id": str(i)} for i in range(64)]
    assert len(normalize_checks(references)) == 64
    with pytest.raises(ValueError, match="64"):
        normalize_checks(references + [{"kind": "feature", "id": "65"}])
    assert len(normalize_checks([{"kind": kind, "id": "same"}
                                 for kind in ("feature", "section", "protected_point")])) == 3


def test_empty_bindings_are_unbound_even_when_other_reports_pass():
    result = status_for_checks([], feature_report(), section_report(), {"status": "consistent"})
    assert result["status"] == "unbound" and result["checks"] == []


def test_all_supported_bound_checks_pass_with_independent_reports():
    references = [{"kind": "feature", "id": "family"}, {"kind": "section", "id": "profile"},
                  {"kind": "protected_point", "id": "protected"}, {"kind": "material_preservation"}]
    feature, section, material = feature_report(), section_report(), {"status": "consistent"}
    before = copy.deepcopy((references, feature, section, material))
    result = status_for_checks(references, feature, section, material)
    assert result["status"] == "consistent"
    assert len(result["checks"]) == 4
    assert all(item["status"] == "consistent" for item in result["checks"])
    assert (references, feature, section, material) == before
    assert "outside declared edit regions" in result["limits"]
    assert "not intended changes inside them" in result["limits"]


@pytest.mark.parametrize("kind", ["feature", "section", "protected_point", "material_preservation"])
def test_missing_reports_never_discharge_a_bound_requirement(kind):
    result = checked(kind)
    assert result["status"] == "unknown" and result["checks"][0]["reason"]


@pytest.mark.parametrize("kind,key", [("feature", "features"), ("section", "sections"),
                                     ("protected_point", "protected_points")])
@pytest.mark.parametrize("fault", ["missing", "empty", "wrong_type", "malformed_row", "missing_id",
                                  "empty_id", "untrimmed_id", "duplicate_id", "different_id"])
def test_missing_malformed_and_duplicate_report_rows_stay_unknown(kind, key, fault):
    report = section_report() if kind == "section" else feature_report()
    if fault == "missing":
        report.pop(key)
    elif fault == "empty":
        report[key] = []
    elif fault == "wrong_type":
        report[key] = {}
    elif fault == "malformed_row":
        report[key].append(None)
    elif fault == "missing_id":
        report[key][0].pop("id")
    elif fault == "empty_id":
        report[key][0]["id"] = " "
    elif fault == "untrimmed_id":
        report[key][0]["id"] = " " + report[key][0]["id"]
    elif fault == "duplicate_id":
        report[key].append(copy.deepcopy(report[key][0]))
    else:
        report[key][0]["id"] = "unrelated"
    reports = {"section_report" if kind == "section" else "feature_report": report}
    assert checked(kind, **reports)["status"] == "unknown"


@pytest.mark.parametrize("status", ["contradicted", "unknown"])
@pytest.mark.parametrize("location", ["family", "first", "second", "protected"])
def test_each_feature_family_member_and_protected_point_status_matters(status, location):
    report = feature_report()
    rows = {"family": report["features"][0], "first": report["features"][0]["members"][0],
            "second": report["features"][0]["members"][1], "protected": report["protected_points"][0]}
    rows[location]["status"] = status
    kind = "protected_point" if location == "protected" else "feature"
    assert checked(kind, feature_report=report)["status"] == status


@pytest.mark.parametrize("fault", ["missing", "empty", "wrong_type", "malformed", "missing_id", "duplicate",
                                  "missing_status", "quantity_wrong", "quantity_boolean"])
def test_incomplete_feature_members_cannot_claim_the_entire_family(fault):
    report = feature_report()
    family = report["features"][0]
    if fault == "missing":
        family.pop("members")
    elif fault == "empty":
        family["members"] = []
    elif fault == "wrong_type":
        family["members"] = {}
    elif fault == "malformed":
        family["members"].append("first")
    elif fault == "missing_id":
        family["members"][0].pop("id")
    elif fault == "duplicate":
        family["members"][1]["id"] = "first"
    elif fault == "missing_status":
        family["members"][0].pop("status")
    elif fault == "quantity_wrong":
        family["quantity"] = 3
    else:
        family["quantity"] = True
    assert checked("feature", feature_report=report)["status"] == "unknown"


@pytest.mark.parametrize("status", ["contradicted", "unknown"])
@pytest.mark.parametrize("location", ["section", "line", "arc", "join"])
def test_every_section_primitive_and_tangency_must_pass(status, location):
    report = section_report()
    section = report["sections"][0]
    rows = {"section": section, "line": section["primitives"][0],
            "arc": section["primitives"][1], "join": section["tangencies"][0]}
    rows[location]["status"] = status
    assert checked("section", section_report=report)["status"] == status


@pytest.mark.parametrize("section_status", [None, "unknown", "contradicted", True, "complete", []])
def test_unresolved_sections_stay_unknown_despite_positive_detail_rows(section_status):
    report = section_report()
    report["sections"][0]["section_status"] = section_status
    assert checked("section", section_report=report)["status"] == "unknown"


@pytest.mark.parametrize("key", ["primitives", "tangencies"])
@pytest.mark.parametrize("fault", ["missing", "wrong_type", "malformed", "missing_id", "duplicate", "missing_status"])
def test_partial_or_malformed_section_details_stay_unknown(key, fault):
    report = section_report()
    section = report["sections"][0]
    if fault == "missing":
        section.pop(key)
    elif fault == "wrong_type":
        section[key] = {}
    elif fault == "malformed":
        section[key].append(None)
    elif fault == "missing_id":
        section[key][0].pop("id")
    elif fault == "duplicate":
        section[key].append(copy.deepcopy(section[key][0]))
    else:
        section[key][0].pop("status")
    assert checked("section", section_report=report)["status"] == "unknown"


def test_section_needs_a_curve_but_may_have_no_declared_tangencies():
    report = section_report()
    report["sections"][0]["tangencies"] = []
    assert checked("section", section_report=report)["status"] == "consistent"
    report["sections"][0]["primitives"] = []
    assert checked("section", section_report=report)["status"] == "unknown"


@pytest.mark.parametrize("value", [None, True, 1, [], {}, "checked", "stale", "success", "", " consistent "])
@pytest.mark.parametrize("kind", ["feature", "section", "protected_point", "material_preservation"])
def test_malformed_or_unsupported_statuses_never_approve(value, kind):
    reports = {"feature_report": feature_report(), "section_report": section_report(),
               "material_report": {"status": "consistent"}}
    target = {"feature": reports["feature_report"]["features"][0],
              "section": reports["section_report"]["sections"][0],
              "protected_point": reports["feature_report"]["protected_points"][0],
              "material_preservation": reports["material_report"]}[kind]
    target["status"] = value
    assert checked(kind, **reports)["status"] == "unknown"


@pytest.mark.parametrize("status", ["consistent", "contradicted", "unknown"])
def test_material_preservation_has_its_own_bounded_scope(status):
    result = checked("material_preservation", material_report={"status": status})
    assert result["status"] == status
    assert result["checks"][0]["kind"] == "material_preservation"
    assert "not intended changes inside them" in result["limits"]


def test_evidence_prose_and_unrelated_positive_reports_do_not_supply_missing_checks():
    report = {"status": "consistent", "evidence": "All details were checked", "features": [],
              "sections": [], "protected_points": []}
    for kind in ("feature", "section", "protected_point"):
        assert checked(kind, feature_report=report, section_report=report)["status"] == "unknown"


def test_each_reference_is_resolved_independently_and_contradictions_take_precedence():
    references = [{"kind": "feature", "id": "family"}, {"kind": "section", "id": "profile"},
                  {"kind": "protected_point", "id": "protected"}]
    feature = feature_report()
    result = status_for_checks(references, feature_report=feature)
    assert result["status"] == "unknown"
    assert [row["status"] for row in result["checks"]] == ["consistent", "consistent", "unknown"]
    feature["features"][0]["members"][1]["status"] = "contradicted"
    result = status_for_checks(references, feature_report=feature)
    assert result["status"] == "contradicted"
    assert [row["status"] for row in result["checks"]] == ["contradicted", "consistent", "unknown"]


def test_unrelated_report_level_unknown_does_not_override_a_prevalidated_referenced_family():
    report = feature_report()
    report["status"] = "unknown"
    report["protected_points"][0]["status"] = "unknown"
    assert checked("feature", feature_report=report)["status"] == "consistent"
