"""Declare native files before launch and bind worker receipts to saved CAD."""
import json
import os
from pathlib import Path

from cadai.v10.mcp_supervisor import atomic_json
from cadai.v10.native_runtime import (fingerprint, installed_inventory,
                                     validate_expected, validate_receipt)

# These paths read drawings or record declarations without a CAD session.
_PRE_NATIVE_TOOLS = {"list_drawings", "see_drawing", "grid", "find_circles", "sheet_map",
                     "ink_probe", "record_dimensions", "record_requirements", "record_features",
                     "record_sections", "completion_status", "verification_issues", "sheet_profile", "worked_example",
                     "defeature_faces", "publish_verification"}


def prepare_expected(work):
    expected = installed_inventory()
    validate_expected(expected)
    declared = os.environ.get("V10_NATIVE_EXPECTED_SHA256")
    if declared and declared != fingerprint(expected):
        raise ValueError("installed native files differ from the board's launch declaration")
    path = Path(work) / "native-runtime-expected.json"
    if path.is_symlink():
        raise ValueError("native runtime declaration must not be a symlink")
    if path.exists():
        prior = json.loads(path.read_text(encoding="utf-8"))
        validate_expected(prior)
        if prior != expected:
            raise ValueError("native runtime declaration changed within this draw")
    else:
        atomic_json(path, expected)
    return expected


def _jsonl(path):
    if path.is_symlink():
        raise ValueError("native evidence must not be a symlink")
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    if not rows or any(not isinstance(row, dict) for row in rows):
        raise ValueError("native evidence is empty or malformed")
    return rows


def _positive(value):
    return type(value) is int and value > 0


def _request_id(value):
    return value is None or type(value) is int or isinstance(value, str) and bool(value)


def verify_native_evidence(work, expected, output_sha256):
    """Check recorded mappings, all completed native calls, and the final bank.

    This is an offline evidence check. Current installed bytes are checked by
    the board's before/after provenance, not inferred from this receipt file.
    """
    work = Path(work)
    validate_expected(expected)
    declaration = work / "native-runtime-expected.json"
    bank_path = work / "bank-receipt.json"
    if declaration.is_symlink() or bank_path.is_symlink():
        raise ValueError("native declaration and bank receipt must not be symlinks")
    if json.loads(declaration.read_text(encoding="utf-8")) != expected:
        raise ValueError("worker native declaration differs from the board")
    failure = work / "infrastructure-failure.json"
    if failure.exists() or failure.is_symlink():
        raise ValueError("the draw has a terminal infrastructure failure")
    events = _jsonl(work / "kernel-events.jsonl")
    starts, intervals, pending = {}, [], None
    current, previous_time = 0, 0
    for event in events:
        generation, stamp, kind = event.get("generation"), event.get("time_ns"), event.get("kind")
        if not _positive(generation) or not _positive(stamp) or stamp <= previous_time:
            raise ValueError("kernel events lack ordered generation/time evidence")
        previous_time = stamp
        if kind == "worker_started":
            if generation <= current or not _positive(event.get("pid")) or pending is not None:
                raise ValueError("worker startup has conflicting identity or an unresolved call")
            current = generation
            starts[generation] = event
        elif generation != current or generation not in starts:
            raise ValueError("kernel event has no matching worker startup")
        elif kind == "request":
            if pending is not None or not _request_id(event.get("id")):
                raise ValueError("kernel request is conflicting or malformed")
            pending = event
        elif kind in ("response", "worker_exited"):
            if "tool_error" in event and type(event["tool_error"]) is not bool:
                raise ValueError("kernel response has an invalid error flag")
            if (pending is None or event.get("id") != pending.get("id")
                    or event.get("method") != pending.get("method")):
                # A worker can exit while the supervisor's internal initialize
                # runs, before the requested tool was dispatched.
                if kind == "worker_exited" and pending is None:
                    continue
                raise ValueError("kernel response does not match the serialized request")
            if pending.get("method") == "tools/call":
                tool = (pending.get("params") or {}).get("name")
                if not isinstance(tool, str) or not tool or pending.get("id") is None:
                    raise ValueError("CAD request lacks a tool identity")
                intervals.append({"generation": generation, "request_id": pending["id"],
                                  "tool": tool, "start": pending["time_ns"], "end": stamp,
                                  "tool_error": event.get("tool_error") is True,
                                  "completed": kind == "response"})
            pending = None
        else:
            raise ValueError("unknown kernel event")
    if pending is not None:
        raise ValueError("kernel evidence ends with an unresolved request")
    rows = _jsonl(work / "native-runtime.jsonl")
    metadata = {"phase", "time_ns", "request_id", "tool", "output_sha256"}
    session_times, banks, previous_time = {}, {}, 0
    for row in rows:
        generation, stamp, phase = row.get("generation"), row.get("time_ns"), row.get("phase")
        if (generation not in starts or not _positive(stamp) or stamp <= previous_time
                or stamp < starts[generation]["time_ns"]
                or phase not in ("session", "before", "after", "bank")
                or not _request_id(row.get("request_id"))):
            raise ValueError("native receipt has missing or conflicting lifecycle evidence")
        previous_time = stamp
        if any(start["time_ns"] <= stamp for gen, start in starts.items() if gen > generation):
            raise ValueError("native receipt belongs to a stale worker")
        validate_receipt({key: value for key, value in row.items() if key not in metadata},
                         expected, generation, starts[generation]["pid"])
        if phase != "bank" and "output_sha256" in row:
            raise ValueError("only a bank receipt may bind output bytes")
        if phase == "session":
            session_times.setdefault(generation, stamp)
        else:
            if generation not in session_times or stamp <= session_times[generation]:
                raise ValueError("native call preceded its session attestation")
            matches = [call for call in intervals if call["generation"] == generation
                       and call["request_id"] == row.get("request_id")
                       and call["tool"] == row.get("tool")
                       and call["start"] < stamp < call["end"]]
            if len(matches) != 1:
                raise ValueError("native call receipt is outside its dispatched request")
            if phase == "bank":
                if row.get("tool") not in ("bank_candidate", "export"):
                    raise ValueError("native bank receipt has a different tool")
                banks[fingerprint(row)] = row
    for call in intervals:
        first = session_times.get(call["generation"])
        if not call["completed"]:
            continue
        if first is None or first >= call["end"]:
            if call["tool"] not in _PRE_NATIVE_TOOLS and not call["tool_error"]:
                raise ValueError("successful CAD call lacks session attestation")
            continue
        receipts = [row for row in rows if row["generation"] == call["generation"]
                    and row.get("request_id") == call["request_id"]
                    and row.get("tool") == call["tool"]
                    and call["start"] < row["time_ns"] < call["end"]]
        after = [row for row in receipts if row["phase"] == "after"]
        before = [row for row in receipts if row["phase"] == "before"]
        if len(after) != 1 or len(before) != (1 if first < call["start"] else 0):
            raise ValueError("completed native call lacks before/after mapping evidence")
        if any(row["time_ns"] >= after[0]["time_ns"] for row in receipts if row["phase"] != "after"):
            raise ValueError("native post-call receipt is out of order")
        anchor = before[0]["time_ns"] if before else first
        if any(row["time_ns"] <= anchor for row in receipts if row["phase"] == "bank"):
            raise ValueError("native bank receipt preceded the pre-call check")
    bank = json.loads(bank_path.read_text(encoding="utf-8"))
    binding = bank.get("native_runtime") if isinstance(bank, dict) else None
    if (not isinstance(binding, dict) or binding.get("generation") != current
            or not _positive(binding.get("generation")) or not _positive(binding.get("pid"))
            or binding.get("pid") != starts[current]["pid"]
            or binding.get("expected_sha256") != fingerprint(expected)
            or bank.get("sha256") != output_sha256
            or bank.get("output_path") != str((work / "output.step").resolve())):
        raise ValueError("final bank is not bound to this worker and output")
    native_bank = banks.get(binding.get("receipt_sha256"))
    if native_bank is None or native_bank.get("output_sha256") != output_sha256:
        raise ValueError("bank receipt lacks matching native evidence")
    if (native_bank["generation"] != current or native_bank["pid"] != binding["pid"]
            or not any(call["completed"] and not call["tool_error"] and call["generation"] == current
                       and call["request_id"] == native_bank["request_id"]
                       and call["start"] < native_bank["time_ns"] < call["end"] for call in intervals)):
        raise ValueError("bank came from a stale worker or an unfinished request")
    return True
