"""Native scheduling consumes current evidence, never approval or fixture scores."""
from copy import deepcopy
import json

import pytest

from cadai.v11.verification_workflow import provider_workflow, schedule, schedule_snapshot
from cadai.v11.tool_policy import offered_tools, permission


def snapshot():
    return dict(checkpoint=True, bank_current=True, needs_recovery=False,
        requirements={"body": {"id": "body", "status": "pending",
            "checks": [{"kind": "feature", "id": "bounds"}], "dimension_ids": ["width"]}},
        dimensions=[{"id": "width", "v": 20, "measurement": {"unit": "mm", "tolerance": .01,
            "expression": {"kind": "feature", "id": "bounds", "member_id": "box", "metric": "extent", "axis": "x"}}}],
        reports={"feature_report": {"features": [{"id": "bounds", "status": "sampled_consistent",
            "quantity": 1, "members": [{"id": "box", "status": "sampled_consistent"}]}]}},
        numerical={"readings": [{"id": "width", "status": "consistent",
            "quantity_verification": {"status": "consistent"}}]}, inventory_checks=[], unread_sheets=[])


@pytest.mark.parametrize("mode", ["gen", "edit"])
@pytest.mark.parametrize("gap", ["requirements", "owner", "checks", "measurement", "unread_sheet"])
def test_source_plan_precedes_construction_for_both_modes(mode, gap):
    state = snapshot()
    state["checkpoint"] = state["bank_current"] = False
    state["mode"] = mode
    if gap == "requirements":
        state["requirements"] = {}
    elif gap == "owner":
        state["requirements"]["body"]["dimension_ids"] = []
    elif gap == "checks":
        state["requirements"]["body"]["checks"] = []
    elif gap == "measurement":
        state["dimensions"][0].pop("measurement")
    else:
        state["unread_sheets"] = [2]
    before = deepcopy(state)
    workflow = schedule_snapshot(state)
    assert workflow["phase"] == "plan" and workflow["missing"]
    assert permission(workflow, "analyze") and permission(workflow, "load_input")
    assert permission(workflow, "see_drawing")
    assert not permission(workflow, "execute") and not permission(workflow, "bank_candidate")
    assert state == before


@pytest.mark.parametrize("count", [1, 81, 512])
def test_plan_covers_every_recorded_reading_without_task_specific_assumptions(count):
    state = snapshot()
    state["checkpoint"] = False
    state["requirements"]["body"]["dimension_ids"] = [f"width-{index}" for index in range(count)]
    state["dimensions"] = [dict(state["dimensions"][0], id=f"width-{index}") for index in range(count)]
    assert schedule_snapshot(state)["phase"] == "draft"
    state["dimensions"][-1].pop("measurement")
    assert schedule_snapshot(state)["missing"] == [f"measurement:width-{count - 1}"]


@pytest.mark.parametrize("kind", ["feature", "section", "protected_point", "material_preservation"])
@pytest.mark.parametrize("status", ["contradicted", "unknown", "missing"])
def test_entire_saved_inventory_drives_queue_even_without_requirement_reference(kind, status):
    state = snapshot()
    reference = {"kind": kind}
    if kind != "material_preservation":
        reference["id"] = "unlinked"
    state["inventory_checks"] = [reference]
    if status != "missing":
        if kind == "feature":
            state["reports"]["feature_report"]["features"].append({"id": "unlinked", "status": status,
                "members": [{"id": "unlinked-member", "status": status}]})
        elif kind == "section":
            state["reports"]["section_report"] = {"sections": [{"id": "unlinked", "status": status,
                "section_status": "resolved", "primitives": [{"id": "curve", "status": status}], "tangencies": []}]}
        elif kind == "protected_point":
            state["reports"]["feature_report"]["protected_points"] = [{"id": "unlinked", "status": status}]
        else:
            state["reports"]["material_report"] = {"status": status}
    before = deepcopy(state)
    workflow = schedule_snapshot(state)
    assert workflow["phase"] == ("repair" if status == "contradicted" else "diagnose")
    assert permission(workflow, "execute") is (status == "contradicted")
    identity = kind + (":unlinked" if kind != "material_preservation" else "")
    assert identity in workflow["contradicted" if status == "contradicted" else "unknown"]
    assert state == before


def test_snapshot_checks_are_evidence_only_and_reconciliation_is_explicit():
    state = snapshot()
    state["checks_by_requirement"] = {"body": {"status": "consistent"}}
    state["completion"] = {"passed": False, "reasons": ["Requirement is pending"]}
    before = deepcopy(state)
    workflow = schedule_snapshot(state)
    assert workflow["phase"] == "reconcile"
    assert permission(workflow, "reconcile_requirements") and permission(workflow, "completion_status")
    assert not permission(workflow, "execute")
    assert state == before and state["requirements"]["body"]["status"] == "pending"


def test_blocked_source_with_consistent_saved_checks_routes_diagnosis_before_reconciliation():
    state = snapshot()
    state["requirements"]["body"]["status"] = "blocked"
    state["source_ambiguities"] = ["body"]
    before = deepcopy(state)
    workflow = schedule_snapshot(state)
    assert workflow["phase"] == "diagnose"
    assert workflow["unknown"] == ["source_ambiguity:body"]
    assert permission(workflow, "see_drawing")
    assert not permission(workflow, "execute")
    assert state == before


def test_unknown_quantities_and_stale_inventory_never_grant_repair():
    state = snapshot()
    state["numerical"]["issue"] = "Recorded inventory changed"
    state["numerical"]["readings"][0].update(status="unknown", quantity_verification={"status": "unknown"})
    workflow = schedule_snapshot(state)
    assert workflow["phase"] == "diagnose" and workflow["unknown"]
    assert not permission(workflow, "execute")


def test_recovery_and_bank_identity_have_priority_over_stale_reports():
    state = snapshot()
    state["needs_recovery"] = True
    assert schedule_snapshot(state)["phase"] == "recover"
    state["needs_recovery"] = False
    state["bank_current"] = False
    assert schedule_snapshot(state)["phase"] == "bank_repair"


def receipt(tmp_path, workflow):
    event = {"schema_version": 1, "time_ns": 10, "request_id": 2, "tool": "analyze",
             "state": {"geometry_revision": 3, "banked_revision": 3, "reading_epoch": 1,
                       "features_sha256": "features", "sections_sha256": "sections",
                       "dims_sha256": "dims", "_requirements_sha256": "requirements"},
             "after": workflow, "offered_tools": offered_tools(workflow, ["analyze", "record_requirements", "execute"])}
    path = tmp_path / "verification-workflow.json"
    path.write_text(json.dumps(event))
    return path, event


def test_compact_projection_is_stable_for_unchanged_native_state_and_bound_to_full_queue(tmp_path):
    workflow = {"phase": "publish", "next_action": "Publish the missing source bindings",
                "missing": ["measurement:" + str(index) for index in range(81)]}
    path, event = receipt(tmp_path, workflow)
    first = provider_workflow(tmp_path)
    assert first["counts"]["missing"] == 81 and len(first["items"]["missing"]) == 8
    event.update(time_ns=20, request_id=3, tool="record_requirements")
    path.write_text(json.dumps(event))
    assert provider_workflow(tmp_path) == first
    event["after"]["missing"][-1] = "measurement:new-callout"
    path.write_text(json.dumps(event))
    second = provider_workflow(tmp_path)
    assert second["items"] == first["items"] and second["counts"] == first["counts"]
    assert second["identity"]["progress_sha256"] != first["identity"]["progress_sha256"]
    assert second["identity"]["source_sha256"] == first["identity"]["source_sha256"]
    event["state"]["dims_sha256"] = "changed-source"
    path.write_text(json.dumps(event))
    assert provider_workflow(tmp_path)["identity"]["source_sha256"] != first["identity"]["source_sha256"]


def test_projection_bounds_long_ids_without_waiving_full_native_item(tmp_path):
    identity = "source-reading:" + "x" * 300
    path, event = receipt(tmp_path, {"phase": "publish", "next_action": "Publish missing bindings", "missing": [identity]})
    projection = provider_workflow(tmp_path)
    assert len(projection["items"]["missing"][0]) == 160
    assert json.loads(path.read_text())["after"]["missing"] == [identity]


@pytest.mark.parametrize("phase", ["publish", "repair", "diagnose"])
def test_compact_projection_shares_eight_named_actions_and_preserves_named_source_ambiguity(tmp_path, phase):
    state = {"phase": phase, "next_action": "Resolve the current native queue",
             "missing": [f"missing-{index}" for index in range(20)],
             "contradicted": [f"failed-{index}" for index in range(20)],
             "unknown": [f"unknown-{index}" for index in range(20)],
             "source_ambiguities": ["blocked-source-1", "blocked-source-2"]}
    receipt(tmp_path, state)
    projection = provider_workflow(tmp_path)
    assert sum(len(values) for values in projection["items"].values()) == 8
    assert projection["items"]["source_ambiguities"] == ["blocked-source-1"]
    priority = {"publish": "missing", "repair": "contradicted", "diagnose": "unknown"}[phase]
    assert len(projection["items"][priority]) == 7
    assert projection["counts"] == {"missing": 20, "contradicted": 20, "unknown": 20, "source_ambiguities": 2}


@pytest.mark.parametrize("menu", [["execute"], ["render_view"], ["unknown_tool"], ["analyze", "analyze"], [{"name": "analyze"}]])
def test_provider_receipt_refuses_forbidden_or_malformed_menus(tmp_path, menu):
    path, event = receipt(tmp_path, {"phase": "publish", "next_action": "Publish source"})
    event["offered_tools"] = menu
    path.write_text(json.dumps(event))
    with pytest.raises(ValueError):
        provider_workflow(tmp_path)


def test_missing_or_substituted_native_receipt_is_not_acceptance(tmp_path):
    assert provider_workflow(tmp_path) is None
    path = tmp_path / "verification-workflow.json"
    path.symlink_to(tmp_path / "foreign")
    with pytest.raises(ValueError, match="symlink"):
        provider_workflow(tmp_path)
