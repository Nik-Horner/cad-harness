"""Overnight launch safety and detached process contracts; no model calls."""
import fcntl
import json
from types import SimpleNamespace

import pytest

from scripts import overnight_v11 as launch


@pytest.mark.parametrize("line", [
    "ANTHROPIC_API_KEY=test-only-key",
    "export ANTHROPIC_API_KEY='test-only-key'",
    'ANTHROPIC_API_KEY="test-only-key" # comment',
    "ANTHROPIC_API_KEY=test-only-key # comment",
])
def test_external_key_file_reads_only_literal_anthropic_key(tmp_path, line):
    path = tmp_path / ".env.local"
    path.write_text("OTHER_SECRET=unrelated\n" + line + "\n")
    assert launch.credential_from_file(path) == "test-only-key"


@pytest.mark.parametrize("content", [
    "OTHER_SECRET=unrelated",
    "ANTHROPIC_API_KEY=",
    "ANTHROPIC_API_KEY=$(cat private)",
    "ANTHROPIC_API_KEY='unterminated",
    "ANTHROPIC_API_KEY=first\nANTHROPIC_API_KEY=second",
])
def test_credential_file_rejects_missing_dynamic_or_ambiguous_values(tmp_path, content):
    path = tmp_path / ".env.local"
    path.write_text(content)
    with pytest.raises(ValueError):
        launch.credential_from_file(path)


def test_default_only_checks_without_dispatch(monkeypatch):
    checked = []
    monkeypatch.setattr(launch.sys, "argv", ["overnight_v11.py"])
    monkeypatch.setattr(launch, "preflight", lambda tag, env, lanes, **kwargs: checked.append((tag, lanes)))
    monkeypatch.setattr(launch.subprocess, "Popen", lambda *a, **k: pytest.fail("unexpected launch"))
    launch.main()
    assert checked == [("opus55max_v11_mac", 1)]


def test_board_configuration_preserves_uniform_quality_and_no_deadline():
    command = launch.board_command("night", start=True)
    assert command[command.index("--effort") + 1] == "max"
    assert command[command.index("--timeout") + 1] == "0"
    assert command[command.index("--lanes") + 1] == "1"
    assert command[command.index("--max-output-tokens") + 1] == "65536"
    assert "--fixtures" not in command
    assert "--approve-full-board" in command
    assert "--dry-run" in launch.board_command("night")
    parallel = launch.board_command("night", start=True, lanes=6)
    assert parallel[parallel.index("--lanes") + 1] == "6"
    assert all("budget" not in item for item in parallel)


@pytest.mark.parametrize("unsupported", [False, True])
def test_preflight_checks_warmed_provider_schemas_before_dispatch(tmp_path, monkeypatch, unsupported):
    env = launch.environment()
    env["HARNESS_TOOL_CACHE"] = str(tmp_path / "tools.json")
    schema = {"type": "object", "properties": {}}
    if unsupported:
        schema["oneOf"] = [{"required": ["first"]}, {"required": ["second"]}]
    (tmp_path / "tools.json").write_text(json.dumps({"tools": [
        {"name": "external_tool", "description": "full", "inputSchema": schema}]}))
    caffeinate = tmp_path / "caffeinate"
    caffeinate.touch()
    monkeypatch.setattr(launch, "CAFFEINATE", str(caffeinate))
    monkeypatch.setattr(launch, "ROOT", tmp_path)
    monkeypatch.setattr(launch.sys, "platform", "darwin")
    monkeypatch.setattr(launch.subprocess, "check_output", lambda *a, **k: "AC Power")
    monkeypatch.setattr(launch.shutil, "disk_usage", lambda path: SimpleNamespace(free=40 * 1024**3))
    execute = launch.subprocess.run
    checked = []
    def run(command, **kwargs):
        if any("validate_mcp_tools" in arg for arg in command):
            checked.append(True)
            return execute(command, **kwargs, capture_output=True)
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(launch.subprocess, "run", run)
    if unsupported:
        with pytest.raises(launch.subprocess.CalledProcessError):
            launch.preflight("audit", env)
    else:
        launch.preflight("audit", env)
    assert checked == [True]


def test_detached_start_keeps_secret_off_disk_and_passes_held_lock(tmp_path, monkeypatch):
    monkeypatch.setattr(launch, "ROOT", tmp_path)
    monkeypatch.setattr(launch.sys, "argv", ["overnight_v11.py", "--start", "--lanes", "6",
                                          "--package-name", "own-board"])
    monkeypatch.setattr(launch, "preflight", lambda *a, **k: None)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-only-secret")
    def spawn(command, **kwargs):
        assert "test-only-secret" not in " ".join(command)
        assert command[command.index("--lanes") + 1] == "6"
        assert command[command.index("--package-name") + 1] == "own-board"
        assert kwargs["env"]["ANTHROPIC_API_KEY"] == "test-only-secret"
        assert kwargs["start_new_session"] is True
        assert kwargs["stdin"] == launch.subprocess.DEVNULL
        assert len(kwargs["pass_fds"]) == 1
        with open(tmp_path / "results/overnight/opus55max_v11_mac/launcher.lock", "a") as second:
            with pytest.raises(BlockingIOError):
                fcntl.flock(second, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return SimpleNamespace(pid=123)
    monkeypatch.setattr(launch.subprocess, "Popen", spawn)
    launch.main()
    for path in tmp_path.rglob("*"):
        if path.is_file():
            assert b"test-only-secret" not in path.read_bytes()


def test_worker_keeps_awake_and_records_failure_without_claiming_completion(tmp_path, monkeypatch):
    monkeypatch.setattr(launch, "ROOT", tmp_path)
    folder = tmp_path / "results/overnight/opus55max_v11_mac"
    folder.mkdir(parents=True)
    calls = []
    with open(folder / "launcher.lock", "a") as lock:
        monkeypatch.setattr(launch.sys, "argv", ["overnight_v11.py", "--worker-lock-fd", str(lock.fileno())])
        def run(command, **kwargs):
            calls.append(command)
            return SimpleNamespace(returncode=1)
        monkeypatch.setattr(launch.subprocess, "run", run)
        launch.main()
    assert calls[0][:2] == [launch.CAFFEINATE, "-is"]
    state = json.loads((folder / "status.json").read_text())
    assert state["status"] == "board-exited" and state["exit_code"] == 1


def test_existing_launcher_refuses_second_dispatch(tmp_path, monkeypatch):
    monkeypatch.setattr(launch, "ROOT", tmp_path)
    monkeypatch.setattr(launch.sys, "argv", ["overnight_v11.py", "--start"])
    monkeypatch.setattr(launch, "preflight", lambda *a, **k: pytest.fail("duplicate dispatch"))
    folder = tmp_path / "results/overnight/opus55max_v11_mac"
    folder.mkdir(parents=True)
    with open(folder / "launcher.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(SystemExit):
            launch.main()


@pytest.mark.parametrize("board_code,package_code", [(0, 0), (0, 2), (1, None)])
def test_automatic_package_requires_successful_board_and_preserves_failure(
        tmp_path, monkeypatch, board_code, package_code):
    monkeypatch.setattr(launch, "ROOT", tmp_path)
    folder = tmp_path / "results/overnight/own-board"
    folder.mkdir(parents=True)
    calls = []
    def run(command, **kwargs):
        calls.append(command)
        return SimpleNamespace(returncode=board_code if len(calls) == 1 else package_code)
    monkeypatch.setattr(launch.subprocess, "run", run)
    with open(folder / "launcher.lock", "a") as lock:
        monkeypatch.setattr(launch.sys, "argv", ["overnight_v11.py", "--tag", "own-board",
            "--lanes", "6", "--package-name", "own-submission", "--worker-lock-fd", str(lock.fileno())])
        launch.main()
    state = json.loads((folder / "status.json").read_text())
    assert state["lanes"] == 6
    assert len(calls) == (1 if board_code else 2)
    assert state["exit_code"] == (board_code or package_code)
    if package_code is not None:
        assert "package_board_v11.py" in " ".join(calls[1])
        assert state["package_exit_code"] == package_code
        assert ("submission_zip" in state) == (package_code == 0)
    else:
        assert "submission_zip" not in state and "package_exit_code" not in state


@pytest.mark.parametrize("provider,model,key_name", [("anthropic", "claude-opus-5-5", "ANTHROPIC_API_KEY"),
                                                     ("openai", "gpt-6-astra", "OPENAI_API_KEY")])
def test_selected_provider_launcher_and_literal_credential_are_isolated(tmp_path, provider, model, key_name):
    path = tmp_path / ".env.local"
    path.write_text("ANTHROPIC_API_KEY=own-anthropic-key\nOPENAI_API_KEY=own-openai-key\nUNRELATED=hidden")
    assert launch.credential_from_file(path, provider) == f"own-{provider}-key"
    command = launch.board_command("own-v11", provider=provider)
    assert command[command.index("--provider") + 1] == provider
    assert command[command.index("--model") + 1] == model
    assert command[command.index("--effort") + 1] == "max"
    assert command[command.index("--max-output-tokens") + 1] == "65536"
    assert command[command.index("--timeout") + 1] == "0"
    assert command[1] == "-B" and command[2].endswith("board_run_v11.py")
