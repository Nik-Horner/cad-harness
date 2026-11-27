# V11 harness

V11 separates source interpretation, workflow routing, CAD operations and saved
verification. V7, V9 and V10 remain frozen. Historical submitted results and
the scope of their verification are documented in [CADGenBench results](BENCHMARKS.md).
The strict saved verification path in this checkout has no published score.

## What changes

V10 combined a source-plan prerequisite with older inspection budgets and
instructions to start building early. Those rules could demand construction
before the verification plan was ready. V11 removes those legacy benchmark
inspection limits, once-only coaching gates, thirteen obsolete gate helpers and
repeated export callout echoes.
One controller determines the next phase from current evidence.

The model records independently sourced expectations, ownership and typed
measurement bindings before construction. After banking, it addresses the named
missing publication, source ambiguity or saved contradiction, then reconciles
explicit requirement IDs. A missing binding calls for publication; it does not
trigger another general drawing survey or require rebuilding the part.

Scheduling, completion, issue diagnosis and reconciliation share a derived
evidence snapshot. Every lookup hashes current source records, histories, reports,
candidate STEP bytes, revisions, session identity and failure state. Unchanged
read-only journal entries preserve reuse. Changes or failures discard the cache.
Final completion still independently validates saved reports and captures its
dependencies before and after checking. The cache cannot mark an owner checked.

The static generation prompt is 7,994 characters, compared with 86,485 for V10's
merged prompt and 45,565 for its `ours` prompt. Editing uses 8,781 characters,
compared with 65,663 and 22,627 respectively. These are character counts, not
token counts or measured cost savings. The output path stays in the task message,
so parts in the same mode share identical static system policy. Phase feedback contains at most eight
named obligations; complete queues, counts and hashes remain in native receipts.

## Responsibilities

- `scripts/harness_v11.py`: thin stdio entrypoint and supervised CAD worker.
- `src/cadai/v11/server.py`: composition of focused server modules.
- `tool_policy.py` and `verification_workflow.py`: one fail-closed policy for
  menus and native dispatch. Unclassified tools fail during catalog discovery.
- `source_actions.py`, `source_inventory.py` and `drawing_actions.py`: declared
  input reading, persistent publication and source corrections.
- `native_actions.py`, `native_operations.py` and `tool_dispatch.py`: controlled
  mutation, recovery, checkpoint banking and automatic saved checks.
- `native_checks.py`, `verification.py` and `evidence_snapshot.py`: independent
  measurements, strict completion and content-bound reuse.
- `orchestration.py`: before/after state, native audit, workflow receipts and
  complete tool evidence with compact provider delivery.
- `scripts/run_v11_api.py`: one lifecycle for OpenAI and Anthropic. Provider
  adapters own transport, signed history, stable schema restrictions, usage and
  request journals; they do not approve geometry.

V11 removes the separate legacy Claude CLI loop. `run_v11.py` aliases the native
Anthropic runner; `run_v11_anthropic.py` and `run_v11_openai.py` select providers.
The `ours` and `merged` prompt aliases share the same compact V11 policy.

## Verification stays strict

All declared sheets must be read. Source values cannot be inferred from candidate
geometry. Known geometric readings need independent ownership, concrete planned
checks and typed measurements. Missing, stale, unknown, contradicted or blocked
evidence remains incomplete. Located feature and complete section checks retain
their numeric precision, material-side and coverage rules. Edit runs require
current saved-output preservation evidence. No export or rendering waives them.

Banking reimports the private saved STEP and checks recorded features and
sections. Changed readings can reuse unchanged saved reports only when their
dependencies remain identical. Geometry changes, failed mutations, source
expectation changes and recovery invalidate the corresponding evidence.
Requirements pass only after explicit reconciliation and current completion.
The driver exits when that strict bar passes, without buying an acknowledgement
turn. A valid checkpoint alone is an unfinished result.

There are no default financial, task-time, geometry-execution or drawing-count
caps. An existing opt-in spend guard stops incomplete; it cannot approve a part.
Wait reports observe the same native call. Unresolved calls are not replayed,
hidden SDK retries are disabled and terminal failures preserve the checkpoint.
Model effort and output allowance are unchanged by this refactor.

## Logs and reproducibility

Each draw retains provider dispatch/settlement journals and content blobs,
complete provider responses, signed context maintenance, native worker events,
tool arguments/results/images, current workflow plus append-only transitions,
source publication histories, saved reports and the final verification bar.
Tool receipts include delivered versus full reply bytes and snapshot hit/build
counts. Provider receipts include usage and duration. Usage supports local cost
estimates under audited pricing; guarded draws also record their estimated
total. Actual billing can differ. The source manifest, tool cache, inputs, native runtime and
saved candidate remain bound together through strict local packaging.

V11 deliberately uses the existing pinned `.venv_v10/`, `vendor_v10/` and
`infra/*_v10` dependency/input locks. These identify the engine and public inputs,
not the controller version. The pinned upstream countersink adapter delegates
to frozen `cadai.v10.countersinks`; both namespaces are included in execution
provenance. V11 has its own source, prompts, tool cache, run schema and archives.

Readiness receipts live in ignored `results/readiness/`. Constructed native
generation/edit/repair cases and scripted SDK controls exercise both providers
without model calls or benchmark fixture execution. No official score is
computed, competitor output used or public submission made. See
[SETUP_V11.md](SETUP_V11.md) for no-call preflight and execution boundaries.
