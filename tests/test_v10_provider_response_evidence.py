"""Rejected native response evidence and adapter state using fake SDKs only."""
import copy
from types import SimpleNamespace

import pytest

from cadai.v10.providers import AnthropicAdapter, OpenAIAdapter, ProviderResponseError


def task(text="Own authored task"):
    return {"role": "user", "content": [{"type": "input_text", "text": text}]}


def native(provider, *, identity="own-response", call=False, text="Own terminal text"):
    raw = {"id": identity, "model": "own-model", "usage": {"tokens": 123},
           "own_unfamiliar_metadata": {"complete": "evidence" * 10000}}
    if provider == "openai":
        blocks = [{"type": "function_call", "call_id": "own-call", "name": "execute",
                   "arguments": '{"code":"own authored operation"}', "status": "completed"}] if call else []
        blocks.append({"type": "message", "content": [{"type": "output_text", "text": text}]})
        raw.update(status="completed", output=blocks)
    else:
        blocks = [{"type": "thinking", "thinking": "Own signed reasoning", "signature": "own-signature"},
                  {"type": "redacted_thinking", "data": "own-opaque"}]
        if call:
            blocks.append({"type": "tool_use", "id": "own-call", "name": "execute",
                           "input": {"code": "own authored operation"}})
        blocks.append({"type": "text", "text": text})
        raw.update(content=blocks, stop_reason="tool_use" if call else "end_turn")
    return raw


def sdk_adapter(provider, raws):
    requests = []
    iterator = iter(raws)

    class Response:
        def __init__(self, raw):
            self.raw = raw

        def model_dump(self, **kwargs):
            # Returning the object itself probes error-evidence copy isolation.
            return self.raw

    def request(**kwargs):
        requests.append(copy.deepcopy(kwargs))
        raw = next(iterator)
        if isinstance(raw, BaseException):
            raise raw
        return Response(raw)

    class Stream:
        def __init__(self, **kwargs):
            self.response = request(**kwargs)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get_final_message(self):
            return self.response

    if provider == "openai":
        client = SimpleNamespace(responses=SimpleNamespace(create=request))
        adapter = OpenAIAdapter(client, "own-model", "high", 1000)
    else:
        client = SimpleNamespace(messages=SimpleNamespace(stream=Stream))
        adapter = AnthropicAdapter(client, "own-model", "high", 1000)
    return adapter, requests


def state(adapter):
    if isinstance(adapter, OpenAIAdapter):
        return adapter.previous_id
    return copy.deepcopy((adapter.messages, adapter.awaiting))


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
@pytest.mark.parametrize("damage", ["missing_text", "nonstring_text", "missing_identity"])
def test_malformed_native_text_or_identity_retains_full_evidence_without_committing_history(provider, damage):
    first = native(provider, identity="own-prior-response")
    rejected = native(provider, call=True)
    block = rejected["output"][-1]["content"][0] if provider == "openai" else rejected["content"][-1]
    if damage == "missing_text":
        del block["text"]
    elif damage == "nonstring_text":
        block["text"] = {"malformed": "must not become driver prose"}
    else:
        del rejected["model"]
    before = copy.deepcopy(rejected)
    adapter, requests = sdk_adapter(provider, [first, rejected])
    adapter.respond("Own system", [task()], [])
    prior = state(adapter)
    with pytest.raises(ProviderResponseError) as error:
        adapter.respond("Own system", [task("Inspect my remaining requirement")], [])
    assert error.value.raw == before
    assert error.value.raw is not rejected
    assert state(adapter) == prior
    rejected["own_unfamiliar_metadata"]["complete"] = "altered SDK object"
    assert error.value.raw == before
    assert len(requests) == 2


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
def test_rejected_response_after_tool_results_keeps_the_prior_outstanding_call_history(provider):
    first = native(provider, identity="own-prior-tool-response", call=True)
    rejected = native(provider, identity="own-rejected-response", call=True, text=17)
    adapter, requests = sdk_adapter(provider, [first, rejected])
    adapter.respond("Own system", [task()], [])
    prior = state(adapter)
    pending = [{"type": "function_call_output", "call_id": "own-call", "is_error": False,
                "output": [{"type": "input_text", "text": "Own checked operation result"}]},
               task("Check my remaining numeric requirement")]
    with pytest.raises(ProviderResponseError) as error:
        adapter.respond("Own system", pending, [])
    assert error.value.raw == rejected and state(adapter) == prior
    assert len(requests) == 2
    if provider == "anthropic":
        assert adapter.awaiting == ["own-call"]
        assert requests[1]["messages"][-1]["content"][0]["type"] == "tool_result"
    else:
        assert adapter.previous_id == "own-prior-tool-response"
        assert requests[1]["previous_response_id"] == "own-prior-tool-response"


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
def test_truncated_native_call_preserves_reasoning_and_metadata_without_returning_calls(provider):
    raw = native(provider, call=True)
    if provider == "openai":
        raw["status"] = "incomplete"
        raw["output"][0]["status"] = "incomplete"
        raw["output"].insert(0, {"type": "reasoning", "encrypted_content": "own-complete-opaque-reasoning"})
    else:
        raw["stop_reason"] = "max_tokens"
    before = copy.deepcopy(raw)
    adapter, requests = sdk_adapter(provider, [raw])
    prior = state(adapter)
    with pytest.raises(ProviderResponseError) as error:
        adapter.respond("Own system", [task()], [])
    assert "no CAD execution" in str(error.value)
    assert error.value.raw == before and state(adapter) == prior
    assert len(requests) == 1


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
@pytest.mark.parametrize("malformed_call", [False, True])
def test_structured_refusal_retains_full_native_payload_and_returns_no_mutating_call(provider, malformed_call):
    raw = native(provider, call=True)
    if provider == "openai":
        raw["output"][-1]["content"] = [{"type": "refusal", "refusal": "Own complete refusal explanation"}]
        if malformed_call:
            del raw["output"][0]["arguments"]
            raw["output"][0]["status"] = "incomplete"
    else:
        raw["stop_reason"] = "refusal"
        if malformed_call:
            del raw["content"][-2]["input"]
    before = copy.deepcopy(raw)
    adapter, requests = sdk_adapter(provider, [raw])
    turn = adapter.respond("Own system", [task()], [])
    assert turn.status == "refusal" and turn.calls == []
    assert turn.raw == before and all(isinstance(text, str) for text in turn.texts)
    assert turn.texts and len(requests) == 1


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
def test_native_memory_failure_remains_fatal_without_wrapper_or_history_commit(provider, monkeypatch):
    raw = native(provider)
    adapter, requests = sdk_adapter(provider, [raw])
    prior = state(adapter)
    failure = MemoryError("Own fatal allocation failure")
    def fail(*args):
        raise failure
    monkeypatch.setattr(adapter, "_parse", fail)
    with pytest.raises(MemoryError) as error:
        adapter.respond("Own system", [task()], [])
    assert error.value is failure and state(adapter) == prior
    assert len(requests) == 1


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
def test_sdk_transport_failure_does_not_invent_native_response_evidence(provider):
    failure = RuntimeError("Own SDK transport failure before response")
    adapter, requests = sdk_adapter(provider, [failure])
    prior = state(adapter)
    with pytest.raises(RuntimeError) as error:
        adapter.respond("Own system", [task()], [])
    assert error.value is failure and not isinstance(error.value, ProviderResponseError)
    assert state(adapter) == prior and len(requests) == 1
