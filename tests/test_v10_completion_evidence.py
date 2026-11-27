"""Bind stop evidence to real saved bytes without CAD or model calls."""
import copy
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from cadai.v10 import completion_evidence as ce
from cadai.v10.session_state import input_fingerprints


INSTRUCTION_SHA256 = hashlib.sha256(b"Retain the input and round the unit corner").hexdigest()
DRAWING_BYTES = b'<svg xmlns="http://www.w3.org/2000/svg"><path d="M0 0H20V10H0Z"/></svg>'
STEP_BYTES = b"ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n"


def _run(tmp_path, *, omit=(), drawing=None, step=None):
    work = tmp_path / "work"
    work.mkdir()
    inputs = tmp_path / "inputs"
    inputs.mkdir(exist_ok=True)
    if drawing is None:
        drawing = inputs / "sheet-1.svg"
        drawing.write_bytes(DRAWING_BYTES)
    if step is None:
        step = inputs / "input.step"
        step.write_bytes(STEP_BYTES)
    drawings = [str(drawing)]
    # The driver declares inputs before the worker publishes completion records.
    declaration = ce.declare_inputs(drawings, str(step), INSTRUCTION_SHA256)
    for name in ce.ARTIFACTS:
        if name not in omit:
            path = work / name
            if name in ce.HISTORY_DIRECTORIES:
                path.mkdir()
                path = path / "1.json"
            path.write_text(json.dumps({"schema_version": 1, "record": name}))
    evidence = ce.capture(work, drawings, str(step), INSTRUCTION_SHA256)
    return SimpleNamespace(work=work, drawing=drawing, drawings=drawings, step=step,
                           declaration=declaration, evidence=evidence)


def test_unchanged_snapshot_accepts_explicit_prelaunch_declaration(tmp_path):
    run = _run(tmp_path)
    saved = json.loads(json.dumps(run.evidence))
    assert saved["inputs"] == run.declaration["inputs"]
    assert saved["inputs"][-1] == {"kind": "edit_instruction", "sheet": None,
                                   "sha256": INSTRUCTION_SHA256}
    assert saved["artifacts"]["features.json"] == hashlib.sha256(
        (run.work / "features.json").read_bytes()).hexdigest()
    assert ce.validate_current(run.work, saved, run.declaration) is None


@pytest.mark.parametrize("change,name", [
    ("changed", "requirements-state.json"),
    ("changed", "features-state.json"),
    ("missing", "features-state.json"),
    ("changed", "sections-state.json"),
    ("missing", "sections-state.json"),
    ("missing", "feature-checks.json"),
    ("new", "section-checks.json"),
    ("changed", "edit-policy.json"),
    ("missing", "session-progress.json"),
    ("new", "dims.json"),
    ("changed", "bank-receipt.json"),
])
def test_completion_record_changes_require_a_fresh_snapshot(tmp_path, change, name):
    run = _run(tmp_path, omit=(name,) if change == "new" else ())
    path = run.work / name
    if change == "missing":
        path.unlink()
    elif change == "new":
        assert run.evidence["artifacts"][name] is None
        path.write_text('{"schema_version": 1}')
    else:
        # Even equivalent JSON with different saved bytes invalidates the seal.
        path.write_bytes(path.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="saved completion records changed"):
        ce.validate_current(run.work, run.evidence, run.declaration)
    fresh = ce.capture(run.work, run.drawings, str(run.step), INSTRUCTION_SHA256)
    assert ce.validate_current(run.work, fresh, run.declaration) is None


@pytest.mark.parametrize("kind", ["feature", "section"])
@pytest.mark.parametrize("damage", ["changed", "missing", "new", "renamed", "symlink"])
def test_cached_stop_cannot_ignore_changed_reading_history(tmp_path, kind, damage):
    run = _run(tmp_path)
    history = run.work / (kind + "-history")
    archive = history / "1.json"
    if damage == "changed":
        archive.write_bytes(archive.read_bytes() + b"\n")
    elif damage == "missing":
        archive.unlink()
    elif damage == "new":
        (history / "2.json").write_text('{"new":true}')
    elif damage == "renamed":
        archive.rename(history / "2.json")
    else:
        archive.rename(run.work / "foreign-history.json")
        archive.symlink_to(run.work / "foreign-history.json")
    with pytest.raises(ValueError, match="saved completion records changed|history must contain regular files"):
        ce.validate_current(run.work, run.evidence, run.declaration)


@pytest.mark.parametrize("source", ["drawing", "step"])
def test_input_file_bytes_changed_after_launch_refuse_old_and_new_snapshots(tmp_path, source):
    run = _run(tmp_path)
    path = getattr(run, source)
    path.write_bytes(path.read_bytes() + b"\nchanged input bytes\n")
    with pytest.raises(ValueError, match="Declared inputs changed after driver launch"):
        ce.validate_current(run.work, run.evidence, run.declaration)
    fresh = ce.capture(run.work, run.drawings, str(run.step), INSTRUCTION_SHA256)
    with pytest.raises(ValueError, match="different declared inputs"):
        ce.validate_current(run.work, fresh, run.declaration)


def test_explicit_instruction_identity_is_independent_of_parent_environment(tmp_path, monkeypatch):
    run = _run(tmp_path)
    monkeypatch.setenv("HARNESS_INSTRUCTION_SHA256", "invalid ambient identity")
    assert input_fingerprints(run.drawings, str(run.step),
                              instruction_sha256=INSTRUCTION_SHA256) == run.declaration["inputs"]
    assert ce.declare_inputs(run.drawings, str(run.step), INSTRUCTION_SHA256) == run.declaration
    assert ce.capture(run.work, run.drawings, str(run.step), INSTRUCTION_SHA256) == run.evidence
    monkeypatch.setenv("HARNESS_INSTRUCTION_SHA256", "f" * 64)
    assert ce.validate_current(run.work, run.evidence, run.declaration) is None


def test_explicit_empty_instruction_identity_disables_ambient_edit_identity(tmp_path, monkeypatch):
    run = _run(tmp_path)
    monkeypatch.setenv("HARNESS_INSTRUCTION_SHA256", "f" * 64)
    explicit = input_fingerprints(run.drawings, str(run.step), instruction_sha256="")
    assert [item["kind"] for item in explicit] == ["drawing", "input_step"]
    assert input_fingerprints(run.drawings, str(run.step))[-1]["sha256"] == "f" * 64


def test_completion_cannot_substitute_another_edit_instruction_identity(tmp_path):
    run = _run(tmp_path)
    other = ce.capture(run.work, run.drawings, str(run.step), "f" * 64)
    with pytest.raises(ValueError, match="different declared inputs"):
        ce.validate_current(run.work, other, run.declaration)


@pytest.mark.parametrize("source", ["drawing", "step"])
def test_original_declared_symlink_retarget_is_detected_even_for_identical_bytes(tmp_path, source):
    extension, content = ("svg", DRAWING_BYTES) if source == "drawing" else ("step", STEP_BYTES)
    first, second = (tmp_path / f"{name}.{extension}" for name in ("first", "second"))
    first.write_bytes(content)
    second.write_bytes(content)
    link = tmp_path / f"declared.{extension}"
    link.symlink_to(first)
    run = _run(tmp_path, **{source: link})
    raw = run.declaration["drawings"][0] if source == "drawing" else run.declaration["input_step"]
    assert raw == str(link.absolute())
    kind = "drawing" if source == "drawing" else "input_step"
    identity = next(item for item in run.evidence["inputs"] if item["kind"] == kind)
    assert identity["path"] == str(first.resolve())
    link.unlink()
    link.symlink_to(second)
    with pytest.raises(ValueError, match="Declared inputs changed after driver launch"):
        ce.validate_current(run.work, run.evidence, run.declaration)


@pytest.mark.parametrize("evidence", [None, {}])
def test_missing_completion_seal_is_refused(tmp_path, evidence):
    run = _run(tmp_path)
    with pytest.raises(ValueError, match="no bound input and record evidence"):
        ce.validate_current(run.work, evidence, run.declaration)


@pytest.mark.parametrize("version", [2, True, "1"])
def test_completion_seal_schema_version_is_exact(tmp_path, version):
    run = _run(tmp_path)
    evidence = copy.deepcopy(run.evidence)
    evidence["schema_version"] = version
    with pytest.raises(ValueError, match="no bound input and record evidence"):
        ce.validate_current(run.work, evidence, run.declaration)


@pytest.mark.parametrize("malformation", ["missing family", "invalid digest", "non-object records"])
def test_malformed_completion_record_seal_is_refused(tmp_path, malformation):
    run = _run(tmp_path)
    evidence = copy.deepcopy(run.evidence)
    if malformation == "missing family":
        evidence["artifacts"].pop("bank-receipt.json")
    elif malformation == "invalid digest":
        evidence["artifacts"]["features.json"] = "not a SHA-256"
    else:
        evidence["artifacts"] = []
    with pytest.raises(ValueError, match="malformed record identities"):
        ce.validate_current(run.work, evidence, run.declaration)


def test_malformed_input_identity_seal_is_refused(tmp_path):
    run = _run(tmp_path)
    evidence = copy.deepcopy(run.evidence)
    evidence["inputs"][0]["sha256"] = "not a SHA-256"
    with pytest.raises(ValueError, match="Malformed declared input digest"):
        ce.validate_current(run.work, evidence, run.declaration)


@pytest.mark.parametrize("replacement", ["directory", "symlink", "dangling symlink"])
def test_completion_records_must_be_regular_files_without_symlinks(tmp_path, replacement):
    run = _run(tmp_path)
    record = run.work / "features.json"
    record.unlink()
    if replacement == "directory":
        record.mkdir()
        reason = "must be a file"
    else:
        target = tmp_path / "external-features.json"
        if replacement == "symlink":
            target.write_text('{"schema_version": 1}')
        record.symlink_to(target)
        reason = "must not be a symlink"
    with pytest.raises(ValueError, match=reason):
        ce.capture(run.work, run.drawings, str(run.step), INSTRUCTION_SHA256)
    with pytest.raises(ValueError, match=reason):
        ce.validate_current(run.work, run.evidence, run.declaration)
