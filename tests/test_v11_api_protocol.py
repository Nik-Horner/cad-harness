"""Native driver protocol controls with fake SDKs and own synthetic inputs."""
import copy
import json
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from cadai.v11.providers import AnthropicAdapter, OpenAIAdapter, ToolCall, Turn
from v11_completion_report import bound_report
from scripts import run_v11_api


def response(provider, identity="own-response-1", *, calls=(), refusal=None):
    if provider == "openai":
        output = [{"type": "function_call", "call_id": call_id, "name": "execute",
                   "arguments": '{"code":"own authored operation"}', "status": "completed"}
                  for call_id in calls]
        content = [{"type": "refusal", "refusal": refusal}] if refusal is not None else [
            {"type": "output_text", "text": "Own terminal response."}]
        output.append({"type": "message", "content": content})
        return {"id": identity, "model": "constructed-model", "status": "completed", "output": output}
    blocks = [{"type": "tool_use", "id": call_id, "name": "execute",
               "input": {"code": "own authored operation"}} for call_id in calls]
    blocks.append({"type": "text", "text": refusal if refusal is not None else "Own terminal response."})
    return {"id": identity, "model": "constructed-model", "stop_reason": "refusal" if refusal is not None
            else "tool_use" if calls else "end_turn", "content": blocks}


def driver_run(tmp_path, monkeypatch, provider, responses, *, passed=False, diagnostics=None,
               pass_after=None, turns=1, seam=False):
    inputs = tmp_path / "inputs" / "constructed"
    inputs.mkdir(parents=True)
    (inputs / "input.step").write_bytes(b"Own synthetic declared input; no native CAD")
    (inputs / "description.yaml").write_text(
        "task_type: editing\ndescription: Preserve my authored numeric callout.\ninput_files: [input.step]\n")
    work, tools, requests, connections = tmp_path / "run", [], [], []

    def verification(positive):
        report = bound_report(work, work / "output.step", passed=positive,
                             reasons=[] if positive else ["Known numeric callout remains unresolved."])
        if not positive and diagnostics is not None:
            report["repair_diagnostics"] = copy.deepcopy(diagnostics)
        (work / "verification-bar.json").write_text(json.dumps(report))

    class MCP:
        def __init__(self, cmd, env, err_path, cwd):
            self.closed = False
            connections.append(self)
            Path(err_path).write_text("")
            (work / "output.step").write_bytes(b"Own preserved checkpoint")
            (work / "bank-receipt.json").write_bytes(b"Own preserved receipt")
            verification(passed)

        def request(self, method, params=None, **kwargs):
            if method == "initialize":
                return {}
            if method == "tools/list":
                return {"tools": [{"name": "execute", "inputSchema": {"type": "object"}}]}
            tools.append(copy.deepcopy(params))
            if pass_after is not None and len(tools) == pass_after:
                verification(True)
            return {"content": [{"type": "text", "text": "Own checked operation."}]}

        def close(self):
            self.closed = True

    class SDKResponse:
        def __init__(self, raw):
            self.raw = raw

        def model_dump(self, **kwargs):
            return copy.deepcopy(self.raw)

    def native_request(**kwargs):
        requests.append(copy.deepcopy(kwargs))
        assert len(requests) <= len(responses), "Terminal protocol/refusal failure must not request another response"
        return SDKResponse(responses[len(requests) - 1])

    class Stream:
        def __init__(self, **kwargs):
            self.response = native_request(**kwargs)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def get_final_message(self):
            return self.response

    if seam:
        class Adapter:
            def tools(self, raw):
                return raw

            def respond(self, prompt, pending, tools):
                requests.append(copy.deepcopy(pending))
                assert len(requests) <= len(responses)
                return copy.deepcopy(responses[len(requests) - 1])
        adapter = Adapter()
    elif provider == "openai":
        client = SimpleNamespace(responses=SimpleNamespace(create=native_request))
        adapter = OpenAIAdapter(client, "constructed-model", "high", 1000)
    else:
        client = SimpleNamespace(messages=SimpleNamespace(stream=Stream))
        adapter = AnthropicAdapter(client, "constructed-model", "high", 1000)
    monkeypatch.setattr(run_v11_api, "BENCH", inputs.parent)
    monkeypatch.setattr(run_v11_api, "StdioMCP", MCP)
    monkeypatch.setattr(run_v11_api, "make_adapter", lambda *args: adapter)
    monkeypatch.setattr("scripts.run_v11_api._gate_step", lambda *args: (True, "Own synthetic gate"))
    monkeypatch.setattr("cadai.v11.validity_gate.preflight", lambda *args, **kwargs: {})
    monkeypatch.setattr("cadai.v11.runtime_evidence.prepare_expected", lambda *args: {})
    monkeypatch.setenv("OPENAI_API_KEY" if provider == "openai" else "ANTHROPIC_API_KEY", "fake-test-value")
    def no_deadline(*args, **kwargs):
        raise AssertionError("No geometry watchdog may be introduced by protocol handling")
    monkeypatch.setattr(threading, "Timer", no_deadline)
    monkeypatch.setattr(sys, "argv", ["run_v11_api.py", "--fixture", "constructed", "--out", str(work),
        "--timeout", "0", "--max-turns", str(turns), "--provider", provider, "--model", "constructed-model"])
    return SimpleNamespace(work=work, tools=tools, requests=requests, connections=connections)


def finished(run, exit_code=1):
    if exit_code:
        with pytest.raises(SystemExit) as error:
            run_v11_api.main()
        assert error.value.code == exit_code
    else:
        run_v11_api.main()
    status = json.loads((run.work / "driver-status.json").read_text())
    assert status["driver_returncode"] == exit_code
    assert status["complete"] is (exit_code == 0)
    assert status["deadline_reached"] is False and status["timeout_seconds"] == 0
    assert (run.work / "output.step").read_bytes() == b"Own preserved checkpoint"
    assert (run.work / "bank-receipt.json").read_bytes() == b"Own preserved receipt"
    assert run.connections[0].closed
    native = [json.loads(line) for line in (run.work / "api.jsonl").read_text().splitlines()]
    events = [json.loads(line) for line in (run.work / "cli.jsonl").read_text().splitlines()]
    assert native[-1]["kind"] == "driver_completed" and native[-1]["status"] == status
    return status, native[:-1], events


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
@pytest.mark.parametrize("replay", ["response", "call"])
def test_replayed_native_response_or_call_cannot_mutate_again(tmp_path, monkeypatch, provider, replay):
    first = response(provider, calls=["own-call-1"])
    second = response(provider, "own-response-1" if replay == "response" else "own-response-2",
                      calls=["own-call-1" if replay == "call" else "own-call-2"])
    run = driver_run(tmp_path, monkeypatch, provider, [first, second])
    status, native, events = finished(run)
    assert len(run.tools) == 1 and len(run.requests) == 2
    assert status["provider_protocol_failure"] and status["provider_refusal"] is None
    assert status["continuations"] == 1 and status["interrupted"] is True
    assert [row["response"] for row in native] == [first, second]
    assert any(row["type"] == "provider_protocol_failure" for row in events)


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
def test_duplicate_calls_in_one_native_turn_prevent_the_first_mutation(tmp_path, monkeypatch, provider):
    raw = response(provider, calls=["own-call", "own-call"])
    run = driver_run(tmp_path, monkeypatch, provider, [raw], passed=True)
    status, native, events = finished(run)
    assert run.tools == [] and len(run.requests) == 1
    assert status["provider_protocol_failure"] and status["provider_refusal"] is None
    assert status["verification_bar_passed"] is True and status["continuations"] == 0
    assert native[0]["response"] == raw


@pytest.mark.parametrize("stop_reason", ["model_context_window_exceeded", "pause_turn", "unknown_stop"])
@pytest.mark.parametrize("passed", [False, True])
def test_anthropic_unsupported_terminal_reason_cannot_complete_or_retry(
        tmp_path, monkeypatch, stop_reason, passed):
    raw = response("anthropic")
    raw["stop_reason"] = stop_reason
    run = driver_run(tmp_path, monkeypatch, "anthropic", [raw], passed=passed)
    adapter = run_v11_api.make_adapter(None, None, None, None)
    status, native, events = finished(run)
    assert run.tools == [] and len(run.requests) == 1
    assert status["provider_protocol_failure"] and stop_reason in status["provider_protocol_failure"]
    assert status["provider_refusal"] is None and status["continuations"] == 0
    assert status["verification_bar_passed"] is passed and status["interrupted"] is True
    assert [row["response"] for row in native] == [raw]
    assert adapter.messages == [] and adapter.awaiting == []
    assert any(row["type"] == "provider_protocol_failure" for row in events)


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
@pytest.mark.parametrize("call_id", [None, "", " ", 17, True])
def test_malformed_native_call_id_is_preserved_and_never_dispatched(tmp_path, monkeypatch, provider, call_id):
    raw = response(provider, calls=[call_id])
    run = driver_run(tmp_path, monkeypatch, provider, [raw], passed=True)
    status, native, events = finished(run)
    assert run.tools == [] and len(run.requests) == 1
    assert status["provider_protocol_failure"] and status["continuations"] == 0
    assert native[0]["response"] == raw


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
@pytest.mark.parametrize("identity", [None, "", " ", 17, True])
@pytest.mark.parametrize("seam", [False, True])
def test_malformed_response_identity_cannot_pass_and_keeps_native_evidence(
        tmp_path, monkeypatch, provider, identity, seam):
    raw = response(provider, identity, calls=["own-call"])
    turn = Turn(identity, "constructed-model", {}, [ToolCall("own-call", "execute",
        '{"code":"own authored operation"}' if provider == "openai" else {"code": "own authored operation"})],
        [], "completed" if provider == "openai" else "tool_use", raw)
    run = driver_run(tmp_path, monkeypatch, provider, [turn if seam else raw], passed=True, seam=seam)
    status, native, events = finished(run)
    assert run.tools == [] and len(run.requests) == 1
    assert status["provider_protocol_failure"] and status["verification_bar_passed"] is True
    assert native[0]["response"] == raw


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
@pytest.mark.parametrize("damage", ["missing_name", "missing_arguments", "malformed_inventory"])
def test_native_parse_failure_keeps_raw_and_never_resumes(tmp_path, monkeypatch, provider, damage):
    raw = response(provider, calls=["own-call"])
    key = "output" if provider == "openai" else "content"
    if damage == "malformed_inventory":
        raw[key] = None
    else:
        del raw[key][0]["name" if damage == "missing_name" else
                        "arguments" if provider == "openai" else "input"]
    run = driver_run(tmp_path, monkeypatch, provider, [raw], passed=True)
    status, native, events = finished(run)
    assert run.tools == [] and len(run.requests) == 1
    assert status["provider_protocol_failure"] and status["continuations"] == 0
    assert native[0]["response"] == raw
    assert any(row["type"] == "api_error" for row in events)


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
@pytest.mark.parametrize("passed", [False, True])
def test_structured_native_refusal_is_terminal_even_with_a_passing_bar(tmp_path, monkeypatch, provider, passed):
    raw = response(provider, refusal="Own explicit structured refusal.")
    run = driver_run(tmp_path, monkeypatch, provider, [raw], passed=passed)
    status, native, events = finished(run)
    assert run.tools == [] and len(run.requests) == 1
    assert status["provider_protocol_failure"] is None and status["provider_refusal"]
    assert status["continuations"] == 0 and status["verification_bar_passed"] is passed
    assert native[0]["response"] == raw
    assert any(row["type"] == "provider_refusal" for row in events)


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
def test_refusal_with_calls_is_preserved_without_dispatch(tmp_path, monkeypatch, provider):
    raw = response(provider, calls=["own-call"], refusal="Own structured refusal with pending call.")
    run = driver_run(tmp_path, monkeypatch, provider, [raw], passed=True)
    status, native, events = finished(run)
    assert run.tools == [] and len(run.requests) == 1
    assert status["provider_refusal"] and status["continuations"] == 0
    assert native[0]["response"] == raw


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
def test_valid_response_chain_continues_without_a_deadline_and_retains_numeric_feedback(
        tmp_path, monkeypatch, provider):
    from cadai.v11.dimension_coverage import verified_coverage
    from cadai.v11.repair_diagnostics import diagnostic_page
    def quantity(reference, **facts):
        return {"expected": 12., "observed": 12.001, "unit": "mm", "resolution": .0001,
                "expected_resolution": 1e-12, "frame": "own-world",
                "check": {"kind": "feature", "id": "own-width"}, "scope": "Own synthetic numeric fact"}
    monkeypatch.setattr("cadai.v11.dimension_measurement._resolve_quantity", quantity)
    reading = {"id": "own-width-callout", "v": 14., "labels": "Own 14 mm width",
        "source": {"sheet": 1, "view": "own side", "callout": "14 mm"},
        "measurement": {"unit": "mm", "tolerance": .01, "expression": {
            "kind": "feature", "id": "own-width", "member_id": "own-body", "metric": "extent", "axis": "x"}}}
    owner = {"id": "own-width-requirement", "status": "checked", "dimension_ids": ["own-width-callout"],
        "checks": [{"kind": "feature", "id": "own-width"}], "verification": {"status": "consistent"}}
    coverage = verified_coverage([reading], [owner])
    feature = {"features": [{"id": "own-width", "status": "sampled_consistent", "quantity": 1,
        "members": [{"id": "own-body", "status": "sampled_consistent", "checks": []}]}], "protected_points": []}
    diagnostics = diagnostic_page({"status": "unresolved", "entries": [owner], "dimension_coverage": coverage},
                                  feature_report=feature)
    first = response(provider)
    # Prose about difficulty is not the provider's structured refusal protocol.
    content = first["output"][0]["content"] if provider == "openai" else first["content"]
    content[0]["text"] = "I cannot finish yet; I need to inspect the numeric issue."
    responses = [first, response(provider, "own-response-2", calls=["own-call"]),
                 response(provider, "own-response-3")]
    run = driver_run(tmp_path, monkeypatch, provider, responses, diagnostics=diagnostics, pass_after=1, turns=2)
    status, native, events = finished(run, 0)
    assert len(run.tools) == 1 and len(run.requests) == 3
    assert status["provider_refusal"] is status["provider_protocol_failure"] is None
    assert status["continuations"] == 1 and status["verification_bar_passed"] is True
    assert [row["response"] for row in native] == responses
    pending = run.requests[1]["input"] if provider == "openai" else run.requests[1]["messages"][-1]["content"]
    encoded = json.dumps(pending)
    assert 'source_value' in encoded and 'expected_value' in encoded and 'observed_value' in encoded
    assert '14.0' in encoded and '12.001' in encoded and '0.0001' in encoded
    assert 'native_resolution' in encoded and 'own-width-callout' in encoded
    if provider == "openai":
        assert run.requests[1]["previous_response_id"] == "own-response-1"
        assert run.requests[2]["previous_response_id"] == "own-response-2"
    else:
        assert len(run.requests[1]["messages"]) == 3
        assert run.requests[2]["messages"][-1]["content"][0]["type"] == "tool_result"
