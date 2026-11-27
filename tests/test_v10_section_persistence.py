"""Recorded section obligations survive failed publication and process restart.

Synthetic inputs, analytic readings and reports exercise durability only. No CAD
worker, model, fixture or native geometry is constructed by these tests.
"""
import copy
import hashlib
import json
import math
import os
import sys
from pathlib import Path

import pytest

from cadai.v10.mcp_supervisor import atomic_json
from cadai.v10.section_witness import validate_ledger
from cadai.v10.session_state import input_fingerprints

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import harness_v10  # noqa: E402


def section(identity="known_round", offset=0):
    return {"id": identity, "source": {"sheet": 1, "view": "detail", "callout": "R2 tangent corner"},
            "plane": {"origin": [offset, 0, 0], "normal": [0, 0, 1], "x_direction": [1, 0, 0]},
            "tolerance": {"linear_mm": .01, "angular_deg": .1}, "topology_policy": "single_edge",
            "primitives": [
                {"id": "round", "kind": "arc", "center": [12, 10], "radius_mm": 2,
                 "start": [14, 10], "midpoint": [12 + math.sqrt(2), 10 + math.sqrt(2)],
                 "end": [12, 12], "sweep_deg": 90},
                {"id": "top", "kind": "line", "start": [-14, 12], "end": [12, 12]}],
            "tangencies": [{"id": "smooth_join", "first": "round", "second": "top", "point": [12, 12]}]}


def ledger(*sections):
    return {"schema_version": 1, "frame": "declared_part", "sections": list(sections)}


def ids(inventory):
    return {item["id"] for item in inventory["sections"]}


@pytest.fixture
def factory(monkeypatch, tmp_path):
    drawing, source = tmp_path / "drawing.png", tmp_path / "input.step"
    drawing.write_bytes(b"own synthetic drawing reading")
    source.write_bytes(b"own synthetic declared input, not native CAD")
    for key, value in {"HARNESS_WORK": str(tmp_path), "HARNESS_OUT": str(tmp_path / "output.step"),
                       "HARNESS_DRAWINGS": json.dumps([str(drawing)]), "HARNESS_MODE": "gen",
                       "HARNESS_INPUT_STEP": ""}.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("HARNESS_DIMS", raising=False)
    monkeypatch.delenv("HARNESS_INSTRUCTION_SHA256", raising=False)
    monkeypatch.setattr(harness_v10.Server, "_build_tools", lambda self: [])
    # This suite exercises publication with non-CAD bytes. Native saved-output
    # verification is covered by the constructed-part inventory tests.
    monkeypatch.setattr(harness_v10.Server, "_check_recorded_bank", lambda self, kind:
                        {"status": "unknown", "reason": "Synthetic publication control; no CAD worker"})

    def make(*, edit=False, recover=False):
        monkeypatch.setenv("HARNESS_MODE", "edit" if edit else "gen")
        monkeypatch.setenv("HARNESS_INPUT_STEP", str(source) if edit else "")
        if edit and not os.environ.get("HARNESS_INSTRUCTION_SHA256"):
            monkeypatch.setenv("HARNESS_INSTRUCTION_SHA256", hashlib.sha256(b"own edit instruction").hexdigest())
        result = harness_v10.Server(recover_session=recover)
        assert result._bd is None
        return result

    return make


def record(server, inventory=None, **extra):
    return server._record_sections({"ledger": ledger(section()) if inventory is None else inventory, **extra})


def assert_record_error(server, inventory=None):
    try:
        result = record(server, inventory)
    except (OSError, ValueError) as exc:
        assert str(exc)
    else:
        assert result.get("error"), result


def synthetic_checked_output(server):
    server._build_n = server._banked_revision = 3
    server._read_sheets = {1}
    Path(server.out).write_bytes(b"own synthetic checkpoint; not native CAD")
    server._banked_sha256 = hashlib.sha256(Path(server.out).read_bytes()).hexdigest()
    common = {"schema_version": 1, "geometry_revision": 3, "session_epoch": server._requirement_epoch,
              "output_sha256": server._banked_sha256, "frame": server.sections["frame"]}
    report = dict(common, ledger_sha256=server._section_ledger_hash(), scope={"all_sections": True},
        status="consistent", sections=[{"id": item["id"], "status": "consistent", "section_status": "resolved",
            "primitives": [{"id": primitive["id"], "status": "consistent", "edge_index": i}
                           for i, primitive in enumerate(item["primitives"])],
            "tangencies": [{"id": join["id"], "status": "consistent"} for join in item["tangencies"]]}
            for item in server.sections["sections"]])
    server._banked_section_checks = copy.deepcopy(report)
    atomic_json(server.work / "section-checks.json", report)
    atomic_json(server.work / "bank-receipt.json", {"output_path": str(Path(server.out).resolve()),
                                                   "sha256": server._banked_sha256})
    completion = server._record_requirements([{
        "id": "details", "source": {"sheet": 1, "view": "detail"},
        "requirement": "Retain all recorded detail profiles", "status": "checked",
        "evidence": "Synthetic complete report for the persistence contract only",
        "checks": [{"kind": "section", "id": section["id"]} for section in server.sections["sections"]]}])
    assert completion["status"] == "reported_checked"
    assert server._write_verification_bar()["passed"]


def test_committed_section_state_binds_every_reading_to_declared_inputs(factory):
    server = factory(edit=True)
    inventory = ledger(section())
    inventory["sections"][0]["source"]["sheet"] = "edit_instruction"
    assert record(server, inventory)["recorded"] == 1
    saved = json.loads((server.work / "sections.json").read_text())
    state = json.loads((server.work / "sections-state.json").read_text())
    assert state["committed"] is True
    assert all(state[key] == saved[key] for key in ("schema_version", "inputs", "ledger"))
    assert state["inputs"] == input_fingerprints(server.drawings, server.input_step)
    assert state["ledger"] == validate_ledger(inventory)


def test_fresh_process_partial_update_retains_all_old_detail_profiles(factory):
    first = factory()
    record(first)
    resumed = factory()
    result = record(resumed, ledger(section("new_detail", 10)))
    assert result["recorded"] == 2
    assert ids(resumed.sections) == {"known_round", "new_detail"}
    state = json.loads((first.work / "sections-state.json").read_text())
    assert state["committed"] is True and state["ledger"] == resumed.sections


@pytest.mark.parametrize("previous", [False, True])
@pytest.mark.parametrize("restart", [False, True])
@pytest.mark.parametrize("phase", ["history", "inventory", "commit"])
def test_partial_retry_retains_pending_profiles_after_publication_failure(factory, monkeypatch, previous, restart, phase):
    first = factory()
    if previous:
        record(first)
        synthetic_checked_output(first)
    else:
        Path(first.out).write_bytes(b"own synthetic checkpoint before section readings")
    checkpoint = Path(first.out).read_bytes()
    path = first.work / "sections.json"
    prior = path.read_bytes() if path.exists() else None

    def fault(target, payload):
        target = Path(target)
        if (phase == "history" and target.parent.name == "section-history"
                or phase == "inventory" and target == path
                or phase == "commit" and target == first.work / "sections-state.json"
                and payload.get("committed") is True):
            raise OSError("constructed section publication failure")
        return atomic_json(target, payload)

    with monkeypatch.context() as failure:
        failure.setattr("cadai.v10.mcp_supervisor.atomic_json", fault)
        with pytest.raises(OSError, match="section publication failure"):
            record(first, ledger(section("pending_junction", 20)))
    pending = json.loads((first.work / "sections-state.json").read_text())
    assert pending["committed"] is False
    assert ids(pending["ledger"]) == ({"known_round", "pending_junction"} if previous else {"pending_junction"})
    if phase in ("history", "inventory"):
        assert (path.read_bytes() if path.exists() else None) == prior
    assert first._write_verification_bar()["passed"] is False
    resumed = factory() if restart else first
    retried = record(resumed, ledger(section("known_round" if previous else "unrelated_profile", 0)))
    assert retried["recorded"] == 2
    assert ids(resumed.sections) == {"pending_junction", "known_round" if previous else "unrelated_profile"}
    committed = json.loads((first.work / "sections-state.json").read_text())
    saved = json.loads(path.read_text())
    assert committed["committed"] is True
    assert all(committed[key] == saved[key] for key in ("schema_version", "inputs", "ledger"))
    assert ids(saved["ledger"]) == ids(resumed.sections)
    assert resumed._banked_section_checks is None
    assert Path(first.out).read_bytes() == checkpoint


@pytest.mark.parametrize("previous", [False, True])
def test_recovery_restores_pending_sections_without_approving_or_loading_cad(factory, monkeypatch, previous):
    first = factory()
    if previous:
        record(first)
        synthetic_checked_output(first)

    def fault(target, payload):
        if Path(target) == first.work / "sections.json":
            raise OSError("constructed section publication failure")
        return atomic_json(target, payload)

    with monkeypatch.context() as failure:
        failure.setattr("cadai.v10.mcp_supervisor.atomic_json", fault)
        with pytest.raises(OSError):
            record(first, ledger(section("pending_junction", 20)))
    state = (first.work / "sections-state.json").read_bytes()
    resumed = factory(recover=True)
    expected = {"known_round", "pending_junction"} if previous else {"pending_junction"}
    assert ids(resumed.sections) == expected
    restored = resumed._restore_section_inventory()
    assert restored["restored"] is True and restored["publication_pending"] is True
    assert resumed._banked_section_checks is None and resumed._section_checks is None
    assert resumed._write_verification_bar()["passed"] is False
    assert resumed._verify_sections(banked=True)["status"] == "unknown"
    assert resumed._bd is None
    assert (first.work / "sections-state.json").read_bytes() == state
    record(resumed, ledger(section("unrelated_profile", 30)))
    assert ids(resumed.sections) == expected | {"unrelated_profile"}
    assert json.loads((first.work / "sections-state.json").read_text())["committed"] is True
    assert resumed._bd is None


@pytest.mark.parametrize("damage", ["inventory", "state", "both"])
def test_missing_committed_records_cannot_make_history_disappear_on_restart(factory, damage):
    first = factory()
    record(first)
    synthetic_checked_output(first)
    checkpoint = Path(first.out).read_bytes()
    history = {path.name: path.read_bytes() for path in (first.work / "section-history").iterdir()}
    for name in (["sections.json"] if damage == "inventory" else
                 ["sections-state.json"] if damage == "state" else ["sections.json", "sections-state.json"]):
        (first.work / name).unlink()
    resumed = factory()
    assert resumed._restore_section_inventory().get("error")
    assert_record_error(resumed, ledger(section("replacement", 30)))
    assert resumed._write_verification_bar()["passed"] is False
    assert {path.name: path.read_bytes() for path in (first.work / "section-history").iterdir()} == history
    assert Path(first.out).read_bytes() == checkpoint


def test_lone_section_history_cannot_be_treated_as_a_new_empty_run(factory):
    first = factory()
    history = first.work / "section-history"
    history.mkdir()
    atomic_json(history / "pending.json", {"previous": None, "current": validate_ledger(ledger(section()))})
    resumed = factory()
    assert resumed._restore_section_inventory().get("error")
    assert_record_error(resumed, ledger(section("unrelated", 10)))
    assert not (first.work / "sections.json").exists()


@pytest.mark.parametrize("damage", ["missing_event", "missing_directory", "malformed_event",
                                    "changed_event", "symlink_directory"])
def test_missing_or_changed_committed_history_cannot_approve_or_replace_readings(factory, damage):
    first = factory()
    record(first)
    synthetic_checked_output(first)
    checkpoint = Path(first.out).read_bytes()
    inventory = (first.work / "sections.json").read_bytes()
    state = (first.work / "sections-state.json").read_bytes()
    history = first.work / "section-history"
    event = next(history.iterdir())
    if damage == "missing_event":
        event.unlink()
    elif damage == "missing_directory":
        event.unlink()
        history.rmdir()
    elif damage == "malformed_event":
        event.write_text("{")
    elif damage == "changed_event":
        saved = json.loads(event.read_text())
        saved["correction"] = {"reason": "Different recorded source reason",
            "source": {"sheet": 1, "view": "detail", "callout": "Changed leader"}}
        event.write_text(json.dumps(saved))
    else:
        target = first.work / "other-section-history"
        history.rename(target)
        history.symlink_to(target, target_is_directory=True)
    resumed = factory()
    assert resumed._restore_section_inventory().get("error")
    assert_record_error(resumed, ledger(section("unrelated", 10)))
    assert first._write_verification_bar()["passed"] is False
    assert (first.work / "sections.json").read_bytes() == inventory
    assert (first.work / "sections-state.json").read_bytes() == state
    assert Path(first.out).read_bytes() == checkpoint


@pytest.mark.parametrize("change", ["update", "retire"])
@pytest.mark.parametrize("phase", ["history", "inventory"])
def test_partial_retry_preserves_original_correction_history(factory, monkeypatch, change, phase):
    first = factory()
    record(first)
    previous = copy.deepcopy(first.sections)
    correction = {"reason": "The section leader refers to the adjacent junction",
                  "source": {"sheet": 1, "view": "detail", "callout": "Junction leader"}}
    if change == "update":
        incoming, retire = ledger(section("known_round", 20)), []
    else:
        incoming, retire = ledger(section("adjacent_junction", 20)), ["known_round"]

    def fault(target, payload):
        target = Path(target)
        if (phase == "history" and target.parent.name == "section-history"
                or phase == "inventory" and target == first.work / "sections.json"):
            raise OSError("constructed corrected section publication failure")
        return atomic_json(target, payload)

    with monkeypatch.context() as failure:
        failure.setattr("cadai.v10.mcp_supervisor.atomic_json", fault)
        with pytest.raises(OSError, match="corrected section publication failure"):
            record(first, incoming, correction=correction, retire=retire)
    pending = json.loads((first.work / "sections-state.json").read_text())
    expected = validate_ledger(incoming)
    assert pending["ledger"] == expected and pending["committed"] is False
    resumed = factory()
    record(resumed, ledger(section("unrelated_profile", 30)))
    corrected = next(item for item in resumed.sections["sections"]
                     if item["id"] == ("known_round" if change == "update" else "adjacent_junction"))
    assert corrected == expected["sections"][0]
    if change == "retire":
        assert "known_round" not in ids(resumed.sections)
    events = [json.loads(path.read_text()) for path in (first.work / "section-history").iterdir()]
    original = [event for event in events if event.get("correction") == correction]
    assert len(original) == 1
    assert original[0]["previous"] == previous and original[0]["current"] == expected
    assert original[0]["changes"]["retired"] == retire
    assert original[0]["inputs"] == input_fingerprints(first.drawings, first.input_step)


@pytest.mark.parametrize("changed", ["drawing", "step", "instruction"])
def test_pending_readings_remain_bound_to_original_declared_inputs(factory, monkeypatch, changed):
    first = factory(edit=True)
    initial = ledger(section())
    initial["sections"][0]["source"]["sheet"] = "edit_instruction"
    record(first, initial)

    def fault(target, payload):
        if Path(target) == first.work / "sections.json":
            raise OSError("constructed section publication failure")
        return atomic_json(target, payload)

    with monkeypatch.context() as failure:
        failure.setattr("cadai.v10.mcp_supervisor.atomic_json", fault)
        with pytest.raises(OSError):
            record(first, ledger(section("pending_round", 10)))
    pending = (first.work / "sections-state.json").read_bytes()
    if changed == "drawing":
        Path(first.drawings[0]).write_bytes(b"different synthetic drawing")
    elif changed == "step":
        Path(first.input_step).write_bytes(b"different synthetic source")
    else:
        monkeypatch.setenv("HARNESS_INSTRUCTION_SHA256", hashlib.sha256(b"different requested edit").hexdigest())
    resumed = factory(edit=True)
    assert resumed._restore_section_inventory().get("error")
    assert_record_error(resumed, initial)
    assert (first.work / "sections-state.json").read_bytes() == pending


@pytest.mark.parametrize("damage", ["malformed", "wrong_commit_type", "changed_ledger", "symlink"])
def test_damaged_section_state_cannot_approve_or_replace_recorded_details(factory, damage):
    first = factory()
    record(first)
    synthetic_checked_output(first)
    path = first.work / "sections-state.json"
    if damage == "malformed":
        path.write_text("{")
    elif damage == "symlink":
        target = first.work / "other-sections-state.json"
        target.write_bytes(path.read_bytes())
        path.unlink()
        path.symlink_to(target)
    else:
        data = json.loads(path.read_text())
        if damage == "wrong_commit_type":
            data["committed"] = "true"
        else:
            data["ledger"]["sections"] = []
        path.write_text(json.dumps(data))
    resumed = factory()
    assert resumed._restore_section_inventory().get("error")
    assert_record_error(resumed, ledger(section("unrelated", 10)))
    assert first._write_verification_bar()["passed"] is False


@pytest.mark.parametrize("restart", [False, True])
@pytest.mark.parametrize("previous", [False, True])
def test_pending_state_write_failure_is_terminal_and_retains_attempted_sections(factory, monkeypatch, restart, previous):
    from cadai.v10 import infrastructure_failure
    first = factory()
    if previous:
        record(first)
        synthetic_checked_output(first)
    else:
        Path(first.out).write_bytes(b"own synthetic checkpoint before first section reading")
    checkpoint = Path(first.out).read_bytes()
    inventory, state = first.work / "sections.json", first.work / "sections-state.json"
    prior_inventory = inventory.read_bytes() if inventory.exists() else None
    prior_state = state.read_bytes() if state.exists() else None

    def fault(target, payload):
        if Path(target) == first.work / "sections-state.json" and payload.get("committed") is False:
            raise OSError("constructed pending section state failure")
        return atomic_json(target, payload)

    with monkeypatch.context() as failure:
        failure.setattr("cadai.v10.mcp_supervisor.atomic_json", fault)
        report = record(first, ledger(section("attempted_junction", 20)))
    assert report["terminal_infrastructure_failure"] is True and report["error"]
    marker = json.loads((first.work / "infrastructure-failure.json").read_text())
    assert marker["operation"] == "section_inventory" and marker["terminal"] is True
    expected = {"known_round", "attempted_junction"} if previous else {"attempted_junction"}
    assert ids(marker["details"]["sections"]["ledger"]) == expected
    assert marker["details"]["sections"]["inputs"] == input_fingerprints(first.drawings, first.input_step)
    assert infrastructure_failure.reason(first.work).startswith("section_inventory:")
    resumed = factory() if restart else first
    assert_record_error(resumed)
    assert resumed._write_verification_bar()["passed"] is False
    assert (inventory.read_bytes() if inventory.exists() else None) == prior_inventory
    assert (state.read_bytes() if state.exists() else None) == prior_state
    assert Path(first.out).read_bytes() == checkpoint


@pytest.mark.parametrize("previous", [False, True])
def test_pending_state_and_terminal_marker_failure_exit_73(factory, monkeypatch, previous):
    first = factory()
    if previous:
        record(first)
        synthetic_checked_output(first)
    else:
        Path(first.out).write_bytes(b"own synthetic checkpoint before first section reading")
    checkpoint = Path(first.out).read_bytes()
    inventory, state = first.work / "sections.json", first.work / "sections-state.json"
    prior_inventory = inventory.read_bytes() if inventory.exists() else None
    prior_state = state.read_bytes() if state.exists() else None

    def fault(target, payload):
        if (Path(target) == first.work / "sections-state.json" and payload.get("committed") is False
                or Path(target) == first.work / "infrastructure-failure.json"):
            raise OSError("constructed section persistence failure")
        return atomic_json(target, payload)

    with monkeypatch.context() as failure:
        failure.setattr("cadai.v10.mcp_supervisor.atomic_json", fault)
        failure.setattr("cadai.v10.infrastructure_failure.atomic_json", fault)
        with pytest.raises(SystemExit) as error:
            record(first, ledger(section("attempted_junction", 20)))
    assert error.value.code == 73
    assert (inventory.read_bytes() if inventory.exists() else None) == prior_inventory
    assert (state.read_bytes() if state.exists() else None) == prior_state
    assert Path(first.out).read_bytes() == checkpoint


def test_variable_ledger_copies_full_precision_and_keeps_source_obligations(factory):
    from types import SimpleNamespace
    server = factory()
    incoming = ledger(section())
    server._bd = SimpleNamespace(_resolve_session=lambda: SimpleNamespace(
        _session=SimpleNamespace(namespace={"source_reading": incoming})))
    assert server._record_sections({"ledger_variable": "source_reading"})["recorded"] == 1
    expected = copy.deepcopy(server.sections)
    incoming["sections"][0]["primitives"][0]["midpoint"][0] = 99
    assert server.sections == expected
    with pytest.raises(ValueError, match="exactly one"):
        server._record_sections({"ledger": incoming, "ledger_variable": "source_reading"})
    with pytest.raises(ValueError, match="plain variable"):
        server._record_sections({"ledger_variable": "source_reading.clear()"})
    with pytest.raises(ValueError, match="existing source-reading"):
        server._record_sections({"ledger_variable": "missing"})
    incoming["sections"] = copy.deepcopy(expected["sections"])
    incoming["sections"][0]["source"]["sheet"] = 2
    with pytest.raises(ValueError, match="declared drawing"):
        server._record_sections({"ledger_variable": "source_reading"})
