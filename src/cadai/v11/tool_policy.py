"""One benchmark tool policy for native dispatch and provider menus.

Unknown tools fail closed, including during construction. Source publication is
never geometry approval. A model menu can intentionally withhold a legal tool,
but cannot offer an action the native dispatcher would deny.
"""
from dataclasses import dataclass


PHASES = frozenset({"plan", "draft", "recover", "bank_repair", "publish",
                    "repair", "diagnose", "reconcile"})


@dataclass(frozen=True)
class ToolRule:
    category: str
    phases: frozenset
    source_diagnostic: bool = False
    bank_diagnostic: bool = False
    bank_repair: bool = False
    hidden_phases: frozenset = frozenset()


def _rule(category, phases, **options):
    if "hidden_phases" in options:
        options["hidden_phases"] = frozenset(options["hidden_phases"])
    return ToolRule(category, frozenset(phases), **options)


_COMMON = _rule("evidence", PHASES)
_DIAGNOSTIC = _rule("diagnostic", {"plan", "draft", "repair", "diagnose"},
                    source_diagnostic=True)
_BANK_DIAGNOSTIC = _rule("diagnostic", {"plan", "draft", "repair", "diagnose"},
                         source_diagnostic=True, bank_diagnostic=True)
_REPAIR = _rule("geometry", {"draft", "repair"}, bank_repair=True)
_DENIED = _rule("unsafe_session_or_setup", ())

# Explicit names prevent a newly installed upstream tool from silently gaining
# construction permission. Keep the categories reviewable even for denied names.
RULES = {
    **dict.fromkeys(("publish_verification", "record_dimensions", "record_requirements",
        "record_features", "record_sections", "reconcile_requirements", "compare_edit_material",
        "verify_banked_features", "verify_banked_sections", "verify_features", "verify_sections",
        "completion_status", "verification_issues", "read_tool_evidence", "analyze",
        "health_check", "version", "session_state", "build123d_session_state",
        "inspect_geometry", "validate", "build123d_quickref", "build123d_selectors_cookbook",
        "build123d_modeling_skill", "build123d_edit_skill", "build123d_repair_skill",
        "sheet_profile"), _COMMON),
    **dict.fromkeys(("see_drawing", "grid", "find_circles", "sheet_map", "list_drawings",
        "measure", "list_objects", "find_candidates", "interface_features", "find_countersinks",
        "compare", "find_holes", "find_hole_patterns", "find_bosses", "find_bored_bosses",
        "recognise_features", "cross_sections", "mesh_section", "mesh_holes", "inspect_part",
        "locate_gate_defects", "repair_hints", "repair_advice", "prepare_drawing", "crop_drawing",
        "view_axes", "inspect_drawing", "lint_drawing", "render_drawing", "depth_map",
        "describe_hole", "defeature_faces", "worked_example"), _DIAGNOSTIC),
    **dict.fromkeys(("project_diff", "ink_probe", "last_error"), _BANK_DIAGNOSTIC),
    **dict.fromkeys(("execute", "execute_file", "edit_feature", "apply_fillet", "apply_defeature"), _REPAIR),
    "render_view": _rule("diagnostic", PHASES, source_diagnostic=True,
                         bank_diagnostic=True, hidden_phases={"plan", "publish"}),
    "bank_candidate": _rule("bank", {"draft", "bank_repair"}),
    "export": _rule("bank", {"draft", "bank_repair"}),
    "recover_candidate": _rule("recovery", {"recover", "bank_repair"}),
    "load_input": _rule("declared_input", {"plan", "draft"}),
    **dict.fromkeys(("design_audit", "analyze_printability", "script", "search_library",
        "workflow_hints", "suggest_spec", "suggest_view_layout", "verify_spec"),
        _rule("optional_diagnostic", {"draft"})),
    **dict.fromkeys(("reset", "restore_snapshot", "import_cad_file", "load_part",
        "destroy_session", "close_session", "list_sessions", "install_skill", "resolve",
        "save_snapshot", "save_drawing_annotations", "part_recipe"), _DENIED),
}

PUBLICATION = frozenset(name for name, rule in RULES.items() if rule is _COMMON) | {"render_view"}
DIAGNOSTICS = frozenset(name for name, rule in RULES.items() if rule.source_diagnostic)
REPAIRS = frozenset(name for name, rule in RULES.items() if rule is _REPAIR)


def permission(workflow, name):
    """Allow a classified action under current native evidence, never approval."""
    if not isinstance(workflow, dict) or not isinstance(name, str):
        return False
    phase = workflow.get("phase")
    rule = RULES.get(name)
    if not isinstance(phase, str) or phase not in PHASES or rule is None:
        return False
    ambiguities = workflow.get("source_ambiguities", [])
    named_ambiguities = (isinstance(ambiguities, list) and bool(ambiguities)
                         and all(isinstance(identity, str) and identity for identity in ambiguities))
    return (phase in rule.phases
            or named_ambiguities and rule.source_diagnostic
            or phase == "bank_repair" and (rule.bank_diagnostic
                or bool(workflow.get("bank_failure")) and rule.bank_repair))


def offered_tools(workflow, names):
    """Offer a stable subset of permitted tools; never broaden native policy."""
    phase = workflow.get("phase") if isinstance(workflow, dict) else None
    return sorted({name for name in names if permission(workflow, name)
                   and phase not in RULES[name].hidden_phases})


def unclassified_tools(names):
    """Return names requiring explicit policy review before native use."""
    return sorted({name for name in names if name not in RULES})


def is_exposed(name):
    """Exclude tools deliberately unavailable in every benchmark phase."""
    rule = RULES.get(name)
    return rule is not None and bool(rule.phases or rule.source_diagnostic
                                    or rule.bank_diagnostic or rule.bank_repair)


def catalog_filter(names):
    """Audit the complete installed catalog before removing denied schemas."""
    names = list(names)
    unknown = unclassified_tools(names)
    if unknown:
        raise ValueError("V11 tools require explicit policy classification: " + ", ".join(unknown))
    return [name for name in names if is_exposed(name)]
