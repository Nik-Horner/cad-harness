"""Terminal failures of mandatory setup or evidence storage, never CAD trial errors."""
import json
from pathlib import Path

from cadai.v10.mcp_supervisor import atomic_json

SCHEMA = "cadai.v10.infrastructure-failure.v1"


def record(work, operation, reason, *, details=None):
    report = {"schema": SCHEMA, "terminal": True, "operation": operation, "reason": reason}
    if details is not None:
        report["details"] = details
    atomic_json(Path(work) / "infrastructure-failure.json", report)


def clear(work):
    path = Path(work) / "infrastructure-failure.json"
    if path.is_symlink():
        raise ValueError("infrastructure failure report must not be a symlink")
    if path.exists():
        report = json.loads(path.read_text(encoding="utf-8"))
        # A successful input load cannot repair a different setup failure.
        if report.get("schema") != SCHEMA or report.get("operation") != "load_input":
            return
        path.unlink()


def reason(work):
    path = Path(work) / "infrastructure-failure.json"
    if path.is_symlink():
        return "Infrastructure failure report must not be a symlink."
    if not path.exists():
        return _kernel_failure(work)
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
        if (not isinstance(report, dict) or report.get("schema") != SCHEMA
                or report.get("terminal") is not True
                or report.get("operation") not in ("load_input", "native_runtime", "requirement_inventory",
                                                    "feature_inventory", "section_inventory", "dimension_inventory", "reading_inventory")
                or not isinstance(report.get("reason"), str) or not report["reason"].strip()):
            raise ValueError("invalid infrastructure failure report")
        return f"{report['operation']}: {report['reason']}"
    except (OSError, ValueError, TypeError):
        return "Infrastructure failure report is unreadable; completion cannot be established."


def _kernel_failure(work):
    path = Path(work) / "kernel-events.jsonl"
    if path.is_symlink():
        return "Saved CAD worker exit evidence must not be a symlink."
    if not path.exists():
        return None
    try:
        with path.open(encoding="utf-8") as stream:
            for line in stream:
                # Request/response payloads can be large; only exit records
                # carry the terminal classification needed by stop acceptance.
                if "worker_exited" not in line:
                    continue
                event = json.loads(line)
                if not isinstance(event, dict) or event.get("kind") != "worker_exited":
                    continue
                code = event.get("exit_code")
                if event.get("terminal") is True or type(code) is int and code in (72, 73):
                    operation = "reading_inventory" if code == 73 else "native_runtime"
                    return f"{operation}: Recorded terminal CAD worker exit {code}; preserve the checkpoint and unresolved readings. Worker replacement cannot repair this failure."
    except (OSError, ValueError, TypeError):
        return "Saved CAD worker exit evidence is unreadable; terminal state cannot be established."
    return None
