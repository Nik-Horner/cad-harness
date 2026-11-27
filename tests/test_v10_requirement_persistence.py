"""Recorded requirement obligations survive restarts and artifact loss."""
import copy
import hashlib
import json
import os
import sys
from pathlib import Path

import pytest

from cadai.v10.mcp_supervisor import atomic_json
from cadai.v10.session_state import input_fingerprints

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import harness_v10  # noqa: E402
from completion_report import synthetic_requirement_evidence, synthetic_material_report


def requirement(identity="detail", status="pending"):
    evidence = {"checked": "Measured the detail on the saved candidate",
                "blocked": "The required round is still missing"}.get(status, "")
    return {"id": identity, "source": {"sheet": 1, "view": "section"},
            "requirement": "The specified detail remains present", "status": status,
            "evidence": evidence, "checks": [{"kind": "section", "id": "requirement-round"}]}


@pytest.fixture
def factory(monkeypatch, tmp_path):
    drawing, step = tmp_path / "drawing.png", tmp_path / "input.step"
    drawing.write_bytes(b"own constructed drawing")
    step.write_bytes(b"own declared input")
    monkeypatch.setenv("HARNESS_WORK", str(tmp_path))
    monkeypatch.setenv("HARNESS_OUT", str(tmp_path / "output.step"))
    monkeypatch.setenv("HARNESS_DRAWINGS", json.dumps([str(drawing)]))
    monkeypatch.setenv("HARNESS_MODE", "gen")
    monkeypatch.setenv("HARNESS_INPUT_STEP", "")
    monkeypatch.delenv("HARNESS_DIMS", raising=False)
    monkeypatch.delenv("HARNESS_INSTRUCTION_SHA256", raising=False)
    monkeypatch.setattr(harness_v10.Server, "_build_tools", lambda self: [])

    def make(*, edit=False, recover=False):
        monkeypatch.setenv("HARNESS_MODE", "edit" if edit else "gen")
        monkeypatch.setenv("HARNESS_INPUT_STEP", str(step) if edit else "")
        if edit and not os.environ.get("HARNESS_INSTRUCTION_SHA256"):
            monkeypatch.setenv("HARNESS_INSTRUCTION_SHA256", hashlib.sha256(b"own edit instruction").hexdigest())
        return harness_v10.Server(recover_session=recover)

    return make


def checked_output(server):
    server._build_n = server._banked_revision = 3
    server._read_sheets = {1}
    Path(server.out).write_bytes(b"own banked synthetic checkpoint; no CAD geometry")
    synthetic_requirement_evidence(server)
    if server.mode == "edit":
        synthetic_material_report(server)
    result = server._record_requirements([requirement(status="checked")])
    assert result["status"] == "reported_checked"


def assert_unresolved_inventory(server):
    status = server._completion_status()
    assert status["status"] == "inventory_unresolved"
    assert isinstance(status.get("issue"), str) and status["issue"]
    bar = server._write_verification_bar()
    assert not bar["passed"]
    assert json.loads((server.work / "verification-bar.json").read_text())["passed"] is False


def test_missing_inventory_feedback_requests_publication_without_approving_anything(factory):
    server = factory()
    result = server._completion_status()
    assert result["status"] == "inventory_missing" and result["entries"] == []
    assert any("record_requirements" in action for action in result["next_actions"])
    assert not server._write_verification_bar()["passed"]


def test_saved_requirements_bind_declared_inputs(factory):
    server = factory(edit=True)
    entry = requirement()
    entry["source"]["sheet"] = "edit_instruction"
    server._record_requirements([entry])
    saved = json.loads((server.work / "requirements.json").read_text())
    assert set(saved) == {"schema_version", "inputs", "entries"}
    assert type(saved["schema_version"]) is int and saved["schema_version"] == 1
    assert saved["inputs"] == input_fingerprints(server.drawings, server.input_step)
    assert saved["entries"][entry["id"]]["source"] == entry["source"]
    assert saved["entries"][entry["id"]]["history"] == []
    history = server.work / "requirements-history"
    assert history.is_dir() and any(history.iterdir())


def test_fresh_process_partial_update_preserves_old_blocked_requirements(factory):
    first = factory()
    first._record_requirements([requirement("missing-round", "blocked")])
    restarted = factory()
    synthetic_requirement_evidence(restarted)
    report = restarted._record_requirements([requirement("outline", "checked")])
    assert report["status"] == "unresolved"
    assert report["unresolved"] == ["missing-round"]
    by_id = {entry["id"]: entry for entry in report["entries"]}
    assert by_id["missing-round"]["status"] == "blocked"
    assert by_id["missing-round"]["evidence"] == "The required round is still missing"
    saved = json.loads((first.work / "requirements.json").read_text())
    assert set(saved["entries"]) == {"missing-round", "outline"}


@pytest.mark.parametrize("fresh", [False, True])
@pytest.mark.parametrize("damage", ["missing", "unreadable", "malformed", "legacy_unbound",
                                    "wrong_version", "different_inputs", "symlink"])
def test_damaged_inventory_refuses_completion_and_partial_replacement(factory, fresh, damage):
    first = factory()
    checked_output(first)
    assert first._write_verification_bar()["passed"]
    path = first.work / "requirements.json"
    saved = json.loads(path.read_text())
    if damage == "missing":
        path.unlink()
    elif damage == "unreadable":
        path.write_text("{")
    elif damage == "malformed":
        path.write_text("[]")
    elif damage == "legacy_unbound":
        path.write_text(json.dumps(saved["entries"]))
    elif damage == "wrong_version":
        saved["schema_version"] = True
        path.write_text(json.dumps(saved))
    elif damage == "different_inputs":
        saved["inputs"] = []
        path.write_text(json.dumps(saved))
    else:
        target = first.work / "other.json"
        target.write_text(json.dumps(saved))
        path.unlink()
        path.symlink_to(target)
    server = factory() if fresh else first
    before = path.read_bytes() if path.exists() else None
    assert_unresolved_inventory(server)
    result = server._record_requirements([requirement("replacement", "checked")])
    assert result.get("error")
    assert (path.read_bytes() if path.exists() else None) == before
    assert_unresolved_inventory(server)


def test_changed_persisted_requirements_cannot_be_approved_from_a_cached_check(factory):
    server = factory()
    checked_output(server)
    assert server._write_verification_bar()["passed"]
    path = server.work / "requirements.json"
    saved = json.loads(path.read_text())
    saved["entries"]["detail"].update(status="blocked", evidence="The detail is missing")
    path.write_text(json.dumps(saved))
    assert_unresolved_inventory(server)
    before = path.read_bytes()
    assert server._record_requirements([requirement("new", "checked")]).get("error")
    assert path.read_bytes() == before


@pytest.mark.parametrize("fresh", [False, True])
@pytest.mark.parametrize("changed", ["drawing", "step", "instruction"])
def test_changed_declared_inputs_refuse_old_requirement_readings(factory, monkeypatch, fresh, changed):
    first = factory(edit=True)
    checked_output(first)
    assert first._write_verification_bar()["passed"]
    before = (first.work / "requirements.json").read_bytes()
    if changed == "instruction":
        monkeypatch.setenv("HARNESS_INSTRUCTION_SHA256", hashlib.sha256(b"changed own instruction").hexdigest())
    else:
        Path(first.drawings[0] if changed == "drawing" else first.input_step).write_bytes(b"changed own source")
    server = factory(edit=True) if fresh else first
    assert_unresolved_inventory(server)
    assert server._record_requirements([requirement("new", "checked")]).get("error")
    assert (first.work / "requirements.json").read_bytes() == before


@pytest.mark.parametrize("recover", [False, True])
def test_unchanged_reload_is_read_only_and_previous_process_checks_stay_stale(factory, recover):
    first = factory()
    checked_output(first)
    path = first.work / "requirements.json"
    before, stamp = path.read_bytes(), path.stat().st_mtime_ns
    history = {entry.name: entry.read_bytes() for entry in (first.work / "requirements-history").iterdir()}
    restarted = factory(recover=recover)
    restarted._build_n = 3
    for _ in range(2):
        result = restarted._completion_status()
        assert result["status"] == "unresolved"
        assert result["unresolved"] == ["detail"]
        assert result["entries"][0]["status"] == "stale"
    assert path.read_bytes() == before and path.stat().st_mtime_ns == stamp
    assert {entry.name: entry.read_bytes() for entry in (first.work / "requirements-history").iterdir()} == history


def test_correction_survives_restart_and_needs_an_unresolved_update_before_checking(factory):
    first = factory()
    initial = requirement("missing-round", "blocked")
    first._record_requirements([initial])
    restarted = factory()
    changed = {**initial, "source": {"sheet": 1, "view": "detail"},
               "requirement": "The detail leader specifies the neighboring blend",
               "correction": "Re-read the detail leader and its attachment point"}
    checked = {**changed, "status": "checked", "evidence": "Measured the corrected blend"}
    before = (first.work / "requirements.json").read_bytes()
    assert restarted._record_requirements([checked]).get("error")
    assert (first.work / "requirements.json").read_bytes() == before
    changed.update(status="pending", evidence="")
    report = restarted._record_requirements([changed])
    assert report["unresolved"] == [initial["id"]]
    retained = report["entries"][0]["history"]
    assert retained == [{"source": initial["source"], "requirement": initial["requirement"],
                         "status": "blocked", "evidence": initial["evidence"],
                         "checks": initial["checks"], "correction": changed["correction"]}]
    again = factory()
    synthetic_requirement_evidence(again)
    report = again._record_requirements([checked])
    assert report["status"] == "reported_checked"
    assert report["entries"][0]["history"] == retained
    assert json.loads((first.work / "requirements.json").read_text())["entries"][initial["id"]]["history"] == retained


@pytest.mark.parametrize("field,value", [
    ("id", ""), ("id", "different-id"), ("requirement", ""),
    ("source", {"sheet": True, "view": "detail"}),
    ("source", {"sheet": 2, "view": "detail"}),
    ("source", {"sheet": 1, "view": ""}),
    ("status", "stale"), ("status", "unknown"), ("evidence", ""),
    ("geometry_revision", True), ("geometry_revision", -1),
    ("session_epoch", True), ("session_epoch", -1),
    ("history", {}), ("history", [{"correction": ""}]),
])
def test_fresh_process_rejects_malformed_stored_entries(factory, field, value):
    first = factory()
    checked_output(first)
    path = first.work / "requirements.json"
    saved = json.loads(path.read_text())
    saved["entries"]["detail"][field] = copy.deepcopy(value)
    path.write_text(json.dumps(saved))
    restarted = factory()
    assert_unresolved_inventory(restarted)
    before = path.read_bytes()
    assert restarted._record_requirements([requirement("new")]).get("error")
    assert path.read_bytes() == before


@pytest.mark.parametrize("restart", [False, True])
def test_failed_requirement_write_invalidates_completion_and_keeps_checkpoint(factory, monkeypatch, restart):
    server = factory()
    checked_output(server)
    assert server._write_verification_bar()["passed"]
    checkpoint = Path(server.out).read_bytes()
    inventory = (server.work / "requirements.json").read_bytes()

    def fail_inventory(path, payload):
        if Path(path) == server.work / "requirements.json":
            raise OSError("constructed requirement write failure")
        return atomic_json(path, payload)

    monkeypatch.setattr("cadai.v10.mcp_supervisor.atomic_json", fail_inventory)
    response = server.handle({"id": 1, "method": "tools/call", "params": {
        "name": "record_requirements", "arguments": {"entries": [requirement("missing-round", "blocked")]}}})
    assert response["isError"]
    assert Path(server.out).read_bytes() == checkpoint
    assert (server.work / "requirements.json").read_bytes() == inventory
    assert json.loads((server.work / "verification-bar.json").read_text())["passed"] is False
    # A later completion request must not approve the previous all-checked
    # envelope after publication of a newly identified omission failed.
    later = factory() if restart else server
    assert_unresolved_inventory(later)
    assert Path(server.out).read_bytes() == checkpoint


def test_completion_inventory_failure_clears_a_previously_positive_bar(factory):
    server = factory()
    checked_output(server)
    assert server._write_verification_bar()["passed"]
    checkpoint = Path(server.out).read_bytes()
    (server.work / "requirements.json").write_text("{")
    response = server.handle({"id": 2, "method": "tools/call", "params": {
        "name": "completion_status", "arguments": {}}})
    assert response.get("content")
    assert json.loads((server.work / "verification-bar.json").read_text())["passed"] is False
    assert Path(server.out).read_bytes() == checkpoint


@pytest.mark.parametrize("restart", [False, True])
@pytest.mark.parametrize("previous", [False, True])
@pytest.mark.parametrize("failure", ["inventory", "commit"])
def test_partial_retry_preserves_a_pending_omission_and_commits_all_readings(
        factory, monkeypatch, restart, previous, failure):
    first = factory()
    first._build_n = first._banked_revision = 3
    first._read_sheets = {1}
    Path(first.out).write_bytes(b"own banked synthetic checkpoint; no CAD geometry")
    first._banked_sha256 = hashlib.sha256(Path(first.out).read_bytes()).hexdigest()
    if previous:
        synthetic_requirement_evidence(first)
        first._record_requirements([requirement(status="checked")])
        assert first._write_verification_bar()["passed"]
    checkpoint = Path(first.out).read_bytes()
    path = first.work / "requirements.json"
    inventory = path.read_bytes() if path.exists() else None

    def fail_publication(path, payload):
        if (failure == "inventory" and Path(path) == first.work / "requirements.json"
                or failure == "commit" and Path(path) == first.work / "requirements-state.json"
                and payload.get("committed") is True):
            raise OSError("constructed requirement publication failure")
        return atomic_json(path, payload)

    monkeypatch.setattr("cadai.v10.mcp_supervisor.atomic_json", fail_publication)
    response = first.handle({"id": 3, "method": "tools/call", "params": {
        "name": "record_requirements", "arguments": {"entries": [requirement("missing-round", "blocked")]}}})
    assert response["isError"]
    state_path = first.work / "requirements-state.json"
    pending = json.loads(state_path.read_text())
    assert pending["committed"] is False
    assert pending["entries"]["missing-round"]["status"] == "blocked"
    if failure == "inventory":
        assert (path.read_bytes() if path.exists() else None) == inventory
    else:
        assert json.loads(path.read_text())["entries"] == pending["entries"]
    assert_unresolved_inventory(first)
    assert "missing-round" in first._completion_status()["unresolved"]

    # The retry can mention only an earlier or unrelated entry. The failed
    # addition remains an obligation in both process scopes.
    monkeypatch.setattr("cadai.v10.mcp_supervisor.atomic_json", atomic_json)
    resumed = factory() if restart else first
    resumed._build_n = resumed._banked_revision = 3
    resumed._banked_sha256 = first._banked_sha256
    resumed._read_sheets = {1}
    synthetic_requirement_evidence(resumed)
    report = resumed._record_requirements([requirement("detail" if previous else "outline", "checked")])
    assert report["status"] == "unresolved"
    assert report["unresolved"] == ["missing-round"]
    entries = {entry["id"]: entry for entry in report["entries"]}
    assert entries["missing-round"]["status"] == "blocked"
    assert entries["missing-round"]["evidence"] == "The required round is still missing"
    committed = json.loads(state_path.read_text())
    assert committed["committed"] is True
    assert committed["entries"] == json.loads(path.read_text())["entries"]
    assert set(committed["entries"]) == {"missing-round", "detail" if previous else "outline"}
    assert not resumed._write_verification_bar()["passed"]
    assert Path(first.out).read_bytes() == checkpoint
    completed = resumed._record_requirements([requirement("missing-round", "checked")])
    assert completed["status"] == "reported_checked"
    assert resumed._write_verification_bar()["passed"]
    assert Path(first.out).read_bytes() == checkpoint


@pytest.mark.parametrize("fresh", [False, True])
@pytest.mark.parametrize("damage", ["missing", "unreadable", "malformed", "wrong_version",
                                    "wrong_commit_type", "different_inputs", "different_entries", "symlink"])
def test_missing_or_damaged_commit_receipt_cannot_approve_or_replace_inventory(factory, fresh, damage):
    first = factory()
    checked_output(first)
    assert first._write_verification_bar()["passed"]
    path = first.work / "requirements-state.json"
    saved = json.loads(path.read_text())
    inventory = (first.work / "requirements.json").read_bytes()
    checkpoint = Path(first.out).read_bytes()
    if damage == "missing":
        path.unlink()
    elif damage == "unreadable":
        path.write_text("{")
    elif damage == "malformed":
        path.write_text("[]")
    elif damage == "wrong_version":
        saved["schema_version"] = True
        path.write_text(json.dumps(saved))
    elif damage == "wrong_commit_type":
        saved["committed"] = 1
        path.write_text(json.dumps(saved))
    elif damage == "different_inputs":
        saved["inputs"] = []
        path.write_text(json.dumps(saved))
    elif damage == "different_entries":
        saved["entries"]["detail"].update(status="blocked", evidence="The detail remains missing")
        path.write_text(json.dumps(saved))
    else:
        target = first.work / "other-state.json"
        target.write_text(json.dumps(saved))
        path.unlink()
        path.symlink_to(target)
    server = factory() if fresh else first
    state = path.read_bytes() if path.exists() else None
    assert_unresolved_inventory(server)
    assert server._record_requirements([requirement("replacement", "checked")]).get("error")
    assert (path.read_bytes() if path.exists() else None) == state
    assert (first.work / "requirements.json").read_bytes() == inventory
    assert Path(first.out).read_bytes() == checkpoint


@pytest.mark.parametrize("fresh", [False, True])
@pytest.mark.parametrize("changed", ["drawing", "step", "instruction"])
def test_pending_publication_cannot_be_retried_after_declared_inputs_change(factory, monkeypatch, fresh, changed):
    first = factory(edit=True)
    checked_output(first)
    checkpoint = Path(first.out).read_bytes()

    def fail_inventory(path, payload):
        if Path(path) == first.work / "requirements.json":
            raise OSError("constructed requirement write failure")
        return atomic_json(path, payload)

    monkeypatch.setattr("cadai.v10.mcp_supervisor.atomic_json", fail_inventory)
    response = first.handle({"id": 4, "method": "tools/call", "params": {
        "name": "record_requirements", "arguments": {"entries": [requirement("missing-round", "blocked")]}}})
    assert response["isError"]
    monkeypatch.setattr("cadai.v10.mcp_supervisor.atomic_json", atomic_json)
    assert_unresolved_inventory(first)
    inventory = (first.work / "requirements.json").read_bytes()
    state = (first.work / "requirements-state.json").read_bytes()
    if changed == "instruction":
        monkeypatch.setenv("HARNESS_INSTRUCTION_SHA256", hashlib.sha256(b"changed own instruction").hexdigest())
    else:
        Path(first.drawings[0] if changed == "drawing" else first.input_step).write_bytes(b"changed own source")
    server = factory(edit=True) if fresh else first
    assert_unresolved_inventory(server)
    assert server._record_requirements([requirement(status="checked")]).get("error")
    assert (first.work / "requirements-state.json").read_bytes() == state
    assert (first.work / "requirements.json").read_bytes() == inventory
    assert Path(first.out).read_bytes() == checkpoint


@pytest.mark.parametrize("restart", [False, True])
def test_real_pending_receipt_replace_failure_is_terminal_and_retains_attempted_readings(factory, monkeypatch, restart):
    from cadai.v10 import infrastructure_failure
    first = factory()
    checked_output(first)
    assert first._write_verification_bar()["passed"]
    inventory_path = first.work / "requirements.json"
    state_path = first.work / "requirements-state.json"
    inventory, state = inventory_path.read_bytes(), state_path.read_bytes()
    checkpoint = Path(first.out).read_bytes()
    history = {entry.name: entry.read_bytes() for entry in (first.work / "requirements-history").iterdir()}
    replace = os.replace

    def fail_pending_replace(source, target):
        if (Path(target) == state_path
                and json.loads(Path(source).read_text()).get("committed") is False):
            raise OSError("constructed pending receipt replace failure")
        return replace(source, target)

    with monkeypatch.context() as fault:
        fault.setattr("cadai.v10.mcp_supervisor.os.replace", fail_pending_replace)
        response = first.handle({"id": 5, "method": "tools/call", "params": {
            "name": "record_requirements", "arguments": {"entries": [requirement("missing-round", "blocked")]}}})
    assert response["isError"]
    marker = first.work / "infrastructure-failure.json"
    report = json.loads(marker.read_text())
    assert report["operation"] == "requirement_inventory"
    assert report["terminal"] is True
    attempted = report["details"]["requirements"]
    assert attempted["schema_version"] == 1
    assert attempted["inputs"] == input_fingerprints(first.drawings, first.input_step)
    assert set(attempted["entries"]) == {"detail", "missing-round"}
    assert attempted["entries"]["missing-round"]["status"] == "blocked"
    assert attempted["entries"]["missing-round"]["evidence"] == "The required round is still missing"
    marker_bytes = marker.read_bytes()
    infrastructure_failure.clear(first.work)
    assert marker.read_bytes() == marker_bytes
    assert infrastructure_failure.reason(first.work).startswith("requirement_inventory:")
    later = factory() if restart else first
    assert_unresolved_inventory(later)
    assert later._record_requirements([requirement(status="checked")]).get("error")
    assert_unresolved_inventory(later)
    assert inventory_path.read_bytes() == inventory
    assert state_path.read_bytes() == state
    assert marker.read_bytes() == marker_bytes
    assert {entry.name: entry.read_bytes() for entry in (first.work / "requirements-history").iterdir()} == history
    assert Path(first.out).read_bytes() == checkpoint
    assert not list(first.work.glob("requirements-state-*.tmp"))


def test_pending_and_terminal_marker_replace_failures_use_terminal_exit_code(factory, monkeypatch):
    first = factory()
    checked_output(first)
    checkpoint = Path(first.out).read_bytes()
    inventory = (first.work / "requirements.json").read_bytes()
    state = (first.work / "requirements-state.json").read_bytes()
    replace = os.replace

    def fail_persistence(source, target):
        target = Path(target)
        if (target == first.work / "requirements-state.json"
                and json.loads(Path(source).read_text()).get("committed") is False
                or target == first.work / "infrastructure-failure.json"):
            raise OSError("constructed requirement persistence failure")
        return replace(source, target)

    with monkeypatch.context() as fault:
        fault.setattr("cadai.v10.mcp_supervisor.os.replace", fail_persistence)
        with pytest.raises(SystemExit) as error:
            first.handle({"id": 6, "method": "tools/call", "params": {
                "name": "record_requirements", "arguments": {"entries": [requirement("missing-round", "blocked")]}}})
    assert error.value.code == 73
    assert first._requirements["missing-round"]["status"] == "blocked"
    assert first._requirement_publication_failed
    assert_unresolved_inventory(first)
    assert (first.work / "requirements.json").read_bytes() == inventory
    assert (first.work / "requirements-state.json").read_bytes() == state
    assert Path(first.out).read_bytes() == checkpoint
    assert not (first.work / "infrastructure-failure.json").exists()
    assert not list(first.work.glob("requirements-state-*.tmp"))
    assert not list(first.work.glob("infrastructure-failure-*.tmp"))


@pytest.mark.parametrize("restart", [False, True])
@pytest.mark.parametrize("failure", ["history_mkdir", "history_replace"])
def test_history_failures_remain_retryable_from_the_pending_readings(factory, monkeypatch, restart, failure):
    from cadai.v10.infrastructure_failure import reason
    first = factory()
    checked_output(first)
    checkpoint = Path(first.out).read_bytes()
    inventory = (first.work / "requirements.json").read_bytes()
    replace, mkdir = os.replace, Path.mkdir
    history = first.work / "requirements-history"

    def fail_history_replace(source, target):
        if failure == "history_replace" and Path(target).parent == history:
            raise OSError("constructed history replace failure")
        return replace(source, target)

    def fail_history_mkdir(path, *args, **kwargs):
        if failure == "history_mkdir" and path == history:
            raise OSError("constructed history mkdir failure")
        return mkdir(path, *args, **kwargs)

    with monkeypatch.context() as fault:
        fault.setattr("cadai.v10.mcp_supervisor.os.replace", fail_history_replace)
        fault.setattr(Path, "mkdir", fail_history_mkdir)
        response = first.handle({"id": 7, "method": "tools/call", "params": {
            "name": "record_requirements", "arguments": {"entries": [requirement("missing-round", "blocked")]}}})
    assert response["isError"]
    assert reason(first.work) is None
    pending = json.loads((first.work / "requirements-state.json").read_text())
    assert pending["committed"] is False
    assert pending["entries"]["missing-round"]["status"] == "blocked"
    assert (first.work / "requirements.json").read_bytes() == inventory
    resumed = factory() if restart else first
    assert_unresolved_inventory(resumed)
    synthetic_requirement_evidence(resumed)
    result = resumed._record_requirements([requirement(status="checked")])
    assert result["status"] == "unresolved" and result["unresolved"] == ["missing-round"]
    committed = json.loads((first.work / "requirements-state.json").read_text())
    assert committed["committed"] is True
    assert committed["entries"]["missing-round"]["status"] == "blocked"
    assert Path(first.out).read_bytes() == checkpoint


@pytest.mark.parametrize("changed", ["drawing", "step", "instruction"])
def test_fresh_pending_retry_refuses_input_drift_between_fingerprint_reads(factory, monkeypatch, changed):
    first = factory(edit=True)
    checked_output(first)
    checkpoint = Path(first.out).read_bytes()

    def fail_inventory(path, payload):
        if Path(path) == first.work / "requirements.json":
            raise OSError("constructed requirement write failure")
        return atomic_json(path, payload)

    with monkeypatch.context() as fault:
        fault.setattr("cadai.v10.mcp_supervisor.atomic_json", fail_inventory)
        response = first.handle({"id": 8, "method": "tools/call", "params": {
            "name": "record_requirements", "arguments": {"entries": [requirement("missing-round", "blocked")]}}})
    assert response["isError"]
    state_path = first.work / "requirements-state.json"
    state = state_path.read_bytes()
    pending = json.loads(state)
    inventory = (first.work / "requirements.json").read_bytes()
    restarted = factory(edit=True)
    assert restarted._progress_inputs is None
    calls = []

    def change_after_first_fingerprint(drawings, step=None):
        calls.append(1)
        inputs = input_fingerprints(drawings, step)
        if len(calls) == 1:
            if changed == "instruction":
                monkeypatch.setenv("HARNESS_INSTRUCTION_SHA256", hashlib.sha256(b"changed own instruction").hexdigest())
            else:
                Path(first.drawings[0] if changed == "drawing" else first.input_step).write_bytes(b"changed own source")
        return inputs

    with monkeypatch.context() as fault:
        fault.setattr("cadai.v10.session_state.input_fingerprints", change_after_first_fingerprint)
        result = restarted._record_requirements([requirement(status="checked")])
    assert result.get("error") and "inputs changed" in result["error"].lower()
    assert restarted._progress_inputs == pending["inputs"]
    assert state_path.read_bytes() == state
    assert (first.work / "requirements.json").read_bytes() == inventory
    assert_unresolved_inventory(restarted)
    assert Path(first.out).read_bytes() == checkpoint


@pytest.mark.parametrize("initial_status", ["pending", "built", "blocked"])
@pytest.mark.parametrize("damage", ["missing_report", "missing_round", "contradicted_round"])
def test_checked_claim_cannot_clear_a_round_without_complete_saved_evidence(factory, initial_status, damage):
    server = factory()
    server._build_n = server._banked_revision = 3
    server._read_sheets = {1}
    synthetic_requirement_evidence(server)
    original = requirement("missing-round", initial_status)
    server._record_requirements([original])
    checkpoint = Path(server.out).read_bytes()
    path = server.work / "section-checks.json"
    if damage == "missing_report":
        path.unlink()
        server._banked_section_checks = None
    else:
        report = copy.deepcopy(server._banked_section_checks)
        section = report["sections"][0]
        if damage == "missing_round":
            section["primitives"] = [item for item in section["primitives"] if item["id"] != "round"]
        else:
            next(item for item in section["primitives"] if item["id"] == "round")["status"] = "contradicted"
        # An optimistic family/section headline cannot hide its absent detail.
        assert report["status"] == section["status"] == "consistent"
        server._banked_section_checks = report
        path.write_text(json.dumps(report))
    response = server._record_requirements([requirement("missing-round", "checked")])
    assert response["status"] == "unresolved" and response["unresolved"] == ["missing-round"]
    assert response["entries"][0]["status"] == "unverified"
    assert response["entries"][0]["verification"]["status"] != "consistent"
    assert not server._write_verification_bar()["passed"]
    saved = json.loads((server.work / "requirements.json").read_text())
    assert saved["entries"]["missing-round"]["status"] == "checked"
    assert saved["entries"]["missing-round"]["checks"] == original["checks"]
    assert Path(server.out).read_bytes() == checkpoint


def test_checked_prose_without_bindings_remains_unverified(factory):
    server = factory()
    server._build_n = server._banked_revision = 3
    server._read_sheets = {1}
    synthetic_requirement_evidence(server)
    claim = requirement(status="checked")
    claim.pop("checks")
    response = server._record_requirements([claim])
    assert response["status"] == "unresolved" and response["unresolved"] == ["detail"]
    assert response["entries"][0]["status"] == "unverified"
    assert response["entries"][0]["checks"] == []
    assert not server._write_verification_bar()["passed"]


def test_requirement_variable_is_copied_and_retains_omissions(factory):
    from types import SimpleNamespace
    server = factory()
    rows = [requirement()]
    server._bd = SimpleNamespace(_resolve_session=lambda: SimpleNamespace(
        _session=SimpleNamespace(namespace={"source_requirements": rows})))
    assert "error" not in server._call_ours("record_requirements", {"entries_variable": "source_requirements"})
    rows[0]["requirement"] = "mutated caller data"
    assert server._completion_status()["entries"][0]["requirement"] != rows[0]["requirement"]
    rows[:] = [requirement("other")]
    result = server._call_ours("record_requirements", {"entries_variable": "source_requirements"})
    assert set(result["unresolved"]) == {"detail", "other"}
    with pytest.raises(ValueError, match="exactly one"):
        server._call_ours("record_requirements", {"entries": [], "entries_variable": "source_requirements"})


def test_late_bank_failure_cannot_be_cleared_by_status_or_diagnostic_refresh(factory, monkeypatch):
    server = factory()
    checked_output(server)
    assert server._write_verification_bar()["passed"]
    # The workflow does not rebank an unchanged, already verified candidate.
    # Model a new repair before exercising the late native bank failure.
    server._build_n += 1
    original_call = server.call
    def late_failure(name, args):
        server._native_banked_this_call = True
        return {"banked": True, "error": "constructed late snapshot failure"}
    monkeypatch.setattr(server, "call", late_failure)
    result = server.handle({"id": 901, "method": "tools/call", "params": {
        "name": "bank_candidate", "arguments": {}}})
    assert result["isError"] is True
    assert server._banked_revision is None
    monkeypatch.setattr(server, "call", original_call)
    status = server.handle({"id": 902, "method": "tools/call", "params": {
        "name": "completion_status", "arguments": {}}})
    assert not status.get("isError")
    assert server._write_verification_bar()["passed"] is False
    assert Path(server.out).is_file()  # checkpoint stays recoverable
