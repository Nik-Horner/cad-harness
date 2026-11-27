"""Crash containment and persisted state with fake workers, without CAD/API calls."""
import hashlib
import io
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from cadai.v10.mcp_supervisor import Supervisor, Worker, WorkerExited
from cadai.v10.session_state import input_fingerprints, restore_progress, save_progress

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import harness_v10  # noqa: E402


def request(identity, name, arguments=None):
    return {"jsonrpc": "2.0", "id": identity, "method": "tools/call",
            "params": {"name": name, "arguments": arguments or {}}}


def test_supervisor_keeps_provider_credentials_out_of_every_worker(tmp_path):
    environment = {"ANTHROPIC_API_KEY": "offline-only", "OPENAI_API_KEY": "offline-only",
                   "HARNESS_MODE": "gen"}
    received = []
    def factory(command, root, child_environment):
        received.append(dict(child_environment))
        return FakeWorker(command, root, child_environment)
    supervisor = Supervisor(["python", "harness"], tmp_path, tmp_path,
                            environment=environment, worker_factory=factory)
    supervisor.handle(request(1, "execute"))
    supervisor.close()
    assert environment["ANTHROPIC_API_KEY"] == "offline-only"
    assert received and all(not {"ANTHROPIC_API_KEY", "OPENAI_API_KEY"} & set(row) for row in received)
    assert received[0]["HARNESS_MODE"] == "gen"


class FakeWorker:
    def __init__(self, command, root, environment, fail=None):
        self.command = command
        self.fail = fail
        self.requests = []
        self.closed = 0

    def exchange(self, message):
        self.requests.append(message)
        if message["method"] == self.fail:
            raise WorkerExited(-11)
        if message.get("id") is None:
            return None
        return {"jsonrpc": "2.0", "id": message["id"], "result": {
            "content": [{"type": "text", "text": "worker response"}]}}

    def close(self):
        self.closed += 1


def test_native_exit_preserves_connection_and_bank_without_replaying_operation(tmp_path):
    output = tmp_path / "output.step"
    output.write_bytes(b"last valid own candidate")
    receipt = {"output_path": str(output), "sha256": hashlib.sha256(output.read_bytes()).hexdigest()}
    (tmp_path / "bank-receipt.json").write_text(json.dumps(receipt))
    (tmp_path / "verification-bar.json").write_text('{"passed":true}')
    workers = []

    def factory(command, root, environment):
        worker = FakeWorker(command, root, environment, "tools/call" if not workers else None)
        workers.append(worker)
        return worker

    supervisor = Supervisor(["python", "harness", "--kernel-worker"], tmp_path, tmp_path,
                            environment={}, worker_factory=factory)
    failed = supervisor.handle(request(10, "execute", {"code": "blend(part)"}))
    assert failed["id"] == 10
    assert failed["result"]["isError"] is True
    detail = json.loads(failed["result"]["content"][0]["text"])
    assert detail["operation_applied"] == "unknown"
    assert detail["replayed"] is False
    assert workers[0].closed == 1
    assert json.loads((tmp_path / "verification-bar.json").read_text())["passed"] is False
    assert output.read_bytes() == b"last valid own candidate"

    recovered = supervisor.handle(request(11, "recover_candidate"))
    assert recovered["id"] == 11 and "result" in recovered
    assert len(workers) == 2
    assert "--recover-session" in workers[1].command
    assert [r["method"] for r in workers[1].requests] == ["initialize", "tools/call"]
    dispatched = [r["params"]["name"] for w in workers for r in w.requests
                  if r["method"] == "tools/call"]
    assert dispatched == ["execute", "recover_candidate"]
    tool_events = [json.loads(line) for line in (tmp_path / "tools.jsonl").read_text().splitlines()]
    assert len(tool_events) == 1 and tool_events[0]["name"] == "execute"
    events = [json.loads(line) for line in (tmp_path / "kernel-events.jsonl").read_text().splitlines()]
    assert any(e["kind"] == "worker_exited" and e["exit_code"] == -11 for e in events)


def test_worker_initialization_failure_does_not_dispatch_or_retry_the_requested_tool(tmp_path):
    workers = []

    def factory(*args):
        worker = FakeWorker(*args, fail="initialize")
        workers.append(worker)
        return worker

    supervisor = Supervisor(["python", "harness"], tmp_path, tmp_path,
                            environment={}, worker_factory=factory)
    result = supervisor.handle(request(7, "execute", {"code": "build()"}))
    assert result["result"]["isError"] is True
    assert len(workers) == 1
    assert [r["method"] for r in workers[0].requests] == ["initialize"]


def test_worker_transport_reports_terminal_exit_without_a_deadline():
    worker = Worker.__new__(Worker)
    worker.process = SimpleNamespace(poll=lambda: -11, returncode=-11,
                                     stdin=io.StringIO(), stdout=io.StringIO())
    with pytest.raises(WorkerExited) as error:
        worker.exchange(request(1, "execute"))
    assert error.value.code == -11
    assert worker.process.stdin.getvalue() == ""


@pytest.mark.parametrize("failure_at", ["worker_started", "request", "response", "worker_exited"])
def test_audit_write_failure_stops_without_misreporting_a_native_exit(monkeypatch, tmp_path, failure_at):
    workers, events = [], []

    def factory(*args):
        worker = FakeWorker(*args, fail="tools/call" if failure_at == "worker_exited" else None)
        workers.append(worker)
        return worker

    supervisor = Supervisor(["python", "harness"], tmp_path, tmp_path,
                            environment={}, worker_factory=factory)

    def record(kind, **fields):
        if kind == failure_at:
            raise OSError("disk full")
        events.append(kind)

    monkeypatch.setattr(supervisor, "record", record)
    with pytest.raises(RuntimeError, match="persistence or launch failure"):
        supervisor.handle(request(1, "execute"))
    assert len(workers) == 1 and workers[0].closed == 1
    assert supervisor.worker is None
    assert json.loads((tmp_path / "verification-bar.json").read_text())["passed"] is False
    if failure_at != "worker_exited":
        assert "worker_exited" not in events
    dispatched = [r for r in workers[0].requests if r["method"] == "tools/call"]
    assert len(dispatched) == int(failure_at in ("response", "worker_exited"))


def test_crash_cleanup_survives_failure_to_invalidate_completion(monkeypatch, tmp_path):
    import cadai.v10.mcp_supervisor as module
    worker = FakeWorker([], tmp_path, {}, fail="tools/call")
    supervisor = Supervisor([], tmp_path, tmp_path, environment={},
                            worker_factory=lambda *args: worker)

    def failing_write(*args):
        raise OSError("disk full")

    monkeypatch.setattr(module, "atomic_json", failing_write)
    with pytest.raises(RuntimeError, match="persistence or launch failure"):
        supervisor.handle(request(1, "execute"))
    assert worker.closed == 1 and supervisor.worker is None


def test_failed_shutdown_retains_worker_handle_and_cannot_start_replacement(tmp_path):
    worker = FakeWorker([], tmp_path, {}, fail="tools/call")

    def incomplete_shutdown():
        raise subprocess.TimeoutExpired("worker shutdown", 2)

    worker.close = incomplete_shutdown
    workers = []

    def factory(*args):
        workers.append(worker)
        return worker

    supervisor = Supervisor([], tmp_path, tmp_path, environment={}, worker_factory=factory)
    for identity in (1, 2):
        with pytest.raises(subprocess.TimeoutExpired):
            supervisor.handle(request(identity, "execute"))
        assert supervisor.worker is worker
    assert len(workers) == 1


def test_readings_survive_restart_only_for_the_same_inputs_in_the_same_order(tmp_path):
    first, second, step = tmp_path / "a.png", tmp_path / "b.png", tmp_path / "start.step"
    first.write_bytes(b"first drawing")
    second.write_bytes(b"second drawing")
    step.write_bytes(b"declared edit baseline")
    inputs = input_fingerprints([first, second], step)
    dims = [{"id": "wall", "v": 3, "labels": "wall"},
            {"id": "bore", "v": 3, "labels": "diameter", "quantity": 5}]
    save_progress(tmp_path, inputs, dims, {1, 2})
    assert restore_progress(tmp_path, inputs) == (dims, {1, 2})
    with pytest.raises(ValueError, match="inputs changed"):
        restore_progress(tmp_path, input_fingerprints([second, first], step))
    step.write_bytes(b"different baseline")
    with pytest.raises(ValueError, match="inputs changed"):
        restore_progress(tmp_path, input_fingerprints([first, second], step))


def test_restart_retains_feature_expectations_without_restoring_old_checks(monkeypatch, tmp_path):
    drawing = tmp_path / "drawing.png"
    drawing.write_bytes(b"declared drawing")
    monkeypatch.setenv("HARNESS_WORK", str(tmp_path))
    monkeypatch.setenv("HARNESS_OUT", str(tmp_path / "output.step"))
    monkeypatch.setenv("HARNESS_MODE", "gen")
    monkeypatch.setenv("HARNESS_DRAWINGS", json.dumps([str(drawing)]))
    monkeypatch.setenv("HARNESS_INPUT_STEP", "")
    monkeypatch.delenv("HARNESS_DIMS", raising=False)
    monkeypatch.setattr(harness_v10.Server, "_build_tools", lambda self: [])
    ledger = {"schema_version": 1, "frame": "drawing_datum", "features": [],
              "protected_points": [{"id": "cavity", "datum": "drawing_datum",
                                    "point": [1, 2, 3], "expected": "void"}]}
    first = harness_v10.Server()
    first._call_ours("record_features", {"ledger": ledger, "baseline_frame": "drawing_datum"})
    save_progress(tmp_path, input_fingerprints([drawing]), [{"v": 2}], {1})
    restarted = harness_v10.Server(recover_session=True)
    assert restarted.features == first.features
    assert restarted._baseline_frame == "drawing_datum"
    assert restarted.dims == [{"v": 2}] and restarted._read_sheets == {1}
    assert restarted._feature_checks is None and restarted._banked_feature_checks is None


@pytest.mark.parametrize("update", [
    {"dimensions": [{"v": float("nan")}]}, {"dimensions": [{"v": True}]},
    {"read_sheets": [True]}, {"read_sheets": [2]}, {"schema_version": 0},
])
def test_invalid_persisted_readings_cannot_unlock_the_session(tmp_path, update):
    drawing = tmp_path / "a.png"
    drawing.write_bytes(b"drawing")
    inputs = input_fingerprints([drawing])
    save_progress(tmp_path, inputs, [{"v": 2}], {1})
    path = tmp_path / "session-progress.json"
    saved = json.loads(path.read_text())
    saved.update(update)
    path.write_text(json.dumps(saved))
    with pytest.raises(ValueError):
        restore_progress(tmp_path, inputs)


def test_persisted_state_cannot_point_to_a_foreign_file(tmp_path):
    outside = tmp_path / "foreign.json"
    outside.write_text('{"schema_version":1}')
    (tmp_path / "session-progress.json").symlink_to(outside)
    with pytest.raises(ValueError, match="symlink"):
        restore_progress(tmp_path, [])
    with pytest.raises(ValueError, match="symlink"):
        save_progress(tmp_path, [], [], set())


@pytest.mark.parametrize("name", ["execute", "execute_file", "edit_feature", "bank_candidate", "export", "reset"])
def test_lost_banked_session_requires_recovery_before_mutation(name):
    srv = harness_v10.Server.__new__(harness_v10.Server)
    srv._needs_recovery = True
    # No geometry/session dependency should be touched before this refusal.
    assert "recover_candidate" in srv.call(name, {})["error"]


def test_recovery_rebinds_geometry_and_invalidates_checks(monkeypatch, tmp_path):
    srv = harness_v10.Server.__new__(harness_v10.Server)
    srv.work, srv.mode = tmp_path, "gen"
    srv._needs_recovery = True
    srv._build_n = 9
    srv._feature_checks = srv._banked_feature_checks = {"status": "sampled_consistent"}
    shape = SimpleNamespace(is_valid=True, solids=lambda: [1], volume=42.0)
    session = SimpleNamespace(objects={}, namespace={}, current_shape=None,
                              release_object_name=lambda name: None)
    srv._bd = SimpleNamespace(_resolve_session=lambda: SimpleNamespace(_session=session))
    monkeypatch.setattr(srv, "_read_banked_shape", lambda: (shape, "verified-own-hash"))
    result = srv._call_ours("recover_candidate", {})
    assert result["output_sha256"] == "verified-own-hash"
    assert session.current_shape is shape
    assert session.namespace == {"part": shape, "result": shape, "recovered": shape}
    assert session.objects == {"part": shape, "result": shape, "recovered": shape}
    assert not srv._defeature_failures and session.source_provenance is None
    assert srv._build_n == 10
    assert srv._feature_checks is None and srv._banked_feature_checks is None
    assert srv._needs_recovery is False


def test_recovery_imports_the_same_bytes_that_were_verified(monkeypatch, tmp_path):
    srv = harness_v10.Server.__new__(harness_v10.Server)
    srv.work, srv.out = tmp_path, str(tmp_path / "output.step")
    srv._bd = SimpleNamespace()  # This test substitutes the native import.
    banked = b"banked before replacement"
    Path(srv.out).write_bytes(banked)
    (tmp_path / "bank-receipt.json").write_text(json.dumps({
        "output_path": srv.out, "sha256": hashlib.sha256(banked).hexdigest()}))
    shape = object()
    observed = []

    def importing(path):
        Path(srv.out).write_bytes(b"externally replaced output")
        observed.append(Path(path).read_bytes())
        return shape

    monkeypatch.setitem(sys.modules, "build123d", SimpleNamespace(import_step=importing))
    candidate, digest = srv._read_banked_shape()
    assert candidate is shape and observed == [banked]
    assert digest == hashlib.sha256(banked).hexdigest()
    assert not list(tmp_path.glob("banked-check-*.step"))
