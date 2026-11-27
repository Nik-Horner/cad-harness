# V10 setup — macOS and Linux

This setup is separate from v9: it installs into `.venv_v10/` and vendors the
MCP into `vendor_v10/`. The root `pyproject.toml`, `.venv/`, `vendor/` and
`infra/bootstrap.sh` retain the original setup. The [benchmark notes](BENCHMARKS.md) describe the historical submissions.

Adapted from the full bench repo’s macOS runbook. This collaborator repo is smaller but the **same four footguns** apply.

## 1. Bootstrap

```bash
./infra/bootstrap_v10.sh
source .venv_v10/bin/activate
python -m pytest tests/ -q
python scripts/check_memcap.py
```

## 2. Vendored build123d-mcp

Not in git. Bootstrap installs **build123d-mcp==0.3.90** with its runtime dependencies, then clones [pzfreo/build123d-mcp](https://github.com/pzfreo/build123d-mcp) at matching tag **v0.3.90** into `vendor_v10/build123d_mcp/`.

`BUILD123D_MCP_TAG` may be set to `v0.3.90`. Other tags fail before environment setup because they would disagree with the distribution pinned in `infra/requirements_v10.txt`; change both pins together for a future upgrade.

Bootstrap applies the attributed `session.py` timing change and countersink
delegation in `scripts/patch_mcp_v10.py`, checking both exact upstream file hashes
before changing either. Symlinked or drifted source is refused. The countersink
routes use the owned `src/cadai/v10/countersinks.py`; an unpatched recognizer is
refused at session startup, including with a positive execution limit.
V10 defaults `HARNESS_EXEC_TIMEOUT`
to zero, disabling the Unix execution alarm. An unpatched library is refused
for that mode; setting zero on original upstream code would instead arm a
one-second alarm. Positive values are explicit execution limits. Sandbox and
geometry gates remain, as do separate bounded read-only/render subprocesses.
The timing patch was applied during the initial local bootstrap. The later
recognizer delta is checked separately against that exact reviewed timing output;
a fresh bootstrap applies both together. Neither change replaces the CAD kernel.

Requires **mcp 2.x**, **build123d 0.10 or 0.11**, and the upstream **quiddity** recogniser. `infra/requirements_v10.txt` also installs **opencv-python-headless** for `see.py`'s circle and outline tools. Bootstrap applies upstream's exclusion of the broken macOS `cadquery-ocp-novtk==7.9.3.1.1` wheel.

Bootstrap also runs `scripts/install_validity_v10.py`. It installs a small public
CADGenBench validity package into `vendor_v10/cadgenbench`, independent of the
fixture download. The engine is pinned to `8ae143221935ecece1d3d4b5141f3afa4e915988`,
the leaderboard Dockerfile's default pin observed on 2026-10-02. The public
self-check script is pinned separately to dataset revision
`f76f965585817c621d6ea0d150d745adf670e66e`. Engine source uses Apache 2.0; the
public dataset declares ODC-BY 1.0. Original headers, license and attribution
are preserved. `infra/cadgenbench_validity_v10.json` locks every installed byte.

For an existing v10 runtime, install/check just this dependency with:

```bash
python scripts/install_validity_v10.py
python scripts/install_validity_v10.py --check
```

Both drivers reject a missing, modified or unimportable validator before model
launch. Local final validation reads only the candidate STEP, has no subprocess
or mesh deadline and retains the public engine's deterministic file/triangle
ceilings. It does not compute CAD Score. A full score still comes from the
leaderboard against its private ground truth; local runtime settings can differ.

## 3. Bench fixtures (optional)

### CADGenBench (this harness)

Only needed to run `--fixture N` against CADGenBench inputs:

```bash
python scripts/install_inputs_v10.py
python scripts/install_inputs_v10.py --check
```

`infra/cadgenbench_inputs_v10.json` pins the official public dataset to revision
`f76f965585817c621d6ea0d150d745adf670e66e` and locks 165 declared inputs across
all 81 tasks: 81 descriptions, 52 drawing sheets and 32 starting STEP files.
The installer checks Git blob or LFS content hashes before installing bytes,
preserves declared sheet order, and refuses changed existing files. Its offline
`--check` reads and verifies the installed inputs without network or writes.
It does not need `huggingface_hub`. Input meshes, unused renders and scoring
scripts are outside this allowlist. See
[the input attribution](../third_party/cadgenbench-inputs-v10-NOTICE.md).

`data/bench/` is gitignored. Downloading inputs does not run models, evaluate
candidate geometry, compute scores or authorize the held batch. Ordinary
standalone drivers still support independently authored input folders. The
official board binds the source revision and input lock into provenance and
checks input bytes again before model dispatch and during packaging.

### BenchCAD (optional, not wired here)

Separate benchmark — CadQuery programs, voxel IoU scoring. Clone [BenchCAD/BenchCAD-main](https://github.com/BenchCAD/BenchCAD-main) and follow their README; see [BENCHMARKS.md](BENCHMARKS.md).

## 4. Drivers

### OpenAI or Anthropic native API

Both use the same v10 runner. Select a provider and its model explicitly. Set
`OPENAI_API_KEY` for OpenAI or `ANTHROPIC_API_KEY` for Anthropic in your local
environment; keep credentials out of source and run artifacts. Use SDK versions
supporting Responses (OpenAI) and Messages streaming (Anthropic).

Examples requiring authorization for the selected model run:

```bash
python scripts/run_v10_api.py --provider openai --model gpt-6-astra --fixture 149 --effort high
python scripts/run_v10_api.py --provider anthropic --model claude-opus-5-5 --fixture 149 --effort max
```

`run_v10_openai.py` and `run_v10_anthropic.py` are aliases with their respective
provider defaults. Both default to `--prompt ours`, use the same tools and
verification bar, and have no fixture deadline. `--max-turns` is an episode size,
not a total run limit. `--max-output-tokens` defaults to 65536 per API request,
including reasoning; choose a value supported by the selected model. Effort
must also be supported by that model. Failed API requests or incomplete tool
calls are recorded as incomplete runs rather than accepted as verified output.

For the intended Opus 5.5 board, the adapter sends `output_config.effort=max`
on every request. Anthropic's current documentation states that adaptive
thinking is always enabled on Opus 5.5, so omitting `thinking` does not disable
reasoning. Do not add `thinking.type=disabled`: that model rejects it. The
adapter retains complete assistant thinking/signature blocks across tool turns,
and `api.jsonl` retains the native usage and response payloads for later audit.
Documentation establishes the request contract; actual reasoning behavior and
CAD accuracy still require an actual native API run. The completed diagnostic
used the Claude CLI at high effort to match the saved v9 settings. See [Anthropic's Opus 5.5 effort guidance](https://platform.claude.com/docs/en/build-with-claude/effort#recommended-effort-levels-for-claude-opus-55).

MCP startup and CAD requests have no default transport deadline. The legacy
`--tool-timeout` API flag is now an optional wait-report interval, default zero.
It observes the same pending call and never cancels or resends it. Connection
EOF or unresolved dispatch stops the run as incomplete. SDK network guards
remain distinct from CAD operation timing. Native SDK clients have automatic
retries disabled and no read deadline. An unknown request outcome is recorded
and stops the draw incomplete; it is never automatically resent.

Drawings and render images remain native image blocks in both APIs. OpenAI's
`--detail` is passed to image inputs; Anthropic receives the full base64 image
through its image source format and has no corresponding detail flag. Direct
first-turn drawing attachment is optional with `--attach-png` on either path.

Native API runs write `cli.jsonl`, `api.jsonl`, and `driver-status.json`. The
full-board runner now supports both native providers and the Claude CLI. Its
default is Anthropic API with Opus 5.5 at max effort. Synthetic integration
tests pass; a complete native board has not been exercised. This does not
establish a validated submission or a score.

For detailed request audits, `provider-requests.jsonl` binds exact SDK arguments
to deduplicated `provider-request-blobs/`; use
`cadai.v10.request_journal.reconstruct(work, receipt)` to validate and rebuild a
request offline. `api.jsonl` retains complete native responses and measured
durations. `cli.jsonl` includes timestamped request starts, pending-request
progress, terminal usage and tool durations. `tools.jsonl` preserves full native
evidence, images, verification state changes and native/model reply byte counts.
`provider-errors.jsonl` retains complete provider failures with known credentials
redacted. Keep these directories intact when saving a run; copied receipts without
their blobs cannot reconstruct the requests. Logging makes no model requests.

The local schema-only preflight exposes 81 tools for generation and 80 for
editing; the edit path excludes `execute_file`, and both benchmark paths
exclude the hobby `part_recipe`. Both provider conversions preserve each
exposed schema and description, including complete-profile coverage, loops and
typed dimension measurement bindings.
The countersink observation is saved in `results/readiness/v10-countersink-readiness.json`;
`v10-countersink-schema.json` retains the actual tool exposure/conversion check.
It made zero model requests and did not execute fixtures or create a submission.
It verifies local registration/conversion, not remote API acceptance or VM
readiness. A new board still prepares and seals its own archive-bound cache.

The later input preparation is recorded in
`results/readiness/v10-input-readiness.json`: all 81 tasks and 165 input files
are installed and verified offline. The whole-board dry-run passes without
creating a board or launching a fixture; that observation passed 3415 tests.
The later source-boundary suite passed 3424 tests; the cache-policy suite passes
3427 tests. Run-host Linux proof,
credentials and the held model batch remain
separate prerequisites. These local checks do not establish benchmark accuracy.

The local VM source overlay is saved separately under `results/readiness/`:
`v10-vm-source-20261003.tar.gz`, its `.manifest.json`, and `v10-vm-restore.py`.
The archive includes current untracked v10 code, Python test sources, bootstrap
requirements, input locks, setup guidance and licence notices. It excludes Git
metadata, actual benchmark inputs, prior results, credentials, virtual
environments and native binaries. File and directory symlinks are refused.

On the VM, first obtain a genuine checkout of the repository at the frozen base,
then apply the verified source overlay. These are future provisioning commands;
the local preparation has not installed or executed a Linux runtime:

```bash
git clone https://github.com/Nik-Horner/cad-harness.git cad-ai-v10
git -C cad-ai-v10 checkout --detach b6d2d64c9c8003a4643931e5fd7fcdd4831cd885
python3 v10-vm-restore.py --archive v10-vm-source-20261003.tar.gz --manifest v10-vm-source-20261003.manifest.json --checkout cad-ai-v10
```

The restore helper requires a clean checkout and checks the archive SHA-256,
exact regular-file membership, payload hashes, sizes, modes and destination
paths before writing. It preserves the real base commit and rechecks the
restored bytes. Install with `infra/bootstrap_v10.sh`, then use the input
installer and offline check above. V10 consumes `infra/requirements_v10.txt`;
the unchanged root `uv.lock` is not a v10 environment lock. Do not copy the
macOS virtual environment or substitute `uv sync` for the v10 bootstrap.
Capture fresh native runtime and board provenance on the run host after
installation. Model execution remains subject to the held full-board batch.

After separate full-board authorization, the intended native board command is:

```bash
python scripts/board_run_v10.py --tag opus55max --runner run_v10_api.py --provider anthropic --model claude-opus-5-5 --approve-full-board
```

This path requires `ANTHROPIC_API_KEY`; Claude CLI login is separate authentication.
Select `--provider openai --model <model-id>` to use OpenAI with the same board
checks. Provider, model, effort, output-token allowance, image detail and wait-report
interval are uniform and recorded. Native boards require complete raw provider
responses, their observed models and IDs, a matching final driver record, the
verification bar and exact output hashes. API/harness failures cannot qualify a
checkpoint as a complete draw. Packaging still requires all 81 official fixtures
from the frozen board, without output selection or replacement draws.
Both API providers and the CLI use the same supervised harness entry point.
The board executes a read-only copy under `results/boards/<tag>/source` and
keeps its prepared schemas in `tools.json` beside it. Dataset and output paths
remain explicit and external; benchmark data is not copied into the source
archive. Completion/status checks and public-validity preflight use copied code
too. Editing the live checkout does not rebind the draw. Preserve the installed
runtime and recorded inputs until packaging finishes. Validated runs require
Python assertions and a fixed numeric hash seed; they reject nonzero
`PYTHONOPTIMIZE`, `PYTHONHASHSEED=random`, and the unbound `V7_HOLECHART` option.
They supply the same SHA-256 identity of the exact declared edit instruction.
Input-bound section readings and session progress cannot be reused after that
instruction, a drawing or the original STEP changes. Manual edit sessions using
`edit_instruction` section sources must provide `HARNESS_INSTRUCTION_SHA256`;
it is the lowercase SHA-256 of the exact instruction text, not another file path.
`kernel-events.jsonl` records worker lifetime and interrupted calls. A CAD worker
exit returns a tool error while the MCP connection remains open; the model must
recover the banked candidate before editing or banking again. Same-run drawing
readings survive only if the declared inputs match their recorded hashes. No
failed CAD call is replayed by the supervisor. Synthetic recovery tests pass;
native CAD crash recovery during a benchmark has not yet been exercised.

Start the v10 entrypoints by their file paths, as in the commands above. They
bind `scripts` helper imports to their declared source tree before loading
helpers, preventing a later installed regular `scripts` package from overriding
the archive's namespace. Foreign or stale already-loaded helper origins are
refused. Changing source trees after helper imports requires a fresh process;
snapshot hashes and read-only permissions separately establish code bytes.
This binding starts inside our entrypoint, so it cannot protect a foreign parent
package executed first through `python -m scripts...` or an external import.

### Claude CLI

Install and log in interactively (`claude /login`). Then:

```bash
python scripts/run_v10.py --fixture 149 --cli --prompt merged --model claude-opus-5-5
```

Use **`--strict-mcp-config`** behaviour via runner defaults so ambient MCP servers do not replace ours.

The CLI runner sets `CLAUDE_CODE_MCP_TOOL_IDLE_TIMEOUT=0` and
`CLAUDE_CODE_MCP_AUTO_BACKGROUND_MS=0` for initial and resumed episodes. This
disables the documented idle watchdog and automatic backgrounding, so a pending
CAD call stays in the serialized foreground session. The completed diagnostic
used Claude Code 2.1.287 and retained the same pending native call until it
returned after 135 minutes, without an idle reset. Opus 5.5 requires CLI 2.1.280 or newer; the first launch on
2.1.278 failed before any CAD tool calls and was retried after updating.

The CLI's overall tool timeout remains a limitation: its documented default is
100000000 ms (about 28 hours), and `MCP_TOOL_TIMEOUT=0` is floored to one second.
Do not use zero to disable it or assume `--timeout 0` removes client limits.
`driver-isolation.json` records inherited/default timeout settings separately
from the settings the runner overrides. Board provenance also records the
explicit timing environment variables. The native API transport has no CAD
request deadline, and now has full-board provenance and packaging source support.
That integration must still be exercised before claiming a validated submission.
See the [official Claude Code environment reference](https://code.claude.com/docs/en/env-vars).

## 5. Platform notes

### Native Anthropic cost policy

The native adapter requests one-hour automatic prompt caching and marks the
last tool definition with the same TTL. This reuses stable tools across parts
and the full conversation across turns, including slow CAD operations. It does
not shorten prompts, images, reasoning history or verification feedback. Effort
stays at `max` for the board; the output limit stays at 65536. `cli.jsonl` records
the policy, and `api.jsonl` retains actual cache creation/read usage from every
response. Cache hits depend on provider eligibility and timing; no savings are
assumed from configuration alone. One-hour writes cost more than five-minute
writes, but avoid rebuilding prefixes after CAD pauses longer than five minutes.
See [Anthropic prompt caching](https://platform.claude.com/docs/en/build-with-claude/prompt-caching).

Before releasing the held board, verify the actual run host's native environment
and Anthropic API credential/model access. Desktop tests and metadata dry-runs
do not prove those external prerequisites or a leaderboard score.

### Memory cap (`cadai.memcap`)

- **Windows:** job object limit (strictest).
- **Linux:** `RLIMIT_AS` where supported.
- **macOS:** RSS polling thread — weaker but prevents runaway OCCT from taking the machine.

Call `cap_default()` at process start (drivers already do).

### PYTHONPATH

Child processes re-exec `build123d_mcp._*` modules. They **do not** inherit `sys.path`. Drivers export `PYTHONPATH` including `vendor_v10/`. Without it, tools “work” but return text fallbacks instead of images — silent failure.

### Python version

Use **3.12**. OCP/build123d wheels may lag on 3.13+.

## 6. Troubleshooting

| Symptom | Likely cause |
|---|---|
| MCP lists 0 tools | `vendor_v10/build123d_mcp` missing or import error — check stderr log |
| Model never sees renders | PYTHONPATH / native image conversion in the selected API adapter |
| `ModuleNotFoundError: build123d_mcp` | Run bootstrap |
| Tests pass but fixture run fails | Missing fixture data or API key |

## 7. Windows

Primary development historically on Windows. Paths in some archived scripts may still reference `C:\Users\...`. Prefer WSL or update paths when porting board automation — not required for hobby MVP.
