import copy
import io
import json
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from cadai.v10.observability import EventWriter, PendingRequest, provider_error
from cadai.v10.providers import AnthropicAdapter, OpenAIAdapter
from cadai.v10.request_journal import RequestJournal, reconstruct


def test_exact_requests_keep_images_signatures_caching_and_only_store_new_messages(tmp_path):
    journal = RequestJournal(tmp_path, "anthropic")
    kwargs = {"model": "own-model", "system": "own instructions" * 1000,
              "tools": [{"name": "own-tool", "cache_control": {"ttl": "1h"}}],
              "extra_body": {"output_config": {"effort": "max"}}, "messages": []}
    receipts, original_bytes = [], 0
    for index in range(30):
        kwargs["messages"].append({"role": "assistant", "content": [
            {"type": "thinking", "thinking": "own reasoning " * 100, "signature": str(index)},
            {"type": "image", "source": {"data": "own-base64" * 100}},
            {"type": "text", "text": "Ø " + str(index)}]})
        original = copy.deepcopy(kwargs)
        receipt = journal.capture(kwargs)
        assert reconstruct(tmp_path, receipt) == original
        assert kwargs == original
        receipts.append(receipt)
        original_bytes += receipt["payload_bytes"]
    blobs = list(journal.directory.glob("*.json"))
    assert len(blobs) == 34  # 30 distinct messages and four static fields
    assert sum(path.stat().st_size for path in blobs) < original_bytes / 10
    assert [row["request"] for row in map(json.loads, journal.path.read_text().splitlines())] == list(range(1, 31))
    assert reconstruct(tmp_path, receipts[0])["messages"][0]["content"][0]["signature"] == "0"


@pytest.mark.parametrize("damage", ["blob", "receipt", "missing", "symlink", "path"])
def test_request_reconstruction_rejects_damaged_evidence(tmp_path, damage):
    receipt = RequestJournal(tmp_path, "openai").capture({"model": "own-model", "input": [{"role": "user"}]})
    digest = receipt["arguments"]["model"]["blob"]
    blob = tmp_path / "provider-request-blobs" / (digest + ".json")
    if damage == "blob":
        blob.write_text('"different model"')
    elif damage == "receipt":
        receipt["payload_sha256"] = "0" * 64
    elif damage == "missing":
        blob.unlink()
    elif damage == "symlink":
        target = tmp_path / "other"
        target.write_bytes(blob.read_bytes())
        blob.unlink()
        blob.symlink_to(target)
    else:
        receipt["arguments"]["model"]["blob"] = "../other"
    with pytest.raises((ValueError, OSError)):
        reconstruct(tmp_path, receipt)


@pytest.mark.parametrize("provider", ["anthropic", "openai"])
def test_journal_failure_never_dispatches_a_paid_request(tmp_path, monkeypatch, provider):
    sent = []
    def dispatch(**kwargs):
        sent.append(kwargs)
        raise AssertionError("Must not dispatch with missing audit evidence")
    adapter = AnthropicAdapter(SimpleNamespace(messages=SimpleNamespace(stream=dispatch)), "own", "max", 1000) \
        if provider == "anthropic" else OpenAIAdapter(SimpleNamespace(responses=SimpleNamespace(create=dispatch)),
                                                       "own", "max", 1000)
    adapter.request_journal = RequestJournal(tmp_path, provider)
    monkeypatch.setattr(adapter.request_journal, "_blob", lambda *args: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError, match="disk full"):
        adapter.respond("own system", [{"role": "user", "content": [{"type": "input_text", "text": "own task"}]}], [])
    assert sent == [] and adapter.last_request is None


def test_pending_request_logs_progress_without_canceling_or_dispatching():
    import threading
    progress = threading.Event()
    rows = []
    def emit(event):
        rows.append(event)
        if event["type"] == "api_wait":
            progress.set()
    with PendingRequest(emit, "own", 1, interval=.001) as observation:
        assert progress.wait(1)
        assert not observation.stopped.is_set()
    count = len(rows)
    assert rows[0]["type"] == "api_request" and rows[-1]["elapsed_s"] >= 0
    assert observation.stopped.is_set() and not observation.thread.is_alive() and len(rows) == count


def test_concurrent_progress_events_remain_complete_json_lines():
    output, writer = io.StringIO(), EventWriter()
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda index: writer(output, {"index": index, "text": "own Ø" * 1000}), range(60)))
    rows = [json.loads(line) for line in output.getvalue().splitlines()]
    assert {row["index"] for row in rows} == set(range(60))
    assert all(row["time_ns"] > 0 and row["monotonic_ns"] > 0 for row in rows)


def test_full_failure_details_redact_credentials_but_keep_nonsecret_evidence(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", 'own-secret-"-key')
    try:
        exc = RuntimeError('own-secret-"-key ' + "own diagnosis " * 1000)
        exc.body = {"error": 'own-secret-"-key', "details": [1, 2, 3]}
        exc.request_id = "own-request"
        raise exc
    except RuntimeError as failure:
        event = provider_error(failure, {"request": 3})
    assert "own-secret" not in json.dumps(event)
    assert event["error"].count("own diagnosis") == 1000
    assert "test_full_failure" in event["traceback"]
    assert event["body"]["details"] == [1, 2, 3] and event["provider_request_id"] == "own-request"


@pytest.mark.parametrize("damage", ["replace", "remove", "symlink"])
def test_a_later_request_cannot_reference_lost_or_changed_cached_content(tmp_path, damage):
    journal = RequestJournal(tmp_path, "openai")
    kwargs = {"model": "own", "input": [{"role": "user"}]}
    receipt = journal.capture(kwargs)
    blob = journal.directory / (receipt["arguments"]["model"]["blob"] + ".json")
    if damage == "replace":
        blob.write_text('"bad"')
    elif damage == "remove":
        blob.unlink()
    else:
        target = tmp_path / "other"
        target.write_bytes(blob.read_bytes())
        blob.unlink()
        blob.symlink_to(target)
    with pytest.raises(ValueError):
        journal.capture(kwargs)
    assert len(journal.path.read_text().splitlines()) == 1
