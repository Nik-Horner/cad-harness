"""run_v10_openai.py: same harness, same env, same transcript shape, new driver.

The port is only a valid experiment if the ONE variable that changed is the
model. These tests pin the things that must be identical to run_v10.py — the
env block the server is spawned with, the prompt selection, the transcript
names downstream readers key on — and the conversions that are new: MCP tool
schemas to Responses API function tools, and MCP image blocks to
`input_image` parts inside a `function_call_output` array.
"""
import ast
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from scripts.run_v10_openai import mcp_tools_to_openai, mcp_result_to_output  # noqa: E402

SRC = (ROOT / "scripts" / "run_v10_api.py").read_text(encoding="utf-8")
SRC_V10 = (ROOT / "scripts" / "run_v10.py").read_text(encoding="utf-8")


# --- conversions -------------------------------------------------------------

def test_tool_schema_maps_one_to_one_and_is_not_strict():
    tools = [{"name": "execute", "description": "run code",
              "inputSchema": {"type": "object",
                              "properties": {"code": {"type": "string"}},
                              "required": ["code"]}}]
    out = mcp_tools_to_openai(tools)
    assert out == [{"type": "function", "name": "execute",
                    "description": "run code",
                    "parameters": tools[0]["inputSchema"], "strict": False}]


def test_tool_without_schema_is_rejected_instead_of_losing_its_arguments():
    with pytest.raises(ValueError, match="reset:.*inputSchema must have type object"):
        mcp_tools_to_openai([{"name": "reset"}])


def test_explicit_argument_free_tool_keeps_its_empty_object_schema():
    schema = {"type": "object", "properties": {}}
    out = mcp_tools_to_openai([{"name": "reset", "inputSchema": schema}])
    assert out[0]["parameters"] == schema


def test_image_block_becomes_input_image_data_url():
    """The whole vision path — see_drawing, grid, depth_map, render_view —
    arrives as {"type":"image","data":b64}. It has to leave as an
    input_image part or the model is blind."""
    r = {"content": [{"type": "image", "data": "AAAA", "mimeType": "image/png"},
                     {"type": "text", "text": "{\"ok\": true}"}]}
    parts, log, n = mcp_result_to_output(r, "high")
    assert n == 1
    assert parts[0] == {"type": "input_image",
                        "image_url": "data:image/png;base64,AAAA",
                        "detail": "high"}
    assert parts[1] == {"type": "input_text", "text": "{\"ok\": true}"}
    assert "[image image/png" in log and "{\"ok\": true}" in log


def test_error_results_are_labelled_and_never_empty():
    parts, log, n = mcp_result_to_output({"content": [], "isError": True}, "high")
    assert parts[0] == {"type": "input_text", "text": "TOOL ERROR:"}
    assert any(p["text"] == "(no output)" for p in parts if p["type"] == "input_text")
    assert n == 0


def test_detail_is_passed_through():
    r = {"content": [{"type": "image", "data": "x"}]}
    assert mcp_result_to_output(r, "low")[0][0]["detail"] == "low"


# --- parity with run_v10.py ----------------------------------------------------

def _env_keys(src):
    """The env block is a dict literal; collect its string keys."""
    tree = ast.parse(src)
    keys = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            for k in node.keys:
                if isinstance(k, ast.Constant) and isinstance(k.value, str) \
                        and k.value.startswith(("HARNESS_", "BUILD123D_", "PYTHONPATH")):
                    keys.add(k.value)
    return keys


def test_server_env_block_matches_run_v10():
    """Two experiments once fired zero times because a flag was set on the
    wrong process. The server must be spawned with exactly the env run_v10
    gives it — nothing added, nothing dropped."""
    assert _env_keys(SRC) == _env_keys(SRC_V10)
    assert 'k.startswith("V7_")' in SRC        # the V7_* forwarding
    assert "dict(os.environ, **srv_env)" in SRC  # parent env + block, not block alone


def test_prompt_modes_are_the_same_three():
    assert 'choices=("ours", "his", "merged")' in SRC
    for needle in ('ROOT / "prompts" / "v10" / "TOOLS.md"',
                   'ROOT / "prompts" / "v10" / "OURS.md"',
                   '"edit_base.txt" if kind == "edit"'):
        assert needle in SRC, needle


def test_output_placeholder_is_substituted():
    assert '.replace("{OUTPUT}"' in SRC


def test_initialize_is_sent_exactly_once():
    """initialize resets the build123d session. Resume rounds must reuse the
    live process, never re-initialize it."""
    assert SRC.count('mcp.request("initialize"') == 1


# --- what downstream readers depend on -----------------------------------------

def test_transcript_keeps_the_mcp_cad_prefix():
    """rnd.py matches r'^  \\[\\s*\\d+\\] mcp__cad__export'; run_features.py
    does name.split('__')[-1]. A bare name breaks both."""
    assert 'full = f"mcp__cad__{fc.name}"' in SRC
    assert '{"type": "tool_use", "name": full' in SRC
    assert 'print(f"  [{tag}{n_calls:3d}] {full}"' in SRC


def test_tool_result_events_carry_is_error_and_block_content():
    assert '"is_error": bool(r.get("isError"))' in SRC
    assert '"content": [{"type": "text", "text": txt[:20000]}]' in SRC


def test_argv_compatible_with_the_sweep_drivers():
    """rnd.py and board_run_v10.py build argv for any --runner."""
    for flag in ("--cli", "--prompt", "--out", "--timeout", "--effort",
                 "--brief", "--max-turns", "--dims", "--fixture", "--bench", "--tool-cache"):
        assert f'"{flag}"' in SRC, flag
    assert '"--input-png"' in SRC
    assert "if not a.fixture and not a.input_png:" in SRC


def test_effort_is_always_explicit():
    """'' meant 'CLI default' under claude; Astra's default is model-dependent.
    Every run must send and print an effort."""
    assert 'choices=("low", "medium", "high", "xhigh", "max")' in SRC
    assert 'make_adapter(a.provider, a.model, a.effort, a.max_output_tokens)' in SRC


def test_first_run_is_the_same_experiment_as_run_v10():
    """Attaching the PNG directly is pzfreo's behaviour, not ours; it is an
    A/B, so it must default off."""
    i = SRC.index('"--attach-png"')
    assert 'action="store_true"' in SRC[i:i + 200]


def test_harness_death_aborts_instead_of_feeding_errors_until_max_turns():
    assert 'harness_dead = isinstance(e, (MCPConnectionLost, MCPRequestUnresolved))' in SRC
    i = SRC.index("if harness_dead:")
    assert "dead.set()" in SRC[i:i + 400]


def test_deadline_kills_the_process_group():
    assert "os.killpg(self.p.pid, signal.SIGKILL)" in SRC
    assert '"start_new_session": True' in SRC


def test_cli_pending_cad_call_is_not_backgrounded_or_idle_cancelled():
    from scripts.run_v10 import cli_isolation_environment

    env = cli_isolation_environment()
    assert env["CLAUDE_CODE_MCP_TOOL_IDLE_TIMEOUT"] == "0"
    assert env["CLAUDE_CODE_MCP_AUTO_BACKGROUND_MS"] == "0"
    # An overall timeout of zero would instead create a one-second deadline.
    assert "MCP_TOOL_TIMEOUT" not in env


def test_stop_check_is_imported_not_copied():
    """One implementation of the accounting prompt, shared by both drivers."""
    assert "from scripts.run_v10 import _stop_check" in SRC
    assert "def _stop_check" not in SRC
