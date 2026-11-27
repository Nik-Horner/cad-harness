"""Both native API driver lifecycles with fake adapters and MCP transport."""
import hashlib
import json
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import run_v10_api, toolloop_v10
from cadai.v10.infrastructure_failure import record
from cadai.v10.providers import ToolCall, Turn
from completion_report import bound_report


def native_turn(provider, identity, model, calls, texts):
    """Own fake SDK response with the same native and parsed call inventory."""
    if provider == "openai":
        output = [{"type": "function_call", "call_id": call.call_id, "name": call.name,
                   "arguments": json.dumps(call.arguments), "status": "completed"} for call in calls]
        output += [{"type": "message", "content": [{"type": "output_text", "text": text} for text in texts]}] if texts else []
        raw = {"id": identity, "model": model, "object": "response", "status": "completed", "output": output}
        calls = [ToolCall(item["call_id"], item["name"], item["arguments"])
                 for item in output if item["type"] == "function_call"]
        status = "completed"
    else:
        content = [{"type": "tool_use", "id": call.call_id, "name": call.name, "input": call.arguments} for call in calls]
        content += [{"type": "text", "text": text} for text in texts]
        status = "tool_use" if calls else "end_turn"
        raw = {"id": identity, "model": model, "type": "message", "role": "assistant",
               "stop_reason": status, "content": content}
    return Turn(identity, model, {}, calls, texts, status, raw)


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
@pytest.mark.parametrize("failure", [True, False])
def test_native_api_stops_terminal_loader_failure_but_continues_geometric_repair(
        tmp_path, monkeypatch, provider, failure):
    inputs = tmp_path / "inputs" / "constructed"
    inputs.mkdir(parents=True)
    (inputs / "input.step").write_bytes(b"constructed input placeholder")
    (inputs / "description.yaml").write_text(
        "task_type: editing\ndescription: Add a bore to a constructed block.\ninput_files: [input.step]\n")
    work = tmp_path / "run"
    tool_requests, adapter_requests = [], []

    def verification(passed):
        output = work / "output.step"
        output.write_bytes(b"own checkpoint")
        (work / "verification-bar.json").write_text(json.dumps(bound_report(
            work, output, passed=passed, reasons=[] if passed else ["One geometric check remains."])))

    class MCP:
        def __init__(self, *args):
            self.closed = False
            verification(False)

        def request(self, method, params=None, **kwargs):
            if method == "initialize":
                return {}
            if method == "tools/list":
                return {"tools": [{"name": name, "inputSchema": {"type": "object"}}
                                  for name in ["load_input", "execute"]]}
            tool_requests.append(params["name"])
            if failure:
                record(work, "load_input", "AttributeError: unavailable shape API")
            elif len(tool_requests) == 2:
                verification(True)
            return {"isError": failure or len(tool_requests) == 1,
                    "content": [{"type": "text", "text": "test tool response"}]}

        def close(self):
            self.closed = True

    class Adapter:
        def respond(self, prompt, pending, tools):
            adapter_requests.append(pending)
            number = len(adapter_requests)
            calls = []
            if failure:
                calls = [ToolCall("c1", "load_input", {}), ToolCall("c2", "execute", {"code": "must not run"})]
            elif number % 2:
                calls = [ToolCall(f"c{number}", "execute", {"code": "constructed geometry"})]
            return native_turn(provider, f"r{number}", "constructed-model", calls,
                               [] if calls else ["episode finished"])

    monkeypatch.setattr(run_v10_api, "BENCH", inputs.parent)
    monkeypatch.setattr(run_v10_api, "StdioMCP", MCP)
    monkeypatch.setattr(run_v10_api, "make_adapter", lambda *args: Adapter())
    monkeypatch.setattr(toolloop_v10, "_gate_step", lambda path: (True, "test gate"))
    monkeypatch.setattr("cadai.v10.validity_gate.preflight", lambda *a, **k: {"source_revision": "test-validator"})
    monkeypatch.setenv("OPENAI_API_KEY" if provider == "openai" else "ANTHROPIC_API_KEY", "fake-test-value")
    def no_deadline(*args, **kwargs):
        raise AssertionError("timeout zero must not create a watchdog")
    monkeypatch.setattr(threading, "Timer", no_deadline)
    monkeypatch.setattr(sys, "argv", ["run_v10_api.py", "--fixture", "constructed",
        "--out", str(work), "--timeout", "0", "--provider", provider, "--model", "constructed-model"])
    if failure:
        with pytest.raises(SystemExit) as error:
            run_v10_api.main()
        assert error.value.code == 1
        assert tool_requests == ["load_input"]
        assert len(adapter_requests) == 1
    else:
        run_v10_api.main()
        assert tool_requests == ["execute", "execute"]
        assert len(adapter_requests) == 4
    status = json.loads((work / "driver-status.json").read_text())
    flags = json.loads((work / "mcp.json").read_text())["mcpServers"]["cad"]["env"]
    assert flags["HARNESS_INSTRUCTION_SHA256"] == hashlib.sha256(
        b"Add a bore to a constructed block.").hexdigest()
    assert status["complete"] is (not failure)
    assert status["driver_returncode"] == int(failure)
    assert status["continuations"] == (0 if failure else 1)
    assert status["deadline_reached"] is False
    assert (work / "output.step").read_bytes() == b"own checkpoint"


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
@pytest.mark.parametrize("response_kind", ["tool", "terminal"])
@pytest.mark.parametrize("observed", ["constructed-model", "constructed-model-20261002", "unexpected-model"])
def test_native_api_checks_observed_model_before_dispatch_or_completion(
        tmp_path, monkeypatch, provider, response_kind, observed):
    work, tool_requests, adapter_requests, native_responses = _model_identity_run(
        tmp_path, monkeypatch, provider, response_kind, [observed])
    mismatch = observed == "unexpected-model"
    if mismatch:
        with pytest.raises(SystemExit) as error:
            run_v10_api.main()
        assert error.value.code == 1
    else:
        run_v10_api.main()
    status = json.loads((work / "driver-status.json").read_text())
    events = [json.loads(line) for line in (work / "api.jsonl").read_text().splitlines()]
    assert events[0]["response"] == native_responses[0]
    assert events[-1]["kind"] == "driver_completed"
    assert events[-1]["status"] == status
    assert status["complete"] is (not mismatch)
    assert status["driver_returncode"] == int(mismatch)
    assert status["models_observed"] == [observed]
    assert status["deadline_reached"] is False
    assert status["timeout_seconds"] == 0
    assert status["continuations"] == 0
    if mismatch:
        assert status["interrupted"] is True
        assert "unexpected-model" in status["model_identity_failure"]
        assert "constructed-model" in status["model_identity_failure"]
        assert tool_requests == []
        assert len(adapter_requests) == 1
    else:
        assert status["model_identity_failure"] is None
        assert tool_requests == (["execute"] if response_kind == "tool" else [])
        assert len(adapter_requests) == 1
    assert (work / "output.step").read_bytes() == b"own banked checkpoint"
    assert (work / "bank-receipt.json").read_bytes() == b"own prior bank receipt"


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
@pytest.mark.parametrize("response_kind", ["tool", "terminal"])
def test_native_api_refuses_model_change_in_a_verification_continuation(
        tmp_path, monkeypatch, provider, response_kind):
    work, tool_requests, adapter_requests, native_responses = _model_identity_run(
        tmp_path, monkeypatch, provider, response_kind,
        ["constructed-model", "unexpected-model"])
    with pytest.raises(SystemExit) as error:
        run_v10_api.main()
    assert error.value.code == 1
    status = json.loads((work / "driver-status.json").read_text())
    events = [json.loads(line) for line in (work / "api.jsonl").read_text().splitlines()]
    assert [event["response"] for event in events[:-1]] == native_responses
    assert status["complete"] is False
    assert status["continuations"] == 1
    assert status["turns"] == len(adapter_requests) == 2
    assert status["model_identity_failure"]
    assert status["deadline_reached"] is False
    assert tool_requests == ["execute"]
    assert (work / "output.step").read_bytes() == b"own banked checkpoint"
    assert (work / "bank-receipt.json").read_bytes() == b"own prior bank receipt"


def _model_identity_run(tmp_path, monkeypatch, provider, response_kind, observed):
    inputs = tmp_path / "inputs" / "constructed"
    inputs.mkdir(parents=True)
    (inputs / "input.step").write_bytes(b"constructed input placeholder")
    (inputs / "description.yaml").write_text(
        "task_type: editing\ndescription: Add a bore to a constructed block.\ninput_files: [input.step]\n")
    work = tmp_path / "run"
    tool_requests, adapter_requests, native_responses = [], [], []

    def verification(passed):
        (work / "verification-bar.json").write_text(json.dumps(bound_report(
            work, work / "output.step", passed=passed, reasons=[] if passed else ["A geometric check remains."])))

    class MCP:
        def __init__(self, cmd, env, err_path, cwd):
            Path(err_path).write_text("")
            (work / "output.step").write_bytes(b"own banked checkpoint")
            (work / "bank-receipt.json").write_bytes(b"own prior bank receipt")
            verification(response_kind == "terminal" and len(observed) == 1)

        def request(self, method, params=None, **kwargs):
            if method == "initialize":
                return {}
            if method == "tools/list":
                return {"tools": [{"name": "execute", "inputSchema": {"type": "object"}}]}
            tool_requests.append(params["name"])
            # A model change in the next episode must leave verification unresolved.
            verification(len(observed) == 1)
            return {"content": [{"type": "text", "text": "constructed tool result"}]}

        def close(self):
            pass

    class Adapter:
        def respond(self, prompt, pending, tools):
            adapter_requests.append(pending)
            index = len(adapter_requests) - 1
            model = observed[min(index, len(observed) - 1)]
            kind = "tool" if index == 0 and len(observed) > 1 else response_kind
            identity = f"response-{index + 1}"
            calls = [ToolCall(f"call-{index + 1}", "execute", {"code": "constructed geometry"})] if kind == "tool" else []
            turn = native_turn(provider, identity, model, calls, [] if calls else ["Finished."])
            native_responses.append(turn.raw)
            return turn

    monkeypatch.setattr(run_v10_api, "BENCH", inputs.parent)
    monkeypatch.setattr(run_v10_api, "StdioMCP", MCP)
    monkeypatch.setattr(run_v10_api, "make_adapter", lambda *args: Adapter())
    monkeypatch.setattr(toolloop_v10, "_gate_step", lambda path: (True, "constructed gate"))
    monkeypatch.setattr("cadai.v10.validity_gate.preflight", lambda *a, **k: {})
    monkeypatch.setattr("cadai.v10.runtime_evidence.prepare_expected", lambda *args: {})
    monkeypatch.setenv("OPENAI_API_KEY" if provider == "openai" else "ANTHROPIC_API_KEY", "fake-test-value")
    def no_deadline(*args, **kwargs):
        raise AssertionError("timeout zero must not create a watchdog")
    monkeypatch.setattr(threading, "Timer", no_deadline)
    monkeypatch.setattr(sys, "argv", ["run_v10_api.py", "--fixture", "constructed",
        "--out", str(work), "--timeout", "0", "--max-turns", "1", "--provider", provider,
        "--model", "constructed-model"])
    return work, tool_requests, adapter_requests, native_responses


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
def test_native_api_stops_requirement_publication_failure_before_another_tool_or_model_request(
        tmp_path, monkeypatch, provider):
    inputs = tmp_path / "inputs" / "constructed"
    inputs.mkdir(parents=True)
    (inputs / "input.step").write_bytes(b"own declared synthetic input")
    (inputs / "description.yaml").write_text(
        "task_type: editing\ndescription: Preserve the specified rounds.\ninput_files: [input.step]\n")
    work = tmp_path / "run"
    tool_requests, adapter_requests, connections = [], [], []
    attempted = {"schema_version": 1, "inputs": [], "entries": {
        "missing-round": {"id": "missing-round", "source": {"sheet": "edit_instruction", "view": "input datum"},
                          "requirement": "Preserve the specified round", "status": "blocked",
                          "evidence": "Round remains missing", "geometry_revision": 0,
                          "session_epoch": 1, "history": []}}}

    class MCP:
        def __init__(self, cmd, env, err_path, cwd):
            self.closed = False
            connections.append(self)
            Path(err_path).write_text("")
            (work / "output.step").write_bytes(b"own prior banked checkpoint")
            (work / "bank-receipt.json").write_bytes(b"own prior bank receipt")
            (work / "verification-bar.json").write_text(json.dumps(bound_report(work, work / "output.step")))

        def request(self, method, params=None, **kwargs):
            if method == "initialize":
                return {}
            if method == "tools/list":
                return {"tools": [{"name": name, "inputSchema": {"type": "object"}}
                                  for name in ["record_requirements", "execute"]]}
            tool_requests.append(params["name"])
            assert params["name"] == "record_requirements"
            record(work, "requirement_inventory", "Pending requirement receipt could not be saved",
                   details={"requirements": attempted})
            return {"isError": True, "content": [{"type": "text", "text": "Requirement persistence failed"}]}

        def close(self):
            self.closed = True

    class Adapter:
        def respond(self, prompt, pending, tools):
            adapter_requests.append(pending)
            assert len(adapter_requests) == 1, "Terminal requirement failure must stop model requests"
            calls = [ToolCall("c1", "record_requirements", {"entries": [attempted["entries"]["missing-round"]]}),
                     ToolCall("c2", "execute", {"code": "must not run"})]
            return native_turn(provider, "r1", "constructed-model", calls, [])

    monkeypatch.setattr(run_v10_api, "BENCH", inputs.parent)
    monkeypatch.setattr(run_v10_api, "StdioMCP", MCP)
    monkeypatch.setattr(run_v10_api, "make_adapter", lambda *args: Adapter())
    monkeypatch.setattr(toolloop_v10, "_gate_step", lambda path: (True, "constructed gate"))
    monkeypatch.setattr("cadai.v10.validity_gate.preflight", lambda *a, **k: {})
    monkeypatch.setattr("cadai.v10.runtime_evidence.prepare_expected", lambda *args: {})
    monkeypatch.setenv("OPENAI_API_KEY" if provider == "openai" else "ANTHROPIC_API_KEY", "fake-test-value")

    def no_deadline(*args, **kwargs):
        raise AssertionError("timeout zero must not create a watchdog")

    monkeypatch.setattr(threading, "Timer", no_deadline)
    monkeypatch.setattr(sys, "argv", ["run_v10_api.py", "--fixture", "constructed",
        "--out", str(work), "--timeout", "0", "--max-turns", "3", "--provider", provider,
        "--model", "constructed-model"])
    with pytest.raises(SystemExit) as error:
        run_v10_api.main()
    assert error.value.code == 1
    assert tool_requests == ["record_requirements"] and len(adapter_requests) == 1
    assert connections[0].closed
    status = json.loads((work / "driver-status.json").read_text())
    assert status["complete"] is False and status["driver_returncode"] == 1
    assert status["continuations"] == 0 and status["deadline_reached"] is False
    assert status["verification_bar_passed"] is False
    assert status["terminal_infrastructure_failure"].startswith("requirement_inventory:")
    marker = json.loads((work / "infrastructure-failure.json").read_text())
    assert marker["details"]["requirements"] == attempted
    assert (work / "output.step").read_bytes() == b"own prior banked checkpoint"
    assert (work / "bank-receipt.json").read_bytes() == b"own prior bank receipt"
