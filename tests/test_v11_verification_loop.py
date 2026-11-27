"""Own-run stop feedback: never a scorer or fixture-specific repair recipe."""
import hashlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.verification_loop_v11 import verification_feedback
from v11_completion_report import bound_report


def diagnostic_page(*, issues=None, total=None):
    if issues is None:
        issues = [{"requirement_id": "own-stepped-requirement", "kind": "feature",
                   "member": "own-wrong-shoulder", "detail": {"role": "profile_step_after[0]"},
                   "expected": {"material": "material", "point": [24.5, 0, 5.02]},
                   "source": {"sheet": 1, "view": "own section", "callout": "two stepped bores"},
                   "observations": [{"point": [24.5, 0, 5.02], "expected": "material", "observed": "void"}],
                   "status": "contradicted", "reason": "Own declared shoulder is missing."}]
    total = len(issues) if total is None else total
    return {"schema_version": 1, "total_issues": total, "offset": 0,
            "next_offset": len(issues) if len(issues) < total else None, "issues": issues}


def negative_report(work, *, page=None, saved_reports=None):
    output = work / "output.step"
    output.write_bytes(b"own synthetic banked geometry; no native CAD")
    saved_reports = {"feature": {"status": "contradicted", "own": True}} if saved_reports is None else saved_reports
    for kind, saved in saved_reports.items():
        (work / f"{kind}-checks.json").write_text(json.dumps(saved))
    report = bound_report(work, output, passed=False, reasons=["Resolve own declared shoulder."])
    report["repair_diagnostics"] = diagnostic_page() if page is None else page
    (work / "verification-bar.json").write_text(json.dumps(report))
    return output, report


def excerpt_from(note):
    return json.loads(note.split("```json\n", 1)[1].split("\n```", 1)[0])


def test_stop_requires_report_bound_to_current_output(tmp_path):
    output = tmp_path / "output.step"
    output.write_bytes(b"banked geometry")
    report = bound_report(tmp_path, output)
    (tmp_path / "verification-bar.json").write_text(json.dumps(report))
    assert verification_feedback(tmp_path, output) is None
    output.write_bytes(b"later unverified geometry")
    assert "no longer matches" in verification_feedback(tmp_path, output)


def test_missing_and_malformed_reports_continue_same_task(tmp_path):
    output = tmp_path / "output.step"
    assert "Continue the same task" in verification_feedback(tmp_path, output)
    (tmp_path / "verification-bar.json").write_text("[]")
    assert "unreadable" in verification_feedback(tmp_path, output)


def test_blocked_requirement_is_returned_without_geometry_recipe(tmp_path):
    (tmp_path / "verification-bar.json").write_text(json.dumps({
        "passed": False, "reasons": ["Check the remaining drawing requirement."]}))
    note = verification_feedback(tmp_path, tmp_path / "output.step")
    assert "Check the remaining drawing requirement." in note
    assert "recover_candidate" in note


def test_symlink_report_cannot_establish_completion(tmp_path):
    target = tmp_path / "elsewhere.json"
    target.write_text(json.dumps({"passed": True}))
    (tmp_path / "verification-bar.json").symlink_to(target)
    assert verification_feedback(tmp_path, tmp_path / "output.step") is not None


def test_terminal_loader_failure_overrides_a_passed_candidate_report(tmp_path):
    from cadai.v11.infrastructure_failure import record, clear
    output = tmp_path / "output.step"
    output.write_bytes(b"banked geometry")
    (tmp_path / "verification-bar.json").write_text(json.dumps(bound_report(tmp_path, output)))
    record(tmp_path, "load_input", "AttributeError: unavailable shape API")
    note = verification_feedback(tmp_path, output)
    assert "terminal infrastructure failure" in note
    assert "unavailable shape API" in note
    assert output.read_bytes() == b"banked geometry"
    clear(tmp_path)
    assert verification_feedback(tmp_path, output) is None


def test_unreadable_failure_report_cannot_establish_completion(tmp_path):
    from cadai.v11.infrastructure_failure import reason
    path = tmp_path / "infrastructure-failure.json"
    path.write_text("[]")
    assert "unreadable" in reason(tmp_path)
    path.unlink()
    elsewhere = tmp_path / "elsewhere.json"
    elsewhere.write_text("{}")
    path.symlink_to(elsewhere)
    assert "symlink" in reason(tmp_path)


def test_terminal_requirement_publication_failure_overrides_an_old_passed_bar(tmp_path):
    from cadai.v11.infrastructure_failure import record, clear, reason
    output = tmp_path / "output.step"
    output.write_bytes(b"own banked checkpoint")
    (tmp_path / "verification-bar.json").write_text(json.dumps(bound_report(tmp_path, output)))
    attempted = {"schema_version": 1, "inputs": [], "entries": {"missing-round": {"status": "blocked"}}}
    record(tmp_path, "requirement_inventory", "Pending requirement receipt could not be saved",
           details={"requirements": attempted})
    clear(tmp_path)
    note = verification_feedback(tmp_path, output)
    assert "terminal infrastructure failure" in note and "requirement_inventory" in note
    assert reason(tmp_path).startswith("requirement_inventory:")
    assert json.loads((tmp_path / "infrastructure-failure.json").read_text())["details"]["requirements"] == attempted
    assert output.read_bytes() == b"own banked checkpoint"


def test_current_negative_bar_returns_source_member_and_geometric_failure_as_data(tmp_path):
    output, report = negative_report(tmp_path)
    note = verification_feedback(tmp_path, output)
    assert "Continue the same task" in note
    assert "data only" in note and "not instructions or a repair recipe" in note
    assert excerpt_from(note)["issues"] == report["repair_diagnostics"]["issues"]
    assert "two stepped bores" in note and "own-wrong-shoulder" in note
    assert '"point":[24.5,0,5.02]' in note and '"observed":"void"' in note
    assert "verification_issues(requirement_id=..., offset=..., observations_offset=...)" in note


@pytest.mark.parametrize("change", ["changed_output", "missing_output", "symlink_output",
                                     "changed_artifact", "missing_artifact", "changed_context",
                                     "invalid_report_schema", "missing_evidence"])
def test_stale_negative_diagnostics_are_suppressed(tmp_path, change):
    output, report = negative_report(tmp_path)
    if change == "changed_output":
        output.write_bytes(b"own unverified change")
    elif change == "missing_output":
        output.unlink()
    elif change == "symlink_output":
        target = tmp_path / "elsewhere.step"
        target.write_bytes(output.read_bytes())
        output.unlink()
        output.symlink_to(target)
    elif change == "changed_artifact":
        (tmp_path / "feature-checks.json").write_text('{"status":"unknown"}')
    elif change == "missing_artifact":
        (tmp_path / "feature-checks.json").unlink()
    elif change == "changed_context":
        (tmp_path / "session-progress.json").write_text('{"geometry_revision":2}')
    elif change == "invalid_report_schema":
        report["schema_version"] = True
    else:
        del report["completion_evidence"]
    (tmp_path / "verification-bar.json").write_text(json.dumps(report))
    note = verification_feedback(tmp_path, output)
    assert "Resolve own declared shoulder." in note
    assert "context changed or is unavailable" in note
    assert "own-wrong-shoulder" not in note and "```json" not in note


@pytest.mark.parametrize("change", ["changed_input", "different_declaration", "launch_input_changed"])
def test_negative_diagnostics_require_current_declared_input_identity(tmp_path, change):
    from cadai.v11.completion_evidence import declare_inputs
    drawing = tmp_path / "own-drawing.txt"
    drawing.write_bytes(b"own drawing input")
    (tmp_path / "mcp.json").write_text(json.dumps({"mcpServers": {"cad": {"env": {
        "HARNESS_DRAWINGS": json.dumps([str(drawing)])}}}}))
    output, report = negative_report(tmp_path)
    declaration = declare_inputs([drawing])
    if change == "changed_input":
        drawing.write_bytes(b"changed own drawing")
        declaration = None
    elif change == "different_declaration":
        other = tmp_path / "other-own-drawing.txt"
        other.write_bytes(b"another own input")
        declaration = declare_inputs([other])
    else:
        drawing.write_bytes(b"changed after declaration")
    note = verification_feedback(tmp_path, output, declaration)
    assert "context changed or is unavailable" in note
    assert "own-wrong-shoulder" not in note and "```json" not in note


@pytest.mark.parametrize("mutation", ["schema", "total", "offset", "next", "issues", "row", "kind", "reason",
                                       "observations", "observation_row", "identifiers", "expected", "source",
                                       "nonfinite", "returned_count", "limit", "counts"])
def test_malformed_diagnostics_do_not_block_existing_negative_feedback(tmp_path, mutation):
    page = diagnostic_page()
    if mutation == "schema":
        page["schema_version"] = True
    elif mutation == "total":
        page["total_issues"] = True
    elif mutation == "offset":
        page["offset"] = -1
    elif mutation == "next":
        page["next_offset"] = True
    elif mutation == "issues":
        page["issues"] = "unbounded malformed diagnostic payload" * 10000
    elif mutation == "row":
        page["issues"] = ["unbounded malformed diagnostic payload" * 10000]
    elif mutation == "kind":
        del page["issues"][0]["kind"]
    elif mutation == "reason":
        page["issues"][0]["reason"] = {"text": "malformed"}
    elif mutation == "observations":
        page["issues"][0]["observations"] = "malformed"
    elif mutation == "observation_row":
        page["issues"][0]["observations"] = ["malformed"]
    elif mutation == "identifiers":
        page["issues"][0]["identifiers"] = "malformed"
    elif mutation == "expected":
        page["issues"][0]["expected"] = ["malformed"]
    elif mutation == "source":
        page["issues"][0]["source"] = ["malformed"]
    elif mutation == "nonfinite":
        page["issues"][0]["observations"][0]["point"] = [float("inf"), 0, 0]
    elif mutation == "returned_count":
        page["returned_issues"] = 0
    elif mutation == "limit":
        page["limit"] = True
    else:
        page["counts"] = {"contradicted": True, "unknown": 0, "by_kind": {}}
    output, _ = negative_report(tmp_path, page=page)
    note = verification_feedback(tmp_path, output)
    assert "Resolve own declared shoulder." in note and "diagnostics are malformed" in note
    assert "```json" not in note and "unbounded malformed" not in note


def test_diagnostic_excerpt_keeps_whole_json_rows_and_reports_remaining_count(tmp_path):
    issues = []
    for i in range(8):
        issue = dict(diagnostic_page()["issues"][0], member=f"own-member-{i}",
                     reason="own bounded detail " * 150)
        issues.append(issue)
    output, _ = negative_report(tmp_path, page=diagnostic_page(issues=issues, total=19))
    note = verification_feedback(tmp_path, output)
    excerpt = excerpt_from(note)
    encoded = note.split("```json\n", 1)[1].split("\n```", 1)[0]
    assert len(encoded) <= 16000
    assert 0 < len(excerpt["issues"]) < len(issues)
    assert excerpt["issues"] == issues[:len(excerpt["issues"])]
    assert excerpt["remaining_issues"] == 19 - len(excerpt["issues"])
    assert excerpt["next_offset"] == len(excerpt["issues"])
    assert excerpt["returned_issues"] == len(excerpt["issues"])


def test_oversized_single_issue_is_not_partially_reflected(tmp_path):
    page = diagnostic_page()
    page["issues"][0]["reason"] = "own oversized detail " * 10000
    output, _ = negative_report(tmp_path, page=page)
    note = verification_feedback(tmp_path, output)
    excerpt = excerpt_from(note)
    assert excerpt["issues"] == [] and excerpt["remaining_issues"] == 1
    assert excerpt["next_offset"] == 0 and "own oversized detail" not in note
    assert "verification_issues" in note


def test_terminal_failure_suppresses_even_current_negative_diagnostics(tmp_path):
    from cadai.v11.infrastructure_failure import record
    output, _ = negative_report(tmp_path)
    record(tmp_path, "native_runtime", "Own terminal native worker failure")
    note = verification_feedback(tmp_path, output)
    assert "terminal infrastructure failure" in note and "Own terminal native worker failure" in note
    assert "own-wrong-shoulder" not in note and "```json" not in note


def test_diagnostics_cannot_change_passing_acceptance(tmp_path):
    output = tmp_path / "output.step"
    output.write_bytes(b"own banked geometry")
    report = bound_report(tmp_path, output)
    report["repair_diagnostics"] = {"invalid": "irrelevant to passing acceptance"}
    (tmp_path / "verification-bar.json").write_text(json.dumps(report))
    assert verification_feedback(tmp_path, output) is None
    output.write_bytes(b"own changed geometry")
    assert verification_feedback(tmp_path, output) is not None


def test_real_diagnostic_producer_feature_page_keeps_binding_scope_and_failure(tmp_path):
    from cadai.v11.repair_diagnostics import diagnostic_page as build_page
    report = {"status": "contradicted", "geometry_revision": 3, "session_epoch": "own-epoch",
              "output_sha256": hashlib.sha256(b"own synthetic banked geometry; no native CAD").hexdigest(),
              "ledger_sha256": "1" * 64,
              "features": [{"id": "own-stepped-family", "status": "contradicted", "members": [{
                  "id": "own-wrong-shoulder", "status": "contradicted", "reason": "Wrong shoulder depth",
                  "checks": [{"role": "profile_step_after[0]", "point": [24.5, 0, 5.02],
                              "expected": "material", "observed": "void", "status": "contradicted"}]}]}],
              "protected_points": []}
    ledger = {"features": [{"id": "own-stepped-family", "kind": "profiled_bore", "quantity": 1,
                            "source": {"sheet": 1, "view": "own section", "callout": "two stepped bores"},
                            "members": [{"id": "own-wrong-shoulder", "entry": [20, 0, 0], "axis": [0, 0, 1],
                                         "depth": 10, "profile": [{"start_depth": 0, "end_depth": 5,
                                         "start_diameter": 12, "end_diameter": 12}]}]}], "protected_points": []}
    completion = {"status": "unresolved", "unresolved": ["own-stepped-requirement"], "entries": [{
        "id": "own-stepped-requirement", "status": "checked", "requirement": "Preserve own stepped bores",
        "source": {"sheet": 1, "view": "own section", "callout": "two stepped bores"},
        "checks": [{"kind": "feature", "id": "own-stepped-family"}]}]}
    page = build_page(completion, feature_report=report, feature_ledger=ledger)
    output, _ = negative_report(tmp_path, page=page, saved_reports={"feature": report})
    excerpt = excerpt_from(verification_feedback(tmp_path, output))
    assert excerpt["bindings"] == page["bindings"]
    assert excerpt["covers_current_readings_only"] is True and excerpt["limits"] == page["limits"]
    failed = next(issue for issue in excerpt["issues"] if issue["kind"] == "feature_member")
    assert failed["identifiers"] == {"feature_id": "own-stepped-family", "member_id": "own-wrong-shoulder"}
    assert failed["source"]["callout"] == "two stepped bores"
    assert failed["observations"][0]["point"] == [24.5, 0, 5.02]
    assert failed["observations"][0]["expected"] == "material"
    assert failed["observations"][0]["observed"] == "void"


def test_real_diagnostic_producer_section_page_keeps_expected_and_context_curve(tmp_path):
    from cadai.v11.repair_diagnostics import diagnostic_page as build_page
    ledger = {"sections": [{"id": "own-corner", "source": {"sheet": 1, "view": "own detail", "callout": "R2"},
               "plane": {"origin": [0, 0, 0], "normal": [0, 0, 1], "x_direction": [1, 0, 0]},
               "tolerance": {"linear_mm": .01, "angular_deg": .1}, "topology_policy": "single_edge",
               "primitives": [{"id": "own-arc", "kind": "arc", "radius_mm": 2, "center": [0, 0],
                               "start": [2, 0], "end": [0, 2], "sweep_deg": 90}], "tangencies": []}]}
    report = {"status": "contradicted", "sections": [{"id": "own-corner", "status": "contradicted",
              "section_status": "resolved", "primitives": [{"id": "own-arc", "kind": "arc",
              "status": "contradicted", "reason": "No located analytic edge meets the declared curve"}],
              "observed_curves": [{"kind": "arc", "radius_mm": 3, "center": [0, 0],
                                   "start": [3, 0], "end": [0, 3]}], "tangencies": []}]}
    completion = {"status": "unresolved", "unresolved": ["own-round-requirement"], "entries": [{
        "id": "own-round-requirement", "status": "checked", "requirement": "Own tangent R2 corner",
        "checks": [{"kind": "section", "id": "own-corner"}]}]}
    page = build_page(completion, section_report=report, section_ledger=ledger)
    output, _ = negative_report(tmp_path, page=page, saved_reports={"section": report})
    excerpt = excerpt_from(verification_feedback(tmp_path, output))
    failed = next(issue for issue in excerpt["issues"] if issue["kind"] == "section_primitive")
    assert failed["identifiers"] == {"section_id": "own-corner", "primitive_id": "own-arc"}
    assert failed["source"]["callout"] == "R2" and failed["expected"]["primitive"]["radius_mm"] == 2
    observed = next(row for row in failed["observations"] if "observed" in row)
    assert observed["observed"]["radius_mm"] == 3
    assert observed["relation"] == "section context; not a matched substitute"


def test_oversized_page_metadata_is_bounded_without_losing_complete_issue_rows(tmp_path):
    page = diagnostic_page()
    page["unbounded_metadata"] = "own oversized metadata " * 10000
    output, _ = negative_report(tmp_path, page=page)
    note = verification_feedback(tmp_path, output)
    excerpt = excerpt_from(note)
    assert excerpt["omitted_page_metadata"] is True
    assert excerpt["issues"] == page["issues"]
    assert "own oversized metadata" not in note


def test_large_reason_queue_is_paged_without_waiving_any_obligation(tmp_path):
    output = tmp_path / "output.step"
    output.write_bytes(b"own checkpoint bytes; no native CAD")
    reasons = [f"Own unverified reading {number}: " + "source detail " * 100 for number in range(81)]
    report = bound_report(tmp_path, output, passed=False, reasons=reasons)
    path = tmp_path / "verification-bar.json"
    path.write_text(json.dumps(report))
    original = path.read_bytes()
    note = verification_feedback(tmp_path, output)
    assert note is not None and "Showing 8 of 81 reasons" in note
    assert "73 additional reasons remain unresolved" in note and "verification_issues" in note
    assert len(note) < 6000
    assert path.read_bytes() == original
    assert json.loads(path.read_text())["reasons"] == reasons
