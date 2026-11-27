"""Stop acceptance remains bound to the same own inputs and saved evidence.

These exercise a real Server's record and completion flows with synthetic witness
reports and bytes. They test persistence, not CAD conformance or a model run.
"""
import copy
import hashlib
import json
import sys
from pathlib import Path

import pytest

from cadai.v10.completion_evidence import ARTIFACTS, declare_inputs
from cadai.v10.edit_preservation import normalize_policy, policy_hash
from cadai.v10.session_state import save_progress

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import harness_v10  # noqa: E402
from verification_loop_v10 import verification_feedback
from completion_report import synthetic_section_report, write_saved_checks


@pytest.fixture
def server(monkeypatch, tmp_path):
    drawing, step = tmp_path / "drawing.png", tmp_path / "input.step"
    drawing.write_bytes(b"own constructed drawing")
    step.write_bytes(b"own constructed input STEP")
    instruction = hashlib.sha256(b"preserve the specified own details").hexdigest()
    for key, value in {
        "HARNESS_WORK": str(tmp_path), "HARNESS_OUT": str(tmp_path / "output.step"),
        "HARNESS_DRAWINGS": json.dumps([str(drawing)]), "HARNESS_MODE": "edit",
        "HARNESS_INPUT_STEP": str(step), "HARNESS_INSTRUCTION_SHA256": instruction,
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("HARNESS_DIMS", raising=False)
    monkeypatch.setattr(harness_v10.Server, "_build_tools", lambda self: [])
    srv = harness_v10.Server()
    feature = {"schema_version": 1, "frame": "part", "features": [],
               "protected_points": [{"id": "wall", "datum": "part", "point": [1, 2, 3],
                                     "expected": "material"}]}
    assert "error" not in srv._call_ours("record_features", {"ledger": feature, "baseline_frame": "part"})
    section = {"schema_version": 1, "frame": "part", "sections": [{
        "id": "outline", "source": {"sheet": 1, "view": "section", "callout": "10mm edge"},
        "plane": {"origin": [0, 0, 0], "normal": [0, 0, 1], "x_direction": [1, 0, 0]},
        "tolerance": {"linear_mm": .01, "angular_deg": .1}, "topology_policy": "single_edge",
        "primitives": [{"id": "edge", "kind": "line", "start": [0, 0], "end": [10, 0]}],
        "tangencies": [],
    }]}
    assert "error" not in srv._record_sections({"ledger": section})
    dimensions = srv._call_ours("record_dimensions", {"dims": [{
        "id": "edge-length", "v": 10, "labels": "specified section edge length",
        "source": {"sheet": 1, "view": "section", "callout": "10mm edge"},
        "measurement": {"unit": "mm", "tolerance": .01, "expression": {
            "kind": "section", "id": "outline", "primitive_id": "edge", "metric": "length"}},
    }]})
    assert "error" not in dimensions and dimensions["recorded"] == 1
    srv._build_n = srv._banked_revision = 3
    srv._read_sheets = {1}
    Path(srv.out).write_bytes(b"own synthetic saved candidate; not native CAD")
    srv._banked_sha256 = hashlib.sha256(Path(srv.out).read_bytes()).hexdigest()
    common = {"schema_version": 1, "geometry_revision": 3, "session_epoch": srv._requirement_epoch,
              "output_sha256": srv._banked_sha256, "frame": "part"}
    srv._banked_feature_checks = dict(common, ledger_sha256=srv._feature_ledger_hash(),
        scope={"all_features": True}, status="sampled_consistent", features=[],
        protected_points=[{"id": "wall", "status": "sampled_consistent"}])
    policy = normalize_policy("part", [{"id": "requested-change", "min": [0, 0, 0],
        "max": [1, 1, 1], "source": {"sheet": "edit_instruction", "view": "input datum",
                                    "callout": "own synthetic intended edit region"}}])
    (srv.work / "edit-policy.json").write_text(json.dumps(policy))
    srv._banked_edit_checks = dict(common, policy_sha256=policy_hash(policy), status="consistent")
    synthetic_section_report(srv)
    write_saved_checks(srv)
    (srv.work / "bank-receipt.json").write_text(json.dumps({
        "output_path": str(Path(srv.out).resolve()), "sha256": srv._banked_sha256}))
    assert srv._record_requirements([{
        "id": "details", "source": {"sheet": "edit_instruction", "view": "input datum"},
        "requirement": "Preserve specified details", "status": "checked",
        "evidence": "Own synthetic positive evidence for the persistence contract",
        "checks": [{"kind": "section", "id": "outline"}, {"kind": "protected_point", "id": "wall"}],
        "dimension_ids": ["edge-length"],
    }])["status"] == "reported_checked"
    save_progress(srv.work, srv._progress_inputs, srv.dims, srv._read_sheets)
    (srv.work / "dims.json").write_text(json.dumps(srv.dims))
    srv.declaration = declare_inputs(srv.drawings, srv.input_step, instruction)
    report = srv._write_verification_bar()
    assert report["passed"], report["reasons"]
    assert verification_feedback(srv.work, Path(srv.out), srv.declaration) is None
    return srv


def feedback(server, declaration=None):
    return verification_feedback(server.work, Path(server.out), declaration or server.declaration)


def test_explicit_short_reconciliation_retains_source_bindings_and_requires_current_readings(server):
    previous = copy.deepcopy(server._requirement_inventory()["details"])
    server._record_requirements([dict(previous, status="built", evidence="Repair and recheck complete")])
    result = server._call_ours("reconcile_requirements", {"ids": ["details"]})
    assert result["status"] == "reported_checked"
    current = server._requirement_inventory()["details"]
    for key in ("source", "requirement", "checks", "dimension_ids", "history"):
        assert current[key] == previous[key]


@pytest.mark.parametrize("fault", ["stale_bank", "missing_report", "contradiction", "unknown_id", "duplicate"])
def test_short_reconciliation_cannot_clear_missing_or_failed_evidence(server, fault):
    previous = copy.deepcopy(server._requirement_inventory())
    ids = ["details"]
    if fault == "stale_bank":
        server._build_n += 1
    elif fault == "missing_report":
        (server.work / "section-checks.json").unlink()
    elif fault == "contradiction":
        server.dims[0]["v"] = 11
    elif fault == "unknown_id":
        ids = ["nonexistent"]
    else:
        ids *= 2
    result = server._call_ours("reconcile_requirements", {"ids": ids})
    assert "error" in result
    assert server._requirement_inventory() == previous


@pytest.mark.parametrize("name", ARTIFACTS)
@pytest.mark.parametrize("damage", ["changed", "missing"])
def test_passed_report_rejects_changed_or_lost_saved_records(server, name, damage):
    path = server.work / name
    assert path.is_file() or path.is_dir()
    checkpoint = Path(server.out).read_bytes()
    if path.is_dir():
        archives = sorted(path.iterdir())
        assert archives
        if damage == "missing":
            for archive in archives:
                archive.unlink()
            path.rmdir()
        else:
            archives[0].write_text(archives[0].read_text() + "\n ")
    elif damage == "missing":
        path.unlink()
    else:
        path.write_text(path.read_text() + "\n ")
    note = feedback(server)
    assert "saved completion records changed" in note
    assert Path(server.out).read_bytes() == checkpoint


def test_edit_completion_cannot_omit_the_preservation_comparison(server):
    for name in ("edit-policy.json", "edit-checks.json"):
        (server.work / name).unlink()
    server._banked_edit_checks = None
    assert "saved completion records changed" in feedback(server)
    report = server._write_verification_bar()
    assert report["passed"] is False
    assert any("surrounding material preservation has not been checked" in reason
               for reason in report["reasons"])
    assert feedback(server) is not None


@pytest.mark.parametrize("changed", ["drawing", "step", "instruction"])
def test_passed_report_rejects_changed_declared_inputs(server, monkeypatch, changed):
    if changed == "drawing":
        Path(server.drawings[0]).write_bytes(b"changed own drawing")
    elif changed == "step":
        Path(server.input_step).write_bytes(b"changed own input STEP")
    else:
        # The worker's changed instruction cannot approve the original report.
        monkeypatch.setenv("HARNESS_INSTRUCTION_SHA256", hashlib.sha256(b"changed instruction").hexdigest())
        declaration = declare_inputs(server.drawings, server.input_step)
        assert "different declared inputs" in feedback(server, declaration)
        assert "inputs or saved completion records changed" in verification_feedback(server.work, Path(server.out))
        return
    assert "Declared inputs changed after driver launch" in feedback(server)


@pytest.mark.parametrize("kind", ["feature", "section"])
@pytest.mark.parametrize("damage", ["missing", "contradictory", "malformed", "symlink"])
def test_new_bar_requires_latest_saved_checks_to_match_positive_cache(server, kind, damage):
    path = server.work / f"{kind}-checks.json"
    if damage == "missing":
        path.unlink()
    elif damage == "contradictory":
        changed = json.loads(path.read_text())
        changed["status"] = "contradicted"
        path.write_text(json.dumps(changed))
    elif damage == "malformed":
        path.write_text("[")
    else:
        target = server.work / f"other-{kind}-checks.json"
        target.write_bytes(path.read_bytes())
        path.unlink()
        path.symlink_to(target)
    report = server._write_verification_bar()
    assert report["passed"] is False
    assert any(f"verify_banked_{kind}s" in reason for reason in report["reasons"])
    assert feedback(server) is not None


@pytest.mark.parametrize("changed", ["dims", "drawing", "step", "instruction"])
def test_bar_rejects_dependency_changes_during_evaluation(server, monkeypatch, changed):
    completion = server._completion_status

    def changed_after_completion():
        result = completion()
        if changed == "dims":
            (server.work / "dims.json").write_text("[]\n")
        elif changed == "drawing":
            Path(server.drawings[0]).write_bytes(b"changed during the gate")
        elif changed == "step":
            Path(server.input_step).write_bytes(b"changed during the gate")
        else:
            monkeypatch.setenv("HARNESS_INSTRUCTION_SHA256", hashlib.sha256(b"changed during gate").hexdigest())
        return result

    monkeypatch.setattr(server, "_completion_status", changed_after_completion)
    report = server._write_verification_bar()
    assert report["passed"] is False
    assert any("changed during verification" in reason for reason in report["reasons"])


def test_unchanged_report_and_real_completion_handle_remain_acceptable(server):
    snapshot = json.loads((server.work / "verification-bar.json").read_text())["completion_evidence"]
    for request_id in (1, 2):
        response = server.handle({"id": request_id, "method": "tools/call", "params": {
            "name": "completion_status", "arguments": {}}})
        assert not response.get("isError"), response
        report = json.loads((server.work / "verification-bar.json").read_text())
        assert report["passed"] and report["completion_evidence"] == snapshot
        assert feedback(server) is None
    assert len((server.work / "tools.jsonl").read_text().splitlines()) == 2


@pytest.mark.parametrize("changed", ["drawing", "step", "instruction"])
def test_explicit_declaration_rejects_report_from_different_task(server, changed):
    declaration = copy.deepcopy(server.declaration)
    if changed == "instruction":
        declaration["instruction_sha256"] = hashlib.sha256(b"different requested edit").hexdigest()
    else:
        original = Path(server.drawings[0] if changed == "drawing" else server.input_step)
        alternate = server.work / ("other.png" if changed == "drawing" else "other.step")
        alternate.write_bytes(original.read_bytes())
        if changed == "drawing":
            declaration["drawings"] = [str(alternate)]
        else:
            declaration["input_step"] = str(alternate)
    declaration = declare_inputs(declaration["drawings"], declaration["input_step"],
                                 declaration["instruction_sha256"])
    assert "different declared inputs" in feedback(server, declaration)


def test_explicit_declaration_keeps_original_instruction_despite_parent_environment(server, monkeypatch):
    monkeypatch.setenv("HARNESS_INSTRUCTION_SHA256", hashlib.sha256(b"another parent task").hexdigest())
    assert feedback(server) is None
    assert verification_feedback(server.work, Path(server.out)) is not None


@pytest.mark.parametrize("kind", ["drawing", "step"])
def test_explicit_declaration_rejects_original_input_symlink_retarget(server, kind):
    original = Path(server.drawings[0] if kind == "drawing" else server.input_step)
    link = server.work / ("source.png" if kind == "drawing" else "source.step")
    link.symlink_to(original)
    declaration = declare_inputs([str(link)] if kind == "drawing" else server.drawings,
                                 str(link) if kind == "step" else server.input_step,
                                 server.declaration["instruction_sha256"])
    assert feedback(server, declaration) is None
    alternate = server.work / ("retargeted.png" if kind == "drawing" else "retargeted.step")
    alternate.write_bytes(original.read_bytes())
    link.unlink()
    link.symlink_to(alternate)
    assert "Declared inputs changed after driver launch" in feedback(server, declaration)
