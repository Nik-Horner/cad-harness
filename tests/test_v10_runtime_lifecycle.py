"""Runtime audit failures stop a draw without discarding its CAD checkpoint."""
from copy import deepcopy
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

from cadai.v10 import infrastructure_failure, native_runtime
from cadai.v10.mcp_supervisor import Supervisor, WorkerExited
from native_runtime_evidence import synthetic_expected, write_native_evidence

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import harness_v10


def _request(identity=1, tool="inspect_geometry"):
    return {"id": identity, "method": "tools/call", "params": {"name": tool, "arguments": {}}}


def _server(tmp_path, monkeypatch):
    expected = synthetic_expected(tmp_path)
    output = tmp_path / "output.step"
    output.write_bytes(b"saved synthetic checkpoint; no CAD geometry")
    rows = write_native_evidence(tmp_path, expected, output)
    base = deepcopy(rows[0])
    for key in ("phase", "time_ns", "request_id", "tool"):
        base.pop(key)
    base["pid"] = os.getpid()
    server = harness_v10.Server.__new__(harness_v10.Server)
    server.work = tmp_path
    server._native_expected = expected
    server._native_generation = 1
    server._native_active = True
    server._save_verification_bar({"passed": True})
    monkeypatch.setattr(harness_v10, "die_if_wedged", lambda name: None)
    return server, base, output


@pytest.mark.parametrize("phase", ["before", "after"])
def test_runtime_mismatch_invalidates_an_already_passed_bar(monkeypatch, tmp_path, phase):
    server, base, output = _server(tmp_path, monkeypatch)
    captures, calls = [], []

    def capture(expected, generation):
        captures.append(generation)
        if len(captures) == (1 if phase == "before" else 2):
            raise native_runtime.NativeRuntimeError("outside native library")
        return deepcopy(base)

    monkeypatch.setattr(native_runtime, "capture", capture)
    monkeypatch.setattr(server, "call", lambda *args: calls.append(args) or {"status": "read"})
    result = server.handle(_request())
    assert result["isError"] is True
    assert len(calls) == (0 if phase == "before" else 1)
    assert json.loads((tmp_path / "verification-bar.json").read_text())["passed"] is False
    assert infrastructure_failure.reason(tmp_path).startswith("native_runtime:")
    assert output.read_bytes() == b"saved synthetic checkpoint; no CAD geometry"
    infrastructure_failure.clear(tmp_path)
    assert infrastructure_failure.reason(tmp_path).startswith("native_runtime:")


def test_post_bank_mapping_failure_preserves_output_but_revokes_completion(monkeypatch, tmp_path):
    server, base, output = _server(tmp_path, monkeypatch)
    captures = []

    def capture(*args):
        captures.append(1)
        if len(captures) == 2:
            raise native_runtime.NativeRuntimeError("mapped native bytes changed")
        return deepcopy(base)

    def bank(*args):
        output.write_bytes(b"new saved candidate bytes")
        return {"banked": True}

    monkeypatch.setattr(native_runtime, "capture", capture)
    monkeypatch.setattr(server, "call", bank)
    monkeypatch.setattr(server, "_write_verification_bar", lambda: server._save_verification_bar({"passed": True}))
    assert server.handle(_request(tool="bank_candidate"))["isError"] is True
    assert output.read_bytes() == b"new saved candidate bytes"
    assert json.loads((tmp_path / "verification-bar.json").read_text())["passed"] is False
    assert infrastructure_failure.reason(tmp_path).startswith("native_runtime:")


def test_native_receipt_persistence_loss_is_terminal_even_with_valid_mappings(monkeypatch, tmp_path):
    server, base, output = _server(tmp_path, monkeypatch)
    foreign = tmp_path / "foreign.jsonl"
    foreign.write_bytes(b"preserve foreign file")
    monkeypatch.setattr(native_runtime, "capture", lambda *args: deepcopy(base))

    def read(*args):
        path = tmp_path / "native-runtime.jsonl"
        path.unlink()
        path.symlink_to(foreign)
        return {"status": "read"}

    monkeypatch.setattr(server, "call", read)
    assert server.handle(_request())["isError"] is True
    assert foreign.read_bytes() == b"preserve foreign file"
    assert output.exists()
    assert infrastructure_failure.reason(tmp_path).startswith("native_runtime:")
    assert json.loads((tmp_path / "verification-bar.json").read_text())["passed"] is False


def test_native_failure_persistence_loss_uses_terminal_exit_code(monkeypatch, tmp_path):
    server, _, _ = _server(tmp_path, monkeypatch)

    def disk_full(*args):
        raise OSError("disk full")

    monkeypatch.setattr(infrastructure_failure, "record", disk_full)
    with pytest.raises(SystemExit) as error:
        server._native_failure(native_runtime.NativeRuntimeError("mismatch"))
    assert error.value.code == 72


def test_memory_exhaustion_in_post_call_audit_retains_fatal_policy(monkeypatch, tmp_path):
    server, base, _ = _server(tmp_path, monkeypatch)
    captures = []

    def capture(*args):
        captures.append(1)
        if len(captures) == 2:
            raise MemoryError("allocation refused")
        return deepcopy(base)

    def exit_process(code):
        raise SystemExit(code)

    monkeypatch.setattr(native_runtime, "capture", capture)
    monkeypatch.setattr(server, "call", lambda *args: {"status": "read"})
    monkeypatch.setattr(harness_v10.os, "_exit", exit_process)
    with pytest.raises(SystemExit) as error:
        server.handle(_request())
    assert error.value.code == 70


@pytest.mark.parametrize("flag", [True, "false", 1])
def test_bound_bank_requires_a_successful_typed_response(tmp_path, flag):
    from cadai.v10.runtime_evidence import verify_native_evidence
    expected = synthetic_expected(tmp_path)
    output = tmp_path / "output.step"
    output.write_bytes(b"synthetic output")
    write_native_evidence(tmp_path, expected, output)
    events = [json.loads(line) for line in (tmp_path / "kernel-events.jsonl").read_text().splitlines()]
    events[-1]["tool_error"] = flag
    (tmp_path / "kernel-events.jsonl").write_text("".join(json.dumps(event) + "\n" for event in events))
    import hashlib
    with pytest.raises(ValueError):
        verify_native_evidence(tmp_path, expected, hashlib.sha256(output.read_bytes()).hexdigest())


class _Worker:
    def __init__(self, command, root, environment, fail=False):
        self.process = SimpleNamespace(pid=4312)
        self.environment = environment
        self.closed = 0
        self.calls = []
        self.fail = fail

    def exchange(self, request):
        self.calls.append(request)
        if self.fail and request["method"] == "tools/call":
            raise WorkerExited(72)
        return {"id": request.get("id"), "result": {}}

    def close(self):
        self.closed += 1


def test_native_failure_exit_cannot_start_a_replacement_worker(tmp_path):
    workers = []

    def factory(*args):
        worker = _Worker(*args, fail=True)
        workers.append(worker)
        return worker

    supervisor = Supervisor([], tmp_path, tmp_path, environment={}, worker_factory=factory)
    for identity in (1, 2):
        with pytest.raises(RuntimeError, match="Terminal infrastructure failure"):
            supervisor.handle(_request(identity))
    assert len(workers) == 1 and workers[0].closed == 1
    assert infrastructure_failure.reason(tmp_path).startswith("native_runtime:")


@pytest.mark.parametrize("exit_code, signalled", [(72, False), (73, False), (-15, True)])
def test_eof_classification_uses_reaped_status_and_refuses_uncertain_recovery(tmp_path, exit_code, signalled):
    workers = []

    class EOFWorker(_Worker):
        def exchange(self, request):
            if request["method"] == "tools/call":
                raise WorkerExited(None)
            return super().exchange(request)

        def close(self):
            self.process.returncode = exit_code
            self.shutdown_signalled = signalled
            super().close()

    def factory(*args):
        worker = EOFWorker(*args)
        workers.append(worker)
        return worker

    supervisor = Supervisor([], tmp_path, tmp_path, environment={}, worker_factory=factory)
    for identity in (1, 2):
        with pytest.raises(RuntimeError, match="Terminal infrastructure failure"):
            supervisor.handle(_request(identity))
    assert len(workers) == 1 and workers[0].closed == 1
    event = [json.loads(line) for line in (tmp_path / "kernel-events.jsonl").read_text().splitlines()
             if json.loads(line)["kind"] == "worker_exited"][0]
    assert event["exit_code"] == exit_code and event["reported_exit_code"] is None


def test_cli_supervisor_relaunch_cannot_reuse_a_generation(tmp_path):
    workers = []

    def factory(*args):
        worker = _Worker(*args)
        workers.append(worker)
        return worker

    for generation in (1, 2):
        supervisor = Supervisor([], tmp_path, tmp_path, environment={}, worker_factory=factory)
        supervisor.handle({"id": 1, "method": "initialize"})
        assert supervisor.generation == generation
        assert workers[-1].environment["V10_KERNEL_GENERATION"] == str(generation)
        supervisor.close()
    starts = [json.loads(line) for line in (tmp_path / "kernel-events.jsonl").read_text().splitlines()
              if json.loads(line)["kind"] == "worker_started"]
    assert [row["generation"] for row in starts] == [1, 2]
    assert [row["resume_session"] for row in starts] == [False, True]


def test_board_declaration_change_stops_before_expected_artifact_write(monkeypatch, tmp_path):
    from cadai.v10 import runtime_evidence
    expected = synthetic_expected(tmp_path)
    monkeypatch.setattr(runtime_evidence, "installed_inventory", lambda: expected)
    monkeypatch.setenv("V10_NATIVE_EXPECTED_SHA256", "0" * 64)
    with pytest.raises(ValueError, match="board's launch declaration"):
        runtime_evidence.prepare_expected(tmp_path)
    assert not (tmp_path / "native-runtime-expected.json").exists()


@pytest.mark.parametrize("secondary_record_failure", [False, True])
@pytest.mark.parametrize("tool", ["record_requirements", "record_features", "record_sections"])
def test_reading_publication_exit_stops_without_replay_or_worker_replacement(
        tmp_path, monkeypatch, secondary_record_failure, tool):
    output = tmp_path / "output.step"
    output.write_bytes(b"own banked checkpoint; no CAD geometry")
    workers = []

    class RequirementWorker(_Worker):
        def exchange(self, request):
            self.calls.append(request)
            if request["method"] == "tools/call":
                raise WorkerExited(73)
            return {"id": request.get("id"), "result": {}}

    def factory(*args):
        worker = RequirementWorker(*args)
        workers.append(worker)
        return worker

    if secondary_record_failure:
        def unavailable_failure_record(*args, **kwargs):
            raise OSError("constructed secondary terminal record failure")
        monkeypatch.setattr(infrastructure_failure, "record", unavailable_failure_record)
    supervisor = Supervisor([], tmp_path, tmp_path, environment={}, worker_factory=factory)
    with pytest.raises(RuntimeError):
        supervisor.handle(_request(tool=tool))
    assert supervisor._terminal_failure
    for identity in (2, 3):
        with pytest.raises(RuntimeError, match="Terminal infrastructure failure"):
            supervisor.handle(_request(identity, tool="completion_status"))
    assert len(workers) == 1 and workers[0].closed == 1
    assert [request["params"]["name"] for request in workers[0].calls
            if request["method"] == "tools/call"] == [tool]
    exits = [row for line in (tmp_path / "kernel-events.jsonl").read_text().splitlines()
             if (row := json.loads(line))["kind"] == "worker_exited"]
    assert len(exits) == 1 and exits[0]["exit_code"] == 73 and exits[0]["replayed"] is False
    assert json.loads((tmp_path / "verification-bar.json").read_text())["passed"] is False
    if secondary_record_failure:
        assert not (tmp_path / "infrastructure-failure.json").exists()
        assert infrastructure_failure.reason(tmp_path).startswith("reading_inventory:")
    else:
        assert infrastructure_failure.reason(tmp_path).startswith("reading_inventory:")
        infrastructure_failure.clear(tmp_path)
        assert infrastructure_failure.reason(tmp_path).startswith("reading_inventory:")
    assert output.read_bytes() == b"own banked checkpoint; no CAD geometry"
    restarted = Supervisor([], tmp_path, tmp_path, environment={}, worker_factory=factory)
    with pytest.raises(RuntimeError, match="Terminal infrastructure failure"):
        restarted.handle(_request(4, tool="completion_status"))
    assert len(workers) == 1
    from completion_report import bound_report
    from verification_loop_v10 import verification_feedback
    (tmp_path / "verification-bar.json").write_text(json.dumps(bound_report(tmp_path, output)))
    assert "terminal infrastructure failure" in verification_feedback(tmp_path, output)
