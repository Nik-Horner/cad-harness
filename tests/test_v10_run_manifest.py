"""Provenance and archive rejection cases using synthetic artifacts only."""
import hashlib
import json
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.package_board_v10 import verify_archive
from scripts.run_manifest_v10 import (OFFICIAL_FIXTURES, environment_flags,
                                     fingerprint, hash_file, model_matches, verify_result)
from native_runtime_evidence import synthetic_expected, write_native_evidence


@pytest.mark.parametrize("name", ["MCP_TOOL_TIMEOUT", "MCP_TIMEOUT",
                                 "CLAUDE_CODE_MCP_TOOL_IDLE_TIMEOUT",
                                 "CLAUDE_CODE_MCP_AUTO_BACKGROUND_MS",
                                 "DYLD_LIBRARY_PATH", "DYLD_INSERT_LIBRARIES",
                                 "LD_LIBRARY_PATH", "LD_PRELOAD", "PYTHONHOME",
                                 "PYTHONUSERBASE"])
def test_changed_runtime_environment_invalidates_identity(name):
    baseline = environment_flags({name: "120000"})
    changed = environment_flags({name: "0"})
    assert baseline[name] == "120000"
    assert fingerprint(baseline) != fingerprint(changed)
    assert fingerprint(baseline) != fingerprint(environment_flags({}))


@pytest.mark.parametrize("observed, expected", [
    (["claude-test-model"], True),
    (["claude-test-model-20261001"], True),
    (["claude-test-model", "claude-test-model-20261001"], True),
    (["claude-other-model"], False),
    (["claude-test-model", "claude-other-model"], False),
    (["claude-test-model-fast"], False),
    (["claude-test-model-202610"], False),
    ([], False),
    (None, False),
    ([None], False),
])
def test_model_identity_uses_observed_models_and_rejects_mixed_runs(observed, expected):
    assert model_matches(observed, "claude-test-model") is expected


def _completed_result(tmp_path):
    tag, fixture, identity = "synthetic", "101", "frozen-provenance"
    work = tmp_path / "results" / f"{tag}_{fixture}"
    work.mkdir(parents=True)
    payloads = {
        "output.step": b"synthetic STEP bytes; no CAD kernel involved",
        "cli.jsonl": (b'{"type":"assistant","message":{"model":"claude-test-model-20261001"}}\n'
                      b'{"type":"result","subtype":"success","is_error":false}\n'),
        "cli.err": b"",
        "mcp.json": json.dumps({"mcpServers": {"cad": {
            "command": sys.executable, "args": [str(tmp_path / "scripts/harness_v10.py")],
            "env": {"HARNESS_NATIVE_EXPECTED": str(work / "native-runtime-expected.json")}}}}).encode(),
        "system.txt": b"synthetic system prompt",
        "tool-definitions.json": b'[{"name":"bank_candidate"}]',
    }
    config = {"model": "claude-test-model", "effort": "max", "max_turns": 120,
              "timeout_seconds": 3600, "native_runtime": "installed"}
    driver = {"schema_version": 1, "fixture": fixture, **config,
              "cli_returncode": 0, "deadline_reached": False,
              "gate_passed": True, "gate_reason": "synthetic valid output",
              "driver_completed": True, "output_path": str((work / "output.step").resolve()),
              "output_sha256": hashlib.sha256(payloads["output.step"]).hexdigest()}
    payloads["driver-status.json"] = json.dumps(driver).encode()
    artifacts = {}
    for name, payload in payloads.items():
        path = work / name
        path.write_bytes(payload)
        artifacts[path.relative_to(tmp_path).as_posix()] = hash_file(path)
    write_native_evidence(work, synthetic_expected(tmp_path), work / "output.step")
    artifacts.update({path.relative_to(tmp_path).as_posix(): hash_file(path)
                      for path in work.iterdir() if path.is_file()})
    log = tmp_path / "results" / "boards" / tag / "logs" / f"{fixture}.log"
    log.parent.mkdir(parents=True)
    log.write_text("benchmark gate: PASS synthetic\n", encoding="utf-8")
    artifacts[log.relative_to(tmp_path).as_posix()] = hash_file(log)
    record = {
        "status": "complete", "provenance_sha256": identity,
        "returncode": 0, "benchmark_gate_passed": True,
        "transcript_terminal_result": True, "deadline_reached": False,
        "termination": {"kind": "terminal_result", "cli_results": [
            {"subtype": "success", "is_error": False}]},
        "cli_returncode": 0, "driver_status": driver,
        "observed_models": ["claude-test-model-20261001"],
        "artifacts": artifacts,
    }
    return work, record, identity, tag, fixture, config


def test_completed_result_requires_unchanged_terminal_evidence(tmp_path):
    _, record, identity, tag, fixture, config = _completed_result(tmp_path)

    assert verify_result(tmp_path, record, identity, tag, fixture, config,
                         synthetic_expected(tmp_path))
    record["transcript_terminal_result"] = False
    assert not verify_result(tmp_path, record, identity, tag, fixture, config,
                             synthetic_expected(tmp_path))


@pytest.mark.parametrize("failure", [
    "provenance", "changed_output", "deleted_transcript", "missing_artifact_hash",
    "empty_tools", "wrong_model", "nonzero_returncode", "failed_gate", "incomplete",
])
def test_result_rejects_changed_or_incomplete_evidence(tmp_path, failure):
    work, record, identity, tag, fixture, config = _completed_result(tmp_path)
    if failure == "provenance":
        record["provenance_sha256"] = "another-run"
    elif failure == "changed_output":
        (work / "output.step").write_bytes(b"foreign output")
    elif failure == "deleted_transcript":
        (work / "cli.jsonl").unlink()
    elif failure == "missing_artifact_hash":
        record["artifacts"].pop(f"results/{tag}_{fixture}/mcp.json")
    elif failure == "empty_tools":
        path = work / "tools.jsonl"
        path.write_bytes(b"")
        record["artifacts"][path.relative_to(tmp_path).as_posix()] = hash_file(path)
    elif failure == "wrong_model":
        record["observed_models"] = ["claude-other-model"]
    elif failure == "nonzero_returncode":
        record["returncode"] = 1
    elif failure == "failed_gate":
        record["benchmark_gate_passed"] = False
    else:
        record["status"] = "incomplete"

    assert not verify_result(tmp_path, record, identity, tag, fixture, config,
                             synthetic_expected(tmp_path))


def test_uniform_deadline_preserves_valid_first_draw_as_complete(tmp_path):
    work, record, identity, tag, fixture, config = _completed_result(tmp_path)
    transcript = work / "cli.jsonl"
    transcript.write_bytes(b'{"type":"assistant","message":{"model":"claude-test-model-20261001"}}\n')
    record["artifacts"][transcript.relative_to(tmp_path).as_posix()] = hash_file(transcript)
    record["driver_status"].update(deadline_reached=True, cli_returncode=-15)
    status = work / "driver-status.json"
    status.write_text(json.dumps(record["driver_status"]), encoding="utf-8")
    record["artifacts"][status.relative_to(tmp_path).as_posix()] = hash_file(status)
    record.update(transcript_terminal_result=False, deadline_reached=True,
                  cli_returncode=-15,
                  termination={"kind": "deadline", "deadline_seconds": 3600,
                               "cli_results": []})

    assert verify_result(tmp_path, record, identity, tag, fixture, config,
                         synthetic_expected(tmp_path))


def test_zero_deadline_cannot_replace_terminal_execution_evidence(tmp_path):
    _, record, identity, tag, fixture, config = _completed_result(tmp_path)
    config["timeout_seconds"] = 0
    record.update(transcript_terminal_result=False, deadline_reached=True,
                  termination={"kind": "deadline", "deadline_seconds": 0, "cli_results": []})
    assert not verify_result(tmp_path, record, identity, tag, fixture, config,
                             synthetic_expected(tmp_path))


@pytest.mark.parametrize("termination, reached", [
    ({"kind": "deadline", "deadline_seconds": 90}, True),
    ({"kind": "deadline", "deadline_seconds": 3600}, False),
    ({"kind": "deadline"}, True),
    ({"kind": "missing_terminal_evidence"}, False),
])
def test_deadline_or_terminal_claim_without_matching_evidence_is_rejected(tmp_path,
                                                                        termination, reached):
    _, record, identity, tag, fixture, config = _completed_result(tmp_path)
    record.update(transcript_terminal_result=False, deadline_reached=reached,
                  termination=termination)

    assert not verify_result(tmp_path, record, identity, tag, fixture, config,
                             synthetic_expected(tmp_path))


def _replace_artifact(root, work, record, name, value):
    path = work / name
    if name.endswith(".jsonl"):
        payload = "".join(json.dumps(item) + "\n" for item in value)
    else:
        payload = json.dumps(value)
    path.write_text(payload, encoding="utf-8")
    record["artifacts"][path.relative_to(root).as_posix()] = hash_file(path)


def test_complete_result_cannot_omit_board_native_expectation(tmp_path):
    _, record, identity, tag, fixture, config = _completed_result(tmp_path)
    assert verify_result(tmp_path, record, identity, tag, fixture, config,
                         synthetic_expected(tmp_path))
    assert not verify_result(tmp_path, record, identity, tag, fixture, config)


@pytest.mark.parametrize("name", ["native-runtime-expected.json", "native-runtime.jsonl",
                                 "bank-receipt.json"])
def test_complete_result_requires_native_proof_artifacts(tmp_path, name):
    work, record, identity, tag, fixture, config = _completed_result(tmp_path)
    expected = synthetic_expected(tmp_path)
    assert verify_result(tmp_path, record, identity, tag, fixture, config, expected)
    record["artifacts"].pop((work / name).relative_to(tmp_path).as_posix())
    assert not verify_result(tmp_path, record, identity, tag, fixture, config, expected)


@pytest.mark.parametrize("failure", ["wrong_pid", "stale_generation", "bank_hash",
                                     "mixed_inventory", "missing_session", "missing_after",
                                     "after_response", "bank_before_before"])
def test_rehashed_native_evidence_cannot_forge_completed_bank(tmp_path, failure):
    work, record, identity, tag, fixture, config = _completed_result(tmp_path)
    expected = synthetic_expected(tmp_path)
    assert verify_result(tmp_path, record, identity, tag, fixture, config, expected)
    receipts = [json.loads(line) for line in (work / "native-runtime.jsonl").read_text().splitlines()]
    bank = json.loads((work / "bank-receipt.json").read_text())
    if failure == "wrong_pid":
        for receipt in receipts:
            receipt["pid"] += 1
        bank["native_runtime"]["pid"] += 1
        bank["native_runtime"]["receipt_sha256"] = fingerprint(
            next(item for item in receipts if item["phase"] == "bank"))
    elif failure == "stale_generation":
        bank["native_runtime"]["generation"] += 1
    elif failure == "bank_hash":
        bank["native_runtime"]["receipt_sha256"] = "0" * 64
    elif failure == "mixed_inventory":
        next(item for item in receipts if item["phase"] == "after")["expected_sha256"] = "0" * 64
    elif failure == "missing_session":
        receipts = [item for item in receipts if item["phase"] != "session"]
    elif failure == "missing_after":
        receipts = [item for item in receipts if item["phase"] != "after"]
    elif failure == "after_response":
        events = [json.loads(line) for line in (work / "kernel-events.jsonl").read_text().splitlines()]
        response_time = next(item["time_ns"] for item in events if item["kind"] == "response")
        next(item for item in receipts if item["phase"] == "after")["time_ns"] = response_time + 1
    else:
        native_bank = next(item for item in receipts if item["phase"] == "bank")
        native_bank["time_ns"] = 3000
        receipts.sort(key=lambda item: item["time_ns"])
        bank["native_runtime"]["receipt_sha256"] = fingerprint(native_bank)
    _replace_artifact(tmp_path, work, record, "native-runtime.jsonl", receipts)
    _replace_artifact(tmp_path, work, record, "bank-receipt.json", bank)
    assert not verify_result(tmp_path, record, identity, tag, fixture, config, expected)


def test_first_lazy_native_import_can_attest_within_the_bank_request(tmp_path):
    work, record, identity, tag, fixture, config = _completed_result(tmp_path)
    expected = synthetic_expected(tmp_path)
    receipts = [json.loads(line) for line in (work / "native-runtime.jsonl").read_text().splitlines()]
    receipts = [item for item in receipts if item["phase"] != "before"]
    next(item for item in receipts if item["phase"] == "session")["time_ns"] = 3000
    _replace_artifact(tmp_path, work, record, "native-runtime.jsonl", receipts)
    assert verify_result(tmp_path, record, identity, tag, fixture, config, expected)


def test_later_completed_native_call_needs_its_own_after_receipt(tmp_path):
    work, record, identity, tag, fixture, config = _completed_result(tmp_path)
    expected = synthetic_expected(tmp_path)
    assert verify_result(tmp_path, record, identity, tag, fixture, config, expected)
    events = [json.loads(line) for line in (work / "kernel-events.jsonl").read_text().splitlines()]
    events.extend([{"kind": "request", "generation": 1, "time_ns": 8000,
                    "method": "tools/call", "id": 2,
                    "params": {"name": "inspect_geometry", "arguments": {}}},
                   {"kind": "response", "generation": 1, "time_ns": 11000,
                    "method": "tools/call", "id": 2, "elapsed_s": 0.001}])
    receipts = [json.loads(line) for line in (work / "native-runtime.jsonl").read_text().splitlines()]
    before = dict(next(item for item in receipts if item["phase"] == "before"),
                  time_ns=9000, request_id=2, tool="inspect_geometry")
    receipts.append(before)
    _replace_artifact(tmp_path, work, record, "kernel-events.jsonl", events)
    _replace_artifact(tmp_path, work, record, "native-runtime.jsonl", receipts)
    assert not verify_result(tmp_path, record, identity, tag, fixture, config, expected)


def test_scored_export_alias_has_completed_bank_runtime_proof(tmp_path):
    work, record, identity, tag, fixture, config = _completed_result(tmp_path)
    expected = synthetic_expected(tmp_path)
    write_native_evidence(work, expected, work / "output.step", tool="export")
    for name in ("native-runtime-expected.json", "native-runtime.jsonl", "bank-receipt.json",
                 "kernel-events.jsonl", "tools.jsonl"):
        path = work / name
        record["artifacts"][path.relative_to(tmp_path).as_posix()] = hash_file(path)
    assert verify_result(tmp_path, record, identity, tag, fixture, config, expected)


def _archive(tmp_path, fixtures=None, changed_output=False, extra_member=False,
             changed_metadata=False):
    path = tmp_path / "synthetic-board.zip"
    meta = {"submission_name": "synthetic unselected board"}
    payloads = {fixture: f"synthetic output {fixture}".encode()
                for fixture in OFFICIAL_FIXTURES}
    hashes = {fixture: hashlib.sha256(payload).hexdigest()
              for fixture, payload in payloads.items()}
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("meta.json", json.dumps(
            {"submission_name": "changed metadata"} if changed_metadata else meta))
        for fixture in (OFFICIAL_FIXTURES if fixtures is None else fixtures):
            payload = payloads[fixture]
            if changed_output and fixture == OFFICIAL_FIXTURES[0]:
                payload = b"changed output after verification"
            archive.writestr(f"{fixture}/output.step", payload)
        if extra_member:
            archive.writestr("unrequested-file.txt", "extra artifact")
    return path, hashes, meta


def test_archive_has_exactly_metadata_and_the_81_recorded_outputs(tmp_path):
    path, hashes, meta = _archive(tmp_path)

    assert verify_archive(path, hashes, meta) is None


@pytest.mark.parametrize("kind", ["missing", "extra", "duplicate"])
def test_archive_rejects_missing_extra_or_duplicate_members(tmp_path, kind):
    fixtures = list(OFFICIAL_FIXTURES)
    if kind == "missing":
        fixtures.pop()
    elif kind == "duplicate":
        fixtures[-1] = fixtures[0]
    if kind == "duplicate":
        with pytest.warns(UserWarning, match="Duplicate name"):
            path, hashes, meta = _archive(tmp_path, fixtures=fixtures)
    else:
        path, hashes, meta = _archive(tmp_path, fixtures=fixtures,
                                      extra_member=kind == "extra")

    with pytest.raises(ValueError, match="exactly meta.json and 81 unique outputs"):
        verify_archive(path, hashes, meta)


def test_archive_rejects_an_output_changed_after_verification(tmp_path):
    path, hashes, meta = _archive(tmp_path, changed_output=True)

    with pytest.raises(ValueError, match="changed during packaging"):
        verify_archive(path, hashes, meta)


def test_archive_rejects_changed_metadata(tmp_path):
    path, hashes, meta = _archive(tmp_path, changed_metadata=True)

    with pytest.raises(ValueError, match="metadata changed"):
        verify_archive(path, hashes, meta)
