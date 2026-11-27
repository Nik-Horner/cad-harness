"""CLI driver lifecycle through fake processes; no model or benchmark inputs."""
import hashlib
import io
import json
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import run_v10, toolloop_v10
from cadai.v10.infrastructure_failure import record
from completion_report import bound_report


@pytest.mark.parametrize("case,expected_processes,expected_exit", [
    ("loader_failure", 1, 1), ("client_error", 1, 1),
    ("geometry_repair", 2, 0), ("episode_cap", 2, 0), ("gate_failed", 1, 1),
])
def test_cli_distinguishes_failed_infrastructure_from_unfinished_geometry(
        tmp_path, monkeypatch, case, expected_processes, expected_exit):
    inputs = tmp_path / "inputs" / "constructed"
    inputs.mkdir(parents=True)
    (inputs / "input.step").write_bytes(b"constructed input placeholder")
    (inputs / "description.yaml").write_text(
        "task_type: editing\ndescription: Add a through bore to a constructed block.\n"
        "input_files: [input.step]\n")
    work = tmp_path / "run"
    executable = tmp_path / "fake-cli"
    executable.touch()
    monkeypatch.setattr(run_v10, "BENCH", inputs.parent)
    monkeypatch.setattr(run_v10.subprocess, "check_output", lambda *a, **k: "2.1.999 fake")
    monkeypatch.setattr("shutil.which", lambda name: str(executable))
    monkeypatch.setattr(toolloop_v10, "_gate_step", lambda path: (case != "gate_failed", "test gate"))
    monkeypatch.setattr("cadai.v10.validity_gate.preflight", lambda *a, **k: {"source_revision": "test-validator"})

    def no_deadline(*args, **kwargs):
        raise AssertionError("A fixture with timeout zero must not create a watchdog")
    monkeypatch.setattr(threading, "Timer", no_deadline)
    processes = []

    class Process:
        def __init__(self, command, **kwargs):
            self.command = command
            self.returncode = 0
            self.stdin = io.StringIO()
            processes.append(self)
            output = work / "output.step"
            output.write_bytes(b"own checkpoint")
            passed = case not in ("geometry_repair", "episode_cap") or len(processes) == 2
            (work / "verification-bar.json").write_text(json.dumps(bound_report(
                work, output, passed=passed, reasons=[] if passed else ["One geometric requirement remains."])))
            if case == "loader_failure":
                record(work, "load_input", "AttributeError: unavailable shape API")
            capped = case == "episode_cap" and len(processes) == 1
            self.stdout = io.StringIO(json.dumps({"type": "result", "num_turns": 1,
                "is_error": case == "client_error" or capped,
                "subtype": "error_max_turns" if capped else "success", "result": "test response"}) + "\n")

        def wait(self):
            return self.returncode

        def poll(self):
            return self.returncode

    monkeypatch.setattr(run_v10.subprocess, "Popen", Process)
    monkeypatch.setattr(sys, "argv", ["run_v10.py", "--fixture", "constructed",
                                     "--out", str(work), "--timeout", "0", "--prompt", "ours"])
    if expected_exit:
        with pytest.raises(SystemExit) as error:
            run_v10.main()
        assert error.value.code == expected_exit
    else:
        run_v10.main()
    assert len(processes) == expected_processes
    flags = json.loads((work / "mcp.json").read_text())["mcpServers"]["cad"]["env"]
    assert flags["HARNESS_INSTRUCTION_SHA256"] == hashlib.sha256(
        b"Add a through bore to a constructed block.").hexdigest()
    status = json.loads((work / "driver-status.json").read_text())
    assert status["complete"] is (expected_exit == 0)
    assert status["driver_returncode"] == expected_exit
    assert status["deadline_reached"] is False
    assert (work / "output.step").read_bytes() == b"own checkpoint"
    if expected_processes == 2:
        first, resumed = processes[0].command, processes[1].command
        assert resumed[resumed.index("--resume") + 1] == first[first.index("--session-id") + 1]
