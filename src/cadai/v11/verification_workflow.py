"""Select the next verification action from current, harness-validated evidence.

This is scheduling, never approval. It cannot interpret drawings, manufacture
source expectations, change a requirement status or replace the completion bar.
"""
from cadai.v11.dimension_coverage import normalize_readings, reading_id
from cadai.v11.requirement_checks import status_for_checks
from cadai.v11.tool_policy import PHASES, PUBLICATION, DIAGNOSTICS, REPAIRS, permission, offered_tools


def publication_missing(requirements, dimensions):
    if not isinstance(requirements, dict) or not requirements:
        return ["requirements"]
    missing, owned = [], set()
    for identity, entry in requirements.items():
        owned.update(entry.get("dimension_ids", []))
        if not entry.get("checks"):
            missing.append("checks:" + identity)
    for row in normalize_readings(dimensions):
        identity = reading_id(row)
        if row.get("disposition", "geometric") == "geometric":
            if identity not in owned:
                missing.append("owner:" + identity)
            if not row.get("measurement"):
                missing.append("measurement:" + identity)
    return missing


def schedule(*, checkpoint, bank_current, requirements, dimensions, reports, numerical,
             needs_recovery=False, inventory_checks=(), unread_sheets=(), checks_by_requirement=None):
    if not checkpoint:
        missing = publication_missing(requirements, dimensions)
        missing.extend("unread_sheet:" + str(sheet) for sheet in unread_sheets)
        if missing:
            return {"phase": "plan", "next_action": "Before construction, publish source requirements, planned check IDs and typed measurement bindings for the readings already recorded. Use analyze for source algebra and publish_verification for the plan. Continue reading declared inputs for missing source details; no candidate is verified by this plan.",
                    "missing": missing}
        return {"phase": "draft", "next_action": "Build and bank a valid draft; keep its source verification plan."}
    if needs_recovery:
        return {"phase": "recover", "next_action": "Recover this run's checkpoint, then bank and check it."}
    if not bank_current:
        return {"phase": "bank_repair", "next_action": "Bank the changed candidate before another repair; inspect any native failure with analyze or last_error."}
    if not isinstance(requirements, dict) or not requirements:
        return {"phase": "publish", "next_action": "Publish source requirements and their planned native check bindings. Use publish_verification with source data, or record_requirements; another build or drawing survey cannot resolve an empty inventory.",
                "missing": ["requirements"]}
    missing = publication_missing(requirements, dimensions)
    if missing:
        return {"phase": "publish", "next_action": "Publish the missing source ownership and typed measurement bindings; reuse source variables with analyze and publish_verification. Missing publication is not a geometry defect.",
                "missing": missing}
    contradictions, unknown = [], []
    # Completion checks the whole recorded inventory, including details without
    # a requirement reference. They must also be reachable in the repair queue.
    for reference in inventory_checks:
        identity = reference["kind"] + (":" + reference["id"] if "id" in reference else "")
        status = status_for_checks([reference], **reports)["status"]
        if status == "contradicted":
            contradictions.append(identity)
        elif status != "consistent":
            unknown.append(identity)
    unknown.extend("unread_sheet:" + str(sheet) for sheet in unread_sheets)
    for identity, entry in requirements.items():
        evaluated = (checks_by_requirement.get(identity) if isinstance(checks_by_requirement, dict)
                     else None)
        status = (evaluated["status"] if isinstance(evaluated, dict) and "status" in evaluated
                  else status_for_checks(entry.get("checks", []), **reports)["status"])
        if status == "contradicted":
            contradictions.append(identity)
        elif status != "consistent":
            unknown.append(identity)
    for row in numerical.get("readings", []):
        measurement = row.get("quantity_verification", {})
        status = measurement.get("status") if isinstance(measurement, dict) else None
        # Numerical coverage can be unknown while owners await reconciliation;
        # only its independently evaluated measurement determines repair work.
        if status == "contradicted":
            contradictions.append("dimension:" + row["id"])
        elif row.get("status") != "consistent":
            unknown.append("dimension:" + row["id"])
    if numerical.get("issue"):
        unknown.append("dimension_inventory")
    if contradictions:
        return {"phase": "repair", "next_action": "Inspect verification_issues, repair the identified saved-check failure in one coherent operation, then bank immediately. Preserve unchanged source expectations.",
                "contradicted": contradictions, "unknown": unknown}
    if unknown:
        return {"phase": "diagnose", "next_action": "Resolve the named missing or unknown saved checks. Publish source bindings or inspect the specific ambiguity; do not rebuild to fix missing evidence.", "unknown": unknown}
    return {"phase": "reconcile", "next_action": "Reconcile the explicit source requirement IDs together, then call completion_status. The current saved checks agree; another geometry refinement needs a new sourced obligation and failing check."}


def schedule_snapshot(snapshot):
    """Schedule the same native evidence snapshot used by strict completion."""
    if not isinstance(snapshot, dict):
        raise ValueError("The native verification snapshot must be an object")
    result = schedule(**{name: snapshot[name] for name in (
        "checkpoint", "bank_current", "requirements", "dimensions", "reports", "numerical",
        "needs_recovery", "inventory_checks", "unread_sheets", "checks_by_requirement")
        if name in snapshot})
    if snapshot.get("source_ambiguities"):
        result["source_ambiguities"] = list(snapshot["source_ambiguities"])
        if result["phase"] == "reconcile":
            result.update(phase="diagnose",
                next_action="Resolve the named blocked source readings before reconciliation. Inspect only those ambiguities, publish a sourced resolution, then reconcile; consistent saved checks cannot waive blocked source obligations.",
                unknown=["source_ambiguity:" + identity for identity in result["source_ambiguities"]])
    return result


# Compatibility for callers of the scheduling facade; dispatch and menus use
# the same policy instead of adding native exceptions to this decision.
decision = permission


def _content_identity(event):
    import hashlib
    import json
    state = event.get("state", {})
    source = {key: state.get(key) for key in (
        "reading_epoch", "features_sha256", "sections_sha256", "dims_sha256", "_requirements_sha256")}
    progress = {key: event.get(key) for key in ("after", "state", "offered_tools")}
    digest = lambda value: hashlib.sha256(json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
    return {"source_sha256": digest(source), "progress_sha256": digest(progress)}


def _work_items(state):
    """Keep eight named actions in all; the receipt retains the complete queue."""
    items = {key: [] for key in ("missing", "contradicted", "unknown", "source_ambiguities")}
    remaining = 8
    # Keep a blocked source reading visible even when its publication queue is
    # long, so the provider can inspect the named ambiguity instead of guessing.
    if state.get("source_ambiguities"):
        items["source_ambiguities"] = state["source_ambiguities"][:1]
        remaining -= 1
    priority = {"repair": ("contradicted", "unknown", "missing"),
                "diagnose": ("unknown", "missing", "contradicted")}.get(
                    state["phase"], ("missing", "contradicted", "unknown"))
    for key in (*priority, "source_ambiguities"):
        start = len(items[key])
        selected = state.get(key, [])[start:start + remaining]
        items[key].extend(selected)
        remaining -= len(selected)
    return {key: [value if len(value) <= 160 else value[:157] + "..." for value in values]
            for key, values in items.items()}


def provider_workflow(work):
    """Read the native queue and menu; refuse malformed or substituted state."""
    import json
    from pathlib import Path
    path = Path(work) / "verification-workflow.json"
    if not path.exists() and not path.is_symlink():
        return None
    if path.is_symlink():
        raise ValueError("Workflow state must not be a symlink")
    event = json.loads(path.read_text())
    if not isinstance(event, dict):
        raise ValueError("Native workflow queue/menu is malformed")
    state, menu = event.get("after"), event.get("offered_tools")
    if (event.get("schema_version") != 1 or not isinstance(state, dict)
            or not isinstance(state.get("phase"), str) or state.get("phase") not in PHASES
            or not isinstance(state.get("next_action"), str)
            or not isinstance(menu, list) or not menu
            or any(not isinstance(name, str) or not name for name in menu)
            or len(menu) != len(set(menu))):
        raise ValueError("Native workflow queue/menu is malformed")
    for key in ("missing", "contradicted", "unknown", "source_ambiguities"):
        values = state.get(key, [])
        if not isinstance(values, list) or any(not isinstance(value, str) or not value for value in values):
            raise ValueError("Native workflow named work items are malformed")
    if not isinstance(event.get("state", {}), dict):
        raise ValueError("Native workflow progress state is malformed")
    if offered_tools(state, menu) != sorted(menu):
        raise ValueError("Native workflow menu contains a forbidden tool")
    return {"phase": state["phase"], "next_action": state["next_action"], "tools": menu,
            "counts": {key: len(state.get(key, [])) for key in ("missing", "contradicted", "unknown", "source_ambiguities")},
            "items": _work_items(state),
            "identity": _content_identity(event)}


def progress_context(work):
    """Log the latest native workflow identity; this is not acceptance evidence."""
    import hashlib
    import json
    from pathlib import Path
    path = Path(work) / "verification-workflow.json"
    if not path.exists() and not path.is_symlink():
        return {"phase": "not_recorded"}
    try:
        if path.is_symlink():
            raise ValueError("Workflow progress must not be a symlink")
        raw = path.read_bytes()
        event = json.loads(raw)
        if not isinstance(event, dict) or event.get("schema_version") != 1 or not isinstance(event.get("after"), dict):
            raise ValueError("Malformed native workflow progress")
        return {"phase": event["after"]["phase"], "native_event_time_ns": event["time_ns"],
                "native_request_id": event["request_id"], "progress_sha256": hashlib.sha256(raw).hexdigest(),
                "content_identity": _content_identity(event),
                "geometry_revision": event["state"].get("geometry_revision"),
                "banked_revision": event["state"].get("banked_revision"),
                "counts": {key: len(event["after"].get(key, []))
                           for key in ("missing", "contradicted", "unknown", "source_ambiguities")}}
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return {"phase": "unknown", "issue": str(exc)}
