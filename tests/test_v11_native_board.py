"""Synthetic board evidence only; no SDK, CAD kernel or model requests."""
import json
import hashlib
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import run_manifest_v11 as manifest
from v11_native_runtime_evidence import synthetic_expected, write_native_evidence
from v11_completion_report import bound_report


def _config(provider, fixtures=("101",)):
    return {"tag": "native", "runner": "run_v11_api.py", "provider": provider,
            "model": "synthetic-model", "effort": "max", "prompt": "merged",
            "max_turns": 120, "timeout_seconds": 0, "max_output_tokens": 65536,
            "detail": "high", "tool_wait_interval": 30, "verification_loop": True,
            "draws": 1, "resume_rounds": 0, "fixtures": list(fixtures),
            "native_runtime": "installed"}


def _response(provider, identity="response-1", model="synthetic-model"):
    if provider == "openai":
        return {"id": identity, "model": model, "object": "response", "status": "completed",
                "output": [{"type": "message", "content": [{"type": "output_text", "text": "Finished."}]}],
                "usage": {"input_tokens": 1, "output_tokens": 1}}
    return {"id": identity, "model": model, "type": "message", "role": "assistant",
            "stop_reason": "end_turn", "content": [{"type": "text", "text": "Finished."}],
            "usage": {"input_tokens": 1, "output_tokens": 1}}


def _events(provider, status):
    return [{"provider": provider, "turn": 1, "response": _response(provider)},
            {"kind": "driver_completed", "provider": provider, "status": status}]


def _write_events(path, events):
    path.write_text("".join(json.dumps(event) + "\n" for event in events), encoding="utf-8")


def _native_result(root, config, fx="101", identity="frozen", official_inputs=None):
    work = root / "results" / f"native_{fx}"
    work.mkdir(parents=True)
    output = work / "output.step"
    output.write_bytes(b"synthetic bytes; this test does not establish CAD validity")
    status = {"schema_version": 1, "fixture": fx, "model": config["model"],
              "model_requested": config["model"], "provider": config["provider"],
              "models_observed": [config["model"]], "effort": config["effort"],
              "max_turns": config["max_turns"], "timeout_seconds": config["timeout_seconds"],
              "max_output_tokens": config["max_output_tokens"], "detail": config["detail"],
              "tool_wait_interval": config["tool_wait_interval"], "attach_png": False,
              "verification_loop": True, "driver_completed": True, "driver_returncode": 0,
              "deadline_reached": False, "verification_bar_passed": True,
              "gate_passed": True, "gate_reason": "synthetic gate evidence",
              "interrupted": False, "complete": True, "turns": 1,
              "provider_protocol_failure": None, "provider_refusal": None,
              "output_path": str(output.resolve()), "output_sha256": manifest.hash_file(output)}
    (work / "driver-status.json").write_text(json.dumps(status), encoding="utf-8")
    _write_events(work / "api.jsonl", _events(config["provider"], status))
    for name in ("cli.jsonl", "system.txt", "tools.jsonl", "tool-definitions.json", "kernel-events.jsonl"):
        (work / name).write_text("synthetic evidence\n", encoding="utf-8")
    (work / "server.err").write_text("", encoding="utf-8")
    from cadai.v11.request_journal import RequestJournal
    journal = RequestJournal(work, config["provider"])
    prompt = (work / "system.txt").read_text()
    if config["provider"] == "anthropic":
        request = {"model": config["model"], "system": prompt, "tools": [],
                   "messages": [{"role": "user", "content": [{"type": "text", "text": "Own synthetic task"}]}],
                   "max_tokens": config["max_output_tokens"],
                   "extra_body": {"output_config": {"effort": config["effort"]}}}
    else:
        request = {"model": config["model"], "instructions": prompt, "tools": [],
                   "input": [{"role": "user", "content": [{"type": "input_text", "text": "Own synthetic task"}]}],
                   "max_output_tokens": config["max_output_tokens"], "reasoning": {"effort": config["effort"]}}
    events = _events(config["provider"], status)
    events[0]["request"] = journal.capture(request)
    _write_events(work / "api.jsonl", events)
    drawing = root / "data/bench/cadgenbench" / fx / "drawing.png"
    drawing.parent.mkdir(parents=True)
    drawing.write_bytes(b"synthetic drawing")
    (drawing.parent / "description.yaml").write_text("input_files: [drawing.png]\ntask_type: generation\n")
    code_root = manifest.execution_root(root, config)
    flags = {"HARNESS_OUT": str(output), "HARNESS_WORK": str(work), "HARNESS_FIXTURE": fx,
             "HARNESS_MODE": "gen", "BUILD123D_IN_PROCESS": "1",
             "PYTHONPATH": manifest.source_pythonpath(code_root), "HARNESS_INPUT_STEP": "",
             "HARNESS_INSTRUCTION_SHA256": "",
             "HARNESS_NATIVE_EXPECTED": str(work / "native-runtime-expected.json"),
             "HARNESS_DRAWINGS": json.dumps([str(drawing)])}
    if official_inputs is not None:
        flags["V11_OFFICIAL_INPUT_IDENTITY"] = manifest.fingerprint(manifest.official_input_subset(official_inputs, [fx]))
    cache_hash = None
    if config.get("source_execution") == "snapshot":
        if not (code_root / "scripts/run_manifest_v11.py").exists():
            (code_root / "scripts").mkdir(parents=True, exist_ok=True)
            for name in ("run_manifest_v11.py", "fixture_inputs_v11.py", "verification_loop_v11.py"):
                shutil.copyfile(ROOT / "scripts" / name, code_root / "scripts" / name)
            shutil.copytree(ROOT / "src/cadai", code_root / "src/cadai",
                            ignore=shutil.ignore_patterns("__pycache__"))
        cache = manifest.tool_cache_path(root, config)
        if not cache.exists():
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text("synthetic schemas")
            cache.chmod(0o444)
        cache_hash = manifest.hash_file(cache)
        flags.update(HARNESS_TOOL_CACHE=str(cache), HARNESS_TOOL_CACHE_SHA256=cache_hash,
                     PYTHONDONTWRITEBYTECODE="1")
    (work / "mcp.json").write_text(json.dumps({"mcpServers": {"cad": {
        "command": sys.executable, "args": [str(code_root / "scripts/harness_v11.py")], "env": flags}}}), encoding="utf-8")
    write_native_evidence(work, synthetic_expected(root), output)
    (work / "verification-bar.json").write_text(json.dumps(bound_report(work, output)), encoding="utf-8")
    log = root / "results/boards/native/logs" / f"{fx}.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("synthetic board log", encoding="utf-8")
    terminal, results, models = manifest.driver_evidence(work, config)
    artifacts = {path.relative_to(root).as_posix(): manifest.hash_file(path) for path in work.rglob("*") if path.is_file()}
    artifacts[log.relative_to(root).as_posix()] = manifest.hash_file(log)
    record = {"status": "complete", "provenance_sha256": identity, "returncode": 0,
              "tool_cache_sha256": cache_hash,
              "command": manifest.driver_command(root, sys.executable, config, fx, work),
              "benchmark_gate_passed": True, "deadline_reached": False,
              "transcript_terminal_result": terminal, "observed_models": models,
              "driver_returncode": 0, "cli_returncode": None, "driver_status": status,
              "termination": {"kind": "terminal_result", "api_results": results}, "artifacts": artifacts}
    return work, record, status


@pytest.fixture
def synthetic_bar(monkeypatch):
    from scripts import verification_loop_v11
    # These tests exercise provenance boundaries, not the geometry verifier.
    monkeypatch.setattr(verification_loop_v11, "verification_feedback", lambda *args: None)


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
def test_archived_driver_status_uses_its_own_instruction_identity(tmp_path, monkeypatch, provider):
    config = _config(provider)
    work, _, status = _native_result(tmp_path, config)
    step = tmp_path / "own-input.step"
    step.write_bytes(b"own constructed input STEP")
    mcp = json.loads((work / "mcp.json").read_text())
    flags = mcp["mcpServers"]["cad"]["env"]
    flags.update(HARNESS_MODE="edit", HARNESS_INPUT_STEP=str(step),
                 HARNESS_INSTRUCTION_SHA256=hashlib.sha256(b"own original edit").hexdigest())
    (work / "mcp.json").write_text(json.dumps(mcp))
    (work / "verification-bar.json").write_text(json.dumps(bound_report(work, work / "output.step")))
    monkeypatch.setenv("HARNESS_INSTRUCTION_SHA256", hashlib.sha256(b"unrelated parent edit").hexdigest())
    assert manifest.read_driver_status(tmp_path, "native", "101", config) == status
    step.write_bytes(b"changed after the passing report")
    with pytest.raises(ValueError, match="verification bar does not match"):
        manifest.read_driver_status(tmp_path, "native", "101", config)


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
def test_native_result_uses_full_responses_not_cli_tool_text(tmp_path, provider, synthetic_bar):
    config = _config(provider)
    work, record, _ = _native_result(tmp_path, config)
    assert manifest.verify_result(tmp_path, record, "frozen", "native", "101", config,
                                  synthetic_expected(tmp_path))
    # Forged compatibility text cannot repair changed native model evidence.
    (work / "cli.jsonl").write_text('{"type":"result","model":"synthetic-model"}\n')
    record["artifacts"]["results/native_101/cli.jsonl"] = manifest.hash_file(work / "cli.jsonl")
    events = [json.loads(line) for line in (work / "api.jsonl").read_text().splitlines()]
    events[0]["response"]["model"] = "another-model"
    _write_events(work / "api.jsonl", events)
    record["artifacts"]["results/native_101/api.jsonl"] = manifest.hash_file(work / "api.jsonl")
    assert not manifest.verify_result(tmp_path, record, "frozen", "native", "101", config,
                                      synthetic_expected(tmp_path))


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
@pytest.mark.parametrize("failure", ["missing_id", "missing_model", "mixed_provider", "turn_gap",
                                     "duplicate_response", "missing_completion", "after_completion"])
def test_native_evidence_refuses_broken_response_history(tmp_path, provider, failure):
    status = {"turns": 1, "models_observed": ["synthetic-model"], "complete": True, "interrupted": False,
              "provider_protocol_failure": None, "provider_refusal": None}
    events = _events(provider, status)
    if failure == "missing_id":
        events[0]["response"].pop("id")
    elif failure == "missing_model":
        events[0]["response"].pop("model")
    elif failure == "mixed_provider":
        events[0]["provider"] = "anthropic" if provider == "openai" else "openai"
    elif failure == "turn_gap":
        events[0]["turn"] = 2
    elif failure == "duplicate_response":
        events.insert(1, dict(events[0], turn=2))
        status["turns"] = 2
    elif failure == "missing_completion":
        events.pop()
    else:
        events.append(dict(events[0], turn=2))
    path = tmp_path / "api.jsonl"
    _write_events(path, events)
    with pytest.raises(ValueError):
        manifest.api_evidence(path, provider)


@pytest.mark.parametrize("field, value", [("provider", "openai"), ("max_output_tokens", 1024),
                                         ("detail", "low"), ("tool_wait_interval", False),
                                         ("attach_png", True), ("complete", False),
                                         ("interrupted", True), ("driver_returncode", False),
                                         ("provider_protocol_failure", "Rejected provider identity"),
                                         ("provider_refusal", "Explicit provider refusal"),
                                         ("model_identity_failure", "Observed model changed"),
                                         ("terminal_infrastructure_failure", "CAD worker failed")])
def test_native_status_refuses_changed_settings_or_interruption(tmp_path, field, value, synthetic_bar):
    config = _config("anthropic")
    work, record, status = _native_result(tmp_path, config)
    status[field] = value
    (work / "driver-status.json").write_text(json.dumps(status))
    _write_events(work / "api.jsonl", _events("anthropic", status))
    for name in ("api.jsonl", "driver-status.json"):
        record["artifacts"][f"results/native_101/{name}"] = manifest.hash_file(work / name)
    record["driver_status"] = status
    assert not manifest.verify_result(tmp_path, record, "frozen", "native", "101", config,
                                      synthetic_expected(tmp_path))


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
def test_full_native_board_requires_all_uniform_draws(tmp_path, provider, monkeypatch, synthetic_bar):
    from scripts import fixture_inputs_v11

    config = _config(provider, manifest.OFFICIAL_FIXTURES)
    config["source_execution"] = "snapshot"
    config["official_input_source"] = {"repository": "constructed-input-source", "revision": "b" * 40}
    official_inputs = {"schema_version": 1, **config["official_input_source"],
                       "lock_sha256": "c" * 64, "fixtures": list(manifest.OFFICIAL_FIXTURES), "files": {}}
    provenance = {"config": config, "official_fixtures": list(manifest.OFFICIAL_FIXTURES),
                  "inputs": {fx: {} for fx in manifest.OFFICIAL_FIXTURES},
                  "input_tasks": {fx: "gen" for fx in manifest.OFFICIAL_FIXTURES},
                  "official_inputs": official_inputs,
                  "source_files": {"infra/cadgenbench_inputs_v10.json": "c" * 64},
                  "python": {"executable": sys.executable},
                  "native_runtime": synthetic_expected(tmp_path)}
    identity = manifest.fingerprint(provenance)
    records = {fx: _native_result(tmp_path, config, fx, identity, official_inputs)[1] for fx in manifest.OFFICIAL_FIXTURES}
    board = tmp_path / "results/boards/native"
    state = {"status": "complete", "provenance": provenance, "provenance_sha256": identity,
             "tool_cache_sha256": records["101"]["tool_cache_sha256"],
             "final_provenance": provenance, "final_provenance_sha256": identity,
             "source_runtime_inputs_unchanged": True, "finished_at": "synthetic", "results": records}
    monkeypatch.setattr(manifest, "verify_snapshot", lambda *args: True)
    monkeypatch.setattr(manifest, "capture_provenance", lambda *args, **kwargs: provenance)
    monkeypatch.setattr(fixture_inputs_v11, "fixture_inputs", lambda directory:
                        ([directory / "drawing.png"], None, "", False))
    outputs = manifest.verify_full_board(tmp_path, board, state, {})
    assert set(outputs) == set(manifest.OFFICIAL_FIXTURES)
    mcp = tmp_path / "results/native_101/mcp.json"
    original = mcp.read_bytes()
    changed = json.loads(original)
    changed["mcpServers"]["cad"]["env"].pop("V11_OFFICIAL_INPUT_IDENTITY")
    mcp.write_text(json.dumps(changed))
    records["101"]["artifacts"][mcp.relative_to(tmp_path).as_posix()] = manifest.hash_file(mcp)
    with pytest.raises(ValueError, match="different harness|incomplete"):
        manifest.verify_full_board(tmp_path, board, state, {})
    mcp.write_bytes(original)
    records["101"]["artifacts"][mcp.relative_to(tmp_path).as_posix()] = manifest.hash_file(mcp)
    records["101"]["command"] += ["--attach-png"]
    with pytest.raises(ValueError, match="different command|incomplete"):
        manifest.verify_full_board(tmp_path, board, state, {})
    records.pop("101")
    with pytest.raises(ValueError, match="81 official fixtures"):
        manifest.verify_full_board(tmp_path, board, state, {})


def test_native_provenance_does_not_require_claude_cli(tmp_path, monkeypatch):
    from scripts import fixture_inputs_v11

    vendor = tmp_path / "vendor_v10/build123d_mcp/session.py"
    vendor.parent.mkdir(parents=True)
    vendor.write_text("synthetic source")
    drawing = tmp_path / "data/bench/cadgenbench/101/drawing.png"
    drawing.parent.mkdir(parents=True)
    drawing.write_bytes(b"synthetic drawing")
    monkeypatch.setattr(manifest, "source_paths", lambda *args: [vendor])
    monkeypatch.setattr(manifest, "source_diff", lambda *args: "")
    monkeypatch.setattr(manifest, "git", lambda *args: "synthetic")
    monkeypatch.setattr(manifest, "dependency_hashes", lambda: [])
    monkeypatch.setattr(manifest, "installed_inventory", lambda: synthetic_expected(tmp_path))
    monkeypatch.setattr(fixture_inputs_v11, "fixture_inputs", lambda *args: ([drawing], None, "", False))

    def refuse_cli(*args, **kwargs):
        raise AssertionError("native provenance must not invoke Claude CLI")

    monkeypatch.setattr(manifest.shutil, "which", refuse_cli)
    provenance = manifest.capture_provenance(tmp_path, drawing.parent.parent, _config("anthropic"), {})
    assert provenance["claude_binaries"] is None


def test_native_commands_keep_provider_controls_uniform():
    config = _config("openai")
    command = manifest.driver_command(ROOT, "python", config, "101", ROOT / "results/native_101")
    assert command[command.index("--provider") + 1] == "openai"
    assert command[command.index("--timeout") + 1] == "0"
    assert command[command.index("--tool-timeout") + 1] == "30"
    assert "--cli" not in command and "--attach-png" not in command


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
def test_incomplete_tool_turn_cannot_be_native_board_evidence(tmp_path, provider):
    status = {"turns": 1, "models_observed": ["synthetic-model"], "complete": True, "interrupted": False,
              "provider_protocol_failure": None, "provider_refusal": None}
    events = _events(provider, status)
    raw = events[0]["response"]
    if provider == "openai":
        raw.update(status="incomplete", output=[{"type": "function_call", "name": "execute",
                                                 "call_id": "call-1", "arguments": "{}"}])
    else:
        raw.update(stop_reason="max_tokens", content=[{"type": "tool_use", "name": "execute",
                                                       "id": "call-1", "input": {}}])
    path = tmp_path / "api.jsonl"
    _write_events(path, events)
    with pytest.raises(ValueError, match="incomplete .* tool turn"):
        manifest.api_evidence(path, provider)


def test_changed_native_output_cannot_reuse_a_passed_gate(tmp_path, synthetic_bar):
    config = _config("anthropic")
    work, record, _ = _native_result(tmp_path, config)
    (work / "output.step").write_bytes(b"replacement candidate")
    record["artifacts"]["results/native_101/output.step"] = manifest.hash_file(work / "output.step")
    assert not manifest.verify_result(tmp_path, record, "frozen", "native", "101", config,
                                      synthetic_expected(tmp_path))


def test_native_board_requires_saved_full_responses_even_with_matching_summary(tmp_path, synthetic_bar):
    config = _config("anthropic")
    work, record, _ = _native_result(tmp_path, config)
    record["artifacts"].pop("results/native_101/api.jsonl")
    assert not manifest.verify_result(tmp_path, record, "frozen", "native", "101", config,
                                      synthetic_expected(tmp_path))


def test_native_result_rejects_another_saved_runtime_inventory(tmp_path, synthetic_bar):
    config = _config("anthropic")
    expected = synthetic_expected(tmp_path)
    work, record, _ = _native_result(tmp_path, config)
    assert manifest.verify_result(tmp_path, record, "frozen", "native", "101", config, expected)
    changed = synthetic_expected(tmp_path / "another-runtime")
    assert changed != expected
    write_native_evidence(work, changed, work / "output.step")
    # Rehash consistent replacement receipts: the board's frozen inventory
    # must still reject them, even when the STEP and model history match.
    for path in (path for path in work.rglob("*") if path.is_file()):
        record["artifacts"][path.relative_to(tmp_path).as_posix()] = manifest.hash_file(path)
    assert not manifest.verify_result(tmp_path, record, "frozen", "native", "101", config, expected)


def test_native_endpoint_change_alters_provenance_without_recording_endpoint_value():
    flags = manifest.environment_flags({"OPENAI_BASE_URL": "https://example.invalid/first"})
    changed = manifest.environment_flags({"OPENAI_BASE_URL": "https://example.invalid/second"})
    assert "https://" not in json.dumps(flags)
    assert manifest.fingerprint(flags) != manifest.fingerprint(changed)
