"""Offline reservations include summaries and never relax output/verification."""
from decimal import Decimal
from types import SimpleNamespace

import pytest

from cadai.v10.spend import SpendGuard, SpendLimitReached, usage_cost


def test_guarded_restart_cannot_reset_liability_or_overwrite_transcripts(tmp_path):
    from cadai.v10.spend import claim_draw
    claim_draw(tmp_path, 18)
    with pytest.raises(ValueError, match="already claimed"):
        claim_draw(tmp_path, 18)
    transcript = tmp_path / "api.jsonl"
    transcript.write_text('preserved paid evidence')
    with pytest.raises(ValueError, match="fresh"):
        claim_draw(tmp_path, 18)
    assert transcript.read_text() == 'preserved paid evidence'


def test_cache_and_iteration_accounting_never_doubles_top_level_counts():
    row = dict(input_tokens=100, output_tokens=200, cache_read_input_tokens=1000,
               cache_creation_input_tokens=300,
               cache_creation=dict(ephemeral_5m_input_tokens=100, ephemeral_1h_input_tokens=200))
    assert usage_cost(row) == Decimal(".0067")
    assert usage_cost(dict(row, iterations=[row, row])) == Decimal(".0134")
    with pytest.raises(ValueError):
        usage_cost(dict(row, cache_creation_input_tokens=301))


def counted_client(count=1000):
    calls = []
    def count_tokens(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(input_tokens=count)
    messages = SimpleNamespace(count_tokens=count_tokens)
    return SimpleNamespace(beta=SimpleNamespace(messages=messages), messages=messages), calls


def request(summary=False):
    return dict(model="claude-opus-5-5", system="system", tools=[], messages=[{
        "role": "user", "content": "own task"}], max_tokens=65536,
        extra_body={"compaction": {"instructions": "keep failures"}} if summary else {})


def test_summaries_reserve_input_and_full_output_and_unknown_liability_stops_dispatch():
    events = []
    guard = SpendGuard(18, "claude-opus-5-5", events.append)
    client, counts = counted_client()
    guard.authorize(client, request(True), "compaction")
    assert len(counts) == 2
    assert events[-1]["reservation_usd"] > 1.31
    with pytest.raises(SpendLimitReached, match="unresolved"):
        guard.authorize(client, request(), "turn")
    guard.settle({"id": "summary", "usage": {"iterations": [{"input_tokens": 1000, "output_tokens": 500}]}})
    assert guard.spent == Decimal(".014")
    guard.authorize(client, request(), "turn")
    assert events[-1]["status"] == "reserved"


def test_prepaid_ceiling_block_preserves_allowance_and_malformed_counts_fail_closed():
    guard = SpendGuard(1, "claude-opus-5-5", lambda event: None)
    client, counts = counted_client()
    payload = request()
    with pytest.raises(SpendLimitReached, match="before|exceed"):
        guard.authorize(client, payload, "turn")
    assert payload["max_tokens"] == 65536
    assert guard.spent == guard.reserved == 0
    client, counts = counted_client(True)
    with pytest.raises(ValueError, match="estimate"):
        guard.authorize(client, payload, "turn")


def test_missing_usage_preserves_full_reservation():
    guard = SpendGuard(18, "claude-opus-5-5", lambda event: None)
    guard.authorize(counted_client()[0], request(), "turn")
    previous = guard.reserved
    with pytest.raises(ValueError, match="usage"):
        guard.settle({"id": "missing"})
    assert guard.reserved == previous


def test_rejection_has_no_completed_usage_and_unknown_outcomes_retain_reservations():
    guard = SpendGuard(18, "claude-opus-5-5", lambda event: None)
    guard.authorize(counted_client()[0], request(), "turn")
    with pytest.raises(ValueError, match="Unknown"):
        guard.rejected(500)
    assert guard.reserved > 0
    guard.rejected(400)
    assert guard.spent == guard.reserved == 0
    with pytest.raises(ValueError, match="accounting"):
        usage_cost({"input_tokens": 1000})


@pytest.mark.parametrize("limit", [0, -1, "NaN", "Infinity"])
def test_invalid_limit_never_dispatches(limit):
    with pytest.raises(ValueError):
        SpendGuard(limit, "claude-opus-5-5", lambda event: None)
