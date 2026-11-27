"""Publish sourced readings without dropping an interrupted update."""
import json
import re
from pathlib import Path
import time

from cadai.v10 import infrastructure_failure


class PendingReadingPublication(ValueError):
    def __init__(self, kind, state):
        super().__init__(f"{kind.capitalize()} publication is incomplete; retry without dropping recorded readings")
        self.state = state


def paths(work, kind):
    if kind not in ("feature", "section", "dimension"):
        raise ValueError("Unsupported reading inventory")
    work = Path(work)
    return (work / f"{kind}s.json", work / f"{kind}s-state.json",
            work / f"{kind}-history")


def read(work, kind, normalize, validate_history, *, recorded=False):
    inventory, receipt, history = paths(work, kind)
    failure = infrastructure_failure.reason(work)
    if failure:
        raise ValueError("Terminal infrastructure failure; reading completion cannot be established: " + failure)
    if any(path.is_symlink() for path in (inventory, receipt, history)):
        raise ValueError(f"{kind.capitalize()} inventory, publication state and history must not be symlinks")
    state = None
    if receipt.exists():
        state = json.loads(receipt.read_text(encoding="utf-8"))
        if (not isinstance(state, dict) or type(state.get("committed")) is not bool
                or not isinstance(state.get("events"), list) or not state["events"]):
            raise ValueError(f"Invalid {kind} publication state")
        payload = normalize({key: value for key, value in state.items()
                             if key not in ("committed", "events")})
        seen, previous_event = set(), None
        for event in state["events"]:
            if (not isinstance(event, dict) or set(event) != {"name", "record"}
                    or not isinstance(event["name"], str)
                    or not re.fullmatch(r"[0-9]+\.json", event["name"])
                    or event["name"] in seen):
                raise ValueError(f"Invalid {kind} publication history")
            seen.add(event["name"])
            validate_history(event["record"], payload["inputs"])
            record = event["record"]
            if previous_event is not None and (
                    record["previous"] != previous_event["current"]
                    or kind == "feature" and record["baseline_frame_before"] != previous_event["baseline_frame_after"]):
                raise ValueError(f"Interrupted {kind} reading history is inconsistent")
            previous_event = record
            if state["committed"]:
                archive = history / event["name"]
                if archive.is_symlink() or not archive.is_file() \
                        or json.loads(archive.read_text(encoding="utf-8")) != record:
                    raise ValueError(f"Committed {kind} reading history is missing or changed")
        if (previous_event["current"] != payload["ledger"]
                or kind == "feature" and previous_event["baseline_frame_after"] != payload["baseline_frame"]):
            raise ValueError(f"{kind.capitalize()} publication state differs from its history")
        state = dict(payload, committed=state["committed"], events=state["events"])
        if not state["committed"]:
            raise PendingReadingPublication(kind, state)
    if not inventory.exists():
        if recorded or history.exists() or receipt.exists():
            raise ValueError(f"Recorded {kind} inventory is missing")
        return None
    saved = normalize(json.loads(inventory.read_text(encoding="utf-8")))
    if state is None:
        raise ValueError(f"Recorded {kind} publication state is missing")
    if saved != {key: value for key, value in state.items()
                 if key not in ("committed", "events")}:
        raise ValueError(f"Recorded {kind} inventory differs from its publication state")
    return saved


def publish(work, kind, payload, history_record, *, pending=None):
    from cadai.v10.mcp_supervisor import atomic_json
    inventory, receipt, history = paths(work, kind)
    if any(path.is_symlink() for path in (inventory, receipt, history)):
        raise ValueError(f"{kind.capitalize()} inventory, publication state and history must not be symlinks")
    events = list(pending["events"]) if pending is not None else []
    latest = None
    if history_record is not None:
        latest = f"{time.time_ns()}.json"
        events.append({"name": latest, "record": history_record})
    if not events:
        raise ValueError("Reading publication needs its sourced history")
    state = dict(payload, committed=False, events=events)
    try:
        atomic_json(receipt, state)
    except (OSError, ValueError) as exc:
        detail = f"Cannot preserve the pending {kind} update: {type(exc).__name__}: {exc}"
        try:
            infrastructure_failure.record(work, f"{kind}_inventory", detail,
                                          details={f"{kind}s": state})
        except MemoryError:
            raise
        except Exception as failure:
            raise SystemExit(73) from failure
        return {"error": detail, "terminal_infrastructure_failure": True,
                "note": "Preserve the checkpoint and attempted readings. Repair reading storage before continuing this draw."}
    history.mkdir(exist_ok=True)
    for event in events:
        archive = history / event["name"]
        if archive.exists() or archive.is_symlink():
            if archive.is_symlink() or not archive.is_file() \
                    or json.loads(archive.read_text(encoding="utf-8")) != event["record"]:
                raise ValueError("Saved reading history changed during publication")
        else:
            atomic_json(archive, event["record"])
    atomic_json(inventory, payload)
    atomic_json(receipt, dict(state, committed=True))
    return {"history_file": str(history / latest) if latest else None}
