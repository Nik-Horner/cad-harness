# Harness v9 — collaborator reference

## Mental model

The harness is an **MCP server** (`scripts/harness_v9.py`) that exposes tools to a **driver**:

| Driver | File | Transport |
|---|---|---|
| Claude (default bench path) | `run_v9.py` | Anthropic Claude CLI subprocess |
| GPT-6 Astra | `run_v9_openai.py` | OpenAI Responses API + stdio MCP |

The model sees **tools**, not raw Python files. It calls `execute`, `validate`, `see_drawing`, `project_diff`, `export`, etc. The harness enforces **gates** so bad geometry cannot ship silently.

## v7 vs v9

- **`harness_v7.py`** — frozen early harness (see [historical results](BENCHMARKS.md)). Do not “improve” it in place.
- **`harness_v9.py`** — copy of v7 plus **gen-only bind-then-verify**:
  1. **FOLD FIRST** — one ask when sheet metal bend chain is implied.
  2. **INK FIRST** — after `project_diff` disagrees, one ask before next boolean.
  3. **PLAN BIND** — large missed ink cluster on plan view before export census.
  4. **Export census** — `project_diff` once on gen export (not a file lock).

Edit path matches v7 byte-for-byte.

## Environment variables (common)

Set by drivers; useful when testing the server alone:

| Variable | Meaning |
|---|---|
| `HARNESS_MODE` | `gen` or `edit` |
| `HARNESS_WORK` | Writable run directory |
| `HARNESS_OUT` | Output STEP path |
| `HARNESS_PNG` | Input drawing PNG |
| `BUILD123D_IN_PROCESS` | `1` — in-process OCCT (required here) |
| `PYTHONPATH` | Must include repo root + `vendor/` (subprocess spawn bug) |

See driver source for full block parity between `run_v9.py` and `run_v9_openai.py`.

## Our tools vs build123d-mcp

**From build123d-mcp (v0.3.84):** execute, validate, export, measure, render_view, compare, repair paths, hole finders, etc.

**Ours (because sheets are faint and multi-view):**

| Tool | Purpose |
|---|---|
| `see_drawing` | Per-view ink, layers, binarise before API resize |
| `grid` | mm grid overlay for scale |
| `depth_map` | Thickness field over footprint |
| `record_dimensions` | Bank transcribed dims to `dims.json` |

`compare_edit` exists in toolloop for edits; not re-exposed when bd-mcp `compare` is present.

## Prompt modes (`--prompt`)

| Value | Contents |
|---|---|
| `ours` | `toolloop.SYSTEM` + `TOOLS.md` |
| `his` | `prompts/gen_base.txt` / `edit_base.txt` verbatim |
| `merged` | his bases + `OURS.md` + `TOOLS.md` |

Default for Astra experiments: **`ours`** on `run_v9_openai.py` so the first run isolates the model variable.

## Running the server manually (debug)

```bash
export HARNESS_MODE=gen
export HARNESS_WORK=/tmp/htest
export HARNESS_OUT=/tmp/htest/out.step
export HARNESS_PNG=/path/to/sheet.png
mkdir -p "$HARNESS_WORK"
python scripts/harness_v9.py
```

Send JSON-RPC lines on stdin (see MCP spec). Easier: use `--dry-run` on `run_v9_openai.py`.

## Memory cap

Long OCCT runs can exhaust RAM. `cadai.memcap` applies a platform-specific cap at driver start. Regenerate venv backstop after rebuild — see `docs/SETUP.md`.

## Clean-room rules (product + bench)

- No `selfgrade` in the harness.
- No training on bench fixture inputs (CADGenBench or other benchmarks — see [BENCHMARKS.md](BENCHMARKS.md)).
- `--brief` only when `HARNESS_ALLOW_BRIEF=1` (R&D); off on validated boards.

## Website integration sketch

1. Store user upload to `HARNESS_WORK/input.png`.
2. Build system prompt from `toolloop` + chosen `--prompt` mode.
3. Spawn driver with timeout and max turns (defaults in `run_v9.py`).
4. Stream transcript JSON to UI; on success read `HARNESS_OUT` STEP.
5. Optional: run `render_view` tool result already returns PNG for preview.

Do **not** expose raw MCP on the public internet without auth and resource limits — run jobs in isolated workers.
