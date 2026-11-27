"""Evidence-based scheduling rejects the observed endless refinement pattern."""
from copy import deepcopy
import hashlib
import json
from types import SimpleNamespace

import pytest

from cadai.v10.verification_workflow import schedule, decision, progress_context, REPAIRS, offered_tools, provider_workflow
from scripts import harness_v10


def inputs():
    return dict(checkpoint=True, bank_current=True,
        requirements={"body": {"id": "body", "checks": [{"kind": "feature", "id": "bounds"}],
                               "dimension_ids": ["width"]}},
        dimensions=[{"id": "width", "v": 20, "measurement": {"unit": "mm", "tolerance": .01,
            "expression": {"kind": "feature", "id": "bounds", "member_id": "box", "metric": "extent", "axis": "x"}}}],
        reports={"feature_report": {"features": [{"id": "bounds", "status": "sampled_consistent",
            "quantity": 1, "members": [{"id": "box", "status": "sampled_consistent"}]}]}},
        numerical={"readings": [{"id": "width", "status": "consistent",
                                 "quantity_verification": {"status": "consistent"}}]})


@pytest.mark.parametrize("missing", ["requirements", "checks", "owner", "measurement"])
def test_missing_publication_blocks_builds_surveys_and_unclassified_mutation_tools(missing):
    state = inputs()
    if missing == "requirements":
        state["requirements"] = {}
    elif missing == "checks":
        state["requirements"]["body"]["checks"] = []
    elif missing == "owner":
        state["requirements"]["body"]["dimension_ids"] = []
    else:
        state["dimensions"][0].pop("measurement")
    before = deepcopy(state)
    workflow = schedule(**state)
    assert workflow["phase"] == "publish"
    for name in (*REPAIRS, "see_drawing", "reset", "restore_snapshot", "load_part", "import_cad_file", "future_mutation_tool"):
        assert not decision(workflow, name)
    for name in ("analyze", "publish_verification", "record_requirements", "record_features", "completion_status"):
        assert decision(workflow, name)
    assert state == before, "Scheduling cannot publish or waive expectations"


@pytest.mark.parametrize("count", [1, 81, 512])
def test_every_recorded_geometric_reading_needs_a_plan_before_first_construction(count):
    state = inputs()
    state['checkpoint'] = state['bank_current'] = False
    state['requirements']['body']['dimension_ids'] = [f'width-{i}' for i in range(count)]
    state['dimensions'] = [dict(state['dimensions'][0], id=f'width-{i}') for i in range(count)]
    assert schedule(**state)['phase'] == 'draft'
    state['dimensions'][-1].pop('measurement')
    workflow = schedule(**state)
    assert workflow['phase'] == 'plan' and workflow['missing'] == [f'measurement:width-{count-1}']
    assert not decision(workflow, 'execute') and not decision(workflow, 'bank_candidate')
    assert decision(workflow, 'analyze') and decision(workflow, 'see_drawing')
    assert decision(workflow, 'load_input') and decision(workflow, 'publish_verification')


@pytest.mark.parametrize('gap', ['requirements', 'owner', 'checks'])
def test_source_plan_cannot_be_skipped_by_recording_values_alone(gap):
    state = inputs()
    state['checkpoint'] = False
    if gap == 'requirements':
        state['requirements'] = {}
    elif gap == 'owner':
        state['requirements']['body']['dimension_ids'] = []
    else:
        state['requirements']['body']['checks'] = []
    assert schedule(**state)['phase'] == 'plan'


@pytest.mark.parametrize('phase', ['plan', 'publish'])
def test_source_publication_menu_withholds_rendering_and_construction(phase):
    workflow = dict(schedule(**dict(inputs(), requirements={})), phase=phase)
    names = ['execute', 'render_view', 'analyze', 'publish_verification', 'record_dimensions', 'inspect_geometry']
    menu = offered_tools(workflow, names)
    assert 'execute' not in menu and 'render_view' not in menu
    assert {'analyze', 'publish_verification', 'record_dimensions', 'inspect_geometry'} <= set(menu)


def test_provider_menu_reads_native_receipt_and_rejects_missing_or_substituted_contract(tmp_path):
    assert provider_workflow(tmp_path) is None
    path = tmp_path / 'verification-workflow.json'
    event = {'schema_version': 1, 'after': {'phase': 'plan', 'next_action': 'Publish source plan', 'missing': ['requirements']},
             'offered_tools': ['analyze', 'record_requirements']}
    path.write_text(json.dumps(event))
    assert provider_workflow(tmp_path)['counts']['missing'] == 1
    event['offered_tools'] = ['execute', 'execute']
    path.write_text(json.dumps(event))
    with pytest.raises(ValueError):
        provider_workflow(tmp_path)
    event['offered_tools'] = [{'name': 'execute'}]
    path.write_text(json.dumps(event))
    with pytest.raises(ValueError):
        provider_workflow(tmp_path)
    path.write_text('[]')
    with pytest.raises(ValueError):
        provider_workflow(tmp_path)
    path.unlink()
    path.symlink_to(tmp_path / 'foreign')
    with pytest.raises(ValueError):
        provider_workflow(tmp_path)


@pytest.mark.parametrize("kind", ["feature", "quantity"])
def test_current_native_contradiction_allows_repair_but_requires_banking_next(kind):
    state = inputs()
    if kind == "feature":
        state["reports"]["feature_report"]["features"][0]["members"][0]["status"] = "contradicted"
    else:
        state["numerical"]["readings"][0].update(status="contradicted", quantity_verification={"status": "contradicted"})
    workflow = schedule(**state)
    assert workflow["phase"] == "repair" and workflow["contradicted"]
    assert decision(workflow, "execute") and decision(workflow, "inspect_geometry")
    state["bank_current"] = False
    workflow = schedule(**state)
    assert workflow["phase"] == "bank_repair"
    assert not decision(workflow, "execute") and decision(workflow, "bank_candidate")


@pytest.mark.parametrize("problem", ["missing_report", "unknown_quantity", "changed_inventory", "unbound_quantity"])
def test_unknowns_cannot_grant_repair_or_completion(problem):
    state = inputs()
    if problem == "missing_report":
        state["reports"] = {}
    elif problem == "changed_inventory":
        state["numerical"]["issue"] = "Recorded inventory changed"
    else:
        state["numerical"]["readings"][0].update(status="unknown", quantity_verification={"status": "unknown"})
    workflow = schedule(**state)
    assert workflow["phase"] == "diagnose"
    assert not decision(workflow, "execute") and decision(workflow, "inspect_geometry")


def test_consistent_checks_route_to_explicit_reconciliation_without_marking_checked():
    state = inputs()
    state["requirements"]["body"]["status"] = "pending"
    before = deepcopy(state)
    workflow = schedule(**state)
    assert workflow["phase"] == "reconcile"
    assert decision(workflow, "reconcile_requirements") and decision(workflow, "completion_status")
    assert decision(workflow, "render_view") and decision(workflow, "inspect_geometry")
    assert decision(workflow, "verify_features") and decision(workflow, "verify_banked_features")
    assert not decision(workflow, "execute") and not decision(workflow, "see_drawing")
    assert not decision(workflow, "bank_candidate") and not decision(workflow, "recover_candidate")
    assert state == before


def test_draft_and_native_recovery_have_distinct_workflows():
    state = inputs()
    assert schedule(**dict(state, checkpoint=False))["phase"] == "draft"
    workflow = schedule(**dict(state, needs_recovery=True))
    assert workflow["phase"] == "recover"
    assert decision(workflow, "recover_candidate") and not decision(workflow, "execute")


def test_dispatch_gate_stops_evasion_without_changing_checkpoint_or_passing_bar(tmp_path, monkeypatch):
    server = harness_v10.Server.__new__(harness_v10.Server)
    server.work = tmp_path
    server._workflow_status = lambda: schedule(**dict(inputs(), requirements={}))
    checkpoint = tmp_path / "output.step"
    checkpoint.write_bytes(b"own preserved checkpoint")
    bar = {"passed": False, "reasons": ["No source requirements"]}
    server._save_verification_bar(bar)
    calls = []
    monkeypatch.setattr(server, "call", lambda *args: calls.append(args) or {"ok": True})
    monkeypatch.setattr(harness_v10, "die_if_wedged", lambda *args: None)
    for index, name in enumerate(("execute", "execute_file", "see_drawing", "load_part", "restore_snapshot", "reset")):
        result = server.handle({"id": index, "method": "tools/call", "params": {"name": name, "arguments": {}}})
        assert result["isError"] and json.loads(result["content"][0]["text"])["workflow_blocked"]
    assert not calls
    assert checkpoint.read_bytes() == b"own preserved checkpoint"
    assert json.loads((tmp_path / "verification-bar.json").read_text()) == bar
    events = [json.loads(line) for line in (tmp_path / "verification-workflow.jsonl").read_text().splitlines()]
    assert len(events) == 6 and all(not event["dispatched"] for event in events)


def test_plan_failure_retains_completed_publication_and_never_auto_reconciles(tmp_path, monkeypatch):
    server = harness_v10.Server.__new__(harness_v10.Server)
    server.work = tmp_path
    calls = []
    original = server._call_ours

    def stage(name, args):
        if name == "publish_verification":
            return original(name, args)
        calls.append((name, deepcopy(args)))
        if name == "record_sections":
            return {"error": "Unknown source plane"}
        return {"recorded": True}

    monkeypatch.setattr(server, "_call_ours", stage)
    result = stage("publish_verification", {"plan": {"features": {"ledger": {}}, "sections": {"ledger": {}},
        "requirements": {"entries": []}, "reconcile": ["body"]}})
    assert result["failed_stage"] == "sections" and result["completed_stages"] == ["features"]
    assert [name for name, args in calls] == ["record_features", "record_sections"]


@pytest.mark.parametrize("plan", [{}, {"geometry": {"code": "change part"}}, {"features": []},
                                  {"reconcile": []}, {"reconcile": ["x", "x"]}, {"reconcile": [1]}])
def test_plan_shape_validation_precedes_all_publication(plan):
    server = harness_v10.Server.__new__(harness_v10.Server)
    result = server._call_ours("publish_verification", {"plan": plan})
    assert result.get("error") and not result.get("completed_stages")


def test_plan_variable_reads_own_worker_data_without_printing_or_retyping(monkeypatch):
    server = harness_v10.Server.__new__(harness_v10.Server)
    plan = {"requirements": {"entries": [{"id": "body"}]}}
    server._bd = SimpleNamespace(_resolve_session=lambda: SimpleNamespace(_session=SimpleNamespace(namespace={"source_plan": plan})))
    original = server._call_ours
    calls = []

    def stage(name, args):
        if name == "publish_verification":
            return original(name, args)
        calls.append((name, args))
        return {"recorded": True}

    monkeypatch.setattr(server, "_call_ours", stage)
    result = stage("publish_verification", {"plan_variable": "source_plan"})
    assert result["completed_stages"] == ["requirements"]
    assert calls[0][1] == plan["requirements"] and calls[0][1] is not plan["requirements"]


def test_usage_phase_context_is_identity_bound_and_does_not_read_historical_approval(tmp_path):
    assert progress_context(tmp_path) == {"phase": "not_recorded"}
    path = tmp_path / "verification-workflow.json"
    event = {"schema_version": 1, "time_ns": 123, "request_id": 7,
             "state": {"geometry_revision": 4, "banked_revision": 4},
             "after": {"phase": "publish", "missing": ["owner:width"]}}
    path.write_text(json.dumps(event))
    context = progress_context(tmp_path)
    assert context["phase"] == "publish" and context["counts"]["missing"] == 1
    assert context["progress_sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert "passed" not in context
    path.write_text("broken")
    assert progress_context(tmp_path)["phase"] == "unknown"
    path.unlink()
    path.symlink_to(tmp_path / "missing-foreign")
    assert progress_context(tmp_path)["phase"] == "unknown"


def test_named_source_ambiguity_allows_diagnosis_but_no_mutation(tmp_path):
    server = harness_v10.Server.__new__(harness_v10.Server)
    workflow = schedule(**dict(inputs(), requirements={}))
    workflow["source_ambiguities"] = ["unclear-callout"]
    server._workflow_status = lambda: workflow
    assert server._workflow_decision("see_drawing")[1]
    assert not server._workflow_decision("execute")[1]


def test_real_banking_failure_allows_geometry_recovery_without_waiving_source(tmp_path):
    server = harness_v10.Server.__new__(harness_v10.Server)
    server._workflow_status = lambda: schedule(**dict(inputs(), bank_current=False))
    assert not server._workflow_decision("execute")[1]
    server._workflow_bank_failure = "Native saved gate rejected an invalid candidate"
    assert server._workflow_decision("execute")[1]
    assert server._workflow_decision("project_diff")[1]


@pytest.mark.parametrize("kind", ["feature", "section", "protected_point", "material_preservation"])
@pytest.mark.parametrize("status", ["contradicted", "unknown", "missing"])
def test_entire_saved_inventory_drives_work_even_without_requirement_reference(tmp_path, kind, status):
    state = inputs()
    server = harness_v10.Server.__new__(harness_v10.Server)
    server.work = tmp_path
    server._banked_sha256 = "own-checkpoint"
    server._build_n = server._banked_revision = 1
    server._diagnostic_output_hash = lambda: "own-checkpoint"
    server.mode = "edit" if kind == "material_preservation" else "gen"
    server.drawings, server._read_sheets = [], set()
    server.dims = state["dimensions"]
    server.features = {"features": [{"id": "bounds"}], "protected_points": []}
    server.sections = {"sections": []}
    if kind == "feature":
        server.features["features"].append({"id": "unlinked"})
        state["reports"]["feature_report"]["features"].append({"id": "unlinked", "status": status,
            "members": [{"id": "missing-bore", "status": status}]})
    elif kind == "section":
        server.sections["sections"].append({"id": "unlinked"})
        state["reports"]["section_report"] = {"sections": [{"id": "unlinked", "status": status,
            "section_status": "resolved", "primitives": [{"id": "curve", "status": status}], "tangencies": []}]}
    elif kind == "protected_point":
        server.features["protected_points"].append({"id": "unlinked"})
        state["reports"]["feature_report"]["protected_points"] = [{"id": "unlinked", "status": status}]
    else:
        state["reports"]["material_report"] = {"status": status}
    if status == "missing":
        if kind == "feature":
            state["reports"]["feature_report"]["features"].pop()
        elif kind == "protected_point":
            state["reports"]["feature_report"]["protected_points"] = []
        else:
            state["reports"].pop("section_report" if kind == "section" else "material_report")
    server._requirement_inventory = lambda: deepcopy(state["requirements"])
    server._requirement_check_reports = lambda: deepcopy(state["reports"])
    server._dimension_completion = lambda *args: deepcopy(state["numerical"])
    before = deepcopy(state)
    workflow, allowed = server._workflow_decision("execute")
    assert workflow["phase"] == ("repair" if status == "contradicted" else "diagnose")
    assert allowed is (status == "contradicted")
    assert (kind + (":unlinked" if kind != "material_preservation" else "")) in workflow[
        "contradicted" if status == "contradicted" else "unknown"]
    assert state == before, "Unlinked checks cannot change source ownership or approve completion"


def test_unread_declared_sheet_remains_diagnosable_after_consistent_checks():
    workflow = schedule(**inputs(), unread_sheets=[2])
    assert workflow["phase"] == "diagnose" and workflow["unknown"] == ["unread_sheet:2"]
    assert decision(workflow, "see_drawing") and not decision(workflow, "execute")


def test_missing_bindings_still_require_publication_before_unlinked_geometry_repair():
    state = inputs()
    state["dimensions"][0].pop("measurement")
    state["reports"]["material_report"] = {"status": "contradicted"}
    workflow = schedule(**state, inventory_checks=[{"kind": "material_preservation"}])
    assert workflow["phase"] == "publish" and not decision(workflow, "execute")
