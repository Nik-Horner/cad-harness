"""Known callouts remain completion obligations across publication and restarts.

These use real inventory/receipt flows with synthetic saved section evidence.
They establish persistence and stop behavior, not CAD or callout interpretation.
"""
import copy
import json
import sys
from pathlib import Path

import pytest

from cadai.v10 import mcp_supervisor
from cadai.v10.dimension_coverage import reading_id
from cadai.v10.session_state import save_progress

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import harness_v10  # noqa: E402
from completion_report import synthetic_requirement_evidence  # noqa: E402
from verification_loop_v10 import verification_feedback  # noqa: E402


def reading(identity="round", value=2):
    row = {"v": value, "labels": "authored corner radius",
           "source": {"sheet": 1, "view": "detail", "callout": "R2 tangent corner"},
           "measurement": {"unit": "mm", "tolerance": .01,
               "expression": {"kind": "section", "id": "requirement-round", "primitive_id": "round", "metric": "radius"}}}
    if identity is not None:
        row["id"] = identity
    return row


def correction():
    return {"reason": "Re-read the independently authored detail",
            "source": reading()["source"]}


def requirement(*, status="checked", identities=None, corrected=None, identity="detail"):
    row = {"id": identity, "source": {"sheet": 1, "view": "detail"},
           "requirement": "Preserve the authored tangent corner", "status": status,
           "checks": [{"kind": "section", "id": "requirement-round"}],
           "evidence": "Synthetic current saved section evidence" if status == "checked" else ""}
    if identities is not None:
        row["dimension_ids"] = identities
    if corrected is not None:
        row["correction"] = corrected
    return row


@pytest.fixture
def factory(monkeypatch, tmp_path):
    drawing = tmp_path / "drawing.png"
    drawing.write_bytes(b"independently authored callout identity")
    for key, value in {"HARNESS_WORK": str(tmp_path), "HARNESS_OUT": str(tmp_path / "out.step"),
                       "HARNESS_DRAWINGS": json.dumps([str(drawing)]), "HARNESS_MODE": "gen",
                       "HARNESS_INPUT_STEP": "", "HARNESS_INSTRUCTION_SHA256": ""}.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("HARNESS_DIMS", raising=False)
    monkeypatch.setattr(harness_v10.Server, "_build_tools", lambda self: [])
    return harness_v10.Server


def check(server, identities=None):
    server._read_sheets = {1}
    synthetic_requirement_evidence(server)
    completion = server._record_requirements([requirement(identities=identities)])
    return completion, server._write_verification_bar()


def record(server, rows, **kwargs):
    return server._call_ours("record_dimensions", {"dims": rows, **kwargs})


def test_unassigned_callout_blocks_even_with_current_checked_geometry(factory):
    server = factory()
    report = record(server, [reading()])
    assert "error" not in report and report["dimension_coverage"]["unresolved"] == ["round"]
    completion, bar = check(server)
    assert completion["entries"][0]["status"] == "checked"
    assert completion["status"] == "unresolved" and completion["unresolved"] == ["dimension:round"]
    assert not bar["passed"] and any("known dimension" in reason for reason in bar["reasons"])
    assert verification_feedback(server.work, Path(server.out)) is not None
    issues = server._verification_issues({"limit": 32})["issues"]
    assert len(issues) == 1 and issues[0]["kind"] == "dimension"
    assert issues[0]["identifiers"]["dimension_id"] == "round" and not issues[0]["observations"]


def test_mapping_change_requires_unresolved_correction_and_current_saved_checks(factory):
    server = factory()
    record(server, [reading()])
    check(server)
    assert "correction" in server._record_requirements([requirement(identities=["round"])])["error"]
    assert "unresolved first" in server._record_requirements([
        requirement(identities=["round"], corrected="Assign the known radius to its corner requirement")])["error"]
    result = server._record_requirements([requirement(status="pending", identities=["round"],
        corrected="Assign the known radius to its corner requirement")])
    assert result["status"] == "unresolved"
    completion, bar = check(server)
    assert completion["entries"][0]["dimension_ids"] == ["round"]
    assert completion["dimension_coverage"]["status"] == "consistent" and bar["passed"]
    assert verification_feedback(server.work, Path(server.out)) is None


def test_later_unassigned_reading_stays_unknown_after_rechecking_the_existing_owner(factory):
    server = factory()
    record(server, [reading()])
    assert check(server, ["round"])[1]["passed"]
    result = record(server, [reading("other-corner", 4)])
    assert "error" not in result and result["recorded"] == 2
    assert server._completion_status()["entries"][0]["status"] == "stale"
    completion, bar = check(server)
    assert completion["entries"][0]["status"] == "checked"
    assert completion["dimension_coverage"]["unresolved"] == ["other-corner"] and not bar["passed"]


def test_identical_readings_do_not_stale_a_positive_bar(factory):
    server = factory()
    record(server, [reading()])
    assert check(server, ["round"])[1]["passed"]
    epoch = server._requirement_epoch
    result = record(server, [reading()])
    assert not result["changes"]["changed"] and server._requirement_epoch == epoch
    assert result["dimension_coverage"]["status"] == "consistent"
    assert verification_feedback(server.work, Path(server.out)) is None


def test_every_linked_owner_must_have_current_checks(factory):
    server = factory()
    record(server, [reading()])
    assert check(server, ["round"])[1]["passed"]
    server._record_requirements([requirement(identity="second-owner", status="pending", identities=["round"])])
    completion = server._completion_status()
    row = completion["dimension_coverage"]["readings"][0]
    assert row["linked_requirements"] == ["detail", "second-owner"]
    assert row["status"] == "unknown" and "second-owner" in row["reason"]
    assert not server._write_verification_bar()["passed"]


@pytest.mark.parametrize("recover", [False, True])
def test_restart_retains_all_known_readings_and_requires_fresh_owner_checks(factory, recover):
    server = factory()
    record(server, [reading()])
    assert check(server, ["round"])[1]["passed"]
    save_progress(server.work, server._progress_inputs, server.dims, server._read_sheets)
    restarted = factory(recover_session=recover)
    assert restarted.dims == server.dims
    assert not restarted._write_verification_bar()["passed"]
    assert check(restarted)[1]["passed"]


@pytest.mark.parametrize("name", ["dimensions.json", "dimensions-state.json", "dimension-history", "dims.json"])
@pytest.mark.parametrize("damage", ["lost", "changed", "symlink"])
def test_lost_or_changed_dimension_evidence_cannot_approve_the_same_output(factory, name, damage):
    server = factory()
    record(server, [reading()])
    assert check(server, ["round"])[1]["passed"]
    path = server.work / name
    if path.is_dir():
        path = next(path.iterdir())
    original = path.read_bytes()
    if damage == "lost":
        path.unlink()
    elif damage == "changed":
        path.write_bytes(b"{}")
    else:
        target = server.work / "external-copy.json"
        target.write_bytes(original)
        path.unlink()
        path.symlink_to(target)
    assert verification_feedback(server.work, Path(server.out)) is not None
    assert not server._write_verification_bar()["passed"]
    assert server._completion_status()["dimension_coverage"]["status"] == "unknown"


def test_malformed_transcription_mirror_can_be_restored_from_owned_history(factory):
    server = factory()
    record(server, [reading()])
    assert check(server, ["round"])[1]["passed"]
    (server.work / "dims.json").write_text("{")
    assert not server._write_verification_bar()["passed"]
    restored = record(server, [])
    assert "error" not in restored and server.dims[0]["id"] == "round"
    assert not server._write_verification_bar()["passed"]
    assert check(server)[1]["passed"]


@pytest.mark.parametrize("phase", ["history", "inventory", "commit", "mirror", "bar"])
@pytest.mark.parametrize("fresh", [False, True])
def test_interrupted_updates_preserve_new_callouts_through_partial_retry(factory, monkeypatch, phase, fresh):
    server = factory()
    record(server, [reading()])
    assert check(server, ["round"])[1]["passed"]
    original = mcp_supervisor.atomic_json

    def fail(path, payload):
        path = Path(path)
        if (phase == "history" and path.parent == server.work / "dimension-history"
                or phase == "inventory" and path == server.work / "dimensions.json"
                or phase == "commit" and path == server.work / "dimensions-state.json" and payload.get("committed") is True
                or phase == "mirror" and path == server.work / "dims.json"
                or phase == "bar" and path == server.work / "verification-bar.json"):
            raise OSError("constructed dimension update failure: " + phase)
        return original(path, payload)

    with monkeypatch.context() as fault:
        fault.setattr(mcp_supervisor, "atomic_json", fail)
        attempted = record(server, [reading("unplaced-callout", 4)])
    assert "error" in attempted
    receipt = json.loads((server.work / "dimensions-state.json").read_text())
    assert {row["id"] for row in receipt["ledger"]["dimensions"]} == {"round", "unplaced-callout"}
    assert verification_feedback(server.work, Path(server.out)) is not None
    restarted = factory() if fresh else server
    assert {row["id"] for row in restarted.dims} == {"round", "unplaced-callout"}
    result = record(restarted, [reading("third-callout", 6)])
    assert "error" not in result
    assert {row["id"] for row in restarted.dims} == {"round", "unplaced-callout", "third-callout"}
    assert not restarted._write_verification_bar()["passed"]


def test_failed_pending_receipt_keeps_attempted_readings_in_terminal_evidence(factory, monkeypatch):
    server = factory()
    record(server, [reading()])
    assert check(server, ["round"])[1]["passed"]
    original = mcp_supervisor.atomic_json

    def fail(path, payload):
        if Path(path) == server.work / "dimensions-state.json" and payload.get("committed") is False:
            raise OSError("constructed pending receipt failure")
        return original(path, payload)

    with monkeypatch.context() as fault:
        fault.setattr(mcp_supervisor, "atomic_json", fail)
        attempted = record(server, [reading("unplaced-callout", 4)])
    assert attempted["terminal_infrastructure_failure"] is True
    failure = json.loads((server.work / "infrastructure-failure.json").read_text())
    assert failure["operation"] == "dimension_inventory"
    assert {row["id"] for row in failure["details"]["dimensions"]["ledger"]["dimensions"]} == {"round", "unplaced-callout"}
    assert verification_feedback(server.work, Path(server.out)) is not None
    assert not server._write_verification_bar()["passed"]
    with pytest.raises(ValueError, match="Terminal infrastructure"):
        factory()


@pytest.mark.parametrize("fault_phase", ["none", "mirror", "history"])
def test_lost_entire_owned_inventory_cannot_rebind_stale_progress_as_legacy(factory, monkeypatch, fault_phase):
    server = factory()
    record(server, [reading()])
    assert check(server, ["round"])[1]["passed"]
    save_progress(server.work, server._progress_inputs, server.dims, server._read_sheets)
    original = mcp_supervisor.atomic_json

    def fail(path, payload):
        path = Path(path)
        if (fault_phase == "mirror" and path == server.work / "dims.json"
                or fault_phase == "history" and path.parent == server.work / "dimension-history"):
            raise OSError("constructed update failure before inventory loss")
        return original(path, payload)

    with monkeypatch.context() as fault:
        fault.setattr(mcp_supervisor, "atomic_json", fail)
        response = record(server, [reading("new-known-reading", 4)])
    assert ("error" in response) == (fault_phase != "none")
    progress = json.loads((server.work / "session-progress.json").read_text())
    assert progress["dimension_inventory_recorded"] is True
    assert {row["id"] for row in progress["dimensions"]} == {"round", "new-known-reading"}
    for name in ("dimensions.json", "dimensions-state.json"):
        (server.work / name).unlink()
    history = server.work / "dimension-history"
    for path in history.iterdir():
        path.unlink()
    history.rmdir()
    assert "missing" in record(server, [])["error"]
    with pytest.raises(ValueError, match="Recorded dimension inventory is missing"):
        factory()
    assert verification_feedback(server.work, Path(server.out)) is not None


def test_generic_progress_save_cannot_clear_the_owned_dimension_marker(factory):
    server = factory()
    record(server, [reading()])
    save_progress(server.work, server._progress_inputs, server.dims, server._read_sheets)
    assert json.loads((server.work / "session-progress.json").read_text())["dimension_inventory_recorded"] is True


@pytest.mark.parametrize("marker", [1, "true", [], None])
def test_invalid_progress_inventory_marker_withholds_current_and_restored_coverage(factory, marker):
    server = factory()
    record(server, [reading()])
    assert check(server, ["round"])[1]["passed"]
    path = server.work / "session-progress.json"
    state = json.loads(path.read_text())
    state["dimension_inventory_recorded"] = marker
    path.write_text(json.dumps(state))
    assert server._completion_status()["dimension_coverage"]["status"] == "unknown"
    assert not server._write_verification_bar()["passed"]
    with pytest.raises(ValueError, match="invalid recorded dimension inventory marker"):
        factory()


@pytest.mark.parametrize("previous", [False, True])
def test_failed_attempted_progress_save_keeps_terminal_readings_and_rejects_old_bar(factory, monkeypatch, previous):
    server = factory()
    if previous:
        record(server, [reading()])
        assert check(server, ["round"])[1]["passed"]
    original = mcp_supervisor.atomic_json

    def fail(path, payload):
        if Path(path) == server.work / "session-progress.json":
            raise OSError("constructed progress storage failure")
        return original(path, payload)

    with monkeypatch.context() as fault:
        fault.setattr("cadai.v10.session_state.atomic_json", fail)
        response = record(server, [reading("new-known-reading", 4)])
    assert response["terminal_infrastructure_failure"] is True
    failure = json.loads((server.work / "infrastructure-failure.json").read_text())
    attempted = failure["details"]["dimensions"]["ledger"]["dimensions"]
    assert {row["id"] for row in attempted} == ({"round", "new-known-reading"} if previous else {"new-known-reading"})
    assert server._completion_status()["dimension_coverage"]["status"] == "unknown"
    assert verification_feedback(server.work, Path(server.out)) is not None
    with pytest.raises(ValueError, match="Terminal infrastructure"):
        factory()


def test_changed_declared_drawing_withholds_coverage_and_refuses_retranscription(factory):
    server = factory()
    record(server, [reading()])
    assert check(server, ["round"])[1]["passed"]
    Path(server.drawings[0]).write_bytes(b"changed authored source")
    assert server._completion_status()["dimension_coverage"]["status"] == "unknown"
    assert "changed" in record(server, [reading()])["error"]
    with pytest.raises(ValueError, match="inputs changed"):
        factory()


def test_anonymous_correction_retains_identity_context_and_history(factory):
    server = factory()
    old = reading(None)
    result = record(server, [old])
    identity = result["dimension_coverage"]["readings"][0]["id"]
    assert identity == reading_id(old)
    assert check(server, [identity])[1]["passed"]
    assert "correction" in record(server, [{"id": identity, "v": 3}])["error"]
    corrected = record(server, [{"id": identity, "v": 3}], correction=correction())
    assert "error" not in corrected
    assert server.dims == [{**old, "id": identity, "v": 3.0}]
    archive = json.loads(Path(corrected["history_file"]).read_text())
    assert archive["previous"]["dimensions"][0]["v"] == 2
    assert archive["current"]["dimensions"][0]["v"] == 3
    assert not server._write_verification_bar()["passed"]


def test_retirement_needs_source_and_cannot_leave_a_dangling_owner_binding(factory):
    server = factory()
    record(server, [reading()])
    assert check(server, ["round"])[1]["passed"]
    assert "correction" in record(server, [], retire=["round"])["error"]
    retired = record(server, [], correction=correction(), retire=["round"])
    assert "error" not in retired and server.dims == []
    assert "unrecorded reading" in retired["dimension_coverage"]["issue"]
    server._record_requirements([requirement(status="pending", identities=[],
        corrected="The sourced correction retires this geometric callout")])
    assert check(server)[1]["passed"]


def test_only_sourced_non_geometric_annotations_can_be_exempt(factory):
    server = factory()
    annotation = reading("revision", 3)
    annotation.update(disposition="annotation", labels="drawing revision number", reason="Document revision, not a geometric dimension")
    for missing in ("reason", "source"):
        invalid = copy.deepcopy(annotation)
        invalid.pop(missing)
        assert "error" in record(server, [invalid])
    invalid = copy.deepcopy(annotation)
    invalid["source"]["sheet"] = 2
    assert "declared drawing" in record(server, [invalid])["error"]
    assert "error" not in record(server, [annotation])
    completion, bar = check(server)
    assert completion["dimension_coverage"]["counts"]["annotation"] == 1 and bar["passed"]


def test_preloaded_known_readings_need_owned_publication_before_they_can_complete(factory):
    server = factory()
    server.dims = [reading()]
    completion, bar = check(server, ["round"])
    assert completion["dimension_coverage"]["status"] == "unknown" and not bar["passed"]
    assert "Bind preloaded" in record(server, [{**reading(), "v": 3}], correction=correction())["error"]
    assert "error" not in record(server, [])
    assert check(server)[1]["passed"]
