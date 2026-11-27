"""Conversation maintenance never substitutes for saved native verification."""
import copy


COMPACT_AT_TOKENS = 100_000
OPUS55_COMPACT_AT_TOKENS = 400_000
OPUS55_CONTEXT_TOKENS = 1_000_000
COMPACTION_EFFORT = "medium"
COMPACTION_BETA = "compact-2026-09-04"
COMPACTION_INSTRUCTIONS = (
    "Summarize the CAD conversation for continuation on the same live worker and candidate. "
    "Preserve the original task, declared inputs, edit constraints, datum frames, dimensions "
    "and their source ownership, source-ledger IDs, reading uncertainties and unresolved "
    "requirements. Preserve exact variable names and object identities still in the worker, "
    "current saved STEP path and hash, successful and failed operations, latest verification "
    "results, contradictions and the next repair actions. Distinguish checkpoint validity "
    "from completed verification. Never invent evidence or mark a pending requirement checked. "
    "A summary is memory, never proof: completion_status and the current saved native reports "
    "remain authoritative. Preserve pointers for retrieving full drawings, reports and "
    "source ledgers. Report established facts and pointers, not new geometry reasoning or "
    "a fresh attempt to solve the task. Do not call tools; return the summary text only."
)


def usage_counts(usage):
    """Compaction bills iterations; adding top-level totals again double counts."""
    iterations = usage.get("iterations")
    rows = iterations if isinstance(iterations, list) and iterations else [usage]
    keys = ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
    return {key: sum(row.get(key, 0) for row in rows) for key in keys}


def conversation_tokens(usage):
    return sum(usage_counts(usage).values())


def summary_block(raw):
    blocks = raw.get("content")
    if (raw.get("type") != "message" or raw.get("role") != "assistant"
            or raw.get("stop_reason") != "compaction" or not isinstance(blocks, list)
            or len(blocks) != 1 or not isinstance(blocks[0], dict)
            or blocks[0].get("type") != "compaction"
            or any(not isinstance(blocks[0].get(key), str) or not blocks[0][key].strip()
                   for key in ("content", "signature"))):
        raise RuntimeError("Compaction did not return a complete signed summary; history preserved")
    return copy.deepcopy(blocks[0])
