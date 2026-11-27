"""Numeric callouts bind to independently authored, saved native STEP facts.

These controls do not use benchmark inputs, model generation or grading. Only
the MCP import boundary is replaced; ledgers, STEP bytes, native measurements,
requirement ownership, persistence and completion acceptance remain real.
"""
import copy
import hashlib
import json
import sys
from pathlib import Path

import pytest

pytest.importorskip("build123d")
from build123d import Box, Pos, export_step, import_step  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import harness_v10  # noqa: E402
from verification_loop_v10 import verification_feedback  # noqa: E402


def source(callout):
    return {"sheet": 1, "view": "independently authored section", "callout": callout}


def envelope(width):
    return {"schema_version": 1, "frame": "own-part", "protected_points": [], "features": [
        {"id": "overall", "source": source("Authored overall box envelope"), "datum": "own-part",
         "kind": "envelope", "quantity": 1, "members": [
             {"id": "body", "min": [-width / 2, -4, -3], "max": [width / 2, 4, 3],
              "tolerance_mm": .01}]}]}


def floor_ledger(floor):
    result = envelope(12)
    result["features"].append({
        "id": "floor", "source": source("Authored hollow box floor thickness"), "datum": "own-part",
        "kind": "material_span", "quantity": 1, "members": [
            {"id": "center-floor", "origin": [0, 0, 0], "axis": [0, 0, 1], "range": [-4, 4],
             "material_intervals": [[-3, -3 + floor]], "tolerance_mm": .01}]})
    return result


def width_reading(value, *, tolerance=.01):
    return {"id": "width-callout", "v": value, "labels": "Authored overall X width",
            "source": source(f"Authored overall X width {value} mm"),
            "measurement": {"unit": "mm", "tolerance": tolerance,
                            "expression": {"kind": "feature", "id": "overall", "member_id": "body",
                                           "metric": "extent", "axis": "x"}}}


def floor_reading(value):
    return {"id": "floor-callout", "v": value, "labels": "Authored center floor thickness",
            "source": source(f"Authored center floor thickness {value} mm"),
            "measurement": {"unit": "mm", "tolerance": .01,
                            "expression": {"kind": "feature", "id": "floor", "member_id": "center-floor",
                                           "metric": "interval_length", "index": 0}}}


@pytest.fixture
def factory(monkeypatch, tmp_path):
    drawing = tmp_path / "drawing.png"
    drawing.write_bytes(b"independently authored numeric dimension controls")
    for key, value in {"HARNESS_WORK": str(tmp_path), "HARNESS_OUT": str(tmp_path / "out.step"),
                       "HARNESS_DRAWINGS": json.dumps([str(drawing)]), "HARNESS_MODE": "gen",
                       "HARNESS_INPUT_STEP": "", "HARNESS_INSTRUCTION_SHA256": ""}.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("HARNESS_DIMS", raising=False)
    monkeypatch.setattr(harness_v10.Server, "_build_tools", lambda self: [])

    def make(ledger, readings, checks=None):
        server = harness_v10.Server()
        assert "error" not in server._call_ours("record_features", {"ledger": ledger})
        assert "error" not in server._call_ours("record_dimensions", {"dims": readings})
        server._build_n = 3
        server._read_sheets = {1}
        if checks is None:
            checks = [{"kind": "feature", "id": row["id"]} for row in ledger["features"]]
        recorded = server._record_requirements([{
            "id": "own-dimensions", "source": {"sheet": 1, "view": "independently authored section"},
            "requirement": "Preserve the independently authored dimensions",
            "status": "pending", "checks": checks,
            "dimension_ids": [row["id"] for row in readings],
        }])
        assert "error" not in recorded and recorded["status"] == "unresolved"
        return server

    return make


def bank_and_check(server, monkeypatch, shape):
    output = Path(server.out)
    assert export_step(shape, str(output))
    digest = hashlib.sha256(output.read_bytes()).hexdigest()
    server._banked_revision = server._build_n
    server._banked_sha256 = digest
    (server.work / "bank-receipt.json").write_text(json.dumps({
        "output_path": str(output.resolve()), "sha256": digest}))

    def private_banked_import():
        assert hashlib.sha256(output.read_bytes()).hexdigest() == digest
        return import_step(str(output)), digest

    monkeypatch.setattr(server, "_read_banked_shape", private_banked_import)
    checked = server._verify_features(banked=True)
    assert checked["output_sha256"] == digest
    completion = server._record_requirements([{
        "id": "own-dimensions", "source": {"sheet": 1, "view": "independently authored section"},
        "requirement": "Preserve the independently authored dimensions", "status": "checked",
        "evidence": "Read native envelope and located material intervals from the saved own STEP",
    }])
    return checked, completion, server._write_verification_bar()


def dimension(completion, identity):
    return next(row for row in completion["dimension_coverage"]["readings"] if row["id"] == identity)


def own_shell(floor):
    return Box(12, 8, 6) - Pos(0, 0, floor / 2) * Box(8, 4, 6 - floor)


@pytest.mark.parametrize("source_width,declared_width,actual_width,passes", [
    (14, 12, 12, False), (12, 14, 14, False), (12, 12, 12, True), (14, 14, 14, True),
])
def test_source_number_and_positive_native_envelope_must_agree(
        factory, monkeypatch, source_width, declared_width, actual_width, passes):
    server = factory(envelope(declared_width), [width_reading(source_width)])
    report, completion, bar = bank_and_check(server, monkeypatch, Box(actual_width, 8, 6))
    assert report["status"] == "sampled_consistent"
    assert completion["entries"][0]["status"] == "checked"
    assert completion["entries"][0]["verification"]["status"] == "consistent"
    row = dimension(completion, "width-callout")
    quantity = row["quantity_verification"]
    assert quantity["status"] == ("consistent" if passes else "contradicted"), quantity
    assert quantity["source_value"] == source_width
    assert quantity["expected_value"] == declared_width
    assert quantity["observed_value"] == pytest.approx(actual_width)
    assert quantity["unit"] == "mm" and quantity["tolerance"] == .01
    assert 0 < quantity["native_resolution"] < .01
    assert row["measurement"] == width_reading(source_width)["measurement"]
    assert bar["passed"] is passes
    assert (verification_feedback(server.work, Path(server.out)) is None) is passes
    assert completion["status"] == ("reported_checked" if passes else "unresolved")


@pytest.mark.parametrize("source_floor,declared_floor,actual_floor,passes", [
    (2, 3, 3, False), (3, 2, 2, False), (2, 2, 2, True), (3, 3, 3, True),
])
def test_numeric_floor_reading_requires_native_material_interval_length(
        factory, monkeypatch, source_floor, declared_floor, actual_floor, passes):
    server = factory(floor_ledger(declared_floor), [floor_reading(source_floor)])
    report, completion, bar = bank_and_check(server, monkeypatch, own_shell(actual_floor))
    assert report["status"] == "sampled_consistent"
    assert completion["entries"][0]["status"] == "checked"
    quantity = dimension(completion, "floor-callout")["quantity_verification"]
    assert quantity["status"] == ("consistent" if passes else "contradicted"), quantity
    assert quantity["source_value"] == source_floor
    assert quantity["expected_value"] == declared_floor
    assert quantity["observed_value"] == pytest.approx(actual_floor)
    assert 0 < quantity["native_resolution"] < .01
    assert bar["passed"] is passes


def test_inconsistent_native_envelope_cannot_supply_a_positive_numeric_observation(factory, monkeypatch):
    server = factory(envelope(12), [width_reading(12)])
    report, completion, bar = bank_and_check(server, monkeypatch, Box(14, 8, 6))
    assert report["status"] == "contradicted"
    assert completion["entries"][0]["verification"]["status"] == "contradicted"
    assert dimension(completion, "width-callout")["status"] != "consistent"
    assert not bar["passed"]


def test_geometric_tolerance_cannot_hide_disagreement_between_recorded_nominal_values(factory, monkeypatch):
    server = factory(envelope(13.5), [width_reading(14, tolerance=.99)])
    report, completion, bar = bank_and_check(server, monkeypatch, Box(13.5, 8, 6))
    assert report["status"] == "sampled_consistent"
    assert completion["entries"][0]["status"] == "checked"
    quantity = dimension(completion, "width-callout")["quantity_verification"]
    assert quantity["source_value"] == 14 and quantity["expected_value"] == 13.5
    assert quantity["observed_value"] == pytest.approx(13.5) and quantity["tolerance"] == .99
    assert quantity["expected_status"] == quantity["status"] == "contradicted"
    assert quantity["observed_status"] == "consistent"
    assert quantity["expected_error"] == .5 and not bar["passed"]


def test_native_resolution_cannot_clear_an_unresolvable_source_tolerance(factory, monkeypatch):
    server = factory(envelope(12), [width_reading(12, tolerance=1e-12)])
    report, completion, bar = bank_and_check(server, monkeypatch, Box(12, 8, 6))
    assert report["status"] == "sampled_consistent"
    assert completion["entries"][0]["status"] == "checked"
    quantity = dimension(completion, "width-callout")["quantity_verification"]
    assert quantity["status"] == "unknown" and quantity["observed_status"] == "unknown"
    assert quantity["native_resolution"] > quantity["tolerance"]
    assert not bar["passed"]


def test_positive_unowned_check_cannot_supply_another_requirement_numeric_value(factory, monkeypatch):
    server = factory(floor_ledger(2), [floor_reading(2)], checks=[{"kind": "feature", "id": "overall"}])
    report, completion, bar = bank_and_check(server, monkeypatch, own_shell(2))
    assert report["status"] == "sampled_consistent"
    assert completion["entries"][0]["status"] == "checked"
    quantity = dimension(completion, "floor-callout")["quantity_verification"]
    assert quantity["status"] == "unknown" and not quantity["checks"]
    assert not bar["passed"]


def test_declared_units_cannot_relabel_a_native_mm_extent_as_degrees(factory, monkeypatch):
    reading = width_reading(12)
    reading["measurement"]["unit"] = "deg"
    server = factory(envelope(12), [reading])
    report, completion, bar = bank_and_check(server, monkeypatch, Box(12, 8, 6))
    assert report["status"] == "sampled_consistent"
    assert completion["entries"][0]["status"] == "checked"
    assert dimension(completion, "width-callout")["quantity_verification"]["status"] == "unknown"
    assert not bar["passed"]


def test_known_unbound_numeric_callout_cannot_clear_on_positive_geometry(factory, monkeypatch):
    reading = width_reading(12)
    del reading["measurement"]
    server = factory(envelope(12), [reading])
    report, completion, bar = bank_and_check(server, monkeypatch, Box(12, 8, 6))
    assert report["status"] == "sampled_consistent"
    assert completion["entries"][0]["status"] == "checked"
    assert dimension(completion, "width-callout")["status"] == "unknown"
    assert not bar["passed"]


def test_source_corrected_numeric_reading_stales_receipts_and_requires_rechecking(factory, monkeypatch):
    server = factory(envelope(12), [width_reading(14)])
    assert bank_and_check(server, monkeypatch, Box(12, 8, 6))[2]["passed"] is False
    refused = server._call_ours("record_dimensions", {"dims": [width_reading(12)]})
    assert "correction" in refused["error"]
    epoch = server._requirement_epoch
    corrected = server._call_ours("record_dimensions", {"dims": [width_reading(12)], "correction": {
        "reason": "Correct the independently authored width transcription", "source": width_reading(12)["source"]}})
    assert "error" not in corrected and server._requirement_epoch != epoch
    history = json.loads(Path(corrected["history_file"]).read_text())
    assert history["previous"]["dimensions"][0]["v"] == 14
    assert history["current"]["dimensions"][0]["v"] == 12
    assert server._completion_status()["entries"][0]["status"] == "stale"
    assert not server._write_verification_bar()["passed"]
    _, completion, bar = bank_and_check(server, monkeypatch, Box(12, 8, 6))
    assert dimension(completion, "width-callout")["quantity_verification"]["status"] == "consistent"
    assert bar["passed"]


def test_binding_change_requires_sourced_correction_and_cannot_reuse_old_positive_bar(factory, monkeypatch):
    server = factory(envelope(12), [width_reading(12)])
    assert bank_and_check(server, monkeypatch, Box(12, 8, 6))[2]["passed"]
    changed = copy.deepcopy(width_reading(12))
    changed["measurement"]["expression"]["axis"] = "y"
    assert "correction" in server._call_ours("record_dimensions", {"dims": [changed]})["error"]
    corrected = server._call_ours("record_dimensions", {"dims": [changed], "correction": {
        "reason": "Reassociate the own source with its authored Y extent", "source": changed["source"]}})
    assert "error" not in corrected
    assert server._completion_status()["entries"][0]["status"] == "stale"
    assert not server._write_verification_bar()["passed"]
    _, completion, bar = bank_and_check(server, monkeypatch, Box(12, 8, 6))
    quantity = dimension(completion, "width-callout")["quantity_verification"]
    assert quantity["status"] == "contradicted" and quantity["expected_value"] == 8
    assert quantity["observed_value"] == pytest.approx(8)
    assert not bar["passed"]


def test_numeric_binding_and_source_value_survive_restart_with_current_recheck(factory, monkeypatch):
    server = factory(envelope(12), [width_reading(14)])
    assert not bank_and_check(server, monkeypatch, Box(12, 8, 6))[2]["passed"]
    restarted = harness_v10.Server()
    assert restarted.dims == server.dims
    assert restarted.dims[0]["measurement"] == width_reading(14)["measurement"]
    restarted._build_n = 3
    restarted._read_sheets = {1}
    assert "error" not in restarted._restore_feature_inventory()
    report, completion, bar = bank_and_check(restarted, monkeypatch, Box(12, 8, 6))
    assert report["status"] == "sampled_consistent"
    assert completion["entries"][0]["status"] == "checked"
    quantity = dimension(completion, "width-callout")["quantity_verification"]
    assert quantity["status"] == "contradicted" and quantity["source_value"] == 14
    assert quantity["expected_value"] == 12 and quantity["observed_value"] == pytest.approx(12)
    assert not bar["passed"]


def test_missing_current_report_withholds_previously_measured_numeric_facts(factory, monkeypatch):
    server = factory(envelope(12), [width_reading(12)])
    assert bank_and_check(server, monkeypatch, Box(12, 8, 6))[2]["passed"]
    (server.work / "feature-checks.json").unlink()
    completion = server._completion_status()
    row = dimension(completion, "width-callout")
    assert row["status"] == "unknown"
    assert "observed_value" not in row["quantity_verification"]
    assert not server._write_verification_bar()["passed"]
