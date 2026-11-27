"""Provider-free authored dry-run and static prompt contracts."""
import copy
import hashlib
import json
import os
from pathlib import Path
import sys

import pytest

from scripts import run_v11_api, run_manifest_v11, toolloop_v11
from cadai.v11.providers import AnthropicAdapter, OpenAIAdapter
from test_v11_providers import FakeMessages, FakeResponses, output, task, workflow, workflow_response, workflow_tools
from types import SimpleNamespace


@pytest.mark.parametrize("mode", ["gen", "edit"])
@pytest.mark.parametrize("provider", ["openai", "anthropic"])
def test_authored_dry_run_never_initializes_provider_or_replays_cad(tmp_path, monkeypatch, provider, mode):
    source = tmp_path / "source"
    prompts = source / "prompts" / "v11"
    prompts.mkdir(parents=True)
    for name in ("gen_base.txt", "edit_base.txt", "TOOLS.md", "OURS.md", "OPERATIONS.md"):
        (prompts / name).write_text(f"Owned archived {name}; use the task output path")
    fixture = tmp_path / "inputs" / "authored"
    fixture.mkdir(parents=True)
    (fixture / "input.png").write_bytes(b"own drawing bytes, mocked transport does not decode")
    paths = ["input.png"]
    if mode == "edit":
        paths.append("input.step")
        (fixture / "input.step").write_bytes(b"own starting STEP placeholder")
    (fixture / "description.yaml").write_text(json.dumps({"task_type": "editing" if mode == "edit" else "generation",
        "description": "Own authored task", "input_files": paths}))
    work = tmp_path / "work"
    calls, connections = [], []

    class MCP:
        def __init__(self, cmd, env, err_path, cwd):
            connections.append(self)
            self.closed = False
            assert cmd == [sys.executable, str(source / "scripts/harness_v11.py")]
            assert cwd == str(source)
            assert not {"ANTHROPIC_API_KEY", "OPENAI_API_KEY"} & set(env)
            assert not any(name.startswith("V7_") for name in env)
            assert env["PYTHONPATH"].split(os.pathsep) == [str(source / "src"), str(source / "vendor_v10")]

        def request(self, method, params=None, **kwargs):
            calls.append((method, copy.deepcopy(params)))
            if method == "tools/list":
                return {"tools": [{"name": name, "inputSchema": {"type": "object"}}
                                  for name in ("measure", "see_drawing")]}
            return {"content": [{"type": "text", "text": "Own preflight response"}]}

        def close(self):
            self.closed = True

    monkeypatch.setenv("V7_PERSIST", "1")
    monkeypatch.setattr(run_v11_api, "ROOT", source)
    monkeypatch.setattr(run_v11_api, "StdioMCP", MCP)
    monkeypatch.setattr(run_v11_api, "make_adapter", lambda *args: pytest.fail("Provider initialized in no-call preflight"))
    monkeypatch.setattr("cadai.v11.validity_gate.preflight", lambda root: {"scope": "own stub validity"})
    monkeypatch.setattr("cadai.v11.runtime_evidence.prepare_expected", lambda *args: {})
    for name in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "V11_OFFICIAL_INPUT_IDENTITY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(sys, "argv", ["run_v11_api.py", "--provider", provider, "--fixture", "authored",
        "--bench", str(fixture.parent), "--out", str(work), "--dry-run"])
    run_v11_api.main()
    assert [method for method, _ in calls] == ["initialize", "tools/list", "tools/call"]
    assert calls[-1][1] == {"name": "see_drawing", "arguments": {"sheet": 1}}
    assert connections[0].closed
    prompt = (work / "system.txt").read_text()
    assert all(f"Owned archived {name}" in prompt for name in (f"{mode}_base.txt", "TOOLS.md", "OURS.md", "OPERATIONS.md"))
    assert "{OUTPUT}" not in prompt and str(work / "output.step") not in prompt
    assert str(work / "output.step") in (work / "task.txt").read_text()
    assert not (work / "api.jsonl").exists() and not (work / "output.step").exists()


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
def test_journal_identity_changes_do_not_repeat_named_work_directions(provider):
    client = FakeMessages([workflow_response(0), workflow_response(1)]) if provider == "anthropic" else FakeResponses([
        workflow_response(0, "openai"), workflow_response(1, "openai")])
    adapter = (AnthropicAdapter(SimpleNamespace(messages=client), "claude-opus-5-5", "max", 65536)
               if provider == "anthropic" else OpenAIAdapter(SimpleNamespace(responses=client), "own-model", "max", 65536))
    tools = adapter.tools(workflow_tools())
    adapter.workflow = dict(workflow("plan", ["analyze", "publish_verification"]),
        items={"missing": ["measurement:own-width"]}, identity={"source_sha256": "a"*64, "progress_sha256": "b"*64})
    adapter.respond("same source policy", [task()], tools)
    adapter.workflow["identity"]["progress_sha256"] = "c"*64
    adapter.respond("same source policy", [output("call-0")], tools)
    second = client.requests[-1]
    if provider == "openai":
        assert len(second["input"]) == 1
    else:
        assert second["messages"][-1]["role"] == "user"
    assert "measurement:own-width" in json.dumps(client.requests[0])
    assert "source_sha256" not in json.dumps(client.requests[0])


@pytest.mark.parametrize("mode", ["gen", "edit"])
def test_compact_prompt_has_one_authoritative_policy_and_all_variants_share_it(mode):
    prompt = toolloop_v11.load_prompt(mode)
    assert prompt == toolloop_v11.load_prompt(mode, "merged")
    assert len(prompt) < 10000
    assert prompt.count("V11 operational policy") == 1
    assert "No default task deadline" in prompt
    assert "typed measurement bindings" in prompt and "source expectations remain independent" in prompt
    assert "all declared sheets" in prompt.lower()
    assert "strict current saved-output verification" in prompt.lower()


def test_runtime_snapshot_covers_every_v11_module_and_prompt():
    root = Path(__file__).resolve().parents[1]
    paths = {path.relative_to(root).as_posix() for path in run_manifest_v11.source_paths(root)}
    for parent in (root / "src/cadai/v11", root / "prompts/v11"):
        for path in parent.rglob("*"):
            if path.is_file() and "__pycache__" not in path.parts:
                assert path.relative_to(root).as_posix() in paths
    assert "scripts/harness_v11.py" in paths and "infra/cadgenbench_inputs_v10.json" in paths


@pytest.mark.parametrize("mode", ["gen", "edit"])
@pytest.mark.parametrize("provider", ["openai", "anthropic"])
def test_independent_output_paths_reuse_exact_static_provider_prefix(mode, provider):
    first_policy = toolloop_v11.load_prompt(mode, output="/own/run-a/output.step")
    second_policy = toolloop_v11.load_prompt(mode, output="/own/run-b/output.step")
    assert first_policy == second_policy
    assert "/own/run-" not in first_policy and "{OUTPUT}" not in first_policy
    static = []
    for number, policy in enumerate((first_policy, second_policy)):
        raw = workflow_response(number, provider)
        client = FakeMessages([raw]) if provider == "anthropic" else FakeResponses([raw])
        adapter = (AnthropicAdapter(SimpleNamespace(messages=client), "claude-opus-5-5", "max", 65536)
                   if provider == "anthropic" else OpenAIAdapter(SimpleNamespace(responses=client), "own-model", "max", 65536))
        tools = adapter.tools(workflow_tools())
        adapter.respond(policy, [task(f"Write the verified candidate to /own/run-{number}/output.step")], tools)
        request = client.requests[0]
        static.append((request["system" if provider == "anthropic" else "instructions"], request["tools"]))
        assert f"/own/run-{number}/output.step" in json.dumps(request["messages" if provider == "anthropic" else "input"])
    assert static[0] == static[1]
