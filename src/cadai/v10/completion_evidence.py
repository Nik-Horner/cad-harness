"""Bind final stop acceptance to this run's inputs and saved completion records."""
import hashlib
import json
import re
from pathlib import Path

from cadai.v10.session_state import input_fingerprints


ARTIFACTS = (
    "requirements.json", "requirements-state.json", "features.json", "features-state.json", "feature-checks.json",
    "sections.json", "sections-state.json", "section-checks.json", "edit-policy.json", "edit-checks.json",
    "session-progress.json", "dims.json", "dimensions.json", "dimensions-state.json", "bank-receipt.json",
    "feature-history", "section-history", "dimension-history",
)
HISTORY_DIRECTORIES = {"feature-history", "section-history", "dimension-history"}


def _validate_inputs(inputs):
    if not isinstance(inputs, list):
        raise ValueError("Missing declared input identities")
    seen = set()
    for item in inputs:
        if not isinstance(item, dict):
            raise ValueError("Malformed declared input identity")
        kind, sheet = item.get("kind"), item.get("sheet")
        if (kind not in ("drawing", "input_step", "edit_instruction")
                or kind == "drawing" and (type(sheet) is not int or sheet < 1)
                or kind != "drawing" and sheet is not None):
            raise ValueError("Malformed declared input source")
        keys = {"kind", "sheet", "sha256"} | ({"path"} if kind != "edit_instruction" else set())
        digest = item.get("sha256")
        if (set(item) != keys or not isinstance(digest, str)
                or not re.fullmatch(r"[0-9a-f]{64}", digest)):
            raise ValueError("Malformed declared input digest")
        if kind != "edit_instruction" and (
                not isinstance(item.get("path"), str) or not Path(item["path"]).is_absolute()):
            raise ValueError("Declared input path must be absolute")
        identity = (kind, sheet)
        if identity in seen:
            raise ValueError("Duplicate declared input identity")
        seen.add(identity)
    drawings = [item["sheet"] for item in inputs if item["kind"] == "drawing"]
    if drawings != list(range(1, len(drawings) + 1)):
        raise ValueError("Declared drawing identities must retain sheet order")
    if ("edit_instruction", None) in seen and ("input_step", None) not in seen:
        raise ValueError("Edit instruction identity needs its declared STEP")
    return inputs


def declare_inputs(drawings, input_step=None, instruction_sha256=None):
    drawings = [str(Path(path).absolute()) for path in drawings]
    input_step = str(Path(input_step).absolute()) if input_step else None
    return {"drawings": drawings, "input_step": input_step,
            "instruction_sha256": instruction_sha256,
            "inputs": input_fingerprints(drawings, input_step, instruction_sha256=instruction_sha256)}


def _artifact_hash(path):
    if path.is_symlink():
        raise ValueError("Completion record must not be a symlink: " + path.name)
    if not path.exists():
        return None
    if path.name in HISTORY_DIRECTORIES:
        if not path.is_dir():
            raise ValueError("Completion history must be a directory: " + path.name)
        entries = {}
        for entry in sorted(path.iterdir(), key=lambda item: item.name):
            if entry.is_symlink() or not entry.is_file():
                raise ValueError("Completion history must contain regular files: " + path.name)
            entries[entry.name] = _artifact_hash(entry)
        return hashlib.sha256(json.dumps(entries, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    if not path.is_file():
        raise ValueError("Completion record must be a file: " + path.name)
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def capture(work, drawings, input_step=None, instruction_sha256=None):
    inputs = input_fingerprints(drawings, input_step, instruction_sha256=instruction_sha256)
    return {"schema_version": 1, "inputs": _validate_inputs(inputs),
            "artifacts": {name: _artifact_hash(Path(work) / name) for name in ARTIFACTS}}


def validate_current(work, evidence, declaration=None):
    if (not isinstance(evidence, dict) or set(evidence) != {"schema_version", "inputs", "artifacts"}
            or type(evidence.get("schema_version")) is not int or evidence["schema_version"] != 1):
        raise ValueError("Completion report has no bound input and record evidence")
    inputs = _validate_inputs(evidence.get("inputs"))
    artifacts = evidence.get("artifacts")
    if (not isinstance(artifacts, dict) or set(artifacts) != set(ARTIFACTS)
            or any(value is not None and (not isinstance(value, str)
                   or not re.fullmatch(r"[0-9a-f]{64}", value)) for value in artifacts.values())):
        raise ValueError("Completion report has malformed record identities")
    if declaration is None:
        drawings = [item["path"] for item in inputs if item["kind"] == "drawing"]
        step = next((item["path"] for item in inputs if item["kind"] == "input_step"), None)
        current = capture(work, drawings, step)
    else:
        if (not isinstance(declaration, dict)
                or set(declaration) != {"drawings", "input_step", "instruction_sha256", "inputs"}
                or not isinstance(declaration["drawings"], list)
                or any(not isinstance(path, str) for path in declaration["drawings"])
                or declaration["input_step"] is not None and not isinstance(declaration["input_step"], str)
                or declaration["instruction_sha256"] is not None and not isinstance(declaration["instruction_sha256"], str)):
            raise ValueError("Malformed driver's declared inputs")
        if inputs != _validate_inputs(declaration["inputs"]):
            raise ValueError("Completion report belongs to different declared inputs")
        current = capture(work, declaration["drawings"], declaration["input_step"],
                          declaration["instruction_sha256"])
        if current["inputs"] != declaration["inputs"]:
            raise ValueError("Declared inputs changed after driver launch")
    if current != evidence:
        raise ValueError("Declared inputs or saved completion records changed; rerun completion_status")
