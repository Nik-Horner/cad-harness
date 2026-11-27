"""Long conversations and rejected maintenance responses, without paid draws."""
import copy
import json
from types import SimpleNamespace

import pytest

from cadai.v10.context import COMPACTION_BETA, conversation_tokens, summary_block, usage_counts
from cadai.v10.providers import AnthropicAdapter
from cadai.v10.request_journal import RequestJournal, reconstruct
from scripts.run_manifest_v10 import api_evidence
from test_v10_providers import FakeMessages, task, output


def normal(number, tokens=60_000):
    return {"type": "message", "role": "assistant", "id": "own-turn-" + str(number),
            "model": "own-model", "stop_reason": "tool_use",
            "content": [{"type": "thinking", "thinking": "", "signature": "opaque-" + str(number)},
                        {"type": "tool_use", "id": "own-call-" + str(number),
                         "name": "inspect_geometry", "input": {}}],
            "usage": {"input_tokens": 2, "cache_read_input_tokens": tokens - 2,
                      "cache_creation_input_tokens": 5, "output_tokens": 100}}


def summary(number=1):
    return {"type": "message", "role": "assistant", "id": "own-summary-" + str(number),
            "model": "own-model", "stop_reason": "compaction",
            "content": [{"type": "compaction", "content": "Source requirements remain pending",
                         "signature": "signed-summary-" + str(number)}],
            "usage": {"input_tokens": 0, "output_tokens": 0,
                      "iterations": [{"type": "compaction", "input_tokens": 70000,
                                      "cache_read_input_tokens": 30000, "output_tokens": 4000}]}}


def adapter_for(turns, summaries):
    messages, compactions = FakeMessages(turns), FakeMessages(summaries)
    adapter = AnthropicAdapter(SimpleNamespace(messages=messages,
        beta=SimpleNamespace(messages=compactions)), "own-model", "max", 65536)
    return adapter, messages, compactions


def test_context_usage_includes_cache_and_output_without_double_counting_iterations():
    assert conversation_tokens(normal(1)["usage"]) == 60105
    assert conversation_tokens(summary()["usage"]) == 104000
    usage = dict(summary()["usage"], input_tokens=999999, output_tokens=999999)
    assert usage_counts(usage)["output_tokens"] == 4000


def test_three_hundred_turns_compact_repeatedly_with_exact_pending_results_and_signed_tail(tmp_path):
    adapter, messages, compactions = adapter_for(
        [normal(i, tokens=150000) for i in range(300)], [summary(i) for i in range(299)])
    adapter.request_journal = RequestJournal(tmp_path, "anthropic")
    archived = []
    adapter.on_compaction_response = lambda raw, request, elapsed: archived.append((raw, request, elapsed))
    initial = task("Declared inputs and original edit constraints")
    tools = [{"name": "inspect_geometry", "description": "full native evidence",
              "input_schema": {"type": "object", "properties": {}}}]
    for i in range(300):
        pending = [initial] if i == 0 else [output("own-call-" + str(i - 1)), task("Remaining verification")]
        before = copy.deepcopy(pending)
        turn = adapter.respond("immutable system prompt", pending, tools)
        assert turn.calls[0].call_id == "own-call-" + str(i)
        assert pending == before
        if i:
            request = messages.requests[-1]
            assert len(request["messages"]) == 3
            assert request["messages"][0]["content"] == summary(i - 1)["content"]
            assert request["messages"][1]["content"] == normal(i - 1, 150000)["content"]
            assert request["messages"][2]["content"][0]["tool_use_id"] == "own-call-" + str(i - 1)
            assert request["messages"][2]["content"][0]["content"][-1]["type"] == "image"
            assert request["extra_headers"] == {"anthropic-beta": COMPACTION_BETA}
            assert request["extra_body"]["output_config"] == {"effort": "max"}
            # Summary covers exactly the previous request, excluding its reply.
            assert compactions.requests[-1]["messages"] == messages.requests[-2]["messages"]
            assert "tool_choice" not in compactions.requests[-1]
            assert compactions.requests[-1]["extra_body"]["output_config"] == {"effort": "medium"}
            assert compactions.requests[-1]["max_tokens"] == 65536
    assert len(compactions.requests) == len(archived) == 299
    receipts = [json.loads(line) for line in adapter.request_journal.path.read_text().splitlines()]
    assert len(receipts) == 599
    assert sum("compaction" in reconstruct(tmp_path, r).get("extra_body", {}) for r in receipts) == 299
    assert len(adapter.messages) == 4


@pytest.mark.parametrize("damage", ["signature", "empty", "truncated", "tool-call", "model", "replayed"])
def test_failed_compaction_preserves_history_and_pending_call_without_another_model_turn(damage):
    failed = summary()
    if damage == "signature":
        failed["content"][0]["signature"] = ""
    elif damage == "empty":
        failed["content"] = []
    elif damage == "truncated":
        failed["stop_reason"] = "max_tokens"
    elif damage == "tool-call":
        failed["content"].append(normal(1)["content"][-1])
    elif damage == "model":
        failed["model"] = "other-model"
    adapter, messages, _ = adapter_for([normal(0, 150000)], [failed])
    archived = []
    adapter.on_compaction_response = lambda raw, *args: archived.append(raw)
    adapter.respond("system", [task()], [])
    before = copy.deepcopy(adapter.messages)
    if damage == "replayed":
        adapter.compaction_ids.add(failed["id"])
    with pytest.raises(RuntimeError):
        adapter.respond("system", [output("own-call-0")], [])
    assert adapter.messages == before and adapter.awaiting == ["own-call-0"]
    assert len(messages.requests) == 1 and archived == [failed]
    assert adapter.last_request_kind == "compaction" and adapter.last_request_completed


def test_context_prefix_changes_cannot_invalidate_retained_thinking():
    adapter, messages, compactions = adapter_for([normal(0, 150000)], [summary()])
    adapter.respond("system", [task()], [])
    with pytest.raises(ValueError, match="system/tools changed"):
        adapter.respond("changed", [output("own-call-0")], [])
    assert len(messages.requests) == 1 and not compactions.requests


def test_unanswered_tool_calls_cannot_reach_compaction():
    adapter, messages, compactions = adapter_for([normal(0, 150000)], [summary()])
    adapter.respond("system", [task()], [])
    with pytest.raises(ValueError, match="every outstanding"):
        adapter.respond("system", [task("continue")], [])
    assert len(messages.requests) == 1 and not compactions.requests


@pytest.mark.parametrize("damage", [None, "summary", "replay", "missing-identity"])
def test_archive_audits_compaction_without_counting_it_as_a_cad_turn(tmp_path, damage):
    first, compact, second = normal(0), summary(), normal(1)
    if damage == "summary":
        compact["content"][0]["signature"] = ""
    elif damage == "replay":
        compact["id"] = first["id"]
    elif damage == "missing-identity":
        compact.pop("model")
    status = {"turns": 2, "models_observed": ["own-model"], "complete": True, "interrupted": False,
              "provider_refusal": None, "provider_protocol_failure": None}
    events = [{"provider": "anthropic", "turn": 1, "response": first},
              {"provider": "anthropic", "kind": "compaction", "response": compact},
              {"provider": "anthropic", "turn": 2, "response": second},
              {"provider": "anthropic", "kind": "driver_completed", "status": status}]
    path = tmp_path / "api.jsonl"
    path.write_text("".join(json.dumps(event) + "\n" for event in events))
    if damage:
        with pytest.raises(ValueError):
            api_evidence(path, "anthropic")
    else:
        assert api_evidence(path, "anthropic")[0]


def fallback_adapter(tmp_path, count=500000):
    first, second, failed = normal(0, 450000), normal(1), summary()
    for raw in (first, second, failed):
        raw["model"] = "claude-opus-5-5"
    failed.update(stop_reason="max_tokens", content=[])
    turns, maintenance = FakeMessages([first, second]), FakeMessages([failed])
    maintenance.count_tokens = lambda **kw: SimpleNamespace(input_tokens=count)
    adapter = AnthropicAdapter(SimpleNamespace(messages=turns,
        beta=SimpleNamespace(messages=maintenance)), "claude-opus-5-5", "max", 65536)
    adapter.request_journal = RequestJournal(tmp_path, "anthropic")
    events = []
    adapter.on_compaction_response = lambda raw, receipt, elapsed: events.append({
        "provider": "anthropic", "kind": "compaction", "response": raw, "request": receipt})
    adapter.on_compaction_fallback = lambda decision: events.append({
        "provider": "anthropic", "kind": "compaction_kept_history", **decision})
    return adapter, turns, maintenance, events, first, second


def test_empty_billed_summary_retains_exact_history_without_retry_and_archives_fallback(tmp_path):
    adapter, turns, maintenance, events, first, second = fallback_adapter(tmp_path)
    adapter.respond("immutable system", [task()], [])
    first_receipt = adapter.last_request
    before = copy.deepcopy(adapter.messages)
    adapter.respond("immutable system", [output("own-call-0")], [])
    assert len(maintenance.requests) == 1 and len(turns.requests) == 2
    assert turns.requests[-1]["messages"][:-1] == before
    assert adapter.compact_at_tokens == 600000
    assert maintenance.requests[0]["extra_body"]["output_config"] == {"effort": "medium"}
    assert turns.requests[-1]["extra_body"]["output_config"] == {"effort": "max"}
    status = {"turns": 2, "models_observed": ["claude-opus-5-5"], "complete": True,
              "interrupted": False, "provider_refusal": None, "provider_protocol_failure": None}
    all_events = [{"provider": "anthropic", "turn": 1, "response": first, "request": first_receipt},
        *events, {"provider": "anthropic", "turn": 2, "response": second, "request": adapter.last_request},
        {"provider": "anthropic", "kind": "driver_completed", "status": status}]
    path = tmp_path / "api.jsonl"
    path.write_text("".join(json.dumps(e) + "\n" for e in all_events))
    assert api_evidence(path, "anthropic")[0]
    # A claimed fallback alone cannot certify a history swap or lost signed turn.
    all_events[2]["preserved_messages_sha256"] = "0" * 64
    path.write_text("".join(json.dumps(e) + "\n" for e in all_events))
    with pytest.raises(ValueError, match="changed preserved history"):
        api_evidence(path, "anthropic")


@pytest.mark.parametrize("count", [901696, 1000000, -1, None, True])
def test_empty_summary_without_confirmed_context_headroom_stops_before_normal_request(tmp_path, count):
    adapter, turns, maintenance, events, *_ = fallback_adapter(tmp_path, count)
    adapter.respond("system", [task()], [])
    before = copy.deepcopy(adapter.messages)
    with pytest.raises(RuntimeError, match="headroom"):
        adapter.respond("system", [output("own-call-0")], [])
    assert adapter.messages == before
    assert len(turns.requests) == len(maintenance.requests) == 1
    assert len(events) == 1


def test_opus55_retains_useful_context_instead_of_summarizing_at_every_100k(tmp_path):
    adapter, turns, maintenance, *_ = fallback_adapter(tmp_path)
    adapter.respond("system", [task()], [])
    adapter.context_tokens = 150000
    adapter.respond("system", [output("own-call-0")], [])
    assert len(turns.requests) == 2 and not maintenance.requests
