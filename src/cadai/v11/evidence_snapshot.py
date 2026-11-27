"""Reuse derived checks only while all independent evidence remains identical.

The cache saves interpretation and quantity evaluation, never file freshness
checks. Every lookup hashes the current dependency bytes and in-memory state.
Completion still performs its independent saved-report and final capture checks.
"""
from copy import deepcopy
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path

from cadai.v11.completion_evidence import _artifact_hash, capture
from cadai.v11.infrastructure_failure import _kernel_failure


STATE_FIELDS = (
    "mode", "_build_n", "_banked_revision", "_banked_sha256",
    "_requirement_epoch", "_verification_session_epoch", "_native_generation",
    "_native_failed", "_requirement_publication_failed", "_needs_recovery",
    "_progress_inputs", "_dimension_inputs", "_baseline_frame", "features",
    "sections", "dims", "_requirements", "_banked_feature_checks",
    "_banked_section_checks", "_banked_edit_checks",
)
# These failures affect the validators but are not final completion artifacts.
FAILURE_ARTIFACTS = ("infrastructure-failure.json",)


class ChangedEvidence(ValueError):
    """A current snapshot cannot be established across this inspection."""


@dataclass(frozen=True)
class EvidenceKey:
    digest: str
    dependencies: dict
    output_sha256: str | None


def evidence_key(server):
    """Hash content, never mtimes, including absent and failed-state identities."""
    dependencies = capture(server.work, server.drawings,
                           getattr(server, "input_step", None))
    output = Path(server.out) if getattr(server, "out", None) else None
    if output is not None and output.is_symlink():
        raise ValueError("Snapshot output must not be a symlink")
    output_hash = _artifact_hash(output) if output is not None else None
    state = {name: getattr(server, name, None) for name in STATE_FIELDS}
    state["read_sheets"] = sorted(getattr(server, "_read_sheets", set()))
    value = {
        "schema_version": 1, "dependencies": dependencies,
        "output_path": str(output.absolute()) if output is not None else None,
        "output_sha256": output_hash, "state": state,
        "failures": {name: _artifact_hash(Path(server.work) / name)
                     for name in FAILURE_ARTIFACTS},
        # Native request/response timestamps do not change a saved measurement.
        # A terminal worker exit or unreadable exit evidence does invalidate it.
        "native_terminal_failure": _kernel_failure(server.work),
    }
    digest = hashlib.sha256(json.dumps(value, sort_keys=True,
        separators=(",", ":"), allow_nan=False).encode()).hexdigest()
    return EvidenceKey(digest, dependencies, output_hash)


class SnapshotCache:
    """One bounded session-local entry; caller mutation cannot change it."""

    def __init__(self):
        self._key = None
        self._value = None
        self.hits = 0
        self.builds = 0

    def invalidate(self):
        self._key = self._value = None

    def current(self, server, builder):
        try:
            before = evidence_key(server)
            if before.digest == self._key:
                self.hits += 1
                return deepcopy(self._value)
            # Drop an old positive result before attempting a new evaluation.
            self.invalidate()
            value = builder(before)
            after = evidence_key(server)
            if after != before:
                raise ChangedEvidence("Inputs, records or candidate changed during snapshot evaluation")
            self._key, self._value = before.digest, deepcopy(value)
            self.builds += 1
            return deepcopy(value)
        except (OSError, ValueError, TypeError, AttributeError):
            self.invalidate()
            raise


def reconciled_coverage(dimensions, entries, numerical):
    """Project already evaluated quantities through explicit current owners.

    Scheduling may inspect a quantity before its owner is reconciled. Strict
    completion withholds that observation until every actual owner is checked.
    This projection never alters the persisted requirements or source values.
    """
    from cadai.v11.dimension_coverage import coverage
    from cadai.v11.dimension_measurement import LIMITS

    result = coverage(dimensions, entries)
    result["limits"] = LIMITS
    if result.get("issue"):
        return result
    evaluated = {row["id"]: row for row in numerical.get("readings", [])}
    for index, row in enumerate(result["readings"]):
        if row["disposition"] == "annotation":
            continue
        measured = evaluated.get(row["id"])
        if measured is not None and "measurement" in measured:
            row["measurement"] = deepcopy(measured["measurement"])
        if row["status"] == "consistent" and measured is not None:
            result["readings"][index] = deepcopy(measured)
        else:
            if row["status"] == "consistent":
                row.update(status="unknown", reason="Current numerical evaluation is missing")
            row["quantity_verification"] = {
                "status": "unknown", "source_value": row["v"], "checks": [],
                "reason": row["reason"], "limits": LIMITS,
            }
    unresolved = [row["id"] for row in result["readings"] if row["status"] != "consistent"]
    result.update(status="unknown" if unresolved else "consistent", unresolved=unresolved)
    result["counts"].update(consistent=len(result["readings"]) - len(unresolved),
        unknown=sum(row["status"] == "unknown" for row in result["readings"]),
        contradicted=sum(row["status"] == "contradicted" for row in result["readings"]))
    return result
