"""Select the next verification action from current, harness-validated evidence.

This is scheduling, never approval. It cannot interpret drawings, manufacture
source expectations, change a requirement status or replace the completion bar.
"""
from cadai.v10.dimension_coverage import normalize_readings, reading_id
from cadai.v10.requirement_checks import status_for_checks


PUBLICATION = frozenset({"publish_verification", "record_dimensions", "record_requirements",
    "record_features", "record_sections", "reconcile_requirements", "compare_edit_material",
    "verify_banked_features", "verify_banked_sections", "verify_features", "verify_sections", "completion_status", "verification_issues",
    "read_tool_evidence", "analyze", "recover_candidate", "bank_candidate", "export",
    "health_check", "version", "session_state", "build123d_session_state",
    "render_view", "inspect_geometry", "validate",
    "build123d_quickref", "build123d_selectors_cookbook", "build123d_modeling_skill",
    "build123d_edit_skill", "build123d_repair_skill", "sheet_profile"})
DIAGNOSTICS = frozenset({"inspect_geometry", "render_view", "validate", "project_diff", "ink_probe",
    "see_drawing", "grid", "find_circles", "sheet_map", "list_drawings", "measure",
    "list_objects", "find_candidates", "interface_features", "find_countersinks", "last_error",
    "verify_features", "verify_sections", "compare", "find_holes", "find_hole_patterns",
    "find_bosses", "find_bored_bosses", "recognise_features", "cross_sections", "mesh_section",
    "mesh_holes", "inspect_part", "locate_gate_defects", "repair_hints", "repair_advice",
    "prepare_drawing", "crop_drawing", "view_axes", "inspect_drawing", "lint_drawing", "render_drawing",
    "depth_map", "describe_hole", "defeature_faces", "sheet_profile", "worked_example"})
REPAIRS = frozenset({"execute", "execute_file", "edit_feature", "apply_fillet", "apply_defeature"})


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
             needs_recovery=False, inventory_checks=(), unread_sheets=()):
    if not checkpoint:
        missing = publication_missing(requirements, dimensions)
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
        status = status_for_checks(entry.get("checks", []), **reports)["status"]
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


def decision(workflow, name):
    phase = workflow["phase"]
    if name in ("bank_candidate", "export"):
        return phase in ("draft", "bank_repair")
    if name == "recover_candidate":
        return phase in ("recover", "bank_repair")
    if phase == "draft" or name in PUBLICATION:
        return True
    if phase == "plan" and (name in DIAGNOSTICS or name == "load_input"):
        return True
    if phase in ("repair", "diagnose") and name in DIAGNOSTICS:
        return True
    return phase == "repair" and name in REPAIRS


def offered_tools(workflow, names):
    """Focus the model on legal actions without granting dispatch permission."""
    selected = {name for name in names if decision(workflow, name)}
    if workflow.get("source_ambiguities"):
        selected.update(set(names) & DIAGNOSTICS)
    if workflow.get("bank_failure"):
        selected.update(set(names) & REPAIRS)
    if workflow["phase"] == "bank_repair":
        selected.update(set(names) & {"validate", "project_diff", "ink_probe", "last_error", "inspect_geometry", "render_view"})
    if workflow["phase"] in ("plan", "publish"):
        selected.discard("render_view")
    return sorted(selected)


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
            or state.get("phase") not in ("plan", "draft", "recover", "bank_repair", "publish", "repair", "diagnose", "reconcile")
            or not isinstance(state.get("next_action"), str)
            or not isinstance(menu, list) or not menu
            or any(not isinstance(name, str) or not name for name in menu)
            or len(menu) != len(set(menu))):
        raise ValueError("Native workflow queue/menu is malformed")
    return {"phase": state["phase"], "next_action": state["next_action"], "tools": menu,
            "counts": {key: len(state.get(key, [])) for key in ("missing", "contradicted", "unknown")}}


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
                "geometry_revision": event["state"].get("geometry_revision"),
                "banked_revision": event["state"].get("banked_revision"),
                "counts": {key: len(event["after"].get(key, []))
                           for key in ("missing", "contradicted", "unknown", "source_ambiguities")}}
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return {"phase": "unknown", "issue": str(exc)}
