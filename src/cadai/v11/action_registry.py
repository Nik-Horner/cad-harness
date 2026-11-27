"""Explicit owned command registry; upstream tools stay behind native dispatch."""

ACTIONS = {
    "publish_verification": "_action_publish_verification",
    "analyze": "_action_analyze",
    "apply_defeature": "_action_apply_defeature",
    "apply_fillet": "_action_apply_fillet",
    "compare_edit_material": "_action_compare_edit_material",
    "inspect_geometry": "_action_inspect_geometry",
    "recover_candidate": "_action_recover_candidate",
    "record_requirements": "_action_record_requirements",
    "reconcile_requirements": "_action_reconcile_requirements",
    "completion_status": "_action_completion_status",
    "verification_issues": "_action_verification_issues",
    "read_tool_evidence": "_action_read_tool_evidence",
    "verify_banked_features": "_action_verify_banked_features",
    "record_sections": "_action_record_sections",
    "verify_sections": "_action_verify_sections",
    "verify_banked_sections": "_action_verify_banked_sections",
    "record_features": "_action_record_features",
    "verify_features": "_action_verify_features",
    "list_drawings": "_action_list_drawings",
    "load_input": "_action_load_input"
}
