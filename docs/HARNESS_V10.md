# Harness v10 — collaborator reference

This is the experimental work moved out of v9 on 2026-10-01. The v9 harness,
drivers, prompts, board runner, dependencies and bootstrap were restored to
commit `b6d2d64c9c8003a4643931e5fd7fcdd4831cd885`. V10 uses separate
`prompts/v10/`, `src/cadai/v10/`, `vendor_v10/`, `.venv_v10/` and
`results/_v10_tools.json` paths. The local bootstrap, tool discovery and all
504 tests passed before the single authorized Claude CLI diagnostic on task 249.
That draw saved a candidate with both ribs at 30 mm and partially restored R2
blends, but verification did not pass. Checkpoint recovery repeatedly failed
because `Solid.copy()` does not exist, then the CLI reached its session usage
limit. The final external sanity check was also unavailable in the input-only
dataset checkout. No timeout fired and no official v10 score was obtained.
The loader now uses independent deep copies, with native constructed STEP tests
covering initial load, repeated load and recovery after a session reset.
The experiment preserves the original runtime snapshot; this fix was applied
after the draw ended and has not been benchmarked.
At that preparation stage the suite passed all 3507 tests. New native cases use constructed shapes;
driver lifecycle tests use fake CLI processes and fake provider adapters.
The absent final validator dependency is now supplied by a separate locked public
validity package. A read-only post-run check accepts both saved v9/v10 candidates;
it does not change the original driver result, verification bar or official score.
Existing drawings, submissions and
analysis images are preserved and are not generation inputs.

## Final Mac launch audit

The first full-board launch (`opus55max_mac`) stopped at an Anthropic tool-schema
400 before any model turn, CAD call or candidate output. Its archived source and
failure records remain intact. The exact-face/surface selector still rejects
missing, mixed or stale arguments at execution, but its advertised schema now
uses a provider-compatible object root. Local preflight validates the complete
warmed tool surface, including upstream tools. Authenticated token-count controls
accepted both full tool surfaces and rejected the original root-alternative
schema; token counting does not validate every Messages API limit.

Every edit now requires current saved-output material-preservation evidence,
even if the model never created an edit policy. Requested changes still need
their own feature or section checks. Unsupported Anthropic stop reasons,
including context exhaustion, stop the draw as incomplete with native evidence
preserved. They cannot become another billed continuation or a completed archive.

Anthropic drawing delivery keeps ordinary images unchanged and sends oversized
images as a labelled overview plus lossless tiles in original pixel coordinates.
Tiles retain all decoded source pixels; the smaller overview is supplemental.
This avoids the documented per-image dimension limit in long image histories
without deleting prior evidence. It does not remove provider-wide context,
request-size or image-count limits. Generation accuracy still requires the run
and independent scoring.

## Mental model

The harness is an **MCP server** (`scripts/harness_v10.py`) that exposes tools to a **driver**:

| Driver | File | Transport |
|---|---|---|
| Claude CLI (optional bench path) | `run_v10.py` | Anthropic Claude CLI subprocess |
| OpenAI or Anthropic API | `run_v10_api.py --provider openai\|anthropic` | Native API + stdio MCP |
| OpenAI alias | `run_v10_openai.py` | Shared API runner, OpenAI default |
| Anthropic alias | `run_v10_anthropic.py` | Shared API runner, Anthropic default |

The model sees **tools**, not raw Python files. It calls `execute`, `validate`, `see_drawing`, `project_diff`, `export`, etc. The harness enforces **gates** so bad geometry cannot ship silently.

## Official input identity

`scripts/install_inputs_v10.py` installs only the public inputs declared in
`infra/cadgenbench_inputs_v10.json`. The lock pins dataset revision
`f76f965585817c621d6ea0d150d745adf670e66e`, all 81 task identities and declared
sheet order. It covers 165 unchanged files: 81 descriptions, 52 drawings and
32 starting STEP files. Each file must match its official Git blob or LFS hash.
Existing files that disagree are refused rather than overwritten. Offline
`--check` verifies installed inputs without writes or network.

Official board provenance records the repository, revision, lock SHA-256 and
actual input SHA-256 values. Source snapshots include the input installer and
lock; resume and packaging checks use that archived source. A board-specific
binding reaches both drivers so changed inputs fail before model dispatch.
This does not restrict independently authored inputs in ordinary standalone
runs, change fixture prompts or supply reference answers. The input download
does not execute fixtures, grade candidates or lift the model-run hold.

The local install and subsequent offline check agree on all 165 files across
81 tasks, totaling 163,342,672 input bytes. The official board dry-run accepts
the whole set at Opus 5.5 max effort with no fixture deadline, creates no board
directory and launches no fixtures. After this integration, the required full
suite passed 3415 tests in 117.23 seconds with zero failures, errors or skips.
`results/readiness/v10-input-readiness.json` binds these receipts, the dry-run
log and test report to the 187-file runtime source inventory. This is desktop
preparation evidence, not Linux execution, a model run or an official score.

A runtime source snapshot is an execution archive, not a complete VM setup.
Prepare Linux from the actual checkout including untracked v10 implementation
files, bootstrap requirements and both vendor attribution notices; a plain
`git archive HEAD` omits the new files before they are committed. Install the
Linux environment with `infra/bootstrap_v10.sh`, then provision/check the inputs
and capture a fresh run-host identity. Copying the macOS virtual environment or
reusing its provenance does not establish Linux runtime readiness.

The later source-boundary controls reject both file and directory symlinks,
including links contained inside the repository or vendor package. Snapshot
copying rechecks this boundary independently of supplied provenance. Regular
assets retain their bytes and executable modes. The full suite then passed
3424 tests in 136.72 seconds; the source dry-run still accepts all 81 fixtures
without creating a board or launching a model.

The separate local VM source overlay contains the runtime inventory, all Python
test sources, README, setup guidance and licence notices. Its manifest binds
every regular member's SHA-256, size and normalized permission mode. The offline
restore helper checks the complete archive before writing and requires a clean,
genuine checkout at `b6d2d64c9c8003a4643931e5fd7fcdd4831cd885`; it neither
creates Git history nor imports the worktree's `.git` pointer. See the source
overlay instructions in [SETUP_V10.md](SETUP_V10.md). Data and installed native
libraries are separate from this source artifact. Restoration alone does not
establish Linux execution or benchmark accuracy.

## Owned countersink recognition

The pinned upstream countersink adapter delegates to
`src/cadai/v10/countersinks.py` in all existing routes: the MCP finder,
the helper inside `execute`, and `verify_spec`. It reads cylinder radii and cone
parameters from native adaptors, including rectangular trimmed surfaces. A
recognized opening needs two full circular rims, a matching cylinder sharing
the minor rim on the same valid solid, and consistent internal material-side
evidence. A globally coaxial cylinder elsewhere cannot supply its drill diameter.
External shaft flares are excluded. Other solids in the selected shape must not
obscure the candidate boundaries; touching, overlapping or unreadable material
context remains unknown rather than producing a complete hole count.

The MCP result preserves `count` and `countersinks` and adds `status`, `unknowns`
and `limits`. Incomplete scans also return an `error`, so `verify_spec` leaves
the countersink requirement unverified even when a requested count matches the
partial records or is zero. The inline compatibility helper raises on unknown
geometry. Clipped or split rims, unreadable native data and ambiguous incidence
remain explicit unknowns. The result describes a geometric flare, including
shallow lead-ins; it does not establish fastener intent, all drawing features,
bore depth or saved-candidate completion. Source-linked banked checks still
govern the completion bar.

Bootstrap verifies both original source hashes before changing either pinned
file; the attribution notice records the timing and recognition deltas. Session
startup requires the owned recognizer marker, independently of execution limits.
Tool discovery preserves the upstream argument schema and replaces the outdated
recognition description with this scope and its uncertainty rules.

After the recognition and selected-material context integration, the full suite
passed 3317 tests in 135.66 seconds with zero failures, errors or skips
(`pytest-after-countersink-final.xml`). The focused recognition controls include
42 owned cases and 13 actual MCP/inline/verification cases, including a saved
STEP roundtrip, trimmed and transformed analytic surfaces, a fresh-topology
filler, and narrow blockers between finite witness directions. Source content
hashes and registered object identities remain unchanged after recognition.
Tool exposure still provides 80 generation and 79 editing tools with matching
schemas and descriptions through both provider conversions. These local proofs
do not establish model effectiveness, Linux execution or an official score.

## Baselines and v10

- **`harness_v7.py`** — frozen early harness (see [historical results](BENCHMARKS.md)). Do not “improve” it in place.
- **`harness_v9.py`** — restored pre-session implementation; use its original
  drivers, root prompts and `infra/bootstrap.sh`.
- **`harness_v10.py`** — current clean-room experiment, including **gen-only bind-then-verify**:
  1. **FOLD FIRST** — one ask when sheet metal bend chain is implied.
  2. **INK FIRST** — after `project_diff` disagrees, one ask before next boolean.
  3. **PLAN BIND** — large missed ink cluster on plan view before export census.
  4. **Export census** — `project_diff` once on gen export (not a file lock).

v10 also reads every declared sheet, preserves separate feature readings at the
same numeric value, and forwards upstream MCP image blocks as images. Editing
loads the declared STEP with `load_input()` and keeps an `original` baseline.
v7 remains unchanged.

## Environment variables (common)

Set by drivers; useful when testing the server alone:

| Variable | Meaning |
|---|---|
| `HARNESS_MODE` | `gen` or `edit` |
| `HARNESS_WORK` | Writable run directory |
| `HARNESS_OUT` | Output STEP path |
| `HARNESS_PNG` | Input drawing PNG |
| `HARNESS_DRAWINGS` | JSON list of all declared sheets, in input order |
| `HARNESS_INPUT_STEP` | Declared starting STEP for editing |
| `BUILD123D_IN_PROCESS` | `1` — in-process OCCT (required here) |
| `PYTHONPATH` | Must include repo root + `vendor_v10/` (subprocess spawn bug) |

See driver source for full block parity between `run_v10.py` and `run_v10_api.py`.

The API runner shares prompt selection, declared input assembly, tool dispatch,
candidate banking and verification continuation across both providers. Its
adapters in `src/cadai/v10/providers.py` translate tool schemas and complete
text/image results. OpenAI retains its response chain and resends instructions;
Anthropic retains complete assistant blocks, including signed thinking, and
returns all matching tool results before continuation feedback. CAD calls are
executed serially against one session. Invalid arguments produce tool errors
without executing an empty CAD call.

A guard for the complete draw validates each response and its ordered native
call inventory before dispatching any tool. Missing, malformed or repeated
response/call identities and raw-versus-parsed inventory mismatches stop the draw
as incomplete. A rejected later call cannot allow an earlier call in that turn
to execute. Ordinary assistant stops still continue the same verification chain;
there is no new geometry deadline or continuation cap.

Explicit provider refusal fields stop the draw as incomplete, including responses
with pending calls or an already-passing bar. This does not infer refusal from
assistant prose. Native parsing failures retain complete rejected responses in
`api.jsonl`, and valid observed model names remain in the driver status. Missing
or nonstring assistant text is rejected before adapter history commits. SDK
transport failures without a native response do not fabricate one. Pure controls
use the actual adapter classes with fake SDKs and MCP; remote provider acceptance
and full-board performance remain unverified.

The archive consumer independently checks native response/call identities and
typed refusal fields using the same pure protocol guard. It requires explicit
null refusal/protocol-failure markers and rejects contradictory model or terminal
infrastructure failure markers, even if a completion record claims success.
Passing live-driver status cannot replace consistent native transcript evidence.

After the shared prompt policy, archive protocol checks and source import binding,
the full suite passed 3228 tests in 133.06 seconds with zero failures, errors or
skips. The local schema preparation exposes 80 generation and 79 editing tools
through both providers. The runtime source inventory includes all 35 owned v10
modules and the shared policy. Native API acceptance, Linux execution and a new
official score remain unverified.

After the feedback/protocol integration, the full `pytest tests/` suite passed
3062 tests in 138.79 seconds with zero failures, errors or skips. Local schema
discovery still exposes 80 generation tools and 79 editing tools and preserves
their descriptions and schemas through both provider conversions. That schema
check created no CAD runtime and made no model request. Frozen v7/v9 and shared
legacy files still match the restored baseline. This validates the local
contracts and controls, not benchmark improvement or a completed native board.

Each API run writes `cli.jsonl` for existing readers, `api.jsonl` with complete
native responses and observed models, and `driver-status.json` with the gate
and verification outcome. A missing response identity or terminal status is an
error; requested model settings never fill in missing observed model evidence.
Each complete native response is saved before comparing its observed model with
the requested identity using the board's canonical matching rule. A mismatch
ends the draw incomplete before any tool from that response is dispatched,
records `model_identity_failure`, and preserves the checkpoint. Compatible dated
model identities remain accepted. This prevents a wrong-model response from
consuming a whole verification loop before the board rejects it. Fake-provider
cases cover both providers, tool/terminal turns and verification continuations.
Incomplete tool turns are refused before CAD execution. An episode turn cap continues the same candidate;
the default fixture deadline is disabled. API/context failures are incomplete
runs. Passing verification is limited evidence, not an official benchmark score.
The full-board runner and packager support both native providers and the Claude
CLI in source. Native board evidence comes from full `api.jsonl` responses and
their final driver record. The synthetic integration tests pass; a complete
native board has not been exercised and no v10 submission has been validated.

Both adapters also write `provider-requests.jsonl` before dispatch, referencing
complete SDK arguments in `provider-request-blobs/`. Reconstruct a request with
`cadai.v10.request_journal.reconstruct(work, receipt)`; hashes bind all values,
ordered messages, images, reasoning signatures and cache controls. These are
adapter arguments, not HTTP headers or provider billing evidence. Shared content
is stored once; damaged or unavailable journal storage prevents another dispatch.
SDK automatic retries are disabled and provider reads have no deadline.
`cli.jsonl` observes pending provider requests every 30 seconds and records API
and tool durations. Events include wall and monotonic timestamps. The separate
`provider-errors.jsonl` keeps complete failure details and tracebacks, with known
provider credentials redacted and no HTTP headers. `tools.jsonl` retains full
native replies, images, before/after verification state and delivered reply sizes.
All new artifacts are included in the board's existing recursive hash manifest.

Native MCP requests now retain one in-flight identity until its matching reply
or connection EOF. Initialization, tool discovery and CAD dispatch have no
default transport deadline. The legacy API flag `--tool-timeout` now selects an
optional observation/reporting interval, default zero; it does not cancel a
call or tell the model the operation failed. Wait events retain the same
request id, and unrelated replies are not cached as future results. A lost
connection or unresolved dispatch stops the API run without another CAD call.
Provider network guards and explicit fixture deadlines are separate controls.

## Control of the MCP dependency

V10 still uses upstream build123d-mcp for CAD execution and several geometry
tools. Pinning it to 0.3.90 gives us a reproducible dependency; it does not give
us ownership of those implementations. We copy its licensed source into an
isolated `vendor_v10/` during bootstrap rather than following moving releases.

Our independent work owns the requirement ledger, stale-evidence rules,
revision tracking, bank receipts, checks on the exact saved STEP, verification
continuation, and typed geometry inspection. `geometry_inspection.py` and
`feature_witness.py` and the located `section_witness.py` checks use build123d/OCP
directly and do not import the upstream
MCP package. The model-independent MCP interface and native API adapters let us
change providers while keeping these controls shared.

The owned supervisor now controls worker lifetime and MCP crash reporting;
upstream still supplies the Python execution session and many tool implementations.
Replace measured failure points behind the same tool
contract, retaining shape validity checks and complete evidence. The transcript
diagnosis motivates general safeguards for omitted features, incorrect API use
and stale checks; fixture IDs and competitor outputs are not harness inputs.
None of these changes has established a benchmark improvement yet.

V10 bootstrap now applies a narrowly scoped attributed change to `session.py`
through `scripts/patch_mcp_v10.py`. It verifies the exact v0.3.90 file hash before
editing. `HARNESS_EXEC_TIMEOUT` defaults to zero: the patched session skips its
Unix execution alarm instead of converting zero into a one-second alarm.
Positive values remain opt-in execution limits; negative values are refused.
The harness refuses zero with an unpatched session. In-namespace isolated
read-only analysis retains its independent operation budget rather than a
negative remaining execution budget. Other rendering/read-only subprocess and
provider network guards remain. The patch retains sandbox, AST, import and
geometry checks; it neither replays failed code nor makes a slow/hung Boolean
correct. The bootstrap and patch were executed locally on 2026-10-02, and the
patch tests pass. This does not establish benchmark accuracy.

Read-only review of the supplied own-run traces identified three explicit
120-second `ExecutionTimeout` tool results, three closed MCP connections and
one comparison warning that an exact calculation timed out and fell back to
`mesh_estimate`. These are distinct failure classes: the execution patch
addresses the first, worker containment/recovery addresses connection loss,
and material checks address preservation claims unsupported by approximation.
The connection messages alone do not identify native exit codes or prove their
causes. This review did not execute CAD, models, grading or tests.

The subsequent trace-wide diagnosis records 127
serialized render results across 73 tasks, reviewed omission/waiver admissions,
and recovered import/comparison errors. V10 preserves render content blocks.
It also states the projection coordinate frames explicitly and rejects invalid
sheet/crop boxes before CAD export; the ten observed division errors followed
pixel-valued boxes where normalized crop fractions were required. The general
boundary fix passed focused checks and the full local suite. No benchmark or
model run was launched for this diagnosis.

Comparison prompts and tool descriptions now require reading `magnitude_method`,
warnings and detection resolution. A mesh estimate or `unchanged_elsewhere`
flag cannot establish preservation of a small feature; no detected region means
no change above that comparison's floor. Saved-output material evidence and
target measurements are needed for their corresponding claims. Tool-cache
identity includes the harness source, so changes to wrapper descriptions outside
the `OURS` dictionary cannot silently reuse old descriptions.

## Our tools vs build123d-mcp

**From build123d-mcp (v0.3.90):** execute, validate, export, measure, render_view, compare, repair paths, hole finders, etc. The v10 bootstrap installs matching dependencies, copies pinned source and applies the attributed execution-deadline delta; see [SETUP_V10.md](SETUP_V10.md).

**Ours (because sheets are faint and multi-view):**

| Tool | Purpose |
|---|---|
| `see_drawing` | Per-view ink, layers, binarise before API resize |
| `list_drawings` | Declared sheets and which have been read |
| `load_input` | Load the declared edit STEP as `original`, with a separate `part` |
| `grid` | mm grid overlay for scale |
| `depth_map` | Tessellated projected height envelope; internal voids can be hidden |
| `record_dimensions` | Retain source-bound callout readings, stable ownership ids and typed numeric bindings |
| `record_requirements` | Link callout `dimension_ids` and geometric `checks` to durable obligations |
| `record_features` | Drawing-sourced member locations, axes, depths and material witnesses |
| `verify_features` | Check declared bores, material spans, overall bounds and protected edit points |
| `record_sections` | Sourced planes, located analytic curves, smooth joins and optional complete contour loops |
| `verify_sections` | Check those curves, joins and declared complete profiles on an own live solid |
| `verify_banked_sections` | Check the full section inventory on the receipt-verified saved STEP |

`compare_edit` exists in toolloop for edits; not re-exposed when bd-mcp `compare` is present.

The feature ledger uses one caller-declared datum frame. Through bores need an
explicit local material witness beside the declared bore, so an empty path in
space cannot establish a hole. Blind bores sample remaining floor material.
Protected edit witnesses compare the candidate with a private input copy,
independent of model-visible object names. Results are `sampled_consistent`,
`contradicted` or `unknown`; boundaries, unsupported features and exhausted
budgets remain unknown. Samples are evidence, not full dimensional proof.

`profiled_bore` extends those member checks to source-declared coaxial cylindrical
and conical segments. Each segment records start/end depth and diameter, and the
ordered profile spans the member's full depth without gaps. Diameter jumps at
shared depths describe counterbore shoulders. Members require axial and radial
tolerances plus explicit material-backed wall directions; each segment checks
void inside and material outside its expected wall, while steps sample both
sides of the declared shoulder. Taper brackets account for normal distance to
the wall. Features too small or steep to resolve, ambiguous shoulder brackets,
and exhausted budgets remain unknown. A blind floor uses the final profile
radius. These samples do not prove complete conicity or sharp/smooth joins;
located section checks still establish recorded axial outlines and tangencies.
No candidate-derived expectations or automatic depth inference is used.
The constructed controls cover stepped/tapered through and blind bores, rotated
datums, missing small family members, wrong shoulders/tapers, disconnected shafts
and breached floors. Real STEP reimports exercise linked requirement completion:
a complete recorded family passes, while an absent member remains unverified.
These are verifier controls, not model or benchmark runs.

Optional radial tolerances and declared material-backed wall directions sample
just inside and outside the expected radius. They check tighter size bounds
than the coarse bore-core probes, while retaining the sample-only limitation.
Wall directions must be perpendicular to the bore axis; they are inappropriate
at open edges, intersecting passages or stepped walls.

Each complete report is preserved under `feature-checks/`; `feature-checks.json`
also contains the latest saved-STEP report. Live diagnostics use
`feature-live-checks.json`, so they cannot displace saved completion proof.
The MCP response retains every member observation with bounded point-issue
previews; large responses expose the complete data through hash-bound paging.
A targeted `feature_id` checks
that family with a fresh budget, preserves protected-point checks and explicitly
reports its partial scope. Its status does not cover the other families.
Banking a valid scored candidate also
returns fresh feature evidence, without preventing the valid floor from landing.
`prepare_drawing` and `crop_drawing` return one generated PNG as image content
along with the upstream coordinate metadata.

Located section expectations check analytic line/chamfer endpoints and arc
center, radius, start/midpoint/end and sweep in an explicit transverse plane.
Each section declares positive bounded linear/angular checking tolerances and
the `single_edge` topology policy. Distinct expectations require distinct actual
edges. Reversed orientation is accepted; splines are never fitted into a
claimed radius, and split substitutes remain unknown. A radius count, material
area or envelope can match even when a blend is misplaced.
Explicit smooth joins need actual endpoint connectivity and compatible tangent
directions. Tangent/coincident planes, native failures, ambiguity and exceeded
edge budgets remain unknown. Source-face normals and local material/void checks
support transverse section classification; their finite stations do not prove
transversality along every point or whole surface conformity. Expectations and
plane choices remain caller readings, not an automatic drawing interpretation.

When a source defines every boundary in a section plane, optional
`coverage: 'complete_profile'` and `loops: [{id, primitives: [ordered ids]}]`
require a complete distinct correspondence between source primitives and native
section edges. Every source primitive occurs exactly once in forward closed
loops; a full circle occupies its own loop. Analytic source validation rejects
open, crossing, touching, overlapping or numerically ambiguous contours without
using drawing tolerance to close gaps. All native loop joins must resolve,
including corners and circular self-closure. Extra resolved edges contradict
the source. Unsupported, split, truncated or under-resolved native data stays
unknown. Native precision must fit within the declared dimensional tolerance;
a full circle's arbitrary seam phase is ignored only in complete-profile mode.
Declared smooth joins use a stable cross/dot angle calculation. In complete
profiles, endpoint-derived native precision also bounds the tangent angle;
measurements that straddle the source angular tolerance remain unknown.
Omitted coverage and explicit `located_details` preserve the existing local
detail scope. Completeness must come from the source; it is not inferred from
the candidate. These checks cover the recorded planes and finite transverse
stations, not all surfaces or the correctness of drawing transcription.

Constructed native controls pass for complete outer and nested contours, while
extra cavities and material islands contradict a complete source profile even
when every recorded outer edge passes. Ellipses, split arcs and tangent planes
remain unknown. Real saved STEP controls cover receipt binding, omitted profile
proof and sourced correction through restart. Pure controls additionally reject
small-angle false smoothness and changed boundary accounting in cached reports.
The full suite after this integration passed 2623 tests in 124.22 seconds, with
no failures, errors or skips; the report is
`results/analysis/own_v9_20261001/pytest-after-complete-section-profile-final.xml`.
No model draw, benchmark grading or submission was run for this integration.

`sections.json` binds the readings to this run's declared input hashes. Both
drivers also provide the SHA-256 of the exact edit instruction; an
`edit_instruction` source requires that identity. Partial updates retain omitted
sections. Changing coverage, loops, a curve, plane, join, source or tolerance, or retiring a
section id, requires a sourced correction; before/after readings remain in
`section-history/`. Reopening the same work directory cannot silently replace
that inventory. Recovery refuses changed inputs/instructions and restores
readings while invalidating checks. Each complete native report, including
bounded observed curves, is retained in `section-checks/`.

## Prompt modes (`--prompt`)

| Value | Contents |
|---|---|
| `ours` | `toolloop.SYSTEM`, editing doctrine when applicable, and generation `TOOLS.md` |
| `his` | Licensed v10 generation/editing bases adapted to the current operational contract |
| `merged` | V10 bases + `OURS.md` + `TOOLS.md` |

All modes end with the owned `prompts/v10/OPERATIONS.md` policy. It applies to
generation and editing in both drivers: no default fixture/geometry cutoff,
await the same pending call without resending it, retain source obligations,
and finish only against the current saved candidate's verification bar. The
v10 bases no longer instruct a 15-minute soft budget, timeout-based fallback,
relative starting-STEP import or authoritative preservation from approximate
comparison. Their geometric guidance and licensing are retained; the root/v9
base files keep their original wording.

Default for Astra experiments: **`ours`** on `run_v10_openai.py` so the first run isolates the model variable.

## Running the server manually (debug)

```bash
export HARNESS_MODE=gen
export HARNESS_WORK=/tmp/htest
export HARNESS_OUT=/tmp/htest/out.step
export HARNESS_PNG=/path/to/sheet.png
mkdir -p "$HARNESS_WORK"
python scripts/harness_v10.py
```

Send JSON-RPC lines on stdin (see MCP spec). Easier: use `--dry-run` on `run_v10_openai.py`.

## Memory cap

Long OCCT runs can exhaust RAM. `cadai.memcap` applies a platform-specific cap at driver start. Regenerate venv backstop after rebuild — see `docs/SETUP_V10.md`.

## Clean-room rules (product + bench)

- No `selfgrade` in the harness.
- No training on bench fixture inputs (CADGenBench or other benchmarks — see [BENCHMARKS.md](BENCHMARKS.md)).
- `--brief` only when `HARNESS_ALLOW_BRIEF=1` (R&D); off on validated boards.

## One-run provenance

`board_run_v10.py` defaults to the Anthropic API, one draw per fixture with Opus 5.5, max effort,
120-turn transport episodes and no default fixture wall-clock cutoff. The
driver continues the same candidate until the run's verification bar passes;
an episode boundary does not start another draw. Before an enabled run it copies the
inventoried source into `results/boards/<tag>/source`, makes it read-only, runs
the copied public-validity preflight, and warms the copied harness's tool schemas.
The cache lives outside the source tree in `results/boards/<tag>/tools.json`;
its hash is supplied to every driver and worker. Missing, changed or stale
schemas fail startup rather than being silently rebuilt. Dry runs do not prepare
or write these artifacts. It records source, runtime, input and output
hashes under `results/boards/<tag>/manifest.json`; the same tag cannot select
alternate runs or silently resume partial outputs. Each fixture also stores
`tools.jsonl`, `tool-definitions.json`, image artifacts and the CLI transcript.
The driver writes `driver-status.json` after the CLI stops and the written STEP
gate finishes, binding the gate result to the output hash. Native runs append
that same status to `api.jsonl`; board verification reads observed model IDs,
response IDs and statuses from the complete provider responses, checks sequential
turns and rejects missing, mixed or changed evidence. Provider settings and exact
driver commands are uniform across the board. Printed tool text cannot establish
the gate result, model identity or terminal event. In CLI runs, Claude's
ambient settings, instruction files, bundled skills and auto memory are disabled
for this board and recorded in `driver-isolation.json`.

Both drivers accept explicit `--bench` and `--tool-cache` paths. The board uses
these to keep fixture inputs and artifacts outside the copied code. Drivers,
prompts, vendor imports, worker restarts, public validity, completion and saved
driver-status checks execute from that copy. Startup `PYTHONPATH` puts the copied
`src` before its vendor directory, including for the optional memory-cap startup
backstop. Bytecode writing is disabled. Snapshot checks refuse extra files,
directories, symlinks, changed hashes or writable source; cache checks also
require a read-only matching file. Live checkout edits do not rebind resumed
fixture parsing, CLI isolation settings or completion callbacks.
The CAD worker's current directory is its writable run directory, so the
upstream file guard accepts banked outputs and relative scratch files. For a
read tool, the wrapper temporarily grants the exact declared external file;
it does not grant the input directory, and resets that grant even on failure.

Validated runs refuse Python optimization because it removes generated CAD
assertions, refuse the optional unbound legacy hole-chart runtime, and declare
a fixed numeric Python hash seed. Configured provider headers, endpoint and
proxy values, certificate paths and executable search paths are recorded by
hash without publishing their values. These environment hashes do not attest
OS proxy settings, certificate contents or provider infrastructure.

Each driver declares the installed OCP wrapper, extension, Python executable and
installed native dependency files before launching CAD, in
`native-runtime-expected.json`. The board passes the launch declaration's hash
to every driver and records the same inventory in its provenance. Native files
are inventoried from installed distribution metadata, not from observed loaded
images. The only supported selection is `installed`; staged experimental kernels
are not activated by this declaration.

The actual CAD worker appends `native-runtime.jsonl` receipts after native session
initialization, before and after native-active tool calls, and after writing a
banked STEP. Each receipt binds the worker PID and generation to loaded image
paths and SHA-256 values. Linux uses mapping device/inode identities; macOS checks
dyld images against their mapped vnode identities. Hashes cover stable backing
file bytes tied to those mappings, not relocated resident code. Loader/import
environment flags are part of board provenance; native injection variables are
refused. Windows mapped-file capture is explicitly unsupported. Actual macOS
capture has been checked locally; Linux has synthetic mapping tests but awaits
an actual VM capture. The separate public validity subprocess is outside this
worker receipt's scope.

The macOS shared-cache system-library exception is confined to Darwin. Linux
checks an undeclared dependency with a matching installed basename even when
it maps from `/usr/lib`; synthetic tests reproduce and reject that mismatch.

`bank-receipt.json` binds the exact output hash to its native bank receipt.
Packaging verifies the declaration, supervisor PID/generation, call chronology,
post-call receipts and the final successful bank. A replacement worker must
attest, recheck and bank again, even when recovery preserves the same STEP bytes.
A native mismatch or evidence write failure invalidates completion and is terminal
for that draw; reset, input loading and recovery cannot clear it. Historical
diagnostics without these receipts cannot be packaged as validated v10 boards.

The same initial/resume environment disables the CLI's documented MCP idle
watchdog and automatic tool backgrounding. Its overall tool timeout is still
finite (documented default about 28 hours); zero is floored to one second, not
disabled. The isolation artifact records this remaining limit, and provenance
captures explicit timing environment variables. Therefore the current CLI
board path does not yet meet a strict requirement for unlimited CAD waiting.
The default native API transport supports waiting without a CAD request deadline;
its board provenance/packaging integration has passing synthetic tests but no
completed native board. See
[SETUP_V10.md](SETUP_V10.md) for the official client controls and version caveat.

`--timeout 0` disables the fixture deadline (the default). A positive timeout is
an explicit optional experiment setting. Individual transport/operation guards
still exist; a failed operation must preserve the banked candidate and report
its error. Copied source and prepared schemas are checked before each launch,
at finish and during packaging. Installed runtime and external inputs are checked
at launch and finish boundaries; the installed environment must remain stable
while a board is active. Read-only file modes prevent ordinary edits, but the
filesystem owner can override them; this is an audit record, not a security
boundary against an administrator.
These records support an audit; official validation still requires the
benchmark's review and a scored submission.

The requirement inventory is merged by stable id and retains pending, built,
checked and blocked entries. Checked declarations need a concrete summary and
structured `checks` binding to current harness-owned reports on the banked STEP.
Bindings name a whole feature family, a whole located section, a protected point,
or material preservation outside the declared edit regions. Completion re-evaluates
those reports against the sealed ledger/policy, output bytes and receipt, revision,
session epoch, exact coverage and saved check artifact. Missing bindings and
unknown/contradicted evidence produce an effective `unverified` entry; status
prose alone cannot discharge it. Geometry changes or a new session make it stale.
Check bindings and `dimension_ids` form part of the requirement's meaning:
changing them requires a correction and an unresolved update first. Omitted bindings retain their previous
values, and older records without bindings remain unresolved until corrected.
This closes a local synthetic reproduction where an unchanged checkpoint passed
after a pending/built/blocked requirement was declared checked with only prose,
including an explicit admission that a required round was still absent. The
regressions also reject missing or contradicted section details behind an
optimistic report headline. This is a v10 acceptance audit, not evidence that
requirement publication caused the historical v9 score losses.
These checks do not prove that the chosen witnesses cover the entire requirement
or that every drawing requirement was recorded. `requirements.json` stores
versioned normalized entries, correction history and the exact declared
sheet/STEP/instruction identities. A fresh process restores those entries before
partial updates, retaining omitted obligations. Missing, corrupt, unbound,
symlinked or input-mismatched records cannot approve completion or be replaced
with a smaller inventory.

Known callout coverage begins with `record_dimensions(dims=[...])`. Each row
has a finite numeric `v`; optional `id`, optional string `labels`, and
`source:{sheet,view,callout}` attach the reading to its feature and view.
Source is optional for a geometric row, but when supplied it must cite a
declared drawing sheet or the bound `edit_instruction`. `disposition` defaults
to `geometric`. Successful calls return `dimension_coverage.readings`, including
each row's stable `id`: the supplied id or `reading:<sha256>` derived from the
normalized anonymous reading. Anonymous stored rows remain anonymous; use the
returned id when correcting one rather than guessing which repeated value it owns.

Requirements declare `dimension_ids:[...]` using those returned ids. Every
known geometric reading needs at least one owner, and **all linked owners** must
be checked with consistent current harness-owned evidence on the source-bound
saved STEP. A checked sentence, a built status, a stale report or one successful
owner among several does not settle coverage. Omitted `dimension_ids` retain
their previous links; changing the links requires the requirement's correction
explanation and an unresolved update before checking again.

Every geometric reading also needs an explicit
`measurement:{unit,tolerance,expression}` binding. Completion separately compares
the reading's `v` with the source check expectation and with its current native
measurement. A positive 12 mm envelope check cannot settle a recorded 14 mm
callout. Numeric checks run only after all linked owners have consistent current
evidence. Unowned, stale, absent or unsupported evidence remains unresolved and
withholds old observations. Binding changes are reading corrections and retain
the same source-bound history and invalidation rules.

The units are `mm`, `deg` and `count`. Count tolerance is exactly `0`; length and
angle tolerances must be positive and at most `1`, derived from the source.
The fixed selectors use feature family/member or section/primitive identities:

- Envelope `extent`, `minimum` and `maximum` select an `axis`; `position` selects
  `point:"min"|"max"` in the recorded world frame.
- Material-span `interval_length`, `gap_length`, `interval_start` and
  `interval_end` select an `index`; world `position` also selects `start` or `end`.
- Section `radius`, `diameter`, `length`, `sweep`, world `position` and oriented
  endpoint `vector` use the matched analytic curve. Endpoint selectors refuse
  ambiguous orientation and phase-dependent full-circle seams.
- Section `coordinate` selects `point:"start"|"end"|"center"` and world
  `axis:"x"|"y"|"z"`. It extracts a scalar from the same verified position,
  retaining its uncertainty and source ownership. Arc centres can lie outside
  material; no artificial material crossing is needed.
- Feature `member_count` counts distinct recorded members with positive checks.
  This proves only those checked readings, not a native feature census.

Expressions contain those typed leaves or `add`, `subtract`, `distance`, `norm`
and `angle` operators with bounded `args`. Every leaf must belong to a linked
owner's explicit feature/section checks. Units and vector frames must agree;
there are no free constants, executable expressions or arbitrary metadata paths.
The parser caps trees at 64 nodes and depth 12. Categorical bore point samples
cannot provide exact diameter, depth or floor measurements; use an independently
located section or material span instead.
Vector `angle` is unsigned from 0 to 180 degrees; reflex or oriented arc callouts
need a matching analytic `sweep` or remain unresolved.

Source expectations must agree with recorded values within only their arithmetic
resolution. Geometric tolerance cannot excuse a nominal source mismatch. Coarse
source precision stays unknown, and native evidence cannot hide a clear source
mismatch. The observed quantity separately requires strict numerical margin
inside its geometric tolerance; a boundary overlap stays unknown.
`dimension_coverage.readings[].quantity_verification` retains both
values, errors, statuses, resolution indicators and selected checks. Repair
diagnostics expose those quantities and page the expression leaves. The numerical
indicators are conservative arithmetic/native resolution estimates, not certified
geometric error bounds. Semantic association, source tolerances, complete drawing
transcription and full surface fidelity remain unproven caller readings.

Repair pages preserve the complete supported expression tree alongside its
numeric source value and current expected/observed facts. The binding is parsed
with the same 64-node/depth-12 limits before copying; strings remain bounded and
malformed formulas receive an explicit omission marker. Unrelated metadata keeps
its generic depth limits. Stop feedback also retains its excerpt budget and
explicit pagination; oversized issues require `verification_issues`. Stale saved
evidence withholds the formula and observations. This is a presentation fix and
does not grant source ownership or geometric approval.

Independent native STEP controls exposed and closed two false passes: a recorded
14 mm width backed by a positive 12 mm envelope, and a 14 mm width backed by a
positive 13.5 mm envelope plus a loose 0.99 mm reading tolerance. Matching native
nominals still pass; missing bindings, unsupported quantities, stale or lost
reports, source corrections and unit mismatches remain unresolved. The complete
suite after numeric integration passed 2838 tests in 136.06 seconds, with zero
failures, errors or skips. This validates the local contracts and controls, not a
model's source interpretation or a new benchmark score.

The sole non-geometric exemption is a row with explicit
`disposition:"annotation"`, `source:{sheet,view,callout}` and a nonempty `reason`
explaining the annotation. This is a sourced caller assertion, not a generic
ignored-callout waiver. Missing geometry or an uncertain interpretation must
remain unresolved rather than be relabeled an annotation.

Partial updates and restarts retain omitted readings. To change a recorded row,
reuse its stable id and pass
`correction:{reason,source:{sheet,view,callout}}` to `record_dimensions`.
Explicit `retire:["reading-id",...]` uses the same sourced correction; retirement
records a corrected reading, not permission to drop a failed construction.
Preloaded readings must first be published with `record_dimensions(dims=[])`
before correction or retirement. `dimensions.json`, `dimensions-state.json`
and `dimension-history/` retain the source-bound ledger and its publication
history; `dims.json` is its transcription mirror. Interrupted publication keeps
the pending readings. Retry for unchanged inputs before claiming completion;
missing or changed records keep coverage unknown. Reading changes invalidate
earlier requirement checks.
Before publication, source-bound session progress retains the complete attempted
reading set and a persistent recorded-inventory marker. Later progress saves
retain that marker. If the owned inventory, receipt and history all disappear,
a fresh process refuses to republish an older progress subset as unbound legacy.
Failure to save attempted progress or a pending receipt records terminal
infrastructure evidence containing the attempted readings; it cannot approve an
old bar or trigger a replacement model draw.

Ownership and numeric checks bind known readings to obligations and measured
quantities. They do not certify semantic association or a correctly read source
tolerance. Untranscribed drawing features, conflicting views and full
profile or surface fidelity still need source review and appropriate geometric
checks. There is no final free-text admission parser: the completion decision
uses the recorded inventories and current evidence, not omissions inferred from
the final narrative.

The authored shell control checks native STEP bounds and located floor/wall
spans. Consistent geometry checks cannot clear its unassigned known callouts;
assigning them to current checked owners permits completion. Filled cavities,
wrong floors and added material remain unresolved through the same owners.
Publication controls retain attempted readings after failures in progress,
history, inventory, commit, mirror and bar writes. Loss of all owned dimension
files cannot rebind stale progress; terminal failures preserve attempted rows.
The full suite after this integration passed 2427 tests in 132.30 seconds,
with no failures, errors or skips. The result is saved in
`results/analysis/own_v9_20261001/pytest-after-dimension-ownership-final.xml`.
These controls do not establish a model score or prove callout interpretation.

`verification_issues` exposes paginated repair evidence rather than reducing a
failed banked check to a generic witness warning. Each issue names the member,
protected point, section primitive/join, material comparison or unresolved
requirement, with the source expectation and current observation. Callout coverage
issues also identify the reading, value, labels, disposition and linked owners;
they supply no invented geometric observations. Unassigned readings remain
available without a requirement filter. Contradictions precede unknowns,
including in the feature verifier's 24 displayed point examples.
Issue pages and observation pages have explicit totals, omitted counts and next
offsets. A requirement filter keeps its linked details together. Current sealed
expectations remain available as unknown when reports are missing or stale;
old observed geometry is withheld. Readings and source text are data rather
than instructions, and this tool neither changes geometry nor approves a bar.
The bar stores the first eight issues with four observations each. Both provider
continuation paths receive complete JSON rows within a 16,000-character budget,
with remaining counts and a pagination hint. The excerpt is used only when the
actual saved STEP hash and completion dependency snapshot still match the draw.
The producer also checks declared inputs, records and output before and after
generating diagnostics. Changed context suppresses examples and requests a
recheck; terminal infrastructure failures retain priority.

Offline reproductions retained a late shoulder contradiction behind 25 earlier
unknown probes and an expected R2 versus observed R3 section discrepancy. The
old tool/continuation presentation hid those details even though the full reports
saved them. Focused synthetic tests now carry both failures through the real
Server/bar/driver path, preserve every paginated example and reject stale
observations. This is evidence of improved feedback, not measured model repair
success or a benchmark-score improvement.
The final full suite passed 1846 tests in 97.28 seconds with no failures, errors
or skips; `results/analysis/own_v9_20261001/pytest-after-repair-diagnostics-final.xml`
retains the evidence, including all 57 pure diagnostic controls and the real
Server/continuation identity checks. No model, benchmark generation, grading
or submission was run for this change.
Publication first saves the full pending update in `requirements-state.json`,
then writes its history and inventory, and finally marks that same update
committed. A failure after the pending write leaves completion unresolved.
Retrying `record_requirements` merges from the pending entries, including newly
blocked details, in either the current or a fresh process. Unrelated partial
updates cannot drop those details. The pending input identity remains fixed
through the retry; a source change during the call cannot rebind old readings.
If the initial pending write fails, the draw stops with a terminal
`requirement_inventory` infrastructure report containing the full attempted
normalized inventory and input identities. It cannot approve the older list or
dispatch further CAD work. A successful input load cannot clear this failure.
Repair storage and restore the attempted update for its unchanged inputs before
continuing; deleting the failure report alone would discard those obligations.
If the failure report itself cannot be saved, the worker exits with terminal
code 73, and the supervisor refuses replacement or replay.
The committed inventory and receipt must
agree; damaged committed records require restoration for unchanged declared
inputs. Publication does not modify the banked STEP. The verification bar
requires a current banked STEP, all declared sheets read, a reconciled inventory
and fresh full checks without unknown/contradicted members when a supported
feature-witness ledger is present. Recorded section expectations likewise
require fresh full banked evidence without unknown or contradicted details,
including exact primitive and join identities. Requirement coverage and check
summaries are model-reported; neither finite witnesses nor declared sections
prove full drawing conformance.
The driver checks the saved STEP hash and `completion_evidence` against the
report before accepting a stop. This versioned snapshot binds declared input
fingerprints and the bytes or absence of the fixed completion records:
requirements and publication state, feature and section inventories/publication states/checks/history,
edit policy/checks, session progress, dimension inventory/publication state/history
and its transcription mirror, and the banking receipt.
The harness captures these dependencies before and after bar evaluation; a
change during that check leaves completion unresolved. Required saved feature
and section reports must also equal their cached banked proof, so a new snapshot
cannot approve a missing or contradictory report.
Both drivers retain the original task declaration before launch, including the
exact instruction identity. At an attempted stop and final status, they rehash
the original declared paths and saved records and compare the report against
that task. A source change, record loss, new record or changed record requires
fresh completion verification. Parent environment variables cannot substitute
another instruction identity. Older passing reports without this binding are
unresolved and must be rechecked. These checks do not run a scorer or another
model draw.
The board auditor uses the archived MCP input declaration for the same recheck
before accepting a recorded driver result or packaging the complete board.
Feature-witness evidence used for completion comes from an exact private
reimport of the banked bytes and binds both the output hash and current feature
ledger hash. Live-object checks and partial scopes cannot replace it. Completion
also compares exact family, member and protected-point identities and quantities
with the inventory: missing, duplicate, unexpected or malformed records fail.
Every report, family, member and protected point needs an explicit consistent
status. A full-scope flag alone cannot establish complete coverage. A changed
output, revised expectation ledger or new geometry revision invalidates that
evidence. Feature evidence also binds the session epoch. `features.json` stores
versioned normalized readings, protected baseline frame and exact declared
sheet/STEP/instruction identities. A fresh process restores this inventory
before partial updates; recovery does not rewrite its history. The completion
bar validates the saved readings against memory and current inputs. Missing,
corrupt, unbound or mismatched records remain unresolved, including when only
history survives a missing file. Checks cannot be reused from another session.

New saved feature, section and material-preservation reports also retain their
own verification dependencies: worker session, declared input fingerprints and
expectation ledger or edit policy. An unrelated dimension-binding update can
retain those unchanged native measurements instead of repeating them. Checked
requirement declarations still become stale and need explicit reconciliation;
source-value disagreement, changed report contents, geometry/output identity or
the check's own expectations remain unresolved. Legacy reports keep the shared
epoch rule.

Two additional kinds use that same feature ledger, history, receipt, full-scope
coverage and requirement binding. `envelope` has exactly one member with
source-derived overall `min`, `max` and `tolerance_mm` in the unchanged named
datum. It reads optimal native surface bounds without triangulation, shape
tolerance inflation or automatic alignment. A wrong dimension or an attached
tab outside recorded section planes can contradict this reading. Agreement
does not establish cavities, walls or complete feature coverage.
Each of the six extrema retains its expected coordinate, observed coordinate,
deviation and numerical resolution. A result straddling the source tolerance
at native resolution remains unknown. The resolution indicator is not a
certified geometric error bound.

`material_span` members declare `origin`, normalized `axis`, finite `range`,
ordered `material_intervals` and `tolerance_mm`. Every interval and gap within
that range is part of the source contract; empty intervals expects void.
Endpoints require outside-range clearance, and material spans/gaps must exceed
four source tolerances. Native bounded line/surface intersections locate
crossings; interval and endpoint classifications check material versus void.
Face-domain `IN` is not solid material: independent solid classifications are
required. Tangent or edge hits, unresolved/coincident boundaries, under-resolved
or near-duplicate crossings, incomplete queries and exceeded hit/query budgets
remain unknown. Native face/edge/vertex precision and crossing angle constrain
station resolution; a comparison straddling the source tolerance remains unknown.
The native hit budget is 128 and the shared per-member query budget bounds the
intersection plus classifications. No mesh fitting or tolerance enlargement
rescues an unresolved check. Source expectations remain independent of candidate
measurements, and these line/bounds checks do not prove full surface fidelity.

The legacy `depth_map` instead rasterizes tessellated top and bottom extrema
and subtracts them. Its `wall_mm` statistics therefore measure a projected height
envelope, not summed material thickness. Enclosed voids, undercuts and separated
material layers can share the same outer envelope. V10 corrects the tool
description and adds this limitation to successful responses; the frozen shared
implementation remains unchanged. Located spans and sections provide the
source-derived material checks.
Repair feedback retains interval counts, signed endpoint errors, endpoint
precision decisions, overall bounds deviations and native precision. Unresolved
span endpoints and native line context have independently pageable observations;
an early display limit cannot hide later failures. These observations inherit
the current saved-output and source-reading bindings used for completion.
The full suite after these dimensional checks passed 2117 tests in 135.94
seconds, with no failures, errors or skips. The saved-output controls use
independently authored walls, floors, cavities and bounds; they do not test
benchmark accuracy or a model's repair behavior. Frozen v7, v9 and shared legacy
paths still match the restored baseline.
Legitimate sourced retirement of every family and protected point leaves an
empty bound inventory and requires no empty witness evaluation. Recovery
restores the feature ledger with its checks left stale.
Feature and section publication now use `features-state.json` and
`sections-state.json`. They save the entire merged pending inventory and its
original correction/history events before history or primary inventory writes.
An interrupted update cannot approve old cached checks, even when an earlier
committed inventory still exists. A partial retry merges from that pending
inventory and replays the retained history events without changing their source
identities. Recovery restores pending readings with verification unresolved,
so the agent can retry publication. Missing publication receipts, surviving
history without its primary inventory, or changed committed history require
restoration for the same declared inputs. Failure to save the pending receipt
records a terminal feature/section infrastructure report with the attempted
readings; if that report also cannot be stored, exit 73 refuses worker replay.
The durable terminal exit event also refuses a new supervisor and cached stop
acceptance when the infrastructure marker could not be saved. Both publication
receipts and the complete feature/section history directory hashes are included
in the completion snapshot checked by API/CLI drivers and board packaging.
Typed fillet selection refuses unpublished section expectations before native
work. A saved section import allocation failure propagates to worker containment.
This publication defect was found by a local state audit; the supplied v9 traces
do not establish that it occurred in the scored run.
Explicit feature/section verification invalidates the persisted stop report
before checking. Feature-check caches are published only after both evidence
writes and response construction succeed. A failed banked check or persistence
failure leaves no new passing proof; allocation failures in native classifier
preparation or point evaluation propagate to worker containment instead of
becoming ordinary unknown samples.
Section evidence likewise binds the session epoch, persisted source readings
and current declared inputs. A correct live object cannot approve a sharp or
misplaced saved profile. Banking preserves a valid candidate even when these
details fail; the completion bar remains unresolved.
Partial feature updates retain previously recorded families and protected points.
Changing an existing expectation, reducing a member list or explicitly retiring
`feature:<id>`/`point:<id>` requires a correction with a reason and declared
sheet/view/callout source. Before/after inventories and correction records are
saved in `feature-history/`. A frame change must explicitly transform all
retained entries; no automatic alignment is inferred. These correction records
remain model-reported interpretations, not proof that a reading was mistaken.
Changed expectations or dimension readings invalidate prior requirement checks.
Ordinary requirement status updates keep source, text and check bindings stable. A corrected
requirement needs an explanation and an unresolved update before it can be
reported checked again; previous wording remains in its history. This prevents
accidental omission or relabeling from silently clearing a recorded defect.
Saved-output verification gives each member a fresh bounded query budget and
batches protected points separately, reusing one classifier per shape. Total
queries may exceed one batch's budget. A single member exhausting its budget,
unsupported geometry or boundary ambiguity remains unknown. This prevents a
large family from leaving its final members unchecked solely because earlier
members consumed the global live-inspection quota.

`inspect_geometry` is an owned, read-only adapter over community build123d shape
APIs. It exposes bounded summary/face/edge inspection with explicit unknowns,
typed axes and appropriate radii, including torus major/minor values. This
reduces raw API guessing in execute calls. It is a surface inventory, not a hole
census or drawing-fidelity oracle; face indices are scoped to an object/revision.
Named inspection resolves the editable namespace variable before the registry,
matching typed native selection and supporting `part` immediately after loading.
Inspection also returns an exact binary native-content hash, using the same
versions 3/4 identity as typed native trials. Face and edge rows use zero-based
`shape.faces()`/`shape.edges()` indices. The hash is not geometric equivalence
across copies.

Optional `include_adjacency=true` on face/edge pages maps native edge ancestors
to those same global indices using exact `IsSame` correspondence. Face rows
include boundary edges and adjacent faces; edge rows include incident faces.
The bounded graph reports repeated ancestor occurrences and seam identities,
plus neighboring faces with the usual analytic facts. It permits 256 ancestor
occurrences/incidences and 128 neighbor facts per page. Missing or ambiguous
correspondence, unsupported native APIs and exceeded limits return explicit
unknown/incomplete adjacency. Unknown analytic fields remain field issues;
allocation failures propagate. `complete` concerns the returned page's native
incidence, not all filtered pages, tangency, design intent or feature coverage.
The constructed cases include a bore mouth torus, corner rounds, seams,
filtered pagination and coincident independent solids.

`source='input'` inspects the private baseline captured by `load_input`,
independently of mutable `original`, registry and active candidate bindings.
Loading fingerprints declared STEP, sheets and instruction before and after
native import/copy. Changed inputs refuse baseline inspection; reset clears the
captured baseline and identities until recovery/loading succeeds. An import-time
change is a terminal infrastructure failure that preserves the banked checkpoint.
The output uses `inspection_source` and `source_inputs`; `source` is reserved by
the MCP content formatter for returned executable code. Private-baseline indices
and hashes cannot substitute for inspection of the editable repair source.
No score, reference geometry, part identifiers or fixture-specific recipes enter
this loop. `recover_candidate()` loads only the declared output matching this
run's banking receipt, restores executable geometry variables and separately
loads the declared input baseline for edits. STEP recovery does not reconstruct
Python construction variables or a FreeCAD feature tree.

`compare_edit_material` is an owned read-only OCCT comparison required for every edit.
The completion bar rejects missing, stale, unknown or contradicted preservation
evidence, including when the model never called the comparison tool. Target
feature and section checks remain necessary inside the intended edit regions.
It compares the private declared-input baseline with a receipt-verified reimport
of the banked output, computes removal and addition separately, then clips both
differences against the union of 1-16 caller-declared intended edit boxes. The
report includes changed volumes and available bounds outside those boxes; net volume alone
cannot establish preservation. Regions must cite the edit instruction or a
declared sheet and share an explicitly named unchanged input datum. No automatic
alignment, file selector or competitor geometry is available. The native cut
uses non-destructive mode and checks completion and result validity. It checks
error/warning reports when the installed OCP bindings expose them and records
their availability. The local 7.9.3.1 bindings do not expose those reports for
the cut operation. Null/invalid results or inconsistent volume accounting stay unknown.

`material_measure.py` integrates exact boundary surfaces with an explicit native
adaptive precision request of `1e-13`, using a reference center local to each
solid. It does not use build123d's default nonadaptive volume property or a mesh
fallback. Valid empty compounds measure zero; loose topology, duplicate solids,
open boundary shells and unsupported internal/external boundary orientations
are rejected. Proper reversed cavity boundaries remain supported. Requested
precision, estimated relative/absolute integration error, method and measured
volumes remain in each report, including failed reconciliation reports. Error
estimates reduce the existing acceptance margin rather than enlarging the
volume tolerance. Unachieved precision or an outside-volume estimate straddling
that tolerance stays unknown.

An independently constructed smooth loft with a bore reproduced a default
integration residual of about `0.00289 mm3`. Adaptive integration reduced it to
about `0.000000061 mm3`, within the unchanged `0.000001 mm3` tolerance. The STEP
round trip also passes. A separately constructed 10-times larger loft retains a
residual above tolerance and remains unknown, even after numerical integration
converges. Integration error estimates describe quadrature, not Boolean or STEP
construction accuracy.

Native Boolean linear tolerances can hide changes whose material volume exceeds
the declared volume tolerance. When both directional differences are empty,
v10 also reads native optimal envelopes without mesh or shape-tolerance inflation.
Different envelope coordinates make preservation unknown and are saved with
their deltas; no geometric epsilon discards this signal. Floating-point envelope
noise can also leave a geometrically unchanged symmetry rotation unknown.
This catches independently constructed tiny translations that
the cuts collapse to empty. Equal envelopes do not prove material equality:
changes inside an unchanged envelope and native numerical curve tolerances
remain limitations. This comparison requires separate located feature and
section evidence for drawing details.

The first accepted request records the intended policy in `edit-policy.json`,
before attempting native geometry reads or comparisons. Changing its regions,
source readings, frame or numerical tolerance requires a correction with a
reason and declared sheet/view/callout source. Before/after policies and the
correction are saved under `edit-checks/policy-*.json`; changed interpretations
invalidate requirement checks. Region ordering alone does not change policy.
The policy survives an unsuccessful comparison and a worker replacement.
Corrections remain model-reported readings, not evidence that relaxing a failed
check is justified.

Each report is saved under `edit-checks/`, with the latest at `edit-checks.json`,
bound to the intended policy hash, banked output hash, geometry revision and current reading/session
epoch. Once an edit uses this comparison, the bar requires fresh consistent
evidence; contradictory, unknown or stale reports cannot be cleared by reporting
requirements checked. The tool is not globally mandatory. Its bounds are caller
interpretations: they do not prove intent, changes inside them still need target
measurements, and zero-volume topology/surface changes are not resolved. A no-op
is reported separately and does not establish completion of the requested edit.
Volume tolerance is numerical mm3, not a drawing or distance tolerance. The
constructed native cases pass, including lost-blend detection, acceptance of a
correct edit, displaced-hole rejection, a STEP round trip, numerical integration
reconciliation and rejection of unresolved boundary/envelope comparisons. The local run
exposed unavailable OCP diagnostic methods; the checker now records that limit
instead of calling missing methods. Complex imported geometry can still return
unknown, as the separate diagnostic comparison of the legacy STEP did.

V10 owns its defeaturing transaction and explicit recipe. `apply_defeature`
selects faces from the editable namespace variable (default `part`), falling
back to a registered name. Selection is either the legacy surface/radius/Z
predicate or exact zero-based inspected `face_indices` plus
`native_content_sha256`; mixed modes and stale identity are refused. Exact
selection maps each wrapper face unambiguously into the native indexed face map,
allowing two same-radius/same-height details to be edited independently. The
effective one-based native selection is sorted for both modes, so aliases,
reordered indices and equivalent predicates share completed failure evidence.
Constructed tests remove one of two matching rounds while preserving the other
at its measured section. The operation runs on an independent native copy. `IsDone`
is only one postcondition: every selected
face must be recorded as deleted and absent from the result, with one valid
positive-volume solid and no extra top-level geometry. A no-op or partial removal
does not replace the named shape. This checks selected-face removal, not the
correctness of the selection or preservation of other features. Native cases
exercise complete removal, partial removal and a completed operation that does
not change the shape. Successful publication updates both the chosen name and
active `result` in the namespace and object registry, clears stale source
provenance and records committed evidence. Publication failure restores those
bindings, group ownership and provenance. Every attempted typed operation makes
prior completion checks stale, including reused failures.

Completed valid face-survival failures save their input identity, actual
one-based native face selection, options, kernel version and deletion history
under `defeature-trials/`. Unchanged content with the same effective selection
returns the verified prior evidence without another defeaturing `Build()`;
aliases or equivalent selector bounds do not trigger another trial. The key
uses exact binary BRep versions 3 and 4, retaining native doubles and cached UV
state; it is not a canonical geometry hash across equivalent copies. Changed
native content or a different effective selection gets a new trial. Exceptions,
incomplete or invalid results, missing history and uncertain source preservation
are uncached. Evidence is hashed before the final atomic publication write.
If source preservation cannot be established, the entire native session is
discarded, including all geometry aliases. The report separates the attempted
revision from the replacement session revision and directs receipt-verified
checkpoint recovery, or declared-input loading/rebuilding when no bank exists.
Failure to replace an untrusted session exits the CAD worker rather than
continuing to serve suspect geometry. Recovery synchronizes registered and
executable `part`, `result` and `recovered` aliases, clears source provenance
and native failure memory, and leaves earlier verification evidence stale.
The 128-entry memory stores no native shapes, is private to the current worker
and clears on reset/recovery. Eviction permits another trial; it is not a retry
ceiling. There is no CAD deadline. This does not cure an in-progress operation
or predict whether another repair will succeed. The explicit `defeature_faces`
snippet and raw `execute` bypass this memory; when used, each execute should
contain one native trial so its postconditions are visible.

V10 also owns constant-radius fillet construction through `apply_fillet`.
The caller selects zero-based edges from `inspect_geometry`, binds the selection
to that native-content hash, and supplies IDs from the saved, input-bound section
inventory. Fresh expected geometry cannot be supplied to this operation. The
native trial maps those exact edges into an independent copy and calls fillet
`Build()` once. Every required section, primitive and tangency must be consistent.
For each selected edge, a requested-radius arc with explicit tangent joins at
both endpoints must lie on a result face returned by that edge's native
`Generated` history. An unaffected line or existing round elsewhere cannot
approve the repair. Missing or ambiguous history stays unknown.

Publication uses the same binding/group/provenance rollback as face removal,
writes hashed evidence under `fillet-trials/`, and leaves earlier checks stale.
All source/CAD reads finish before the final source-content check; uncertainty
discards the session. Native allocation failures propagate to worker containment.
Constructed cases cover independent copied edges, two-edge completeness, wrong
corners, partial profiles, missing joins/history, stale selection, persistence
failure and successful STEP round trips. Passing selected sections does not
establish full surface conformance, preservation elsewhere or coverage of details
the model omitted. The final saved-STEP/full-inventory checks remain required.
There is no CAD deadline or retry ceiling and no failed-fillet reuse cache.
These cases contain no benchmark fixture data; no benchmark gain is established.
Actual macOS supervisor/worker cases load a constructed STEP and record manually
derived profiles. One applies the fillet directly; another inspects adjacency,
removes the exact round face, re-inspects changed topology and rebuilds the round
before banking. Private-input inspection retains the declared baseline through
that candidate repair. Native receipts bind the written STEP hash to the worker
PID and generation; an independent STEP reimport retains all required curves
and joins. These exercise the real tool path without model or benchmark inputs.

The owned inspection adapter falls back to OCCT analytic measurements for
trimmed cylinders, spheres and tori when wrapper radius data is absent. Axis
measurements use the transformed surface frame, including for spherical surfaces.
Constructed valid STEP-independent cases exercise these measurements. The
small compatibility adapter restores only missing legacy shape-list and topology
cast aliases; it does not broaden sandbox imports. The production dependency
versions remain unchanged; exploratory OCCT 8 compatibility does not establish
upgrade readiness or faster CAD operations.

The separate native experiment under
`results/experiments/native_defeaturing_20261002/` rebuilds only the pinned
OCCT 7.9.3 TKGeomBase toolkit in copied stock, indexed and profiling runtimes.
An owned parameter index replaces the accumulating linear duplicate scan in
nonanalytic point-curve extrema; production libraries remain unchanged.
Six independently constructed defeaturing cases retain matching deletion
history, located geometry, sections and material. Eight mathematical BRep
intersection cases exercise the indexed branch and retain identical live native
state and vertex coordinate bits. Saved output correspondence is checked
one-to-one at a fixed tolerance, with serialization residuals recorded.

The largest observed whole-operation median improves from `0.313814 s` to
`0.234464 s` (about `1.34x`); smaller cases show modest or no gains. The earlier
`24x` measurement applies only to an isolated point-curve solver. A separately
sampled indexed construction spends about 94% of its observed main-thread
stacks in spline arc-length calculation. These constructed results neither
predict benchmark runtime nor establish a whole-defeaturing speedup, portable
ABI qualification or CAD Score improvement. No toolkit override is activated.

The separate `results/experiments/native_length_prefix_20261002/` shadow
experiment evaluates the exact existing CPnts integrals in CN-span order,
records the first prefix above the unchanged splitting threshold, and still
evaluates the complete suffix. Thirteen frozen composite edges and four
independent size controls retain bitwise-identical native/reference/ordered
lengths. All thirteen frozen edges cross after the first term, including an
8,192-span curve. Two small controls remain unsplittable; two cross only after
multiple terms. An exact-knot subrange preserves both zero-width calls, and a
micro control retains the native incomplete flag. These observations identify
potential avoidable integration work, not an activated optimization or observed
whole-operation speedup. A future Boolean-only path must certify every skipped
suffix evaluation as non-NaN and nonthrowing, including boundary arithmetic,
or retain the full calculation. Public scalar length behavior stays unchanged.

The subsequent counted stock-adaptor diagnostic in
`results/experiments/native_length_prefix_20261002/counted-adaptor/` uses an
independently authored eight-span spline. Its complete public and ordered calls
retain identical recorded derivative samples, scalar bits and native exceptions
across seven controls in two processes. The ordinary first crossing occurs at
63 derivative evaluations out of 504. Deliberate later throwing/NaN controls
demonstrate that an uncertified prefix return can suppress a native exception
or change the splitting comparison; they do not establish failures in ordinary
stock splines. Exact-knot zero-width calls and strict threshold equality also
remain observable. The offline validator passed 251 assertions and verified
actual mapped stock toolkit hashes and all 76 unchanged installed native files.
This does not activate an optimization, execute actual IntTools Perform, prove
a whole-operation speedup, or establish a benchmark score improvement.
All production native file hashes and frozen corpus references still match.

Mandatory input-loader, native provenance and initial requirement-publication
failures are written to `infrastructure-failure.json`.
Both drivers preserve the checkpoint and finish incomplete instead of starting
another verification episode. The API driver also stops dispatching tools after
that failure. A successful loader initialization clears only its own failure
report; it cannot repair native provenance or requirement storage.
Ordinary geometric errors remain repairable and do not become terminal setup
failures. CLI result errors and failed gates now produce a nonzero driver exit
and `complete=false`, even if the CLI process itself exited zero. None of these
conditions is an elapsed-time cutoff or a limit on geometry repair attempts.

Before model launch, both drivers check that the pinned public validity package
exists, matches every source checksum and imports its required runtime helpers.
Bootstrap installs the official self-check entry point and only its required
geometry modules under `vendor_v10/cadgenbench`. The source revision matches the
leaderboard Dockerfile's default pin observed on 2026-10-02; this does not prove
the live server's actual deployed binary or future pin. Engine and public dataset
script revisions, licenses and checksums are recorded separately. These files
and licenses enter the frozen source inventory. The final self-check receives
only the candidate path, with inherited CADGenBench data paths removed, mesh
timeouts disabled and upstream file-size/triangle ceilings retained. No score
modules or reference generator are installed, and validity results are not fed
into generation as CAD Score feedback. Server time limits and kernel/runtime
versions can differ; a local validity pass does not establish an official score.

The normal `harness_v10.py` entry point runs an owned MCP supervisor. It forwards
serialized requests to a separate `--kernel-worker` process containing the
existing CAD session, sandbox and memory cap. Native worker exit leaves the
model-facing MCP connection alive and returns an error for the interrupted
call, with its effect explicitly unknown. The supervisor invalidates completion,
records the exit and does not replay that call. A later request can create a
replacement worker within the same model conversation. This isolates native
process exits; it does not make failing geometry operations correct or prove a
hang is recoverable. The supervisor introduces no CAD-operation deadline.
Log persistence and worker-launch failures stop the supervisor as incomplete
runs, rather than being labeled native CAD exits. Worker cleanup runs even if
writing crash artifacts fails. A worker handle is retained when shutdown fails,
so the supervisor cannot start a second worker while cleanup is unresolved.

`session-progress.json` retains the run's dimension readings and read-sheet set,
bound to the ordered paths and SHA-256 hashes of every declared drawing and
edit STEP. A replacement worker rejects changed inputs. With a banking receipt,
geometry mutation and output writes are refused until `recover_candidate()`
reimports the exact receipt-verified bytes, restores the declared edit baseline
and rebinds executable shape variables. Requirement checks become stale. The
model must reconstruct scratch variables and selections and recheck/rebank.
The root supervisor reads no other run's artifacts and supplies no fixture
recipes, scores or reference geometry.

`kernel-events.jsonl` records worker PIDs, generations, request dispatch and terminal
exits. Failed calls also receive an entry in `tools.jsonl`. Full-board provenance
requires and hashes these logs and the native receipts, and validates their
worker identities and lifecycle. Generations continue across CLI supervisor
relaunches within a draw. Synthetic crash/protocol checks pass.
The single-fixture diagnostic did not exercise a native CAD crash. Its session
continuation exposed the missing `Solid.copy()` API described above. Recovery
now passes constructed STEP tests; benchmark recovery after the fix remains
unverified.

## Website integration sketch

1. Store user upload to `HARNESS_WORK/input.png`.
2. Build system prompt from `toolloop` + chosen `--prompt` mode.
3. Spawn the configured driver with uniform settings; the native API path is
   the board default, with no fixture/CAD transport deadline and 120-turn episodes.
4. Stream transcript JSON to UI; on success read `HARNESS_OUT` STEP.
5. Optional: run `render_view` tool result already returns PNG for preview.

Do **not** expose raw MCP on the public internet without auth and resource limits — run jobs in isolated workers.

### Source section arithmetic and native endpoint precision

`record_sections` accepts exactly one of `ledger` or `ledger_variable`.
For calculated source profiles, build a plain dict in `execute` and pass its
variable name, for example `record_sections(ledger_variable="source_reading")`.
This copies JSON data directly from the worker; no printing/retyping is needed.
Use drawing dimensions and analytic math, never measurements of the candidate.
Compute arc points without rounding and reuse shared endpoints. Complete-profile
closure remains an arithmetic check independent of drawing tolerance. An arc
error names the section, primitive, point, residual and allowed arithmetic guard.

Native curve endpoints are compared with their corresponding vertex's reported
kernel tolerance. Accepted discrepancies retain the original curve coordinates
and propagate native uncertainty to downstream measurements. Endpoints are never
snapped. Source loop closure still uses strict arithmetic. Distinct native
vertices still require the strict coordinate join; an exact shared native vertex
can establish a join when both curve endpoints independently agree with that
same vertex within reported kernel precision below the source tolerance. Missing,
inconsistent or under-resolved vertex evidence cannot use this route. Surface UV
checks similarly use reported native precision, retained as measurement uncertainty.
An endpoint outside its kernel precision stays unknown with numerical diagnostics.


Successful diagnostic `execute` calls retain the geometry revision only after
exact binary native identity agrees for current/registered/Python-named shapes
and drawing metadata. Errors, first construction, unreadable identity, changed
bindings or actual geometry changes remain conservative invalidations. This does
not use equal boxes, face counts or volume as a substitute for native identity.
Input and saved-report dependencies are rechecked before retaining completion.

The source-reading variable route also accepts `record_features(ledger_variable=...)`,
`record_dimensions(dims_variable=...)` and `record_requirements(entries_variable=...)`.
Only existing plain dict/list variables are copied as finite JSON; expressions
are refused. Both input routes use identical source, correction, persistence,
ownership and saved-output verification rules. Partial updates retain omissions.

Large model-facing verification replies carry statuses/counts, explicit partial
previews and a `full_report` receipt. `read_tool_evidence(evidence_id, sha256,
pointer, offset, limit)` retrieves exact JSON text; follow `next_offset` until
null. RFC 6901 pointers select a specific member/primitive without retransmitting
the whole report. Every full reply remains in `tools.jsonl`, and historical
receipt files are hash-bound. Storage failure returns the full reply. Drawing
images and non-report tools remain unchanged. Historical data never approves
current completion; use `verification_issues` for current bank-bound repair
observations. Omitted rows are never passing checks.

Changed feature/section publication on a current bank now returns
`banked_verification` from the same full saved-output checkers used by banking.
An unchanged publication does not repeat native verification. Missing, stale or
damaged banks remain pending/unknown, and changed readings still require explicit
requirement reconciliation. Live reports use `feature-live-checks.json` and
`section-live-checks.json`; the existing canonical check files and completion
snapshot belong only to saved-STEP proof. Opposing live results cannot displace
or approve that proof. Both response builders retain complete native observations
before paging, including feature samples and section curves. The initial native
topology screen accepts bounded exact shared-vertex joins without changing source
closure or skipping complete-profile precision checks.

An explicit `completion_status` request now ends the provider loop immediately
when the complete current saved-output bar passes, after every tool in that
response has finished. The driver rechecks the strict bar; a failed status,
stale bank or subsequent mutation cannot approve an unfinished candidate. This
avoids a paid acknowledgement turn after verified completion. Eight free native
provider controls exercise both generation and editing, early/late source
publication, failed completion, repair and explicit successful completion.

The Mac launcher accepts `--lanes` for independent parallel parts without changing
the model, effort or verification bar. There is no financial cutoff or fixture
wall-clock cutoff. `--package-name` invokes the existing strict 81-part packager
only after the board exits successfully; packaging failure is recorded, and a
submission path is recorded only on success. The packager checks every part and
its provenance and prepares a local ZIP; it does not submit to the leaderboard.
# Verification cost repair

The final 2026-10-05 local suite passes 3718 tests, with zero failures, errors or
skips, including native CAD and FreeCAD. Twelve scripted-provider rehearsals
exercise actual generation/edit repair, signed context maintenance, source
reconciliation and saved STEP completion; Anthropic rehearsals also exercise the
$18 guard. Source and test hashes are unchanged during the final audit. No new
paid task cost, autonomous convergence or official benchmark score is proven.

`analyze(code=...)` handles source-data calculations and queries on an existing
native candidate. It retains the revision only after successful execution and
exact native state identity; mutations, new named Shapes and failures stale
the saved evidence. Use `execute` for construction and repairs.

Use `reconcile_requirements(ids=[...])` to explicitly reconcile previously
recorded interpretations after fresh saved-bank checks. It retains source,
meaning, ownership and bindings. Unknown, contradicted, stale or missing native
checks and owned numerical readings prevent publication; it cannot waive a
detail or approve a render.

Numerical coverage now creates one isolated evidence snapshot per completion
evaluation. Each feature/section inventory is normalized and checked once, and
identical typed selectors are resolved once within that evaluation. Every
reading still checks its own requirement ownership, source value, expression
and propagated precision, and retains its full diagnostic checks. A new
evaluation reads new facts; no positive measurement cache survives a repair,
source correction or later completion check. Saved-bank provenance and the
before/after artifact hashes remain mandatory.

The scaling controls use 512 independently authored readings across 32 feature
and 32 section records. They compare the full cached and uncached reports,
including failed source/ownership checks, and reject missing, duplicated,
changed and uncertain evidence. These are general verification controls, not
tests of the 81 benchmark parts. No per-fixture rules or reduced tolerances are
introduced. Local reuse reduces repeated computation; it does not by itself
establish autonomous task cost or a full-board score.

For authorized Opus 5.5 single tests, `run_v10_api.py --max-cost-usd 18` opts
into conservative pre-dispatch reservations, including signed compaction.
Free token estimates reserve all input at the one-hour write price with
headroom and the full output allowance. `spend.jsonl` records reservations,
settlements and denied dispatches. The guard does not change model effort,
output allowance or verification strictness. An unfinished checkpoint stays
incomplete. The provider token count is an estimate, not an invoice guarantee.

The fresh 101 paid test on frozen efbbe82 ended incomplete at $12.69 with a
$5.74 saved checkpoint. Nine max-effort context summaries consumed $3.69;
the final summary and its preceding thinking-only turn each exhausted 65,536
output tokens. No feature/section bindings were published, so the numerical
verification improvements were not exercised. The STEP is valid but unverified;
104 remains held and the full board is not authorized.

Opus 5.5 now retains conversation history until 400k tokens before maintenance.
Factual maintenance uses medium effort on the same model/system/tools; main CAD
requests keep their configured max effort and output allowance. Only a known,
billed empty truncation can fall back to unchanged history, after a free count
confirms room for the complete next output and 32k extra headroom. The fallback
is journaled and validated against exact request blobs and the previous signed
turn before an archive can accept it. No CAD action or summary is retried.
Other failed summaries stop. Subsequent maintenance is deferred to avoid
immediately paying to repeat a failed summary.

Post-test validation has 3732 unique passing results: 3731 passes in the full
suite and a corrected prompt-formatting check in the subsequent 56-check prompt
suite. Sixteen authored scripted-provider native rehearsals include empty-summary
fallback in generation/editing, exact request reconstruction, full settlements
and strict saved completion. This establishes software controls, not autonomous
completion, price below $18 or benchmark performance.

The repaired fresh 104 test ended incomplete at $13.25 with zero unresolved
reservations. Its first valid checkpoint cost $4.68; later contour/fillet/body
refinement reached a second bank at $12.57. It used no summaries but published
no formal feature/section/requirement verification records across 95 tool calls.
The next conservative compaction reservation would exceed the $18 ceiling and
was denied before dispatch. The software controls passed; autonomous verification
convergence did not. Both single-test authorizations are consumed and the full
run remains held. A valid checkpoint is not a submission-ready part.
