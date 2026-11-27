"""Durable known-callout obligations, without CAD or candidate arithmetic."""
import copy
import json
from pathlib import Path

import pytest

from cadai.v10 import dimension_inventory as inventory
from cadai.v10 import infrastructure_failure, reading_publication
from cadai.v10.dimension_coverage import reading_id
from cadai.v10.session_state import input_fingerprints


def row(identity="width", value=20, label="overall width"):
    result = {"v": value, "labels": label,
              "source": {"sheet": 1, "view": "front", "callout": label}}
    if identity is not None:
        result["id"] = identity
    return result


def correction(sheet=1):
    return {"reason": "Re-read the authored detail callout",
            "source": {"sheet": sheet, "view": "detail", "callout": "corrected width"}}


@pytest.fixture
def declared(tmp_path):
    drawing, step = tmp_path / "drawing.png", tmp_path / "input.step"
    drawing.write_bytes(b"independently authored drawing identity")
    step.write_bytes(b"independently authored edit input identity")
    return input_fingerprints([drawing], step, instruction_sha256="a" * 64)


def event(inputs, previous, incoming, *, sourced=None, retire=()):
    rows, changes = inventory.reconcile(previous, incoming, correction=sourced, retire=retire)
    record = {"inputs": inputs,
              "previous": None if previous is None else {"dimensions": previous},
              "current": {"dimensions": rows}, "changes": changes, "correction": sourced}
    return rows, record


def initial(tmp_path, declared):
    rows, record = event(declared, None, [row()])
    inventory.publish(tmp_path, declared, rows, record)
    return rows


def fault_publication(monkeypatch, work, phase):
    from cadai.v10 import mcp_supervisor
    original = mcp_supervisor.atomic_json
    mkdir = Path.mkdir

    def fail(path, payload):
        path = Path(path)
        if (phase == "inventory" and path == work / "dimensions.json"
                or phase == "history" and path.parent == work / "dimension-history"
                or phase == "receipt" and path == work / "dimensions-state.json"
                and payload.get("committed") is False
                or phase == "commit" and path == work / "dimensions-state.json"
                and payload.get("committed") is True):
            raise OSError("constructed dimension publication failure: " + phase)
        return original(path, payload)

    def fail_mkdir(path, *args, **kwargs):
        if phase == "history_mkdir" and path == work / "dimension-history":
            raise OSError("constructed dimension history directory failure")
        return mkdir(path, *args, **kwargs)

    monkeypatch.setattr(mcp_supervisor, "atomic_json", fail)
    monkeypatch.setattr(Path, "mkdir", fail_mkdir)


def test_partial_readings_retain_omissions_and_distinct_equal_values():
    previous = [row(), row("wall", 20, "wall length")]
    before = copy.deepcopy(previous)
    merged, changes = inventory.reconcile(previous, [row("depth", 8, "blind depth")])
    assert [reading_id(item) for item in merged] == ["width", "wall", "depth"]
    assert changes == {"changed": True, "added": ["depth"], "updated": [], "retired": []}
    assert previous == before


@pytest.mark.parametrize("change", ["value", "source", "context", "disposition"])
def test_every_changed_reading_needs_a_sourced_correction(change):
    previous, incoming = [row()], row()
    if change == "value":
        incoming["v"] = 21
    elif change == "source":
        incoming["source"]["view"] = "section"
    elif change == "context":
        incoming["datum"] = "inner wall"
    else:
        incoming.update(disposition="annotation", reason="drawing revision number")
    with pytest.raises(ValueError, match="correction"):
        inventory.reconcile(previous, [incoming])
    merged, changes = inventory.reconcile(previous, [incoming], correction=correction())
    assert merged[0] == {**incoming, "v": float(incoming["v"])}
    assert changes["updated"] == ["width"]


def test_returned_anonymous_identity_can_be_corrected_and_remains_stable():
    old = row(None)
    identity = reading_id(old)
    incoming = {**row(None, 21), "id": identity}
    merged, changes = inventory.reconcile([old], [incoming], correction=correction())
    assert merged == [{**incoming, "v": 21.0}]
    assert reading_id(merged[0]) == identity
    assert changes["updated"] == [identity]
    with pytest.raises(ValueError, match="correction"):
        inventory.reconcile([old], [incoming])


@pytest.mark.parametrize("anonymous", [False, True])
def test_partial_id_correction_retains_source_labels_quantity_and_context(anonymous):
    previous = row(None if anonymous else "width")
    previous.update(quantity=4, context={"datum": "front", "notes": ["author reading"]})
    identity = reading_id(previous)
    incoming = {"id": identity, "v": 21}
    before = copy.deepcopy(previous)
    with pytest.raises(ValueError, match="correction"):
        inventory.reconcile([previous], [incoming])
    merged, changes = inventory.reconcile([previous], [incoming], correction=correction())
    assert merged == [{**previous, "id": identity, "v": 21.0}]
    assert merged[0]["context"] == previous["context"]
    assert changes["updated"] == [identity]
    assert previous == before and incoming == {"id": identity, "v": 21}


@pytest.mark.parametrize("anonymous", [False, True])
def test_partial_identical_refinement_keeps_all_metadata_without_correction(anonymous):
    previous = row(None if anonymous else "width")
    previous.update(quantity=4, context={"datum": "front"})
    merged, changes = inventory.reconcile([previous], [{"id": reading_id(previous), "v": 20}])
    assert merged == [{**previous, "v": 20.0}]
    assert ("id" in merged[0]) is (not anonymous)
    assert changes == {"changed": False, "added": [], "updated": [], "retired": []}


def test_partial_quantity_correction_retains_the_other_readings():
    old = {**row("mounting-holes", 8, "mounting hole diameter"), "quantity": 4}
    other = row("wall", 2, "floor thickness")
    incoming = {"id": "mounting-holes", "v": 8, "quantity": 6}
    with pytest.raises(ValueError, match="correction"):
        inventory.reconcile([old, other], [incoming])
    merged, changes = inventory.reconcile([old, other], [incoming], correction=correction())
    assert merged == [{**old, "v": 8.0, "quantity": 6}, {**other, "v": 2.0}]
    assert changes == {"changed": True, "added": [], "updated": ["mounting-holes"], "retired": []}


@pytest.mark.parametrize("anonymous", [False, True])
def test_partial_correction_is_published_and_replays_the_full_merged_reading(tmp_path, declared, anonymous):
    old = {**row(None if anonymous else "width"), "quantity": 4, "datum": "front"}
    previous, first = event(declared, None, [old])
    inventory.publish(tmp_path, declared, previous, first)
    rows, record = event(declared, previous, [{"id": reading_id(old), "v": 21}], sourced=correction())
    assert record["current"]["dimensions"] == [{**old, "id": reading_id(old), "v": 21.0}]
    inventory.publish(tmp_path, declared, rows, record)
    assert inventory.read(tmp_path, declared)["ledger"]["dimensions"] == rows


@pytest.mark.parametrize("omitted", ["labels", "source", "quantity", "context", "disposition", "reason"])
def test_history_cannot_drop_metadata_inherited_by_a_partial_correction(declared, omitted):
    old = {**row("revision", 2, "drawing revision"), "quantity": 1,
           "context": {"datum": "front"}, "disposition": "annotation", "reason": "drawing revision"}
    _, record = event(declared, [old], [{"id": "revision", "v": 3}], sourced=correction())
    record["current"]["dimensions"][0].pop(omitted)
    with pytest.raises(ValueError):
        inventory.validate_history(record, declared)


def test_partial_value_refinement_preserves_existing_annotation_state():
    previous = {**row("revision", 2, "drawing revision"), "disposition": "annotation",
                "reason": "Revision number does not describe geometric size"}
    merged, changes = inventory.reconcile([previous], [{"id": "revision", "v": 3}],
                                         correction=correction())
    assert merged == [{**previous, "v": 3.0}]
    assert changes["updated"] == ["revision"]
    with pytest.raises(ValueError, match="correction"):
        inventory.reconcile([previous], [{"id": "revision", "v": 3}])


def test_annotation_transition_is_explicit_and_validates_its_source_and_reason(declared):
    previous = [row()]
    # A reason alone does not reclassify a geometric reading.
    reason = {"id": "width", "v": 20, "reason": "author context note"}
    retained, _ = inventory.reconcile(previous, [reason], correction=correction())
    assert retained[0].get("disposition", "geometric") == "geometric"
    for incomplete in ({"id": "width", "v": 20, "disposition": "annotation"},
                       {"id": "width", "v": 20, "disposition": "annotation", "reason": "revision"},
                       {"id": "width", "v": 20, "disposition": "annotation", "source": row()["source"]}):
        with pytest.raises(ValueError, match="Annotation"):
            inventory.reconcile(previous, [incomplete], correction=correction())
    transition = {"id": "width", "v": 20, "disposition": "annotation",
                  "source": row()["source"], "reason": "drawing revision number"}
    with pytest.raises(ValueError, match="correction"):
        inventory.reconcile(previous, [transition])
    rows, record = event(declared, previous, [transition], sourced=correction())
    assert rows[0]["labels"] == previous[0]["labels"]
    inventory.validate_history(record, declared)
    record["current"]["dimensions"][0]["source"]["sheet"] = 2
    with pytest.raises(ValueError, match="declared drawing"):
        inventory.validate_history(record, declared)


def test_annotation_to_geometry_requires_explicit_disposition_and_correction():
    previous = {**row("revision", 2, "drawing revision"), "disposition": "annotation",
                "reason": "Revision number is an authored annotation"}
    merged, changes = inventory.reconcile([previous], [{"id": "revision", "v": 2}])
    assert merged[0]["disposition"] == "annotation" and changes["changed"] is False
    transition = {"id": "revision", "v": 2, "disposition": "geometric"}
    with pytest.raises(ValueError, match="correction"):
        inventory.reconcile([previous], [transition])
    merged, _ = inventory.reconcile([previous], [transition], correction=correction())
    assert merged[0]["disposition"] == "geometric"
    assert merged[0]["source"] == previous["source"]


@pytest.mark.parametrize("explicit", [False, True])
def test_identical_anonymous_retranscription_does_not_mutate_identity(explicit):
    old = row(None)
    incoming = copy.deepcopy(old)
    if explicit:
        incoming["id"] = reading_id(old)
    merged, changes = inventory.reconcile([old], [incoming])
    assert "id" not in merged[0]
    assert reading_id(merged[0]) == reading_id(old)
    assert changes == {"changed": False, "added": [], "updated": [], "retired": []}


def test_anonymous_retranscription_retains_existing_explicit_identity():
    merged, changes = inventory.reconcile([row()], [row(None)])
    assert merged == [{**row(), "v": 20.0}]
    assert changes["changed"] is False


def test_identical_incoming_alias_is_deduplicated_without_inserting_an_id():
    anonymous = row(None)
    merged, changes = inventory.reconcile(None, [anonymous, {**anonymous, "id": "new alias"}])
    assert merged == [{**anonymous, "v": 20.0}]
    assert changes["added"] == [reading_id(anonymous)]
    distinct, _ = inventory.reconcile(None, [row("first"), row("second")])
    assert [item["id"] for item in distinct] == ["first", "second"]


@pytest.mark.parametrize("order", [False, True])
def test_correction_precedes_redundant_anonymous_transcription(order):
    old = row(None)
    corrected = {**row(None, 21), "id": reading_id(old)}
    incoming = [corrected, row(None, 21)]
    if order:
        incoming.reverse()
    merged, changes = inventory.reconcile([old], incoming, correction=correction())
    assert merged == [{**corrected, "v": 21.0}]
    assert changes["added"] == [] and changes["updated"] == [reading_id(old)]


@pytest.mark.parametrize("retire", [["missing"], ["width", "width"], ["width", " width "]])
def test_retirement_requires_one_known_target(retire):
    with pytest.raises(ValueError):
        inventory.reconcile([row()], [], retire=retire, correction=correction())


def test_retirement_requires_correction_and_cannot_update_the_target():
    with pytest.raises(ValueError, match="correction"):
        inventory.reconcile([row()], [], retire=["width"])
    with pytest.raises(ValueError, match="same call"):
        inventory.reconcile([row()], [row()], retire=["width"], correction=correction())
    rows, changes = inventory.reconcile([row()], [], retire=["width"], correction=correction())
    assert rows == [] and changes["retired"] == ["width"]


def test_unsourced_legacy_metadata_is_retained_but_not_promoted_to_geometry(declared):
    legacy = {"v": 10, "labels": "legacy raw reading", "quantity": 4,
              "context": {"notes": ["independent transcription", None]}}
    normalized = inventory.normalize_payload({"schema_version": 1, "inputs": declared,
                                              "ledger": {"dimensions": [legacy]}}, declared)
    assert normalized["ledger"]["dimensions"] == [{**legacy, "v": 10.0}]
    assert "id" not in normalized["ledger"]["dimensions"][0]
    assert "source" not in normalized["ledger"]["dimensions"][0]


@pytest.mark.parametrize("target", ["current", "previous", "correction"])
def test_history_sources_must_cite_bound_declared_inputs(declared, target):
    rows, record = event(declared, None, [row()])
    if target == "previous":
        rows, record = event(declared, rows, [row("depth", 4, "recess depth")])
    if target == "correction":
        record["correction"] = correction(2)
    else:
        record[target]["dimensions"][0]["source"]["sheet"] = 2
    with pytest.raises(ValueError, match="declared drawing"):
        inventory.validate_history(record, declared)


def test_edit_instruction_source_needs_its_bound_instruction_identity(declared):
    reading = row()
    reading["source"]["sheet"] = "edit_instruction"
    payload = {"schema_version": 1, "inputs": declared, "ledger": {"dimensions": [reading]}}
    assert inventory.normalize_payload(payload, declared)["ledger"]["dimensions"][0] == reading
    without_instruction = [item for item in declared if item["kind"] != "edit_instruction"]
    payload["inputs"] = without_instruction
    with pytest.raises(ValueError, match="declared drawing"):
        inventory.normalize_payload(payload, without_instruction)


@pytest.mark.parametrize("damage", ["changed", "added", "updated", "retired", "drop", "correction"])
def test_history_replays_exact_changes_and_refuses_forged_transition(declared, damage):
    old, _ = event(declared, None, [row()])
    _, record = event(declared, old, [row("depth", 4, "blind depth")])
    if damage == "changed":
        record["changes"]["changed"] = False
    elif damage in ("added", "updated"):
        record["changes"][damage] = ["fabricated"]
    elif damage == "retired":
        record["changes"]["retired"] = ["width"]
    elif damage == "drop":
        record["current"]["dimensions"].pop(0)
    else:
        record["current"]["dimensions"][0]["v"] = 21
    with pytest.raises(ValueError):
        inventory.validate_history(record, declared)


def test_anonymous_correction_history_replays_with_stable_canonical_id(declared):
    previous = [row(None)]
    incoming = {**row(None, 21), "id": reading_id(previous[0])}
    merged, record = event(declared, previous, [incoming], sourced=correction())
    canonical = inventory.validate_history(record, declared)
    assert canonical["current"]["dimensions"] == merged
    assert canonical["changes"]["updated"] == [incoming["id"]]


def test_reverse_order_partial_corrections_replay_in_durable_ledger_order(tmp_path, declared):
    previous, first = event(declared, None, [row(), row("wall", 2, "floor thickness")])
    inventory.publish(tmp_path, declared, previous, first)
    rows, record = event(declared, previous,
                         [row("wall", 3, "floor thickness"), row(value=21)], sourced=correction())
    assert record["changes"]["updated"] == ["width", "wall"]
    inventory.publish(tmp_path, declared, rows, record)
    assert inventory.read(tmp_path, declared)["ledger"]["dimensions"] == rows


def test_initial_publication_and_read_are_exactly_source_bound(tmp_path, declared):
    rows = initial(tmp_path, declared)
    saved = inventory.read(tmp_path, declared, recorded=True)
    assert saved == {"schema_version": 1, "inputs": declared, "ledger": {"dimensions": rows}}
    assert (tmp_path / "dimensions.json").is_file()
    assert (tmp_path / "dimensions-state.json").is_file()
    assert list((tmp_path / "dimension-history").glob("*.json"))


@pytest.mark.parametrize("partial", [False, True])
@pytest.mark.parametrize("fresh", [False, True])
@pytest.mark.parametrize("phase", ["history", "history_mkdir", "inventory", "commit"])
def test_interrupted_publication_retains_obligations_through_retry(
        monkeypatch, tmp_path, declared, phase, partial, fresh):
    previous = None if fresh else initial(tmp_path, declared)
    rows, record = event(declared, previous, [row("depth", 4, "blind depth")])
    inventory_path = tmp_path / "dimensions.json"
    before = inventory_path.read_bytes() if inventory_path.exists() else None
    with monkeypatch.context() as failure:
        fault_publication(failure, tmp_path, phase)
        with pytest.raises(OSError):
            inventory.publish(tmp_path, declared, rows, record)
    with pytest.raises(reading_publication.PendingReadingPublication) as unresolved:
        inventory.read(tmp_path, declared, recorded=True)
    pending = unresolved.value.state
    assert pending["committed"] is False
    assert pending["ledger"]["dimensions"] == rows
    if phase != "commit":
        assert (inventory_path.read_bytes() if inventory_path.exists() else None) == before
    if partial:
        rows, record = event(declared, rows, [row("wall", 2, "floor thickness")])
    else:
        record = None
    inventory.publish(tmp_path, declared, rows, record, pending=pending)
    assert inventory.read(tmp_path, declared)["ledger"]["dimensions"] == rows
    committed = json.loads((tmp_path / "dimensions-state.json").read_text())
    assert committed["committed"] is True
    assert committed["events"][:len(pending["events"])] == pending["events"]


def test_failed_pending_receipt_is_terminal_and_preserves_attempted_readings(
        monkeypatch, tmp_path, declared):
    previous = initial(tmp_path, declared)
    rows, record = event(declared, previous, [row("depth", 4, "blind depth")])
    before = {name: (tmp_path / name).read_bytes()
              for name in ("dimensions.json", "dimensions-state.json")}
    with monkeypatch.context() as failure:
        fault_publication(failure, tmp_path, "receipt")
        result = inventory.publish(tmp_path, declared, rows, record)
    assert result["terminal_infrastructure_failure"] is True
    marker = json.loads((tmp_path / "infrastructure-failure.json").read_text())
    assert marker["terminal"] is True
    assert marker["details"]["dimensions"]["ledger"]["dimensions"] == rows
    assert {name: (tmp_path / name).read_bytes() for name in before} == before
    infrastructure_failure.clear(tmp_path)
    with pytest.raises(ValueError, match="Terminal infrastructure failure"):
        inventory.read(tmp_path, declared)
    assert not list(tmp_path.glob("dimensions-state-*.tmp"))


@pytest.mark.parametrize("pending", [False, True])
@pytest.mark.parametrize("changed", ["drawing", "input_step", "edit_instruction"])
def test_committed_and_pending_publication_refuse_changed_source_inputs(
        monkeypatch, tmp_path, declared, pending, changed):
    previous = initial(tmp_path, declared)
    if pending:
        rows, record = event(declared, previous, [row("depth", 4, "blind depth")])
        with monkeypatch.context() as failure:
            fault_publication(failure, tmp_path, "inventory")
            with pytest.raises(OSError):
                inventory.publish(tmp_path, declared, rows, record)
    before = {name: (tmp_path / name).read_bytes()
              for name in ("dimensions.json", "dimensions-state.json")}
    changed_inputs = copy.deepcopy(declared)
    next(item for item in changed_inputs if item["kind"] == changed)["sha256"] = "b" * 64
    with pytest.raises(ValueError, match="inputs changed"):
        inventory.read(tmp_path, changed_inputs, recorded=True)
    assert {name: (tmp_path / name).read_bytes() for name in before} == before


@pytest.mark.parametrize("damage", ["inventory", "receipt", "history", "history_file"])
@pytest.mark.parametrize("method", ["missing", "changed", "symlink"])
def test_recorded_inventory_refuses_lost_changed_or_redirected_evidence(
        tmp_path, declared, damage, method):
    initial(tmp_path, declared)
    target = {"inventory": tmp_path / "dimensions.json", "receipt": tmp_path / "dimensions-state.json",
              "history": tmp_path / "dimension-history",
              "history_file": next((tmp_path / "dimension-history").glob("*.json"))}[damage]
    if damage == "history" and method == "changed":
        next(target.glob("*.json")).write_text("{}")
    elif method == "missing":
        if target.is_dir():
            next(target.glob("*.json")).unlink()
            target.rmdir()
        else:
            target.unlink()
    elif method == "changed":
        target.write_text("{}")
    else:
        redirected = target.with_name("redirected-" + target.name)
        target.rename(redirected)
        target.symlink_to(redirected, target_is_directory=redirected.is_dir())
    with pytest.raises(ValueError):
        inventory.read(tmp_path, declared, recorded=True)


def test_read_requires_recorded_state_even_if_every_file_was_lost(tmp_path, declared):
    assert inventory.read(tmp_path, declared) is None
    with pytest.raises(ValueError, match="missing"):
        inventory.read(tmp_path, declared, recorded=True)
    previous, _ = event(declared, None, [row()])
    rows, record = event(declared, previous, [row("depth", 4, "blind depth")])
    with pytest.raises(ValueError, match="recorded transition"):
        inventory.publish(tmp_path, declared, rows, record)
    assert not (tmp_path / "dimensions-state.json").exists()


def test_retry_must_preserve_exact_pending_receipt(monkeypatch, tmp_path, declared):
    old = initial(tmp_path, declared)
    rows, record = event(declared, old, [row("depth", 4, "blind depth")])
    with monkeypatch.context() as failure:
        fault_publication(failure, tmp_path, "inventory")
        with pytest.raises(OSError):
            inventory.publish(tmp_path, declared, rows, record)
    with pytest.raises(reading_publication.PendingReadingPublication) as unresolved:
        inventory.read(tmp_path, declared)
    pending = unresolved.value.state
    mutated = copy.deepcopy(pending)
    mutated["events"] = mutated["events"][:-1]
    before = (tmp_path / "dimensions-state.json").read_bytes()
    with pytest.raises(ValueError, match="preserve"):
        inventory.publish(tmp_path, declared, rows, None, pending=mutated)
    assert (tmp_path / "dimensions-state.json").read_bytes() == before


def test_payload_rejects_bool_sheet_alias_and_unsupported_fields(declared):
    payload = {"schema_version": 1, "inputs": copy.deepcopy(declared),
               "ledger": {"dimensions": [row()]}}
    payload["inputs"][0]["sheet"] = True
    with pytest.raises(ValueError, match="drawing sheet"):
        inventory.normalize_payload(payload, declared)
    payload["inputs"] = declared
    payload["ledger"]["candidate_value"] = 20
    with pytest.raises(ValueError, match="ledger"):
        inventory.normalize_payload(payload, declared)


def test_dimension_kind_preserves_existing_publication_paths(tmp_path):
    assert reading_publication.paths(tmp_path, "dimension") == (
        tmp_path / "dimensions.json", tmp_path / "dimensions-state.json", tmp_path / "dimension-history")
    for kind in ("feature", "section"):
        assert reading_publication.paths(tmp_path, kind) == (
            tmp_path / (kind + "s.json"), tmp_path / (kind + "s-state.json"), tmp_path / (kind + "-history"))
