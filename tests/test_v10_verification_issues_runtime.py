"""Synthetic diagnostic requests and native receipts; no CAD library is loaded."""
import hashlib
import json

import pytest

from cadai.v10.native_runtime import fingerprint
from cadai.v10.runtime_evidence import verify_native_evidence
from native_runtime_evidence import synthetic_expected, write_native_evidence


def write_rows(path, rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


def request_pair(tool, *, generation=1, start=1200, end=1300, identity="own-diagnostics"):
    return [{"kind": "request", "generation": generation, "time_ns": start,
             "method": "tools/call", "id": identity,
             "params": {"name": tool, "arguments": {}}},
            {"kind": "response", "generation": generation, "time_ns": end,
             "method": "tools/call", "id": identity, "tool_error": False}]


def own_bank(work, *, generation=1):
    output = work / "output.step"
    output.write_bytes(b"own synthetic bank bytes; no native operation")
    expected = synthetic_expected(work)
    receipts = write_native_evidence(work, expected, output, generation=generation)
    events = [json.loads(line) for line in (work / "kernel-events.jsonl").read_text().splitlines()]
    digest = hashlib.sha256(output.read_bytes()).hexdigest()
    return expected, receipts, events, digest


def test_successful_verification_issues_before_first_native_session_is_allowed(tmp_path):
    expected, _, events, digest = own_bank(tmp_path)
    events[1:1] = request_pair("verification_issues")
    write_rows(tmp_path / "kernel-events.jsonl", events)
    assert verify_native_evidence(tmp_path, expected, digest) is True


def test_successful_verification_issues_before_recovery_in_restarted_worker_is_allowed(tmp_path):
    expected, receipts, events, digest = own_bank(tmp_path, generation=2)
    for row in receipts + events:
        row["time_ns"] += 10000
    events[1:1] = request_pair("verification_issues", generation=2, start=11200, end=11300)
    prior = [{"kind": "worker_started", "generation": 1, "pid": 4123, "time_ns": 1000},
             *request_pair("verification_issues", generation=1),
             {"kind": "worker_exited", "generation": 1, "time_ns": 1400, "exit_code": 0}]
    write_rows(tmp_path / "kernel-events.jsonl", prior + events)
    write_rows(tmp_path / "native-runtime.jsonl", receipts)
    bank = json.loads((tmp_path / "bank-receipt.json").read_text())
    bank["native_runtime"]["receipt_sha256"] = fingerprint(next(row for row in receipts if row["phase"] == "bank"))
    (tmp_path / "bank-receipt.json").write_text(json.dumps(bank))
    assert verify_native_evidence(tmp_path, expected, digest) is True


@pytest.mark.parametrize("tool", ["bank_candidate", "inspect_geometry", "recover_candidate"])
def test_actual_cad_tools_still_require_pre_session_native_attestation(tmp_path, tool):
    expected, _, events, digest = own_bank(tmp_path)
    events[1:1] = request_pair(tool)
    write_rows(tmp_path / "kernel-events.jsonl", events)
    with pytest.raises(ValueError, match="successful CAD call lacks session attestation"):
        verify_native_evidence(tmp_path, expected, digest)


def test_verification_issues_after_native_session_still_requires_mapping_receipts(tmp_path):
    expected, _, events, digest = own_bank(tmp_path)
    events.extend(request_pair("verification_issues", start=8000, end=9000))
    write_rows(tmp_path / "kernel-events.jsonl", events)
    with pytest.raises(ValueError, match="completed native call lacks before/after mapping evidence"):
        verify_native_evidence(tmp_path, expected, digest)
