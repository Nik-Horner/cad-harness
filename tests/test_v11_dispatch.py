"""Authored dispatch controls keep source review cheap and saved evidence strict."""
import hashlib
import json

import pytest

from cadai.v11.server import Server
from cadai.v11.verification_workflow import schedule


def server(tmp_path, phase="plan"):
    instance = Server.__new__(Server)
    instance.work = tmp_path
    drawing = tmp_path / "own-source.png"
    drawing.write_bytes(b"authored drawing placeholder")
    instance.png = str(drawing)
    instance.drawings = [str(drawing)]
    instance._read_sheets = set()
    instance.input_step = None
    instance.mode = "gen"
    instance.out = str(tmp_path / "output.step")
    instance.hobby = False
    instance.dims = []
    instance.features = instance.sections = None
    instance._build_n = 1
    instance._banked_revision = None
    instance._banked_sha256 = None
    instance._needs_recovery = False
    instance._workflow_status = lambda: {"phase": phase, "next_action": "Owned authored control"}
    return instance


@pytest.mark.parametrize("reads", [17, 32])
def test_source_plan_can_read_declared_drawing_without_legacy_build_or_picture_caps(tmp_path, monkeypatch, reads):
    instance = server(tmp_path)
    from cadai import see
    calls = []
    monkeypatch.setattr(see, "crop", lambda *args: calls.append(args) or {"_image": "own-image"})
    for _ in range(reads):
        assert instance.call("see_drawing", {"sheet": 1}) == {"_image": "own-image"}
    assert len(calls) == reads and instance._read_sheets == {1}
    assert instance._build_n == 1
    assert instance.call("execute", {"code": "part = authored_shape"})["workflow_blocked"]


@pytest.mark.parametrize("name", ["future_upstream_mutation", "destroy_session", "load_part", "restore_snapshot", "reset"])
def test_direct_dispatch_also_refuses_unknown_or_session_replacement_tools(tmp_path, monkeypatch, name):
    instance = server(tmp_path, phase="draft")
    dispatched = []
    monkeypatch.setattr(instance, "_dispatch_native", lambda *args: dispatched.append(args) or {"ok": True})
    assert instance.call(name, {})["workflow_blocked"]
    assert not dispatched and instance._build_n == 1


def test_values_alone_do_not_unlock_construction(tmp_path, monkeypatch):
    instance = server(tmp_path)
    instance.dims = [{"id": "own-width", "v": 20}]
    instance._workflow_status = lambda: schedule(checkpoint=False, bank_current=False,
        requirements={}, dimensions=instance.dims, reports={}, numerical={})
    dispatched = []
    monkeypatch.setattr(instance, "_dispatch_native", lambda *args: dispatched.append(args) or {"ok": True})
    assert instance.call("execute", {"code": "part = authored_shape"})["workflow_blocked"]
    assert instance.call("bank_candidate", {"filename": instance.out})["workflow_blocked"]
    assert not dispatched


def test_handle_evaluates_native_policy_once_before_private_dispatch_and_audits(tmp_path, monkeypatch):
    instance = server(tmp_path)
    instance.tools = [{"name": "health_check"}, {"name": "analyze"}]
    instance._native_active = True
    events = []
    policy = instance._workflow_decision
    def decide(name):
        events.append(("policy", name))
        return policy(name)
    monkeypatch.setattr(instance, "_workflow_decision", decide)
    monkeypatch.setattr(instance, "_native_check", lambda stage: events.append(("audit", stage)))
    monkeypatch.setattr(instance, "_call_allowed", lambda name, args: events.append(("dispatch", name)) or {"ok": True})
    result = instance.handle({"id": 1, "method": "tools/call", "params": {"name": "health_check", "arguments": {}}})
    assert not result.get("isError")
    assert events == [("policy", "health_check"), ("audit", "before"), ("dispatch", "health_check"), ("audit", "after")]
    receipt = json.loads((tmp_path / "verification-workflow.json").read_text())
    assert receipt["allowed"] and receipt["dispatched"]


def test_denied_handle_never_enters_private_dispatch_or_invalidates_preserved_bar(tmp_path, monkeypatch):
    instance = server(tmp_path)
    instance.tools = [{"name": "execute"}, {"name": "analyze"}]
    bar = {"passed": False, "reasons": ["Source plan incomplete"]}
    instance._save_verification_bar(bar)
    policy_calls = []
    policy = instance._workflow_decision
    def decide(name):
        policy_calls.append(name)
        return policy(name)
    monkeypatch.setattr(instance, "_workflow_decision", decide)
    monkeypatch.setattr(instance, "_call_allowed", lambda *args: pytest.fail("Denied action reached private dispatch"))
    result = instance.handle({"id": 2, "method": "tools/call", "params": {"name": "execute", "arguments": {"code": "part = authored_shape"}}})
    assert result.get("isError") and policy_calls == ["execute"]
    assert json.loads((tmp_path / "verification-bar.json").read_text()) == bar
    receipt = json.loads((tmp_path / "verification-workflow.json").read_text())
    assert not receipt["allowed"] and not receipt["dispatched"]


def test_execute_file_checks_local_source_for_forbidden_disk_geometry_loads_before_dispatch(tmp_path, monkeypatch):
    instance = server(tmp_path, phase="draft")
    source = tmp_path / "own-code.py"
    source.write_text("part = import_step('/foreign/reference.step')\n")
    dispatched = []
    monkeypatch.setattr(instance, "_dispatch_native", lambda *args: dispatched.append(args) or {"ok": True})
    result = instance.call("execute_file", {"path": str(source)})
    assert "CLEAN ROOM" in result["error"]
    assert not dispatched and instance._build_n == 1


def banked_floor(instance):
    output = instance.work / "output.step"
    output.write_bytes(b"own preserved candidate")
    digest = hashlib.sha256(output.read_bytes()).hexdigest()
    instance._banked_revision = instance._build_n
    instance._banked_sha256 = digest
    receipt = {"output_path": str(output), "sha256": digest}
    (instance.work / "bank-receipt.json").write_text(json.dumps(receipt))
    return receipt


@pytest.mark.parametrize("name", ["execute", "execute_file", "edit_feature"])
def test_thrown_native_mutation_invalidates_saved_reports_without_destroying_floor(tmp_path, monkeypatch, name):
    instance = server(tmp_path, phase="repair")
    if name == "execute_file":
        # File construction is allowed while drafting; edits must use execute.
        instance._workflow_status = lambda: {"phase": "draft", "next_action": "Build authored source"}
    receipt = banked_floor(instance)
    source = tmp_path / "own-code.py"
    source.write_text("part = authored_shape\n")
    monkeypatch.setattr(instance, "_execution_identity", lambda: "own-before-identity")
    def partial_mutation(*args):
        raise ValueError("Native operation partially changed geometry then failed")
    monkeypatch.setattr(instance, "_dispatch_native", partial_mutation)
    args = {"path": str(source)} if name == "execute_file" else {"code": "part = authored_shape"}
    if name == "edit_feature":
        args = {"operation": "authored-edit", "result_name": "candidate"}
    with pytest.raises(ValueError, match="partially changed"):
        instance.call(name, args)
    assert instance._build_n == 2
    assert instance._requirement_check_reports() == {}
    assert json.loads((tmp_path / "bank-receipt.json").read_text()) == receipt
    assert (tmp_path / "output.step").read_bytes() == b"own preserved candidate"


def test_failed_execute_return_cannot_reuse_saved_evidence(tmp_path, monkeypatch):
    instance = server(tmp_path, phase="repair")
    banked_floor(instance)
    monkeypatch.setattr(instance, "_execution_identity", lambda: "own-before-identity")
    monkeypatch.setattr(instance, "_dispatch_native", lambda *args: {"error": "Own failed mutation"})
    assert instance.call("execute", {"code": "part = authored_shape"})["error"]
    assert instance._build_n == 2 and instance._requirement_check_reports() == {}


def test_export_returns_current_strict_result_without_full_callout_echo_or_legacy_census(tmp_path, monkeypatch):
    instance = server(tmp_path, phase="draft")
    instance.dims = [{"id": "width-" + str(index), "v": index, "labels": "source-label-" + str(index)}
                     for index in range(200)]
    current = {"status": "unresolved", "unresolved": ["own-reading"], "dimension_coverage": {"status": "unknown"}}
    monkeypatch.setattr(instance, "_completion_status", lambda: current)
    monkeypatch.setattr(instance, "_dispatch_native", lambda *args: {"exported": True})
    for name in ("_census_gate", "_face_census", "_source_complaint", "_orphan_complaint", "_silhouette_complaint"):
        monkeypatch.setattr(instance, name, lambda: pytest.fail("Legacy census/coaching was invoked"), raising=False)
    result = instance.call("export", {"filename": str(tmp_path / "diagnostic.step"), "format": "step"})
    assert result == {"exported": True, "requirements": current}
    assert "source-label-" not in json.dumps(result)
    assert result["requirements"]["status"] == "unresolved"


def test_hobby_export_requires_current_freecad_recipe_provenance(tmp_path, monkeypatch):
    instance = server(tmp_path, phase="draft")
    instance.hobby = True
    instance._recipe_n = 0
    dispatched = []
    monkeypatch.setattr(instance, "_dispatch_native", lambda *args: dispatched.append(args) or {"exported": True})
    result = instance.call("export", {"filename": str(tmp_path / "maker.step"), "format": "step"})
    assert result.get("error") and "recipe" in result["error"]
    assert not dispatched


@pytest.mark.parametrize("name", ["import_cad_file", "load_part", "restore_snapshot", "reset", "destroy_session", "close_session"])
def test_hobby_session_mutations_cannot_retain_recipe_or_saved_check_identity(tmp_path, monkeypatch, name):
    instance = server(tmp_path, phase="draft")
    instance.hobby = True
    instance._recipe_n = instance._build_n
    banked_floor(instance)
    monkeypatch.setattr(instance, "_dispatch_native", lambda *args: {"loaded": True})
    instance.call(name, {"path": instance.out})
    assert instance._build_n == 2
    assert instance._recipe_n != instance._build_n
    assert instance._requirement_check_reports() == {}
    if name in ("reset", "destroy_session", "close_session"):
        assert instance._banked_revision is None and instance._banked_sha256 is None
        assert instance._original_baseline is None and not instance._input_loaded
