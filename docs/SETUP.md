# Setup — macOS and Linux

Adapted from the full bench repo’s macOS runbook. This collaborator repo is smaller but the **same four footguns** apply.

## 1. Bootstrap

```bash
./infra/bootstrap.sh
source .venv/bin/activate
python -m pytest tests/ -q
python scripts/check_memcap.py
```

## 2. Vendored build123d-mcp

Not in git. Bootstrap clones [pzfreo/build123d-mcp](https://github.com/pzfreo/build123d-mcp) at **v0.3.84** into `vendor/build123d_mcp/`.

Override tag: `BUILD123D_MCP_TAG=v0.3.84 ./infra/bootstrap.sh`

Requires **mcp 2.x** (installed by `pyproject.toml`).

## 3. Bench fixtures (optional)

### CADGenBench (this harness)

Only needed to run `--fixture N` against CADGenBench drawings:

```bash
python -c "from huggingface_hub import snapshot_download; \
  snapshot_download('HuggingAI4Engineering/cadgenbench-data', repo_type='dataset', \
  local_dir='data/bench/cadgenbench')"
```

`data/bench/` is gitignored.

### BenchCAD (optional, not wired here)

Separate benchmark — CadQuery programs, voxel IoU scoring. Clone [BenchCAD/BenchCAD-main](https://github.com/BenchCAD/BenchCAD-main) and follow their README; see [BENCHMARKS.md](BENCHMARKS.md).

## 4. Drivers

### OpenAI (Astra)

```bash
export OPENAI_API_KEY=sk-...
python scripts/run_v9_openai.py --fixture 149 --dry-run
```

### Claude CLI

Install and log in interactively (`claude /login`). Then:

```bash
python scripts/run_v9.py --fixture 149 --cli --prompt merged --model claude-fable-5-1
```

Use **`--strict-mcp-config`** behaviour via runner defaults so ambient MCP servers do not replace ours.

## 5. Platform notes

### Memory cap (`cadai.memcap`)

- **Windows:** job object limit (strictest).
- **Linux:** `RLIMIT_AS` where supported.
- **macOS:** RSS polling thread — weaker but prevents runaway OCCT from taking the machine.

Call `cap_default()` at process start (drivers already do).

### PYTHONPATH

Child processes re-exec `build123d_mcp._*` modules. They **do not** inherit `sys.path`. Drivers export `PYTHONPATH` including `vendor/`. Without it, tools “work” but return text fallbacks instead of images — silent failure.

### Python version

Use **3.12**. OCP/build123d wheels may lag on 3.13+.

## 6. Troubleshooting

| Symptom | Likely cause |
|---|---|
| MCP lists 0 tools | `vendor/build123d_mcp` missing or import error — check stderr log |
| Model never sees renders | PYTHONPATH / image conversion in OpenAI driver |
| `ModuleNotFoundError: build123d_mcp` | Run bootstrap |
| Tests pass but fixture run fails | Missing fixture data or API key |

## 7. Windows

Primary development historically on Windows. Paths in some archived scripts may still reference `C:\Users\...`. Prefer WSL or update paths when porting board automation — not required for hobby MVP.
