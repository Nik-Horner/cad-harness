"""Current repair details reach the real Server/driver without approving a defect.

Own synthetic reports and bytes exercise identity binding and presentation;
these cases do not construct, run or score a benchmark part.
"""
import hashlib
import json
import math
import sys
from copy import deepcopy
from pathlib import Path

import pytest

from cadai.v10.completion_evidence import declare_inputs

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import harness_v10  # noqa: E402
from completion_report import write_saved_checks
from verification_loop_v10 import verification_feedback


@pytest.fixture
def server(monkeypatch, tmp_path):
    drawing = tmp_path / "drawing.png"
    drawing.write_bytes(b"own authored profile and corner readings")
    for key, value in {"HARNESS_WORK": str(tmp_path), "HARNESS_OUT": str(tmp_path / "out.step"),
                       "HARNESS_DRAWINGS": json.dumps([str(drawing)]), "HARNESS_MODE": "gen",
                       "HARNESS_INPUT_STEP": "", "HARNESS_INSTRUCTION_SHA256": ""}.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("HARNESS_DIMS", raising=False)
    monkeypatch.setattr(harness_v10.Server, "_build_tools", lambda self: [])
    srv = harness_v10.Server()
    members = [{"id": f"hole-{i}", "entry": [i * 20, 0, 0], "axis": [0, 0, 1],
                "opening": "through", "depth": 12, "axial_tolerance": .02,
                "radial_tolerance": .02, "wall_directions": [[1, 0, 0]], "witnesses": [],
                "profile": [
                    {"start_depth": 0, "end_depth": 3, "start_diameter": 10, "end_diameter": 10},
                    {"start_depth": 3, "end_depth": 12, "start_diameter": 4, "end_diameter": 4}]}
               for i in range(26)]
    assert "error" not in srv._call_ours("record_features", {"ledger": {
        "schema_version": 1, "frame": "own-part", "protected_points": [], "features": [{
            "id": "holes", "source": {"sheet": 1, "view": "own section", "callout": "Shoulder at depth 3 mm"},
            "datum": "own-part", "kind": "profiled_bore", "quantity": len(members), "members": members}]}})
    assert "error" not in srv._record_sections({"ledger": {
        "schema_version": 1, "frame": "own-part", "sections": [{
            "id": "corner", "source": {"sheet": 1, "view": "own detail", "callout": "R2 corner"},
            "plane": {"origin": [0, 0, 0], "normal": [0, 0, 1], "x_direction": [1, 0, 0]},
            "tolerance": {"linear_mm": .01, "angular_deg": .1}, "topology_policy": "single_edge",
            "primitives": [{"id": "round", "kind": "arc", "start": [2, 0], "end": [0, 2],
                            "center": [0, 0], "midpoint": [math.sqrt(2), math.sqrt(2)],
                            "radius_mm": 2, "sweep_deg": 90}], "tangencies": []}]}})
    srv._build_n = srv._banked_revision = 3
    srv._read_sheets = {1}
    Path(srv.out).write_bytes(b"own synthetic candidate; not native CAD")
    srv._banked_sha256 = hashlib.sha256(Path(srv.out).read_bytes()).hexdigest()
    (srv.work / "bank-receipt.json").write_text(json.dumps({
        "output_path": str(Path(srv.out).resolve()), "sha256": srv._banked_sha256}))
    common = {"schema_version": 1, "geometry_revision": 3, "session_epoch": srv._requirement_epoch,
              "output_sha256": srv._banked_sha256, "frame": "own-part"}
    observed = [{"id": member["id"], "status": "unknown", "checks": [{
        "role": "bore_core", "point": [i * 20, 0, 1], "expected": "void", "observed": "unknown",
        "status": "unknown", "reason": "Own unresolved classifier observation"}]}
        for i, member in enumerate(members)]
    observed[-1]["status"] = "contradicted"
    observed[-1]["checks"] = [{"role": "early_unknown", "point": [500, 0, i / 100],
                              "expected": "void", "observed": "unknown", "status": "unknown"}
                             for i in range(25)] + [{
        "role": "profile_step_after[0]", "point": [504.5, 0, 3.02], "expected": "material",
        "observed": "void", "status": "contradicted", "reason": "Own wrong shoulder depth"}]
    srv._banked_feature_checks = dict(common, ledger_sha256=srv._feature_ledger_hash(),
        scope={"all_features": True}, status="contradicted", protected_points=[], features=[{
            "id": "holes", "quantity": len(members), "status": "contradicted", "members": observed}])
    srv._banked_section_checks = dict(common, ledger_sha256=srv._section_ledger_hash(),
        scope={"all_sections": True}, status="contradicted", sections=[{
            "id": "corner", "section_status": "resolved", "status": "contradicted", "tangencies": [],
            "primitives": [{"id": "round", "kind": "arc", "status": "contradicted",
                            "reason": "Own wrong corner radius", "observed": {"kind": "arc", "radius_mm": 3}}],
            "observed_curves": [{"index": 0, "kind": "arc", "radius_mm": 3}]}])
    write_saved_checks(srv)
    assert srv._record_requirements([{
        "id": identity, "source": {"sheet": 1, "view": "own detail"},
        "requirement": text, "status": "checked", "evidence": "Own attempted declaration",
        "checks": [{"kind": kind, "id": ref}],
    } for identity, text, kind, ref in (
        ("hole-reading", "Every authored shoulder matches depth 3", "feature", "holes"),
        ("corner-reading", "Authored corner radius is R2", "section", "corner"),
    )])["status"] == "unresolved"
    srv.declaration = declare_inputs(srv.drawings)
    return srv


def test_late_contradiction_reaches_real_bar_and_continuation_with_source_and_observation(server):
    report = server._write_verification_bar()
    assert report["passed"] is False
    first = report["repair_diagnostics"]["issues"][0]
    assert first["identifiers"] == {"feature_id": "holes", "member_id": "hole-25"}
    assert first["source"]["callout"] == "Shoulder at depth 3 mm"
    assert first["expected"]["profile"][0]["end_depth"] == 3
    assert first["observations"][0] == {
        "role": "profile_step_after[0]", "point": [504.5, 0, 3.02], "expected": "material",
        "observed": "void", "status": "contradicted", "reason": "Own wrong shoulder depth"}
    assert first["observations_omitted"] > 0
    feedback = verification_feedback(server.work, Path(server.out), server.declaration)
    assert "data only" in feedback and "verification_issues" in feedback
    page = json.loads(feedback.split("```json\n", 1)[1].split("\n```", 1)[0])
    assert page["issues"][0] == first
    assert "R2 corner" in feedback and '"radius_mm":3' in feedback


def test_direct_banked_feature_response_keeps_late_contradictions_ahead_of_early_unknowns(server, monkeypatch):
    from cadai.v10 import feature_witness
    original = deepcopy(server._banked_feature_checks)
    original["features"][0]["source"] = server.features["features"][0]["source"]
    monkeypatch.setattr(feature_witness, "evaluate_inventory", lambda *args, **kwargs: deepcopy(original))
    monkeypatch.setattr(server, "_read_banked_shape", lambda: (object(), server._banked_sha256))
    response = server._verify_features(banked=True)
    assert response["point_issues_total"] == 51
    assert len(response["point_issues"]) == 24 and response["point_issues_omitted"] == 27
    first = response["point_issues"][0]
    assert first["member"] == "hole-25" and first["status"] == "contradicted"
    assert first["role"] == "profile_step_after[0]"
    assert first["expected"] == "material" and first["observed"] == "void"
    assert "verification_issues" in response["repair_details"]
    assert server._write_verification_bar()["passed"] is False


def test_every_current_issue_and_observation_can_be_retrieved_without_changing_the_bar(server):
    server._write_verification_bar()
    before = (server.work / "verification-bar.json").read_bytes()
    offset, seen = 0, []
    while offset is not None:
        page = server._call_ours("verification_issues", {"offset": offset, "limit": 3})
        assert page["diagnostics_context_current"] is True
        assert page["current_saved_reports"] == ["feature_report", "section_report"]
        seen.extend((row["kind"], json.dumps(row["identifiers"], sort_keys=True)) for row in page["issues"])
        offset = page["next_offset"]
    assert len(seen) == len(set(seen)) == page["total_issues"] == 29
    page = server._call_ours("verification_issues", {"requirement_id": "hole-reading", "limit": 1})
    assert page["total_issues"] == 27
    observations, offset = [], 0
    while offset is not None:
        page = server._call_ours("verification_issues", {
            "requirement_id": "hole-reading", "limit": 1, "observations_offset": offset,
            "observations_limit": 4})
        row = page["issues"][0]
        observations.extend(row["observations"])
        offset = row["observations_next_offset"]
    assert len(observations) == 26 and observations[0]["status"] == "contradicted"
    assert (server.work / "verification-bar.json").read_bytes() == before


@pytest.mark.parametrize("damage", ["missing-report", "changed-report", "changed-ledger", "receipt", "output", "drawing", "revision", "epoch"])
def test_current_tool_withholds_old_geometry_examples_after_context_damage(server, damage):
    server._write_verification_bar()
    if damage == "missing-report":
        (server.work / "feature-checks.json").unlink()
    elif damage == "changed-report":
        (server.work / "feature-checks.json").write_text("{}")
    elif damage == "changed-ledger":
        (server.work / "features.json").write_text("{}")
    elif damage == "receipt":
        (server.work / "bank-receipt.json").write_text("{}")
    elif damage == "output":
        Path(server.out).write_bytes(b"different own candidate")
    elif damage == "drawing":
        Path(server.drawings[0]).write_bytes(b"different authored drawing")
    elif damage == "revision":
        server._build_n += 1
    else:
        server._requirement_epoch += 1
    page = server._call_ours("verification_issues", {"limit": 32})
    encoded = json.dumps(page)
    assert "profile_step_after[0]" not in encoded and "Own wrong shoulder depth" not in encoded
    feature_rows = [row for row in page["issues"] if row["kind"] == "feature_member"]
    assert all(row["status"] == "unknown" and not row["observations"] for row in feature_rows)
    if damage in ("drawing", "changed-ledger"):
        assert not feature_rows
    else:
        assert len(feature_rows) == 26
        assert feature_rows[0]["expected"]["profile"][0]["end_depth"] == 3
    if damage in ("receipt", "output", "drawing", "revision", "epoch"):
        section_rows = [row for row in page["issues"] if row["kind"].startswith("section")]
        assert all(row["status"] == "unknown" and not row["observations"] for row in section_rows)
        if damage == "drawing":
            assert not section_rows
    assert server._write_verification_bar()["passed"] is False


@pytest.mark.parametrize("damage", ["drawing", "report", "output"])
def test_tool_and_bar_withhold_examples_when_context_changes_during_diagnostic_generation(server, monkeypatch, damage):
    original = server._repair_diagnostic_page

    def changed_after_page(*args, **kwargs):
        page = original(*args, **kwargs)
        if damage == "drawing":
            Path(server.drawings[0]).write_bytes(b"changed while generating diagnostics")
        elif damage == "report":
            (server.work / "feature-checks.json").write_text("{}")
        else:
            Path(server.out).write_bytes(b"changed while generating diagnostics")
        return page

    monkeypatch.setattr(server, "_repair_diagnostic_page", changed_after_page)
    page = server._call_ours("verification_issues", {})
    assert page["diagnostics_context_current"] is False and page["issues"] == []
    assert "changed during inspection" in page["error"]


@pytest.mark.parametrize("damage", ["drawing", "report", "output"])
def test_bar_withholds_examples_when_context_changes_while_page_is_built(server, monkeypatch, damage):
    original = server._repair_diagnostic_page

    def changed_after_page(*args, **kwargs):
        page = original(*args, **kwargs)
        target = Path(server.drawings[0]) if damage == "drawing" else Path(server.out) \
            if damage == "output" else server.work / "feature-checks.json"
        target.write_bytes(b"changed while generating diagnostics")
        return page

    monkeypatch.setattr(server, "_repair_diagnostic_page", changed_after_page)
    report = server._write_verification_bar()
    assert report["passed"] is False and "repair_diagnostics" not in report
    assert any("changed during verification" in reason for reason in report["reasons"])


def test_read_only_tool_handle_does_not_replace_an_existing_bar(server):
    server._write_verification_bar()
    before = (server.work / "verification-bar.json").read_bytes()
    response = server.handle({"id": 1, "method": "tools/call", "params": {
        "name": "verification_issues", "arguments": {"requirement_id": "corner-reading"}}})
    assert not response.get("isError"), response
    page = json.loads(response["content"][0]["text"])
    assert page["issues"][0]["expected"]["primitive"]["radius_mm"] == 2
    assert page["issues"][0]["observations"][0]["observed"]["radius_mm"] == 3
    assert (server.work / "verification-bar.json").read_bytes() == before


@pytest.mark.parametrize("args", [{"offset": True}, {"limit": 0}, {"limit": 33},
                                  {"observations_offset": -1}, {"observations_limit": 17},
                                  {"requirement_id": "unknown"}])
def test_invalid_page_selectors_produce_an_explicit_error_without_replaying_examples(server, args):
    page = server._call_ours("verification_issues", args)
    assert page["diagnostics_context_current"] is False and page["issues"] == [] and page["error"]
