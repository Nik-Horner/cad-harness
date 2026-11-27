"""Unrelated reading updates do not discard identical saved native evidence."""
import copy
import json
from pathlib import Path

import pytest

from test_v10_dimension_measurements_native import (
    factory, envelope, width_reading, bank_and_check, Box,
)
from test_v10_completion_persistence import server as complete_server


@pytest.mark.parametrize("value", [12, 14])
def test_late_numeric_binding_reuses_native_report_but_still_checks_source_value(factory, monkeypatch, value):
    initial = width_reading(12)
    del initial["measurement"]
    server = factory(envelope(12), [initial])
    _, _, bar = bank_and_check(server, monkeypatch, Box(12, 8, 6))
    assert not bar["passed"]
    original = (server.work / "feature-checks.json").read_bytes()
    old_epoch = server._requirement_epoch
    updated = server._record_dimensions({"dims": [width_reading(value)], "correction": {
        "reason": "Read the own width callout and attach its typed saved-envelope quantity",
        "source": initial["source"]}})
    assert "error" not in updated
    assert server._requirement_epoch != old_epoch
    assert server._completion_status()["entries"][0]["status"] == "stale"
    assert "feature_report" in server._requirement_check_reports()
    checked = server._record_requirements([{
        "id": "own-dimensions", "source": {"sheet": 1, "view": "independently authored section"},
        "requirement": "Preserve the independently authored dimensions", "status": "checked",
        "evidence": "Reconcile the own source width with the retained saved native measurement"}])
    bar = server._write_verification_bar()
    assert bar["passed"] is (value == 12)
    quantity = checked["dimension_coverage"]["readings"][0]["quantity_verification"]
    assert quantity["status"] == ("consistent" if value == 12 else "contradicted")
    assert (server.work / "feature-checks.json").read_bytes() == original
    if value == 12:
        monkeypatch.setattr(server, "_witness_epoch_current",
                            lambda report, kind: report["session_epoch"] == server._requirement_epoch)
        assert not server._write_verification_bar()["passed"]


def bind_contexts(server):
    for kind in ("feature", "section", "edit"):
        report = getattr(server, f"_banked_{kind}_checks")
        report["verification_context"] = server._witness_context(kind)
        (server.work / f"{kind}-checks.json").write_text(json.dumps(report))


def advance_readings(server):
    reading = copy.deepcopy(server.dims[0])
    reading["measurement"]["tolerance"] = .02
    result = server._record_dimensions({"dims": [reading], "correction": {
        "reason": "Re-read the independently authored callout's measurement tolerance",
        "source": reading["source"]}})
    assert "error" not in result


def reconcile(server):
    return server._record_requirements([{
        "id": "details", "source": {"sheet": "edit_instruction", "view": "input datum"},
        "requirement": "Preserve specified details", "status": "checked",
        "evidence": "Reconcile retained owned checks with the changed reading"}])


def test_unrelated_dimension_update_preserves_all_three_owned_report_kinds(complete_server):
    server = complete_server
    bind_contexts(server)
    reports = {kind: (server.work / f"{kind}-checks.json").read_bytes()
               for kind in ("feature", "section", "edit")}
    advance_readings(server)
    assert server._completion_status()["entries"][0]["status"] == "stale"
    assert set(server._requirement_check_reports()) == {"feature_report", "section_report", "material_report"}
    assert not server._write_verification_bar()["passed"]
    assert reconcile(server)["status"] == "reported_checked"
    assert server._write_verification_bar()["passed"]
    for kind, original in reports.items():
        assert (server.work / f"{kind}-checks.json").read_bytes() == original


@pytest.mark.parametrize("damage", ["session", "revision", "bank", "drawing", "input", "instruction",
                                    "feature", "section", "policy", "baseline", "epoch", "missing", "changed", "symlink"])
def test_dependency_damage_never_reuses_a_report(complete_server, monkeypatch, damage):
    server = complete_server
    bind_contexts(server)
    advance_readings(server)
    reconcile(server)
    if damage == "session":
        server._verification_session_epoch += 1
    elif damage == "revision":
        server._build_n += 1
    elif damage == "bank":
        Path(server.out).write_bytes(b"changed saved candidate")
    elif damage in ("drawing", "input"):
        Path(server.drawings[0] if damage == "drawing" else server.input_step).write_bytes(b"changed source")
    elif damage == "instruction":
        monkeypatch.setenv("HARNESS_INSTRUCTION_SHA256", "a" * 64)
    elif damage == "feature":
        server.features["protected_points"][0]["point"][0] += 1
    elif damage == "section":
        server.sections["sections"][0]["primitives"][0]["end"][0] += 1
    elif damage == "baseline":
        server._baseline_frame = "changed"
    else:
        path = server.work / ("edit-policy.json" if damage == "policy" else "section-checks.json")
        if damage == "policy":
            policy = json.loads(path.read_text())
            policy["regions"][0]["max"][0] += 1
            path.write_text(json.dumps(policy))
        elif damage == "missing":
            path.unlink()
        elif damage == "changed":
            report = json.loads(path.read_text())
            report["status"] = "contradicted"
            path.write_text(json.dumps(report))
        elif damage == "epoch":
            server._banked_section_checks["session_epoch"] -= 1
            path.write_text(json.dumps(server._banked_section_checks))
        else:
            target = server.work / "other-checks.json"
            target.write_bytes(path.read_bytes())
            path.unlink()
            path.symlink_to(target)
    assert not server._write_verification_bar()["passed"]


def test_legacy_reports_without_dependencies_stay_stale(complete_server):
    server = complete_server
    advance_readings(server)
    assert server._requirement_check_reports() == {}
    reconcile(server)
    assert not server._write_verification_bar()["passed"]


@pytest.mark.parametrize("kind", ["features", "dimensions"])
def test_successful_unchanged_reading_tool_refreshes_the_actual_bar(complete_server, kind):
    server = complete_server
    server._native_active = False
    bind_contexts(server)
    assert server._write_verification_bar()["passed"]
    args = {"ledger": copy.deepcopy(server.features)} if kind == "features" else {"dims": copy.deepcopy(server.dims)}
    response = server.handle({"id": "own-unchanged-reading", "method": "tools/call",
        "params": {"name": "record_" + kind, "arguments": args}})
    assert not response.get("isError"), response
    assert json.loads((server.work / "verification-bar.json").read_text())["passed"]
