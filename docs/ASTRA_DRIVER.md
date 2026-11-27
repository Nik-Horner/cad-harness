# Astra driver — `run_v9_openai.py`

## Why this file exists

The V9 OpenAI driver runs the same CAD harness as the Claude CLI driver. See [historical benchmark results](BENCHMARKS.md).

## Design choices

| Topic | Decision |
|---|---|
| API | OpenAI **Responses** API (function calling + vision in tool outputs) |
| Not used | Agents SDK — we must convert MCP `{"type":"image","data":...}` to `input_image` parts inside `function_call_output` |
| MCP client | ~60 lines stdio JSON-RPC (`StdioMCP` class) |
| Defaults | `--model gpt-6-astra`, `--prompt ours`, `--effort high`, attach PNG **off** |
| Parity | Env block, deadline, process-group kill, resume/accounting loop match `run_v9.py` |

## Vision path

Tools return image blocks in MCP results. The driver converts them to:

```json
{"type": "input_image", "image_url": "data:image/png;base64,...", "detail": "high"}
```

Without this conversion the model is **blind** even when `see_drawing` succeeds.

## Commands

```bash
# No API key — lists tools, converts schemas, round-trips see_drawing
python scripts/run_v9_openai.py --fixture 149 --dry-run

# Full run (needs OPENAI_API_KEY + model access)
python scripts/run_v9_openai.py --fixture 149 --prompt ours --effort high

# Leaderboard submission (after validating `--prompt ours` baseline)
python scripts/run_v9_openai.py --fixture 149 --prompt merged --effort high

# Match pzfreo prompt experiment
python scripts/run_v9_openai.py --fixture 149 --prompt his --effort high
```

## Blockers you may hit

- **`OPENAI_API_KEY` unset** — driver exits cleanly with message.
- **Model rollout** — `gpt-6-astra` may not be on every account yet.
- **Fixture path** — requires `data/bench/cadgenbench/<id>/` or pass custom work dir via future wrapper.

## Tests

```bash
python -m pytest tests/test_run_v9_openai.py -q
```

Pins env-key parity with `run_v9.py`, tool schema mapping, and image conversion.

## Alternative: Codex CLI

Some public submissions drive Astra through Codex CLI MCP config. We chose the **API directly** for reproducibility and full control of the loop — no CLI login state.
