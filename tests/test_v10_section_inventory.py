"""Section readings, saved-output evidence and recovery on constructed parts."""
import copy
import hashlib
import json
import math
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from cadai.v10.section_inventory import reconcile
import harness_v10
from completion_report import write_saved_checks


def section(identity="corner"):
    return {"id": identity, "source": {"sheet": 1, "view": "section", "callout": "R2 corner"},
            "plane": {"origin": [0, 0, 0], "normal": [0, 0, 1], "x_direction": [1, 0, 0]},
            "tolerance": {"linear_mm": .01, "angular_deg": .1},
            "topology_policy": "single_edge", "primitives": [
                {"id": "round", "kind": "arc", "center": [12, 10], "radius_mm": 2,
                 "start": [14, 10], "midpoint": [12 + math.sqrt(2), 10 + math.sqrt(2)],
                 "end": [12, 12], "sweep_deg": 90},
                {"id": "top", "kind": "line", "start": [-14, 12], "end": [12, 12]}],
            "tangencies": [{"id": "smooth_join", "first": "round", "second": "top", "point": [12, 12]}]}


def ledger(*sections):
    return {"schema_version": 1, "frame": "part_datum", "sections": list(sections)}


def correction():
    return {"reason": "Re-read the detail's plane and callout",
            "source": {"sheet": 1, "view": "detail", "callout": "corrected section reading"}}


def requirement():
    return {"id": "corner_round", "source": {"sheet": 1, "view": "section"},
            "requirement": "Preserve the located rounded corner and tangent join", "status": "checked",
            "evidence": "Inspected the section against the sourced reading",
            "checks": [{"kind": "section", "id": "corner"}]}


@pytest.fixture
def server(monkeypatch, tmp_path):
    drawing = tmp_path / "drawing.png"
    drawing.write_bytes(b"constructed drawing reading")
    for key, value in {"HARNESS_WORK": str(tmp_path), "HARNESS_OUT": str(tmp_path / "output.step"),
                       "HARNESS_DRAWINGS": json.dumps([str(drawing)]), "HARNESS_MODE": "gen",
                       "HARNESS_INPUT_STEP": ""}.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("HARNESS_DIMS", raising=False)
    monkeypatch.setattr(harness_v10.Server, "_build_tools", lambda self: [])
    srv = harness_v10.Server()
    srv._build_n = 1
    srv._read_sheets = {1}
    srv._call_ours("record_sections", {"ledger": ledger(section())})
    srv._record_requirements([requirement()])
    return srv


def native_part(rounded=True):
    bd = pytest.importorskip("build123d")
    base = bd.Box(28, 24, 16)
    if not rounded:
        return base
    edge = max(base.edges().filter_by(bd.Axis.Z), key=lambda edge: edge.center().X + edge.center().Y)
    return base.fillet(2, [edge])


def save_candidate(srv, shape):
    bd = pytest.importorskip("build123d")
    bd.export_step(shape, srv.out)
    srv._banked_sha256 = hashlib.sha256(Path(srv.out).read_bytes()).hexdigest()
    srv._banked_revision = srv._build_n
    (srv.work / "bank-receipt.json").write_text(json.dumps({"output_path": srv.out,
                                                           "sha256": srv._banked_sha256}))


def test_partial_updates_retain_sections_and_cannot_silently_clear_them():
    previous = ledger(section())
    before = copy.deepcopy(previous)
    merged, changes = reconcile(previous, ledger(section("second_section")))
    assert [s["id"] for s in merged["sections"]] == ["corner", "second_section"]
    assert changes["added"] == ["second_section"] and previous == before
    retained, changes = reconcile(merged, ledger())
    assert retained == merged and not changes["changed"]
    with pytest.raises(ValueError, match="at least one"):
        reconcile(None, ledger())


@pytest.mark.parametrize("field", ["radius", "plane", "tolerance", "source", "primitive_removal", "tangency_removal"])
def test_changed_section_meaning_requires_an_explicit_correction(field):
    previous = ledger(section())
    incoming = copy.deepcopy(previous)
    edited = incoming["sections"][0]
    if field == "radius":
        arc = edited["primitives"][0]
        arc.update(center=[11, 9], radius_mm=3, start=[14, 9],
                   midpoint=[11 + 3 / math.sqrt(2), 9 + 3 / math.sqrt(2)], end=[11, 12])
        edited["primitives"][1]["end"] = [11, 12]
        edited["tangencies"][0]["point"] = [11, 12]
    elif field == "plane":
        edited["plane"]["origin"][2] = 1
    elif field == "tolerance":
        edited["tolerance"]["linear_mm"] = .02
    elif field == "source":
        edited["source"]["callout"] = "Corrected callout"
    elif field == "primitive_removal":
        edited["primitives"] = edited["primitives"][:1]
        edited["tangencies"] = []
    else:
        edited["tangencies"] = []
    with pytest.raises(ValueError, match="drawing-sourced correction"):
        reconcile(previous, incoming)
    corrected, changes = reconcile(previous, incoming, correction=correction())
    assert changes["updated"] == ["corner"] and corrected != previous


def test_retiring_every_section_is_an_audited_reading_change():
    previous = ledger(section())
    with pytest.raises(ValueError, match="correction"):
        reconcile(previous, ledger(), retire=["corner"])
    retired, changes = reconcile(previous, ledger(), correction=correction(), retire=["corner"])
    assert retired["sections"] == [] and changes["retired"] == ["corner"]
    with pytest.raises(ValueError, match="previously recorded"):
        reconcile(previous, ledger(), correction=correction(), retire=["foreign"])


def test_frame_correction_must_explicitly_restate_every_retained_section():
    previous = ledger(section(), section("other"))
    incoming = ledger(section())
    incoming["frame"] = "corrected_datum"
    with pytest.raises(ValueError, match="every retained"):
        reconcile(previous, incoming, correction=correction())


def test_section_correction_archives_readings_and_stales_prior_checks(server):
    saved = (server.work / "sections.json").read_bytes()
    incoming = ledger(section())
    incoming["sections"][0]["tolerance"]["linear_mm"] = .02
    with pytest.raises(ValueError, match="correction"):
        server._call_ours("record_sections", {"ledger": incoming})
    assert (server.work / "sections.json").read_bytes() == saved
    server._section_checks = server._banked_section_checks = {"status": "consistent"}
    result = server._call_ours("record_sections", {"ledger": incoming, "correction": correction()})
    history = json.loads(Path(result["history_file"]).read_text())
    assert history["previous"]["sections"][0]["tolerance"]["linear_mm"] == .01
    assert history["current"]["sections"][0]["tolerance"]["linear_mm"] == .02
    assert history["correction"] == correction() and history["inputs"]
    assert server._section_checks is None and server._banked_section_checks is None
    assert server._completion_status()["entries"][0]["status"] == "stale"


def test_identical_reading_keeps_checks_and_input_changes_refuse_reuse(server):
    epoch = server._requirement_epoch
    result = server._call_ours("record_sections", {"ledger": ledger(section())})
    assert not result["changes"]["changed"] and server._requirement_epoch == epoch
    before = (server.work / "sections.json").read_bytes()
    Path(server.drawings[0]).write_bytes(b"changed drawing")
    with pytest.raises(ValueError, match="inputs changed"):
        server._call_ours("record_sections", {"ledger": ledger(section("new"))})
    assert (server.work / "sections.json").read_bytes() == before


@pytest.mark.parametrize("where", ["section", "correction"])
def test_undeclared_source_does_not_change_recorded_expectations(server, where):
    before = (server.work / "sections.json").read_bytes()
    incoming = ledger(section())
    fix = correction()
    if where == "section":
        incoming["sections"][0]["source"]["sheet"] = 2
    else:
        fix["source"]["sheet"] = "edit_instruction"
    with pytest.raises(ValueError, match="declared drawing"):
        server._call_ours("record_sections", {"ledger": incoming, "correction": fix})
    assert (server.work / "sections.json").read_bytes() == before


def test_live_correct_part_cannot_approve_sharp_saved_part(server):
    good, bad = native_part(), native_part(False)
    save_candidate(server, bad)
    session = SimpleNamespace(objects={"good": good}, current_shape=good)
    server._bd = SimpleNamespace(_resolve_session=lambda: SimpleNamespace(_session=session))
    assert server._call_ours("verify_sections", {"object_name": "good"})["status"] == "consistent"
    assert not server._write_verification_bar()["passed"]
    result = server._call_ours("verify_banked_sections", {})
    assert result["status"] == "contradicted"
    assert result["output_sha256"] == server._banked_sha256
    assert "Resolve contradicted or unknown located section details." in server._write_verification_bar()["reasons"]
    saved = json.loads(Path(result["evidence_file"]).read_text())
    assert saved["sections"][0]["observed_curves"]
    assert result["sections"][0]["observed_curves"] == saved["sections"][0]["observed_curves"]


def test_fresh_complete_saved_section_details_can_pass(server):
    save_candidate(server, native_part())
    result = server._call_ours("verify_banked_sections", {})
    assert result["status"] == "consistent", result
    assert result["sections"][0]["tangencies"][0]["status"] == "consistent"
    assert server._write_verification_bar()["passed"]
    Path(server.out).write_bytes(b"externally changed candidate")
    assert not server._write_verification_bar()["passed"]
    assert server._call_ours("verify_banked_sections", {})["status"] == "unknown"
    assert server._banked_section_checks is None


@pytest.mark.parametrize("saved_correct", [True, False])
def test_live_diagnostics_cannot_displace_saved_section_evidence(server, saved_correct):
    from cadai.v10.completion_evidence import validate_current
    save_candidate(server, native_part(saved_correct))
    session = SimpleNamespace(objects={}, current_shape=native_part(not saved_correct))
    server._bd = SimpleNamespace(_resolve_session=lambda: SimpleNamespace(_session=session))
    server._verify_sections(banked=True)
    before = server._write_verification_bar()
    assert before["passed"] is saved_correct
    original = (server.work / "section-checks.json").read_bytes()
    live = server._verify_sections()
    assert live["status"] == ("contradicted" if saved_correct else "consistent")
    assert (server.work / "section-checks.json").read_bytes() == original
    assert json.loads((server.work / "section-live-checks.json").read_text())["status"] == live["status"]
    assert server._write_verification_bar()["passed"] is saved_correct
    validate_current(server.work, before["completion_evidence"])


def test_saved_section_import_allocation_failure_propagates_to_worker_containment(server, monkeypatch):
    server._banked_section_checks = {"status": "consistent"}

    def allocation_failure():
        raise MemoryError("constructed saved STEP import allocation failure")

    monkeypatch.setattr(server, "_read_banked_shape", allocation_failure)
    with pytest.raises(MemoryError, match="allocation failure"):
        server._call_ours("verify_banked_sections", {})
    assert server._banked_section_checks is None


def test_banking_preserves_valid_floor_but_reports_missing_section_details(server, monkeypatch):
    bd = pytest.importorskip("build123d")
    server.mode = "edit"  # Isolate the shared bank wrapper from drawing census.
    sharp = native_part(False)

    def bank(**args):
        bd.export_step(sharp, args["filename"])
        return {"banked": True}

    monkeypatch.setattr(server, "_bd_tools", lambda: {"bank_candidate": SimpleNamespace(fn=bank)})
    result = server.call("bank_candidate", {"filename": server.out})
    assert result["banked"] is True
    assert result["section_witnesses"]["status"] == "contradicted"
    assert bd.import_step(server.out).is_valid
    assert json.loads((server.work / "bank-receipt.json").read_text())["sha256"] == server._banked_sha256
    assert not server._write_verification_bar()["passed"]


@pytest.mark.parametrize("damage", ["missing_primitive", "missing_join", "duplicate_section", "duplicate_edge",
    "unknown_primitive", "unknown_join", "unknown_section", "scope", "ledger", "epoch", "revision", "schema"])
def test_incomplete_unknown_or_stale_report_cannot_approve_saved_output(server, damage):
    save_candidate(server, native_part())
    server._call_ours("verify_banked_sections", {})
    assert server._write_verification_bar()["passed"]
    checks = copy.deepcopy(server._banked_section_checks)
    detail = checks["sections"][0]
    if damage == "missing_primitive":
        detail["primitives"].pop()
    elif damage == "missing_join":
        detail["tangencies"] = []
    elif damage == "duplicate_section":
        checks["sections"] *= 2
    elif damage == "duplicate_edge":
        detail["primitives"][1]["edge_index"] = detail["primitives"][0]["edge_index"]
    elif damage == "unknown_primitive":
        detail["primitives"][0]["status"] = "unknown"
    elif damage == "unknown_join":
        detail["tangencies"][0]["status"] = "unknown"
    elif damage == "unknown_section":
        detail["section_status"] = "unknown"
    elif damage == "scope":
        checks["scope"]["all_sections"] = False
    elif damage == "ledger":
        checks["ledger_sha256"] = "other reading"
    elif damage == "epoch":
        checks["session_epoch"] -= 1
    elif damage == "revision":
        checks["geometry_revision"] -= 1
    else:
        checks["schema_version"] = 0
    server._banked_section_checks = checks
    write_saved_checks(server)
    assert not server._write_verification_bar()["passed"]


def test_restart_restores_readings_but_never_old_section_checks(server):
    save_candidate(server, native_part())
    server._call_ours("verify_banked_sections", {})
    before = (server.work / "sections.json").read_bytes()
    restarted = harness_v10.Server(recover_session=True)
    assert restarted.sections == server.sections
    assert restarted._section_checks is None and restarted._banked_section_checks is None
    assert restarted._needs_recovery
    assert (server.work / "sections.json").read_bytes() == before


def test_reusing_existing_workdir_cannot_replace_expectations_without_correction(server):
    server._call_ours("record_sections", {"ledger": ledger(section("other"))})
    before = (server.work / "sections.json").read_bytes()
    fresh = harness_v10.Server()
    incoming = ledger(section())
    incoming["sections"][0]["tolerance"]["linear_mm"] = .02
    with pytest.raises(ValueError, match="correction"):
        fresh._call_ours("record_sections", {"ledger": incoming})
    assert (server.work / "sections.json").read_bytes() == before
    result = fresh._call_ours("record_sections", {"ledger": ledger(section())})
    assert result["recorded"] == 2 and not result["changes"]["changed"]


def test_edit_instruction_identity_is_required_and_changed_request_cannot_restore_readings(server, monkeypatch):
    source = server.work / "input.step"
    source.write_bytes(b"same declared original STEP")
    server.mode, server.input_step = "edit", str(source)
    server._progress_inputs = None
    incoming = ledger(section("edit_profile"))
    incoming["sections"][0]["source"]["sheet"] = "edit_instruction"
    monkeypatch.delenv("HARNESS_INSTRUCTION_SHA256", raising=False)
    with pytest.raises(ValueError, match="instruction identity"):
        server._call_ours("record_sections", {"ledger": incoming})
    first_identity = hashlib.sha256(b"Keep the R2 corner while widening the body").hexdigest()
    monkeypatch.setenv("HARNESS_INSTRUCTION_SHA256", first_identity)
    with pytest.raises(ValueError, match="inputs changed"):
        server._call_ours("record_sections", {"ledger": incoming})
    edit_work = server.work / "edit"
    edit_work.mkdir()
    monkeypatch.setenv("HARNESS_WORK", str(edit_work))
    monkeypatch.setenv("HARNESS_OUT", str(edit_work / "output.step"))
    monkeypatch.setenv("HARNESS_MODE", "edit")
    monkeypatch.setenv("HARNESS_INPUT_STEP", str(source))
    server = harness_v10.Server()
    server._call_ours("record_sections", {"ledger": incoming})
    saved = json.loads((server.work / "sections.json").read_text())
    assert saved["inputs"][-1] == {"kind": "edit_instruction", "sheet": None, "sha256": first_identity}
    monkeypatch.setenv("HARNESS_INSTRUCTION_SHA256", hashlib.sha256(b"Remove the corner round").hexdigest())
    assert "inputs changed" in server._restore_section_inventory()["error"]
    with pytest.raises(ValueError, match="inputs changed"):
        server._call_ours("record_sections", {"ledger": incoming})


def test_recovery_restores_section_readings_and_requires_new_checks(server):
    save_candidate(server, native_part())
    server._call_ours("verify_banked_sections", {})
    session = SimpleNamespace(objects={}, namespace={}, current_shape=None,
                              release_object_name=lambda name: None)
    server._bd = SimpleNamespace(_resolve_session=lambda: SimpleNamespace(_session=session))
    server._needs_recovery = True
    recovered = server._call_ours("recover_candidate", {})
    assert "error" not in recovered, recovered
    assert server._section_checks is None and server._banked_section_checks is None
    assert server.sections["sections"][0]["id"] == "corner"
    assert not server._write_verification_bar()["passed"]


@pytest.mark.parametrize("damage", ["drawing", "missing", "symlink", "record"])
def test_persisted_readings_or_input_changes_cannot_unlock_bar_or_recovery(server, damage):
    save_candidate(server, native_part())
    server._call_ours("verify_banked_sections", {})
    assert server._write_verification_bar()["passed"]
    path = server.work / "sections.json"
    if damage == "drawing":
        Path(server.drawings[0]).write_bytes(b"new drawing bytes")
    elif damage == "missing":
        path.unlink()
    elif damage == "symlink":
        path.rename(server.work / "other.json")
        path.symlink_to(server.work / "other.json")
    else:
        saved = json.loads(path.read_text())
        saved["ledger"]["sections"][0]["tolerance"]["linear_mm"] = .02
        path.write_text(json.dumps(saved))
    assert not server._write_verification_bar()["passed"]
    if damage != "record":
        assert "error" in server._restore_section_inventory()


def test_handle_persists_input_bound_readings_and_clears_stale_bar(server):
    incoming = ledger(section())
    incoming["sections"][0]["tolerance"]["linear_mm"] = .02
    server._save_verification_bar({"passed": True})
    result = server.handle({"method": "tools/call", "params": {"name": "record_sections",
                           "arguments": {"ledger": incoming, "correction": correction()}}})
    assert not result.get("isError"), result
    assert json.loads((server.work / "session-progress.json").read_text())["inputs"]
    assert not json.loads((server.work / "verification-bar.json").read_text())["passed"]


@pytest.mark.parametrize('rounded,status', [(True, 'consistent'), (False, 'contradicted')])
def test_changed_sections_check_saved_output_without_using_live_shape(server, rounded, status):
    save_candidate(server, native_part(rounded))
    # A different live representation must never approve the saved artifact.
    server._bd = SimpleNamespace(_resolve_session=lambda: SimpleNamespace(
        _session=SimpleNamespace(objects={}, current_shape=native_part(not rounded))))
    result = server._call_ours('record_sections', {'ledger': ledger(section('new-source'))})
    checks = result['banked_verification']
    assert checks['status'] == status
    assert checks['output_sha256'] == server._banked_sha256
    assert checks['scope']['all_sections'] is True
    assert [item['id'] for item in checks['sections']] == ['corner', 'new-source']
    assert server._banked_section_checks['sections'][0]['observed_curves']
    assert not server._write_verification_bar()['passed'], 'Changed readings require explicit reconciliation'
    server._record_requirements([requirement()])
    assert server._write_verification_bar()['passed'] is rounded


def test_repeating_section_readings_does_not_repeat_saved_native_checks(server, monkeypatch):
    save_candidate(server, native_part())
    verify = server._verify_sections
    calls = []
    def observed(*args, **kwargs):
        calls.append(kwargs)
        return verify(*args, **kwargs)
    monkeypatch.setattr(server, '_verify_sections', observed)
    first = server._call_ours('record_sections', {'ledger': ledger(section('added'))})
    assert first['banked_verification']['status'] == 'consistent'
    epoch = server._requirement_epoch
    second = server._call_ours('record_sections', {'ledger': ledger(section('added'))})
    assert not second['changes']['changed']
    assert 'banked_verification' not in second
    assert calls == [{'banked': True}]
    assert server._requirement_epoch == epoch
    assert not server._write_verification_bar()['passed']
    server._record_requirements([requirement()])
    assert server._write_verification_bar()['passed']


@pytest.mark.parametrize('damage', ['revision', 'failed_bank', 'output', 'receipt', 'linked_output'])
def test_changed_sections_cannot_approve_stale_or_damaged_bank(server, damage):
    save_candidate(server, native_part())
    if damage == 'revision':
        server._build_n += 1
    elif damage == 'failed_bank':
        server._banked_revision = None
    elif damage == 'output':
        Path(server.out).write_bytes(b'different output')
    elif damage == 'receipt':
        (server.work / 'bank-receipt.json').write_text('{}')
    else:
        output = Path(server.out)
        target = output.with_name('different.step')
        output.rename(target)
        output.symlink_to(target)
    result = server._call_ours('record_sections', {'ledger': ledger(section('added'))})
    assert result['banked_verification']['status'] in ('pending_bank', 'unknown')
    assert not server._write_verification_bar()['passed']
    assert server._banked_section_checks is None


def test_automatic_saved_section_allocation_failure_propagates(server, monkeypatch):
    save_candidate(server, native_part())
    def allocation_failure():
        raise MemoryError('constructed saved-check allocation failure')
    monkeypatch.setattr(server, '_read_banked_shape', allocation_failure)
    with pytest.raises(MemoryError, match='allocation failure'):
        server._call_ours('record_sections', {'ledger': ledger(section('added'))})
    assert server._banked_section_checks is None
