"""Rejected-response audit controls with fake SDKs; no CAD or network calls."""
import pytest

from test_v10_api_protocol import driver_run, finished, response
from cadai.v10.request_journal import reconstruct


def assert_exact_rejected_response(run, native, provider, raw):
    assert len(native) == 1
    event = native[0]
    assert {key: event[key] for key in ("provider", "turn", "response")} == {
        "provider": provider, "turn": 1, "response": raw}
    assert event["time_ns"] > 0 and event["monotonic_ns"] > 0 and event["elapsed_s"] >= 0
    assert reconstruct(run.work, event["request"]) == run.requests[0]


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
@pytest.mark.parametrize("model", ["constructed-model", "another-observed-model"])
@pytest.mark.parametrize("damage", ["missing-name", "missing-arguments", "missing-response-id", "nonterminal-status"])
def test_observed_model_survives_native_parser_rejection_without_dispatch(
        tmp_path, monkeypatch, provider, model, damage):
    raw = response(provider, calls=["own-call"])
    raw["model"] = model
    block = raw["output" if provider == "openai" else "content"][0]
    if damage == "missing-name":
        del block["name"]
    elif damage == "missing-arguments":
        del block["arguments" if provider == "openai" else "input"]
    elif damage == "missing-response-id":
        del raw["id"]
    else:
        raw["status" if provider == "openai" else "stop_reason"] = "in_progress" if provider == "openai" else None
    run = driver_run(tmp_path, monkeypatch, provider, [raw], passed=True)
    status, native, events = finished(run)
    assert status["models_observed"] == [model]
    assert status["model_requested"] == "constructed-model"
    assert status["provider_protocol_failure"]
    assert status["interrupted"] is True and status["verification_bar_passed"] is True
    assert status["turns"] == 1 and status["tool_calls"] == status["continuations"] == 0
    assert run.tools == [] and len(run.requests) == 1
    assert_exact_rejected_response(run, native, provider, raw)
    assert any(event["type"] == "provider_protocol_failure" for event in events)


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
@pytest.mark.parametrize("model", [None, "", " ", 17, True, ["constructed-model"]])
def test_malformed_observed_model_is_archived_without_configuration_fallback(
        tmp_path, monkeypatch, provider, model):
    raw = response(provider, calls=["own-call"])
    raw["model"] = model
    run = driver_run(tmp_path, monkeypatch, provider, [raw], passed=True)
    status, native, events = finished(run)
    assert status["models_observed"] == []
    assert status["model_requested"] == "constructed-model"
    assert status["provider_protocol_failure"]
    assert status["interrupted"] is True and status["continuations"] == 0
    assert run.tools == [] and len(run.requests) == 1
    assert_exact_rejected_response(run, native, provider, raw)
