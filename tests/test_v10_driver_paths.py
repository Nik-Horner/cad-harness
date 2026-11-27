"""Declared driver paths at fake launch boundaries; no CAD or model calls."""
import hashlib
import json
import os
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import fixture_inputs_v10, run_v10, run_v10_api


class LaunchBoundary(RuntimeError):
    pass


@pytest.fixture
def setup(monkeypatch, tmp_path):
    source = tmp_path / "archived-source"
    prompts = source / "prompts" / "v10"
    prompts.mkdir(parents=True)
    for name, text in {"edit_base.txt": "Owned archive base {OUTPUT}",
                       "TOOLS.md": "Owned archive tools", "OURS.md": "Owned archive doctrine",
                       "OPERATIONS.md": "Owned archive policy"}.items():
        (prompts / name).write_text(text)
    default, declared = tmp_path / "default-inputs", tmp_path / "declared-inputs"
    for bench in (default, declared):
        fixture = bench / "constructed"
        fixture.mkdir(parents=True)
        (fixture / "drawing.png").write_bytes(b"own synthetic drawing bytes")
        (fixture / "input.step").write_bytes(b"own synthetic source bytes, not native CAD")
    (tmp_path / "input-link").symlink_to(declared, target_is_directory=True)
    cache_parent = tmp_path / "shared-cache"
    cache_parent.mkdir()
    (tmp_path / "cache-link").symlink_to(cache_parent, target_is_directory=True)
    monkeypatch.chdir(tmp_path)
    for driver in (run_v10, run_v10_api):
        monkeypatch.setattr(driver, "ROOT", source)
        monkeypatch.setattr(driver, "BENCH", default)
    for key in ("HARNESS_TOOL_CACHE", "HARNESS_TOOL_CACHE_SHA256", "PYTHONDONTWRITEBYTECODE"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr("cadai.memcap.cap_default", lambda: (None, "test cap stub"))
    monkeypatch.setattr("cadai.v10.runtime_evidence.prepare_expected", lambda *args: {})
    preflight = []
    monkeypatch.setattr("cadai.v10.validity_gate.preflight", lambda root: preflight.append(root) or {})
    prompt_module = ModuleType("scripts.toolloop_v10")
    prompt_module.SYSTEM, prompt_module.EDITING = "Owned system", "Owned editing"
    monkeypatch.setitem(sys.modules, "scripts.toolloop_v10", prompt_module)
    looked_up = []

    def fixture_inputs(directory):
        directory = Path(directory)
        looked_up.append(directory)
        return [directory / "drawing.png"], directory / "input.step", "Own declared edit instruction", True

    monkeypatch.setattr(fixture_inputs_v10, "fixture_inputs", fixture_inputs)
    executable = tmp_path / "fake-cli"
    executable.touch()
    monkeypatch.setattr("shutil.which", lambda name: str(executable))
    monkeypatch.setattr(run_v10.subprocess, "check_output", lambda *args, **kwargs: "2.1.999 test CLI")
    monkeypatch.setattr(run_v10.subprocess, "run", lambda *args, **kwargs: pytest.fail("external process launched"))
    launches = []

    def cli_launch(command, **kwargs):
        launches.append({"command": command, "cwd": kwargs.get("cwd"), "env": kwargs.get("env")})
        raise LaunchBoundary("stop before CLI process")

    def mcp_launch(command, env, err_path, cwd):
        launches.append({"command": command, "cwd": cwd, "env": env})
        raise LaunchBoundary("stop before MCP process")

    monkeypatch.setattr(run_v10.subprocess, "Popen", cli_launch)
    monkeypatch.setattr(run_v10_api, "StdioMCP", mcp_launch)
    monkeypatch.setattr(run_v10_api, "make_adapter", lambda *args: pytest.fail("model adapter initialized"))
    return source, default, declared, cache_parent / "tools.json", looked_up, preflight, launches


def argv(driver, work):
    args = ["run_v10.py" if driver == "cli" else "run_v10_api.py", "--fixture", "constructed",
            "--out", str(work), "--prompt", "merged", "--timeout", "0"]
    if driver != "cli":
        args.extend(["--provider", driver])
    return args


def main(driver):
    return run_v10.main() if driver == "cli" else run_v10_api.main()


@pytest.mark.parametrize("driver", ["cli", "openai", "anthropic"])
@pytest.mark.parametrize("declared_bench,declared_cache", [(False, False), (True, False), (False, True), (True, True)])
@pytest.mark.parametrize("binding_environment", [False, True])
def test_declared_data_and_cache_paths_preserve_archived_code_root(
        setup, tmp_path, monkeypatch, driver, declared_bench, declared_cache, binding_environment):
    source, default, declared, cache, looked_up, preflight, launches = setup
    work = tmp_path / "run"
    args = argv(driver, work)
    if declared_bench:
        args.extend(["--bench", "input-link/."])
    if declared_cache:
        args.extend(["--tool-cache", "cache-link/tools.json"])
    if binding_environment:
        monkeypatch.setenv("HARNESS_TOOL_CACHE_SHA256", "a" * 64)
        monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")
    monkeypatch.setattr(sys, "argv", args)
    with pytest.raises(LaunchBoundary):
        main(driver)
    fixture = (declared if declared_bench else default) / "constructed"
    assert looked_up == [fixture]
    assert preflight == [source]
    assert len(launches) == 1 and launches[0]["cwd"] == str(source)
    server = json.loads((work / "mcp.json").read_text())["mcpServers"]["cad"]
    flags = server["env"]
    assert server["command"] == sys.executable
    assert server["args"] == [str(source / "scripts" / "harness_v10.py")]
    assert flags["PYTHONPATH"].split(os.pathsep) == [str(source / "src"), str(source / "vendor_v10")]
    assert flags["HARNESS_WORK"] == str(work) and flags["HARNESS_OUT"] == str(work / "output.step")
    assert json.loads(flags["HARNESS_DRAWINGS"]) == [str(fixture / "drawing.png")]
    assert flags["HARNESS_INPUT_STEP"] == str(fixture / "input.step")
    assert flags["HARNESS_INSTRUCTION_SHA256"] == hashlib.sha256(b"Own declared edit instruction").hexdigest()
    assert flags.get("HARNESS_TOOL_CACHE") == (str(cache) if declared_cache else None)
    assert flags.get("HARNESS_TOOL_CACHE_SHA256") == ("a" * 64 if declared_cache and binding_environment else None)
    assert flags.get("PYTHONDONTWRITEBYTECODE") == ("1" if binding_environment else None)
    if driver != "cli":
        assert all(launches[0]["env"][key] == value for key, value in flags.items())
    prompt = (work / "system.txt").read_text()
    assert all(text in prompt for text in ("Owned archive base", "Owned archive tools",
                                         "Owned archive doctrine", "Owned archive policy"))
    assert str(work / "output.step") in prompt
    assert not cache.exists() and not (source / "results").exists()


@pytest.mark.parametrize("driver", ["cli", "openai", "anthropic"])
@pytest.mark.parametrize("damage", ["missing", "file"])
def test_invalid_declared_bench_fails_before_input_or_process_work(setup, tmp_path, monkeypatch, driver, damage):
    source, default, declared, cache, looked_up, preflight, launches = setup
    path = tmp_path / "invalid-bench"
    if damage == "file":
        path.write_bytes(b"own non-directory placeholder")
    monkeypatch.setattr(sys, "argv", argv(driver, tmp_path / "run") + ["--bench", str(path)])
    with pytest.raises(SystemExit) as error:
        main(driver)
    assert error.value.code == 2
    assert looked_up == preflight == launches == []
    assert not (tmp_path / "run").exists()
