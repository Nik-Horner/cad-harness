"""Saved native protocol controls using authored JSON only; no CAD or API."""
import copy
import io
import json
from types import SimpleNamespace

import pytest

from cadai.v10.provider_protocol import ProtocolError, TurnIdentityGuard, native_refusal
from scripts.run_manifest_v10 import api_evidence


def native(provider, identity="own-response-1", calls=("own-call-1",)):
    if provider == "openai":
        return {"object": "response", "id": identity, "model": "constructed-model", "status": "completed",
                "output": [{"type": "function_call", "status": "completed", "call_id": call_id,
                            "name": "execute", "arguments": '{"code":"own authored operation"}'}
                           for call_id in calls]}
    return {"type": "message", "role": "assistant", "id": identity, "model": "constructed-model",
            "stop_reason": "tool_use" if calls else "end_turn",
            "content": [{"type": "tool_use", "id": call_id, "name": "execute",
                         "input": {"code": "own authored operation"}} for call_id in calls]}


def blocks(raw, provider):
    return raw["output" if provider == "openai" else "content"]


def evidence(provider, raws, *, omit=(), **completion_changes):
    status = {"turns": len(raws), "models_observed": ["constructed-model"],
              "complete": True, "interrupted": False,
              "provider_refusal": None, "provider_protocol_failure": None,
              **completion_changes}
    for field in omit:
        status.pop(field, None)
    events = [{"provider": provider, "turn": index, "response": raw}
              for index, raw in enumerate(raws, 1)]
    events.append({"kind": "driver_completed", "provider": provider, "status": status})
    text = "".join(json.dumps(event) + "\n" for event in events)
    # Exercise the actual archive consumer without writing an artifact or fixture.
    return SimpleNamespace(is_symlink=lambda: False, open=lambda **kwargs: io.StringIO(text))


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
def test_native_guard_preserves_whole_valid_transcript_without_adapter_state(provider):
    raws = [native(provider), native(provider, "own-response-2", ()),
            native(provider, "own-response-3", ("own-call-2", "own-call-3"))]
    before = copy.deepcopy(raws)
    guard = TurnIdentityGuard()
    for raw in raws:
        assert native_refusal(raw, provider) is None
        assert guard.validate_native(raw, provider) is None
    assert raws == before
    terminal, results, models = api_evidence(evidence(provider, raws), provider)
    assert terminal and len(results) == 4 and models == ["constructed-model"]


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
@pytest.mark.parametrize("damage", ["response-replay", "call-replay", "duplicate-calls"])
def test_native_guard_refuses_replayed_identities_atomically(provider, damage):
    guard = TurnIdentityGuard()
    guard.validate_native(native(provider), provider)
    invalid = (native(provider, calls=("own-call-2",)) if damage == "response-replay" else
               native(provider, "own-response-2", ("own-call-2", "own-call-1")) if damage == "call-replay" else
               native(provider, "own-response-2", ("own-call-2", "own-call-2")))
    with pytest.raises(ProtocolError):
        guard.validate_native(invalid, provider)
    guard.validate_native(native(provider, "own-response-2", ("own-call-2",)), provider)


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
@pytest.mark.parametrize("damage", ["response-id", "model", "call-id", "tool-name", "wire-arguments", "block", "inventory"])
def test_native_guard_refuses_malformed_evidence_without_consuming_ids(provider, damage):
    raw = native(provider, calls=("own-call-1", "own-call-2"))
    if damage == "response-id":
        raw["id"] = "own-response-1\n"
    elif damage == "model":
        raw["model"] = None
    elif damage == "call-id":
        blocks(raw, provider)[1]["call_id" if provider == "openai" else "id"] = False
    elif damage == "tool-name":
        blocks(raw, provider)[1]["name"] = ""
    elif damage == "wire-arguments":
        blocks(raw, provider)[1]["arguments" if provider == "openai" else "input"] = []
    elif damage == "block":
        blocks(raw, provider).append(None)
    else:
        raw["output" if provider == "openai" else "content"] = None
    guard = TurnIdentityGuard()
    with pytest.raises(ProtocolError):
        guard.validate_native(raw, provider)
    guard.validate_native(native(provider, calls=("own-call-1", "own-call-2")), provider)


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
@pytest.mark.parametrize("damage", ["response-replay", "call-replay", "duplicate-calls", "call-id", "tool-name", "wire-arguments"])
def test_archive_consumer_refuses_broken_protocol_despite_claimed_complete_status(provider, damage):
    first = native(provider)
    second = native(provider, "own-response-2", ("own-call-2", "own-call-3"))
    if damage == "response-replay":
        second["id"] = first["id"]
    elif damage == "call-replay":
        blocks(second, provider)[1]["call_id" if provider == "openai" else "id"] = "own-call-1"
    elif damage == "duplicate-calls":
        blocks(second, provider)[1]["call_id" if provider == "openai" else "id"] = "own-call-2"
    elif damage == "call-id":
        blocks(second, provider)[1]["call_id" if provider == "openai" else "id"] = None
    elif damage == "tool-name":
        blocks(second, provider)[1]["name"] = ""
    else:
        blocks(second, provider)[1]["arguments" if provider == "openai" else "input"] = []
    with pytest.raises((ValueError, ProtocolError)):
        api_evidence(evidence(provider, [first, second]), provider)


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
@pytest.mark.parametrize("calls", [(), ("own-call-1",)])
def test_native_refusal_and_archive_consumer_reject_structured_refusal(provider, calls):
    raw = native(provider, calls=calls)
    if provider == "openai":
        blocks(raw, provider).append({"type": "message", "content": [
            {"type": "refusal", "refusal": "Own invented refusal."}]})
    else:
        raw["stop_reason"] = "refusal"
    assert native_refusal(raw, provider)
    with pytest.raises(ValueError, match="refus"):
        api_evidence(evidence(provider, [raw]), provider)


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
@pytest.mark.parametrize("field", ["provider_refusal", "provider_protocol_failure"])
@pytest.mark.parametrize("value", ["Own saved failure", "", False, {}])
def test_archive_consumer_rejects_any_nonnull_failure_marker(provider, field, value):
    with pytest.raises(ValueError):
        api_evidence(evidence(provider, [native(provider, calls=())], **{field: value}), provider)


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
@pytest.mark.parametrize("field", ["provider_refusal", "provider_protocol_failure"])
def test_archive_consumer_requires_explicit_null_protocol_completion_markers(provider, field):
    with pytest.raises(ValueError):
        api_evidence(evidence(provider, [native(provider, calls=())], omit=[field]), provider)


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
@pytest.mark.parametrize("field", ["model_identity_failure", "terminal_infrastructure_failure"])
@pytest.mark.parametrize("value", ["Own saved terminal failure", "", False, {}])
def test_archive_consumer_rejects_contradictory_terminal_failure_markers(provider, field, value):
    with pytest.raises(ValueError):
        api_evidence(evidence(provider, [native(provider, calls=())], **{field: value}), provider)


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
def test_plain_refusal_prose_is_data_and_keeps_normal_archive_chain_valid(provider):
    raw = native(provider, calls=())
    text = "I cannot accept this wrong dimension; I will repair it."
    if provider == "openai":
        blocks(raw, provider).append({"type": "message", "content": [{"type": "output_text", "text": text}]})
    else:
        blocks(raw, provider).append({"type": "text", "text": text})
    assert native_refusal(raw, provider) is None
    terminal, _, _ = api_evidence(evidence(provider, [raw]), provider)
    assert terminal


@pytest.mark.parametrize("stop_reason", ["model_context_window_exceeded", "pause_turn", "unknown_stop", "", None])
def test_archive_rejects_unsupported_anthropic_stop_even_with_claimed_completion(stop_reason):
    raw = native("anthropic", calls=())
    raw["stop_reason"] = stop_reason
    with pytest.raises(ValueError, match="unsupported Anthropic response"):
        api_evidence(evidence("anthropic", [raw]), "anthropic")


@pytest.mark.parametrize("stop_reason", ["end_turn", "max_tokens", "stop_sequence"])
def test_archive_keeps_supported_anthropic_non_tool_turns(stop_reason):
    raw = native("anthropic", calls=())
    raw["stop_reason"] = stop_reason
    terminal, _, _ = api_evidence(evidence("anthropic", [raw]), "anthropic")
    assert terminal
