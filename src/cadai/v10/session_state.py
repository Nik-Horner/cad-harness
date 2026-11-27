"""Recover only this run's readings for identical declared inputs."""
import hashlib
import json
import math
import os
import re
from pathlib import Path

from cadai.v10.mcp_supervisor import atomic_json


def input_fingerprints(drawings, input_step=None, *, instruction_sha256=None):
    declared = [("drawing", i, path) for i, path in enumerate(drawings, 1)]
    if input_step:
        declared.append(("input_step", None, input_step))
    fingerprints = []
    for kind, sheet, path in declared:
        path = Path(path).resolve()
        digest = hashlib.sha256()
        with path.open("rb") as fh:
            for block in iter(lambda: fh.read(1024 * 1024), b""):
                digest.update(block)
        fingerprints.append({"kind": kind, "sheet": sheet,
                             "path": str(path), "sha256": digest.hexdigest()})
    instruction = os.environ.get("HARNESS_INSTRUCTION_SHA256", "") if instruction_sha256 is None else instruction_sha256
    if input_step and instruction:
        if not re.fullmatch(r"[0-9a-f]{64}", instruction):
            raise ValueError("invalid declared edit instruction identity")
        fingerprints.append({"kind": "edit_instruction", "sheet": None, "sha256": instruction})
    return fingerprints


def save_progress(work, inputs, dimensions, read_sheets, *, dimension_inventory_recorded=False):
    if type(dimension_inventory_recorded) is not bool:
        raise ValueError("dimension inventory marker must be boolean")
    previous = _saved_progress(work, inputs)
    recorded = dimension_inventory_recorded or bool(previous and previous.get("dimension_inventory_recorded"))
    state = {
        "schema_version": 1, "inputs": inputs, "dimensions": dimensions,
        "read_sheets": sorted(read_sheets)}
    if recorded:
        state["dimension_inventory_recorded"] = True
    atomic_json(Path(work) / "session-progress.json", state)


def _saved_progress(work, inputs):
    path = Path(work) / "session-progress.json"
    if path.is_symlink():
        raise ValueError("session progress must not be a symlink")
    if not path.exists():
        return None
    saved = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(saved, dict) or saved.get("schema_version") != 1:
        raise ValueError("invalid session progress")
    if "dimension_inventory_recorded" in saved and type(saved["dimension_inventory_recorded"]) is not bool:
        raise ValueError("invalid recorded dimension inventory marker")
    if saved.get("inputs") != inputs:
        raise ValueError("declared inputs changed; cannot reuse prior session readings")
    dimensions = saved.get("dimensions")
    if not isinstance(dimensions, list) or any(
            not isinstance(d, dict) or isinstance(d.get("v"), bool)
            or not isinstance(d.get("v"), (int, float)) or not math.isfinite(d["v"])
            for d in dimensions):
        raise ValueError("invalid dimension readings in session progress")
    sheets = saved.get("read_sheets")
    declared = {item["sheet"] for item in inputs if item["kind"] == "drawing"}
    if not isinstance(sheets, list) or any(
            isinstance(sheet, bool) or not isinstance(sheet, int) or sheet not in declared
            for sheet in sheets):
        raise ValueError("invalid sheet readings in session progress")
    return saved


def restore_progress(work, inputs):
    saved = _saved_progress(work, inputs)
    return (saved["dimensions"], set(saved["read_sheets"])) if saved is not None else ([], set())


def recorded_dimensions(work, inputs):
    """A missing owned ledger cannot turn a recorded run into unbound legacy."""
    saved = _saved_progress(work, inputs)
    return bool(saved and saved.get("dimension_inventory_recorded"))
