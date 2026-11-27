"""Strict local packaging requires every settled dispatch and immutable blob."""
import copy
import json

import pytest

from cadai.v11.request_journal import RequestJournal, reconstruct
from scripts.run_manifest_v11 import request_journal_evidence
from test_v11_native_board import _config, _native_result


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
@pytest.mark.parametrize("damage", ["missing_journal", "extra_dispatch", "missing_receipt", "wrong_receipt",
                                    "wrong_provider", "wrong_sequence", "boolean_sequence", "missing_blob",
                                    "changed_blob", "symlink_blob", "missing_usage", "invalid_usage"])
def test_incomplete_or_changed_dispatch_evidence_cannot_be_submission_ready(tmp_path, provider, damage):
    config = _config(provider)
    work, _, _ = _native_result(tmp_path, config)
    assert request_journal_evidence(work, config)["dispatches"] == 1
    journal = work / "provider-requests.jsonl"
    receipt = json.loads(journal.read_text())
    events = [json.loads(line) for line in (work / "api.jsonl").read_text().splitlines()]
    if damage == "missing_journal":
        journal.unlink()
    elif damage == "extra_dispatch":
        journal.write_text(journal.read_text() * 2)
    elif damage == "missing_receipt":
        events[0].pop("request")
    elif damage == "wrong_receipt":
        events[0]["request"]["payload_sha256"] = "0" * 64
    elif damage in ("wrong_provider", "wrong_sequence", "boolean_sequence"):
        if damage == "wrong_provider":
            receipt["provider"] = "anthropic" if provider == "openai" else "openai"
        else:
            receipt["request"] = True if damage == "boolean_sequence" else 2
        journal.write_text(json.dumps(receipt) + "\n")
        events[0]["request"] = receipt
    elif damage in ("missing_blob", "changed_blob", "symlink_blob"):
        reference = receipt["arguments"]["model"]["blob"]
        blob = work / "provider-request-blobs" / f"{reference}.json"
        if damage == "missing_blob":
            blob.unlink()
        elif damage == "changed_blob":
            blob.write_text('"different-model"')
        else:
            other = work / "elsewhere.json"
            other.write_bytes(blob.read_bytes())
            blob.unlink()
            blob.symlink_to(other)
    elif damage == "missing_usage":
        events[0]["response"].pop("usage")
    elif damage == "invalid_usage":
        events[0]["response"]["usage"]["output_tokens"] = True
    (work / "api.jsonl").write_text("\n".join(json.dumps(row) for row in events) + "\n")
    with pytest.raises((ValueError, OSError)):
        request_journal_evidence(work, config)


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
@pytest.mark.parametrize("damage", ["model", "prompt", "effort", "output_allowance", "missing_input", "response_chain"])
def test_a_well_hashed_request_cannot_change_the_declared_quality_or_chain(tmp_path, provider, damage):
    config = _config(provider)
    work, _, _ = _native_result(tmp_path, config)
    path = work / "provider-requests.jsonl"
    receipt = json.loads(path.read_text())
    request = reconstruct(work, receipt)
    if damage == "model":
        request["model"] = "other-model"
    elif damage == "prompt":
        request["instructions" if provider == "openai" else "system"] = "Changed source policy"
    elif damage == "effort":
        if provider == "openai":
            request["reasoning"]["effort"] = "low"
        else:
            request["extra_body"]["output_config"]["effort"] = "low"
    elif damage == "output_allowance":
        request["max_output_tokens" if provider == "openai" else "max_tokens"] = 100
    elif damage == "missing_input":
        request["input" if provider == "openai" else "messages"] = []
    else:
        if provider == "openai":
            request["previous_response_id"] = "foreign-response"
        else:
            request["extra_body"]["compaction"] = {"type": "summarize"}
    path.unlink()
    replacement = RequestJournal(work, provider).capture(request)
    events = [json.loads(line) for line in (work / "api.jsonl").read_text().splitlines()]
    events[0]["request"] = replacement
    (work / "api.jsonl").write_text("\n".join(json.dumps(row) for row in events) + "\n")
    with pytest.raises(ValueError):
        request_journal_evidence(work, config)


def test_settled_maintenance_and_main_turns_have_exactly_one_receipt_each(tmp_path):
    config = _config("anthropic")
    work, _, _ = _native_result(tmp_path, config)
    receipt = json.loads((work / "provider-requests.jsonl").read_text())
    main = reconstruct(work, receipt)
    (work / "provider-requests.jsonl").unlink()
    journal = RequestJournal(work, "anthropic")
    original = [json.loads(line) for line in (work / "api.jsonl").read_text().splitlines()]
    first = copy.deepcopy(original[0])
    first["request"] = journal.capture(main)
    summary = copy.deepcopy(main)
    summary["extra_body"].update(compaction={"type": "summarize"}, output_config={"effort": "medium"})
    middle = {"provider": "anthropic", "kind": "compaction", "request": journal.capture(summary), "response": {
        "id": "own-summary", "model": config["model"], "usage": {"iterations": [
            {"type": "compaction", "input_tokens": 1, "output_tokens": 2}]}}}
    last = copy.deepcopy(first)
    last["response"]["id"] = "own-main-after-summary"
    last["request"] = journal.capture(main)
    events = [first, middle, last, original[-1]]
    (work / "api.jsonl").write_text("\n".join(json.dumps(row) for row in events) + "\n")
    assert request_journal_evidence(work, config)["dispatches"] == 3
