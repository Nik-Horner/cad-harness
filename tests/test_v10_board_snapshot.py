"""Constructed execution roots and evidence only; no model or benchmark calls."""
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import board_run_v10 as board_runner
from scripts import run_manifest_v10 as manifest
from scripts import harness_v10
from native_runtime_evidence import synthetic_expected


def _snapshot(tmp_path, monkeypatch):
    contents = {"scripts/run.py": "import helper; print(helper.VALUE)\n",
                "scripts/helper.py": "VALUE = 'archived'\n",
                "vendor_v10/build123d_mcp/session.py": "# constructed vendor\n"}
    for name, value in contents.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value)
    config = {"tag": "sealed", "source_execution": "snapshot", "fixtures": [],
              "runner": "run_v10_api.py", "provider": "anthropic"}
    provenance = {"config": config,
                  "source_files": {name: manifest.hash_file(tmp_path / name) for name in contents},
                  "git": {"dirty_diff_sha256": hashlib.sha256(b"").hexdigest()}}
    monkeypatch.setattr(manifest, "source_diff", lambda *args: "")
    board = tmp_path / "results/boards/sealed"
    board.mkdir(parents=True)
    manifest.snapshot_source(tmp_path, board, provenance)
    assert manifest.verify_snapshot(board, provenance)
    return board, provenance


def test_execution_uses_the_archived_import_after_live_source_changes(tmp_path, monkeypatch):
    board, provenance = _snapshot(tmp_path, monkeypatch)
    (tmp_path / "scripts/helper.py").write_text("VALUE = 'live changed'\n")
    source = manifest.execution_root(tmp_path, provenance["config"])
    run = subprocess.run([sys.executable, "-B", str(source / "scripts/run.py")],
                         cwd=source, capture_output=True, text=True, check=True)
    assert run.stdout.strip() == "archived"
    assert manifest.verify_snapshot(board, provenance)
    assert not list(source.rglob("*.pyc"))


@pytest.mark.parametrize("fault", ["changed", "missing", "extra_py", "extra_pyc", "extra_directory",
                                  "file_symlink", "directory_symlink", "writable_file", "writable_directory"])
def test_execution_snapshot_refuses_open_or_changed_source_inventory(tmp_path, monkeypatch, fault):
    board, provenance = _snapshot(tmp_path, monkeypatch)
    source = board / "source"
    parent = source / "scripts"
    path = parent / "helper.py"
    if fault == "writable_file":
        path.chmod(0o644)
    elif fault == "writable_directory":
        parent.chmod(0o755)
    else:
        parent.chmod(0o755)
        if fault == "changed":
            path.chmod(0o644)
            path.write_text("VALUE = 'different'\n")
            path.chmod(0o444)
        elif fault == "missing":
            path.unlink()
        elif fault.startswith("extra_"):
            extra = parent / ("extra.pyc" if fault == "extra_pyc" else "extra.py")
            if fault == "extra_directory":
                extra.mkdir()
                extra.chmod(0o555)
            else:
                extra.write_bytes(b"unrecorded import")
                extra.chmod(0o444)
        elif fault == "file_symlink":
            path.unlink()
            path.symlink_to(tmp_path / "scripts/helper.py")
        else:
            (parent / "extra").symlink_to(tmp_path / "scripts", target_is_directory=True)
        parent.chmod(0o555)
    assert not manifest.verify_snapshot(board, provenance)


@pytest.mark.parametrize("runner", ["run_v10.py", "run_v10_api.py"])
def test_board_command_binds_separate_code_data_and_cache_roots(tmp_path, runner):
    config = {"tag": "sealed", "source_execution": "snapshot", "runner": runner,
              "provider": "anthropic", "model": "synthetic", "effort": "max", "prompt": "merged",
              "max_output_tokens": 100, "detail": "high", "tool_wait_interval": 30,
              "timeout_seconds": 0, "max_turns": 120}
    command = manifest.driver_command(tmp_path, sys.executable, config, "101", tmp_path / "output")
    assert command[1] == str(tmp_path / "results/boards/sealed/source/scripts" / runner)
    assert command[command.index("--bench") + 1] == str(tmp_path / "data/bench/cadgenbench")
    assert command[command.index("--tool-cache") + 1] == str(tmp_path / "results/boards/sealed/tools.json")


def test_schema_preparation_runs_archived_harness_with_external_cache(tmp_path, monkeypatch):
    source, cache = tmp_path / "source", tmp_path / "tools.json"
    calls = []
    def prepared(command, **kwargs):
        calls.append((command, kwargs))
        return subprocess.CompletedProcess(command, 0, "", "")
    monkeypatch.setattr(board_runner.subprocess, "run", prepared)
    board_runner.warm_tools({"HARNESS_TOOL_CACHE_SHA256": "old"}, source, cache)
    command, kwargs = calls[0]
    assert command == [sys.executable, str(source / "scripts/harness_v10.py"), "--warm-tools"]
    assert kwargs["cwd"] == str(source)
    assert kwargs["env"]["HARNESS_TOOL_CACHE"] == str(cache)
    assert kwargs["env"]["PYTHONDONTWRITEBYTECODE"] == "1"
    assert kwargs["env"]["PYTHONPATH"] == manifest.source_pythonpath(source)
    assert "HARNESS_TOOL_CACHE_SHA256" not in kwargs["env"]


@pytest.mark.parametrize("response", [{"validity": {"locked": True}}, None, {"validity": None}, {"valid": True}])
def test_board_preflight_uses_archived_validator_and_refuses_missing_proof(tmp_path, monkeypatch, response):
    calls = []
    def checked(root, config, payload):
        calls.append((root, config, payload))
        return response
    monkeypatch.setattr(board_runner, "archived_check", checked)
    config = {"tag": "sealed", "source_execution": "snapshot"}
    if isinstance(response, dict) and isinstance(response.get("validity"), dict):
        assert board_runner.preflight_archive(tmp_path, config) == {"locked": True}
    else:
        with pytest.raises(ValueError, match="archived public validity"):
            board_runner.preflight_archive(tmp_path, config)
    assert calls == [(tmp_path, config, {"operation": "validity_preflight"})]


def test_supervised_harness_uses_writable_workspace_for_relative_cad_files(tmp_path, monkeypatch):
    from cadai.v10 import mcp_supervisor
    work = tmp_path / "own workspace"
    monkeypatch.setenv("HARNESS_WORK", str(work))
    monkeypatch.setattr(sys, "argv", [str(ROOT / "scripts/harness_v10.py")])
    calls = []
    def served(command, cwd, artifacts):
        calls.append((command, cwd, artifacts))
        return "served"
    monkeypatch.setattr(mcp_supervisor, "serve", served)
    assert harness_v10.main() == "served"
    command, cwd, artifacts = calls[0]
    assert command == [sys.executable, str(ROOT / "scripts/harness_v10.py"), "--kernel-worker"]
    assert cwd == work and artifacts == work


@pytest.mark.parametrize("runner", ["run_v10.py", "run_v10_api.py"])
def test_archived_provenance_survives_live_parser_and_cli_helper_edits(tmp_path, monkeypatch, runner):
    from scripts import fixture_inputs_v10, run_v10
    board, initial = _snapshot(tmp_path, monkeypatch)
    # Prepare a real standalone input parser and our own declared drawing.
    source = board / "source"
    source.chmod(0o755)
    (source / "scripts").chmod(0o755)
    parser = tmp_path / "scripts/fixture_inputs_v10.py"
    parser.write_bytes((ROOT / "scripts/fixture_inputs_v10.py").read_bytes())
    (source / "scripts").chmod(0o555)
    source.chmod(0o555)
    config = dict(initial["config"], runner=runner, fixtures=["101"])
    drawing = tmp_path / "data/bench/cadgenbench/101/input.png"
    drawing.parent.mkdir(parents=True)
    drawing.write_bytes(b"constructed drawing bytes")
    paths = [tmp_path / name for name in initial["source_files"]] + [parser]
    monkeypatch.setattr(manifest, "source_paths", lambda *args: paths)
    monkeypatch.setattr(manifest, "git", lambda *args: "original source")
    monkeypatch.setattr(manifest, "dependency_hashes", lambda: [])
    monkeypatch.setattr(manifest, "installed_inventory", lambda: synthetic_expected(tmp_path))
    monkeypatch.setattr(manifest, "claude_binaries", lambda: {"synthetic": True})
    bench = drawing.parent.parent
    provenance = manifest.capture_provenance(tmp_path, bench, config, {})
    # Recreate the snapshot with this parser included, then edit live helpers.
    import shutil
    for directory in source.rglob("*"):
        if directory.is_dir():
            directory.chmod(0o755)
    source.chmod(0o755)
    shutil.rmtree(source)
    (board / "source.patch").chmod(0o644)
    manifest.snapshot_source(tmp_path, board, provenance)
    parser.write_text("raise RuntimeError('live parser must not load')\n")
    monkeypatch.setattr(fixture_inputs_v10, "fixture_inputs", lambda *args: pytest.fail("live parser used"))
    monkeypatch.setattr(run_v10, "cli_isolation_environment", lambda: pytest.fail("live CLI helper used"))
    archived = manifest.capture_provenance(tmp_path, bench, config, {}, source_provenance=provenance)
    assert archived == provenance
    drawing.write_bytes(b"changed visible input")
    changed = manifest.capture_provenance(tmp_path, bench, config, {}, source_provenance=provenance)
    assert manifest.fingerprint(changed) != manifest.fingerprint(provenance)


@pytest.mark.parametrize("value", ["1", "2", "yes", "-1"])
def test_optimized_python_is_refused_before_a_validated_run(value):
    with pytest.raises(ValueError, match="assertions"):
        manifest.validated_environment({"PYTHONOPTIMIZE": value})


def test_already_optimized_interpreter_is_refused():
    code = "from scripts.run_manifest_v10 import validated_environment; validated_environment({})"
    result = subprocess.run([sys.executable, "-O", "-B", "-c", code], cwd=ROOT,
                            capture_output=True, text=True)
    assert result.returncode != 0 and "require Python assertions" in result.stderr


@pytest.mark.parametrize("value", ["random", "-1", "4294967296", ""])
def test_random_or_invalid_hash_seed_is_refused(value):
    with pytest.raises(ValueError, match="fixed numeric"):
        manifest.validated_environment({"PYTHONHASHSEED": value})


def test_validated_runtime_records_fixed_seed_and_suppresses_bytecode():
    env = manifest.validated_environment({})
    assert env["PYTHONHASHSEED"] == "0" and env["PYTHONDONTWRITEBYTECODE"] == "1"
    assert manifest.validated_environment({"PYTHONHASHSEED": "17"})["PYTHONHASHSEED"] == "17"
    with pytest.raises(ValueError, match="legacy"):
        manifest.validated_environment({"V7_HOLECHART": "1"})


@pytest.mark.parametrize("name", ["ANTHROPIC_CUSTOM_HEADERS", "OPENAI_CUSTOM_HEADERS", "HTTP_PROXY",
                                  "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY", "http_proxy", "https_proxy",
                                  "all_proxy", "no_proxy", "SSL_CERT_FILE", "SSL_CERT_DIR", "PATH"])
def test_transport_setting_changes_are_bound_without_exposing_values(name):
    first = manifest.environment_flags({name: "opaque-setting-one"})
    second = manifest.environment_flags({name: "opaque-setting-two"})
    assert "opaque-setting" not in json.dumps(first)
    assert manifest.fingerprint(first) != manifest.fingerprint(second)
    assert manifest.fingerprint(first) != manifest.fingerprint(manifest.environment_flags({}))
    assert manifest.fingerprint(manifest.environment_flags({name: ""})) != manifest.fingerprint({})


def _cache_server(tmp_path, monkeypatch):
    cache = tmp_path / "tools.json"
    monkeypatch.setenv("HARNESS_TOOL_CACHE", str(cache))
    monkeypatch.delenv("HARNESS_TOOL_CACHE_SHA256", raising=False)
    server = harness_v10.Server.__new__(harness_v10.Server)
    server._bd_tools = lambda: {}
    tools = server._build_tools()
    digest = manifest.hash_file(cache)
    cache.chmod(0o444)
    monkeypatch.setenv("HARNESS_TOOL_CACHE_SHA256", digest)
    return server, cache, tools


def test_archived_cache_is_read_without_rebuilding_or_touching_source(tmp_path, monkeypatch):
    server, cache, tools = _cache_server(tmp_path, monkeypatch)
    server._bd_tools = lambda: pytest.fail("sealed tools must not rebuild")
    assert server._build_tools() == tools and server._cache_ready
    assert not cache.stat().st_mode & 0o222
    assert manifest.verify_tool_cache(tmp_path, manifest.hash_file(cache))


@pytest.mark.parametrize("fault", ["missing", "changed", "stale_source_key", "symlink"])
def test_sealed_cache_never_silently_regenerates_after_corruption(tmp_path, monkeypatch, fault):
    server, cache, _ = _cache_server(tmp_path, monkeypatch)
    server._bd_tools = lambda: pytest.fail("corrupted sealed tools must not rebuild")
    if fault == "missing":
        cache.unlink()
    elif fault == "symlink":
        other = tmp_path / "other.json"
        other.write_bytes(cache.read_bytes())
        cache.unlink()
        cache.symlink_to(other)
    else:
        cache.chmod(0o644)
        value = json.loads(cache.read_text())
        value["ours"] = ["wrong archived source"]
        cache.write_text(json.dumps(value))
        cache.chmod(0o444)
        if fault == "stale_source_key":
            monkeypatch.setenv("HARNESS_TOOL_CACHE_SHA256", manifest.hash_file(cache))
    with pytest.raises(ValueError, match="declared board tool cache"):
        server._build_tools()


def test_cache_verification_refuses_writable_or_symlink_artifact(tmp_path):
    cache = tmp_path / "tools.json"
    cache.write_bytes(b"constructed schemas")
    digest = manifest.hash_file(cache)
    assert not manifest.verify_tool_cache(tmp_path, digest)
    cache.chmod(0o444)
    assert manifest.verify_tool_cache(tmp_path, digest)
    cache.unlink()
    other = tmp_path / "other.json"
    other.write_bytes(b"constructed schemas")
    other.chmod(0o444)
    cache.symlink_to(other)
    assert not manifest.verify_tool_cache(tmp_path, digest)
