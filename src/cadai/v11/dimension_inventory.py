"""Retain known callouts and publish their source-bound reading history."""
import copy
import re

from cadai.v11 import reading_publication
from cadai.v11.dimension_coverage import normalize_readings, reading_id
from cadai.v11.feature_inventory import validate_correction


def _targets(retire):
    if not isinstance(retire, (list, tuple)) or any(
            not isinstance(identity, str) or not identity.strip()
            or len(identity.strip()) > 4096 for identity in retire):
        raise ValueError("retire must list previously recorded dimension ids")
    result = [identity.strip() for identity in retire]
    if len(set(result)) != len(result):
        raise ValueError("do not repeat a dimension retirement")
    return result


def _body(row):
    return {key: value for key, value in row.items() if key != "id"}


def reconcile(previous_rows, incoming_rows, *, correction=None, retire=()):
    """Retain omissions; only sourced corrections change recorded readings.

    Anonymous rows keep their derived identity until a correction names that
    identity explicitly. An identical retranscription does not insert an id.
    Existing-id refinements retain metadata omitted by the incoming row.
    """
    incoming = normalize_readings(incoming_rows)
    correction = validate_correction(correction)
    retire = _targets(retire)
    if previous_rows is None:
        if retire:
            raise ValueError("no previous dimension exists to retire")
    previous = [] if previous_rows is None else normalize_readings(previous_rows)
    prior = {reading_id(row): row for row in previous}
    if any(identity not in prior for identity in retire):
        raise ValueError("retirement must name a previously recorded dimension")
    if retire and correction is None:
        raise ValueError("retiring a dimension requires a drawing-sourced correction")
    merged = {identity: copy.deepcopy(row) for identity, row in prior.items()
              if identity not in retire}
    added, updated = [], []
    # Corrections naming an existing id take precedence over a redundant
    # anonymous transcription of the corrected row in this same submission.
    for row in sorted(incoming, key=lambda row: reading_id(row) not in prior):
        identity = reading_id(row)
        if identity in retire:
            raise ValueError("a dimension cannot be updated and retired in the same call")
        if identity in prior:
            old = prior[identity]
            row = normalize_readings([{**old, **row}])[0]
            if _body(row) == _body(old):
                # Keep an existing explicit id, or keep an unchanged anonymous
                # row anonymous when the caller repeats its returned hash id.
                continue
            updated.append(identity)
            merged[identity] = row
            continue
        identical = next((old_id for old_id, old in {**prior, **merged}.items()
                          if _body(row) == _body(old)
                          and ("id" not in row or "id" not in old)), None)
        if identical is not None:
            if identical in retire:
                raise ValueError("a dimension cannot be retranscribed and retired in the same call")
            continue
        added.append(identity)
        merged[identity] = row
    if updated and correction is None:
        raise ValueError("changing recorded dimensions requires a drawing-sourced correction: "
                         + ", ".join(updated)
                         + ". Updating labels, source or measurement bindings also changes the reading. "
                           "Submit only changed ids and a correction {reason, source:{sheet,view,callout}}; "
                           "omitted readings are retained.")
    result = normalize_readings(list(merged.values()))
    # History replays the complete resulting ledger, so change identities use
    # that durable order rather than the order of a partial retranscription.
    identities = [reading_id(row) for row in result]
    added = [identity for identity in identities if identity in added]
    updated = [identity for identity in identities if identity in updated]
    return result, {"changed": previous_rows is None or result != previous, "added": added,
                    "updated": updated, "retired": retire}


def _inputs(inputs):
    if not isinstance(inputs, list):
        raise ValueError("Dimension inputs must be declared fingerprints")
    sheets, singleton = set(), set()
    for item in inputs:
        if not isinstance(item, dict) or not isinstance(item.get("sha256"), str) \
                or not re.fullmatch(r"[0-9a-f]{64}", item["sha256"]):
            raise ValueError("Invalid declared dimension input identity")
        kind = item.get("kind")
        keys = {"kind", "sheet", "sha256"}
        if kind in ("drawing", "input_step"):
            keys.add("path")
            if not isinstance(item.get("path"), str) or not item["path"].strip():
                raise ValueError("Invalid declared dimension input path")
        elif kind != "edit_instruction":
            raise ValueError("Invalid declared dimension input kind")
        if set(item) != keys:
            raise ValueError("Invalid declared dimension input fields")
        if kind == "drawing":
            sheet = item["sheet"]
            if type(sheet) is not int or sheet < 1 or sheet in sheets:
                raise ValueError("Invalid declared dimension drawing sheet")
            sheets.add(sheet)
        elif item["sheet"] is not None or kind in singleton:
            raise ValueError("Invalid declared dimension input sheet or duplicate input")
        else:
            singleton.add(kind)
    if "edit_instruction" in singleton and "input_step" not in singleton:
        raise ValueError("An edit instruction identity requires its declared input STEP")
    return copy.deepcopy(inputs)


def _sources(rows, inputs, correction=None):
    declared = {item["sheet"] for item in inputs if item["kind"] == "drawing"}
    instruction = any(item["kind"] == "edit_instruction" for item in inputs)
    sources = [row["source"] for row in rows if "source" in row]
    if correction is not None:
        sources.append(correction["source"])
    if any(source["sheet"] not in declared and not (
            source["sheet"] == "edit_instruction" and instruction) for source in sources):
        raise ValueError("Dimension source must cite a declared drawing sheet or edit instruction")


def normalize_payload(payload, inputs):
    """Normalize only readings durably bound to these exact declared inputs."""
    inputs = _inputs(inputs)
    if (not isinstance(payload, dict) or set(payload) != {"schema_version", "inputs", "ledger"}
            or type(payload.get("schema_version")) is not int or payload["schema_version"] != 1):
        raise ValueError("Invalid saved dimension inventory")
    if _inputs(payload["inputs"]) != inputs:
        raise ValueError("Declared inputs changed; cannot reuse prior dimension readings")
    ledger = payload["ledger"]
    if not isinstance(ledger, dict) or set(ledger) != {"dimensions"}:
        raise ValueError("Invalid dimension ledger")
    rows = normalize_readings(ledger["dimensions"])
    _sources(rows, inputs)
    return {"schema_version": 1, "inputs": inputs, "ledger": {"dimensions": rows}}


def validate_history(record, inputs):
    """Replay the recorded transition, including exact additions and retirements."""
    inputs = _inputs(inputs)
    if (not isinstance(record, dict)
            or set(record) != {"inputs", "previous", "current", "changes", "correction"}
            or _inputs(record["inputs"]) != inputs):
        raise ValueError("Invalid dimension reading history")

    def ledger(value):
        return normalize_payload({"schema_version": 1, "inputs": inputs,
                                  "ledger": value}, inputs)["ledger"]

    current = ledger(record["current"])
    previous = None if record["previous"] is None else ledger(record["previous"])
    correction = validate_correction(record["correction"])
    _sources(current["dimensions"], inputs, correction)
    changes = record["changes"]
    if not isinstance(changes, dict) or set(changes) != {"changed", "added", "updated", "retired"} \
            or type(changes["changed"]) is not bool:
        raise ValueError("Invalid dimension reading changes")
    for key in ("added", "updated", "retired"):
        if not isinstance(changes[key], list) or _targets(changes[key]) != changes[key]:
            raise ValueError("Invalid dimension reading change identities")
    merged, expected_changes = reconcile(
        None if previous is None else previous["dimensions"], current["dimensions"],
        correction=correction, retire=changes["retired"])
    if merged != current["dimensions"]:
        raise ValueError("Dimension history drops or reorders a recorded reading")
    if changes != expected_changes:
        raise ValueError("Dimension history changes differ from its recorded transition")
    return {"inputs": inputs, "previous": previous, "current": current,
            "changes": expected_changes, "correction": correction}


def read(work, inputs, *, recorded=False):
    return reading_publication.read(work, "dimension",
                                    lambda payload: normalize_payload(payload, inputs),
                                    validate_history, recorded=recorded)


def publish(work, inputs, rows, history_record, *, pending=None):
    """Publish a complete or interrupted transition without erasing prior state."""
    payload = normalize_payload({"schema_version": 1, "inputs": inputs,
                                 "ledger": {"dimensions": rows}}, inputs)
    try:
        saved = read(work, inputs)
    except reading_publication.PendingReadingPublication as exc:
        if pending != exc.state:
            raise ValueError("Retry must preserve the recorded pending dimension publication") from exc
        saved = {key: value for key, value in exc.state.items()
                 if key not in ("committed", "events")}
    else:
        if pending is not None:
            raise ValueError("Pending dimension publication differs from recorded state")
    previous = None if saved is None else saved["ledger"]
    if history_record is not None:
        history_record = validate_history(history_record, inputs)
        if history_record["previous"] != previous or history_record["current"] != payload["ledger"]:
            raise ValueError("Dimension publication differs from its recorded transition")
    elif pending is None or payload != saved:
        raise ValueError("Dimension publication needs its complete sourced transition")
    return reading_publication.publish(work, "dimension", payload, history_record, pending=pending)
