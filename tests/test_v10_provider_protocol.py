"""Whole-turn protocol controls with invented SDK messages; no CAD or network."""
import copy
from types import SimpleNamespace

import pytest

from cadai.v10.provider_protocol import (
    MAX_ID_LENGTH, ProtocolError, TurnIdentityGuard, structured_refusal,
)
from cadai.v10.providers import AnthropicAdapter, OpenAIAdapter, ToolCall, Turn


def turn(provider, identity="response-1", call_ids=("call-1",)):
    arguments = '{"code":"constructed operation"}' if provider == "openai" else {"code": "constructed operation"}
    calls = [ToolCall(call_id, "execute", copy.deepcopy(arguments)) for call_id in call_ids]
    if provider == "openai":
        raw = {"object": "response", "id": identity, "model": "constructed-model", "status": "completed",
               "output": [{"type": "function_call", "status": "completed", "call_id": call.call_id,
                           "name": call.name, "arguments": call.arguments} for call in calls]}
        status = "completed"
    else:
        status = "tool_use" if calls else "end_turn"
        raw = {"type": "message", "role": "assistant", "id": identity, "model": "constructed-model",
               "stop_reason": status, "content": [{"type": "tool_use", "id": call.call_id,
                           "name": call.name, "input": copy.deepcopy(call.arguments)} for call in calls]}
    return Turn(identity, "constructed-model", {}, calls, [], status, raw)


def wire_calls(item, provider):
    return item.raw["output" if provider == "openai" else "content"]


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
def test_unique_turns_keep_original_evidence_and_allow_terminal_messages(provider):
    guard = TurnIdentityGuard()
    first = turn(provider)
    before = copy.deepcopy(first)
    assert guard.validate(first, provider) is None
    assert first == before
    guard.validate(turn(provider, "response-2", ("call-2", "call-3")), provider)
    guard.validate(turn(provider, "response-3", ()), provider)
    with pytest.raises(ProtocolError, match="response id was already seen"):
        guard.validate(turn(provider, "response-3", ()), provider)


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
@pytest.mark.parametrize("case", ["duplicate-in-turn", "response-replay", "call-replay"])
def test_whole_turn_rejection_prevents_first_mutation(provider, case):
    guard = TurnIdentityGuard()
    guard.validate(turn(provider), provider)
    if case == "duplicate-in-turn":
        invalid = turn(provider, "response-2", ("call-2", "call-2"))
    elif case == "response-replay":
        invalid = turn(provider, "response-1", ("call-2",))
    else:
        invalid = turn(provider, "response-2", ("call-2", "call-1"))
    dispatched = []
    with pytest.raises(ProtocolError, match="no CAD execution"):
        guard.validate(invalid, provider)
        dispatched.extend(invalid.calls)
    assert dispatched == []
    # The rejected response and its fresh first call remain available.
    guard.validate(turn(provider, "response-2", ("call-2",)), provider)


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
@pytest.mark.parametrize("value", [None, "", " ", " leading", "trailing ", "internal space", "line\nfeed",
                                   "null\0byte", "delete\x7fbyte", 1, True, "a" * (MAX_ID_LENGTH + 1)])
@pytest.mark.parametrize("field", ["response", "call"])
def test_malformed_response_and_call_ids_refuse_the_turn_atomically(provider, value, field):
    guard = TurnIdentityGuard()
    item = turn(provider, "response-1", ("call-1", "call-2"))
    if field == "response":
        item.id = item.raw["id"] = value
    else:
        item.calls[1].call_id = value
        wire_calls(item, provider)[1]["call_id" if provider == "openai" else "id"] = value
    with pytest.raises(ProtocolError, match="missing or malformed"):
        guard.validate(item, provider)
    guard.validate(turn(provider, "response-1", ("call-1", "call-2")), provider)


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
def test_exact_bounded_ids_are_retained_without_normalization(provider):
    guard = TurnIdentityGuard()
    identity = "r" * MAX_ID_LENGTH
    call_id = "c" * MAX_ID_LENGTH
    guard.validate(turn(provider, identity, (call_id,)), provider)
    guard.validate(turn(provider, "Response-1", ("Call-1",)), provider)
    guard.validate(turn(provider, "response-1", ("call-1",)), provider)
    # Response IDs and call IDs occupy different protocol namespaces.
    guard.validate(turn(provider, "same-name", ("same-name",)), provider)


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
@pytest.mark.parametrize("change", ["raw-id", "raw-model", "raw-call-id", "raw-tool-name", "raw-arguments",
                                    "call-order", "missing-call", "extra-call"])
def test_raw_and_parsed_inventories_must_agree_before_committing_ids(provider, change):
    item = turn(provider, "response-1", ("call-1", "call-2"))
    blocks = wire_calls(item, provider)
    if change == "raw-id":
        item.raw["id"] = "another-response"
    elif change == "raw-model":
        item.raw["model"] = "another-model"
    elif change == "raw-call-id":
        blocks[1]["call_id" if provider == "openai" else "id"] = "another-call"
    elif change == "raw-tool-name":
        blocks[1]["name"] = "another-tool"
    elif change == "raw-arguments":
        blocks[1]["arguments" if provider == "openai" else "input"] = '{}'
        if provider == "anthropic":
            blocks[1]["input"] = {}
    elif change == "call-order":
        blocks.reverse()
    elif change == "missing-call":
        blocks.pop()
    else:
        blocks.append(copy.deepcopy(blocks[0]))
    guard = TurnIdentityGuard()
    with pytest.raises(ProtocolError, match="disagree"):
        guard.validate(item, provider)
    guard.validate(turn(provider, "response-1", ("call-1", "call-2")), provider)


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
@pytest.mark.parametrize("malformation", ["raw", "blocks", "block", "block-type", "parsed-calls",
                                         "missing-arguments", "wire-arguments", "tool-name"])
def test_malformed_call_inventory_fails_closed_without_poisoning_next_turn(provider, malformation):
    item = turn(provider)
    blocks = wire_calls(item, provider)
    if malformation == "raw":
        item.raw = None
    elif malformation == "blocks":
        item.raw["output" if provider == "openai" else "content"] = None
    elif malformation == "block":
        blocks.append(None)
    elif malformation == "block-type":
        blocks.append({"type": None})
    elif malformation == "parsed-calls":
        item.calls = None
    elif malformation == "missing-arguments":
        blocks[0].pop("arguments" if provider == "openai" else "input")
    elif malformation == "wire-arguments":
        blocks[0]["arguments" if provider == "openai" else "input"] = []
    else:
        blocks[0]["name"] = ""
    guard = TurnIdentityGuard()
    with pytest.raises(ProtocolError):
        guard.validate(item, provider)
    guard.validate(turn(provider), provider)


def test_anthropic_arguments_distinguish_boolean_and_integer_and_ignore_key_order():
    item = turn("anthropic")
    item.calls[0].arguments = {"first": 1, "second": 2}
    wire_calls(item, "anthropic")[0]["input"] = {"second": 2, "first": 1}
    guard = TurnIdentityGuard()
    guard.validate(item, "anthropic")
    item = turn("anthropic", "response-2", ("call-2",))
    item.calls[0].arguments = {"value": True}
    wire_calls(item, "anthropic")[0]["input"] = {"value": 1}
    with pytest.raises(ProtocolError, match="disagree"):
        guard.validate(item, "anthropic")


@pytest.mark.parametrize("bad_arguments", [{"value": float("nan")}, {"value": float("inf")}, {"value": object()}])
def test_non_json_parsed_arguments_cannot_become_dispatchable(bad_arguments):
    item = turn("anthropic")
    item.calls[0].arguments = bad_arguments
    guard = TurnIdentityGuard()
    with pytest.raises(ProtocolError, match="not JSON evidence"):
        guard.validate(item, "anthropic")
    guard.validate(turn("anthropic"), "anthropic")


def test_cyclic_arguments_are_refused_without_partial_identity_commit():
    item = turn("anthropic")
    cyclic = {}
    cyclic["cycle"] = cyclic
    item.calls[0].arguments = cyclic
    guard = TurnIdentityGuard()
    with pytest.raises(ProtocolError, match="not JSON evidence"):
        guard.validate(item, "anthropic")
    guard.validate(turn("anthropic"), "anthropic")


def test_rejected_first_turn_does_not_bind_provider_but_valid_draw_does():
    guard = TurnIdentityGuard()
    invalid = turn("openai", call_ids=("same", "same"))
    with pytest.raises(ProtocolError):
        guard.validate(invalid, "openai")
    guard.validate(turn("anthropic"), "anthropic")
    with pytest.raises(ProtocolError, match="identity changed"):
        guard.validate(turn("openai", "response-2", ("call-2",)), "openai")
    guard.validate(turn("anthropic", "response-2", ("call-2",)), "anthropic")


class Response:
    def __init__(self, raw):
        self.raw = raw

    def model_dump(self, **kwargs):
        return copy.deepcopy(self.raw)


class FakeSDK:
    def __init__(self, raw):
        self.raw = raw

    def create(self, **kwargs):
        return Response(self.raw)

    def stream(self, **kwargs):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def get_final_message(self):
        return Response(self.raw)


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
def test_repeated_real_adapter_turn_is_refused_before_another_mutation(provider):
    sdk = FakeSDK(turn(provider).raw)
    adapter = (OpenAIAdapter(SimpleNamespace(responses=sdk), "constructed-model", "high", 100)
               if provider == "openai" else AnthropicAdapter(SimpleNamespace(messages=sdk), "constructed-model", "high", 100))
    first = [{"role": "user", "content": [{"type": "input_text", "text": "constructed task"}]}]
    pending = [{"type": "function_call_output", "call_id": "call-1",
                "output": [{"type": "input_text", "text": "constructed result"}]}]
    guard = TurnIdentityGuard()
    dispatched = []
    initial = adapter.respond("constructed prompt", first, [])
    guard.validate(initial, provider)
    dispatched.extend(initial.calls)
    repeated = adapter.respond("constructed prompt", pending, [])
    with pytest.raises(ProtocolError, match="already seen"):
        guard.validate(repeated, provider)
        dispatched.extend(repeated.calls)
    assert len(dispatched) == 1


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
@pytest.mark.parametrize("calls", [(), ("call-1",)])
def test_structured_refusal_is_terminal_with_or_without_tool_calls(provider, calls):
    item = turn(provider, call_ids=calls)
    if provider == "openai":
        item.raw["output"].append({"type": "message", "content": [{"type": "refusal", "refusal": "Invented refusal."}]})
    else:
        item.raw["stop_reason"] = "refusal"
    TurnIdentityGuard().validate(item, provider)
    assert "draw remains incomplete" in structured_refusal(item, provider)


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
def test_refusal_words_in_free_prose_do_not_stop_a_valid_turn(provider):
    item = turn(provider)
    item.texts = ["I refuse to accept a wrong dimension; I will repair it."]
    if provider == "openai":
        item.raw["output"].append({"type": "message", "content": [{"type": "output_text", "text": item.texts[0]}]})
    else:
        item.raw["content"].append({"type": "text", "text": item.texts[0]})
    assert structured_refusal(item, provider) is None


@pytest.mark.parametrize("raw", [None, {}, {"output": None}, {"output": [None]}, {"output": [{"type": "message", "content": None}]},
                                  {"output": [{"type": "refusal", "refusal": "not a typed message content block"}]}])
def test_refusal_detector_does_not_invent_a_refusal_from_missing_or_unrelated_fields(raw):
    assert structured_refusal(SimpleNamespace(raw=raw), "openai") is None
