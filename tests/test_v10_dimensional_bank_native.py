"""Own wall/floor contracts survive the feature ledger and real STEP checks."""
import hashlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

build123d = pytest.importorskip("build123d")
from build123d import Box, Pos, export_step, import_step  # noqa: E402
from cadai.v10.feature_witness import validate_ledger  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import harness_v10  # noqa: E402
from verification_loop_v10 import verification_feedback  # noqa: E402


def ledger():
    source = {"sheet": 1, "view": "own section", "callout": "12 by 8 by 6 body, 2 mm floor and side walls"}
    return {"schema_version": 1, "frame": "own-part", "protected_points": [], "features": [
        {"id": "overall", "source": source, "datum": "own-part", "kind": "envelope", "quantity": 1,
         "members": [{"id": "body", "min": [-6, -4, -3], "max": [6, 4, 3], "tolerance_mm": .01}]},
        {"id": "walls", "source": source, "datum": "own-part", "kind": "material_span", "quantity": 2,
         "members": [
             {"id": "side-walls", "origin": [0, 0, 1], "axis": [1, 0, 0], "range": [-7, 7],
              "material_intervals": [[-6, -4], [4, 6]], "tolerance_mm": .01},
             {"id": "floor", "origin": [0, 0, 0], "axis": [0, 0, 1], "range": [-4, 4],
              "material_intervals": [[-3, -1]], "tolerance_mm": .01}]}]}


@pytest.fixture
def server(monkeypatch, tmp_path):
    drawing = tmp_path / "drawing.png"
    drawing.write_bytes(b"independently authored wall and floor readings")
    for key, value in {"HARNESS_WORK": str(tmp_path), "HARNESS_OUT": str(tmp_path / "out.step"),
                       "HARNESS_DRAWINGS": json.dumps([str(drawing)]), "HARNESS_MODE": "gen",
                       "HARNESS_INPUT_STEP": "", "HARNESS_INSTRUCTION_SHA256": ""}.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("HARNESS_DIMS", raising=False)
    monkeypatch.setattr(harness_v10.Server, "_build_tools", lambda self: [])
    srv = harness_v10.Server()
    assert "error" not in srv._call_ours("record_features", {"ledger": ledger()})
    srv._build_n = 3
    srv._read_sheets = {1}
    assert srv._record_requirements([{
        "id": "body-and-cavity", "source": {"sheet": 1, "view": "own section"},
        "requirement": "Authored envelope with the located 2 mm floor and walls",
        "status": "pending", "checks": [{"kind": "feature", "id": "overall"},
                                          {"kind": "feature", "id": "walls"}],
    }])["status"] == "unresolved"
    return srv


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

    # Replace only the MCP import boundary, preserving real native reading,
    # STEP bytes, ledgers, owned reports and completion acceptance.
    monkeypatch.setattr(server, "_read_banked_shape", private_banked_import)
    result = server._verify_features(banked=True)
    assert result["output_sha256"] == digest
    completion = server._record_requirements([{
        "id": "body-and-cavity", "source": {"sheet": 1, "view": "own section"},
        "requirement": "Authored envelope with the located 2 mm floor and walls",
        "status": "checked", "evidence": "Checked the saved own STEP envelope and both located spans",
    }])
    return result, completion, server._write_verification_bar()


def own_shell(floor=2, cavity_width=8):
    cavity_height = 6 - floor
    cavity = Pos(0, 0, floor / 2) * Box(cavity_width, 4, cavity_height)
    return Box(12, 8, 6) - cavity


def test_source_declared_shell_passes_saved_step_span_and_envelope_binding(server, monkeypatch):
    result, completion, bar = bank_and_check(server, monkeypatch, own_shell())
    assert result["status"] == "sampled_consistent", result
    assert completion["status"] == "reported_checked" and bar["passed"] is True
    assert verification_feedback(server.work, Path(server.out)) is None
    report = json.loads((server.work / "feature-checks.json").read_text())
    spans = report["features"][1]["members"]
    assert len(spans) == 2 and all(row["dimensional_check"]["kind"] == "material_span" for row in spans)
    assert bar["repair_diagnostics"]["total_issues"] == 0


@pytest.mark.parametrize("candidate", ["filled", "thick-floor", "wide-cavity", "wrong-envelope"])
def test_valid_shapes_with_wrong_structure_do_not_resolve_the_same_source_contract(server, monkeypatch, candidate):
    shape = Box(12, 8, 6) if candidate == "filled" else own_shell(floor=3) \
        if candidate == "thick-floor" else own_shell(cavity_width=10) \
        if candidate == "wide-cavity" else own_shell() + Pos(6.5, 0, 0) * Box(2, 2, 2)
    result, completion, bar = bank_and_check(server, monkeypatch, shape)
    assert result["status"] == "contradicted", result
    assert completion["status"] == "unresolved" and bar["passed"] is False
    assert verification_feedback(server.work, Path(server.out)) is not None
    page = server._verification_issues({"requirement_id": "body-and-cavity", "limit": 32})
    assert any(row["status"] == "contradicted" and row["observations"] for row in page["issues"])
    if candidate == "filled":
        reports = server._banked_feature_checks["features"]
        assert reports[0]["status"] == "sampled_consistent"
        assert reports[1]["status"] == "contradicted"
        assert any(row["observations"][0].get("kind") == "material_span" for row in page["issues"] if row["observations"])
        walls = next(row for row in page["issues"] if row["identifiers"].get("member_id") == "side-walls")
        assert walls["expected"]["material_intervals"] == [[-6, -4], [4, 6]]
        assert walls["observations"][0]["comparison"]["expected_count"] == 2
        assert walls["observations"][0]["comparison"]["observed_count"] == 1
    elif candidate == "thick-floor":
        floor = next(row for row in page["issues"] if row["identifiers"].get("member_id") == "floor")
        detail = floor["observations"][0]
        assert detail["comparison"]["endpoint_errors"][0]["end_error_mm"] == pytest.approx(1)
        endpoint = next(row for row in floor["observations"] if row.get("kind") == "material_span_endpoint")
        assert endpoint["expected_mm"] == -1 and endpoint["observed_mm"] == pytest.approx(0)
        assert endpoint["status"] == "contradicted"


def test_current_dimension_expectations_survive_correction_and_restart_with_evidence_stale(server):
    changed = ledger()
    changed["features"][1]["members"][1]["material_intervals"] = [[-3, 0]]
    with pytest.raises(ValueError, match="correction"):
        server._call_ours("record_features", {"ledger": changed})
    result = server._call_ours("record_features", {"ledger": changed, "correction": {
        "reason": "Corrected the independently authored floor dimension",
        "source": changed["features"][1]["source"]}})
    assert "error" not in result
    archive = json.loads(Path(result["history_file"]).read_text())
    assert archive["previous"]["features"][1]["members"][1]["material_intervals"] == [[-3, -1]]
    restarted = harness_v10.Server()
    saved = restarted._read_feature_inventory()["ledger"]
    assert saved == validate_ledger(changed) and restarted._banked_feature_checks is None


def test_lost_saved_dimension_check_withholds_observations_and_leaves_fresh_reading_unknown(server, monkeypatch):
    _, _, bar = bank_and_check(server, monkeypatch, own_shell())
    assert bar["passed"]
    (server.work / "feature-checks.json").unlink()
    page = server._verification_issues({"limit": 32})
    rows = [row for row in page["issues"] if row["kind"] == "feature_member"]
    assert len(rows) == 3 and all(row["status"] == "unknown" and not row["observations"] for row in rows)
    assert rows[0]["expected"]["min"] == [-6, -4, -3]
    assert server._write_verification_bar()["passed"] is False


def test_dimension_contracts_cannot_use_bore_fields_or_count_the_same_global_envelope_twice():
    reading = ledger()
    reading["features"][1]["members"][0]["diameter"] = 4
    with pytest.raises(ValueError):
        validate_ledger(reading)
    reading = ledger()
    reading["features"][0]["quantity"] = 2
    reading["features"][0]["members"].append(dict(reading["features"][0]["members"][0], id="duplicate"))
    with pytest.raises(ValueError, match="envelope"):
        validate_ledger(reading)


def test_depth_map_response_states_that_legacy_wall_statistics_are_surface_separation(server, monkeypatch):
    from cadai import see

    def export_file(path, format):
        assert format == "step"
        Path(path).write_bytes(b"own synthetic depth-map export boundary")

    server._bd = SimpleNamespace(_resolve_session=lambda: SimpleNamespace(export_file=export_file))
    monkeypatch.setattr(see, "depth_map", lambda path: {"wall_mm": {"median": 6}})
    result = server._call_ours("depth_map", {})
    assert result["wall_mm"]["median"] == 6
    assert "not material interval thickness" in result["measurement_limits"]
    assert "not summed material thickness" in harness_v10.OURS["depth_map"]["description"]


def known_readings():
    source = ledger()["features"][1]["source"]
    return [{"id": "floor-dimension", "v": 2, "labels": "own shell floor thickness", "source": source,
             "measurement": {"unit": "mm", "tolerance": .01, "expression": {
                 "kind": "feature", "id": "walls", "member_id": "floor", "metric": "interval_length", "index": 0}}},
            {"id": "body-width", "v": 12, "labels": "own shell overall width", "source": source,
             "measurement": {"unit": "mm", "tolerance": .01, "expression": {
                 "kind": "feature", "id": "overall", "member_id": "body", "metric": "extent", "axis": "x"}}}]


def assign_known_readings(server, identities):
    result = server._record_requirements([{
        "id": "body-and-cavity", "source": {"sheet": 1, "view": "own section"},
        "requirement": "Authored envelope with the located 2 mm floor and walls",
        "status": "pending", "dimension_ids": identities,
        "correction": "Connect the authored floor and overall width callouts to their located measurements",
    }])
    assert "error" not in result and result["status"] == "unresolved"


def test_current_native_checks_cannot_clear_an_unassigned_known_dimension(server, monkeypatch):
    recorded = server._call_ours("record_dimensions", {"dims": known_readings()})
    assert "error" not in recorded
    result, completion, bar = bank_and_check(server, monkeypatch, own_shell())
    assert result["status"] == "sampled_consistent"
    assert completion["entries"][0]["status"] == "checked"
    assert completion["dimension_coverage"]["unresolved"] == ["floor-dimension", "body-width"]
    assert completion["status"] == "unresolved" and not bar["passed"]
    assert verification_feedback(server.work, Path(server.out)) is not None
    issues = server._verification_issues({"limit": 32})["issues"]
    dimensions = [row for row in issues if row["kind"] == "dimension"]
    assert len(dimensions) == 2 and all(not row["observations"] for row in dimensions)
    assign_known_readings(server, [row["id"] for row in known_readings()])
    result, completion, bar = bank_and_check(server, monkeypatch, own_shell())
    assert result["status"] == "sampled_consistent"
    assert completion["dimension_coverage"]["status"] == "consistent" and bar["passed"]
    assert verification_feedback(server.work, Path(server.out)) is None


@pytest.mark.parametrize("candidate", ["filled", "thick-floor", "wrong-envelope"])
def test_assigned_known_dimensions_require_consistent_native_owner_checks(server, monkeypatch, candidate):
    assert "error" not in server._call_ours("record_dimensions", {"dims": known_readings()})
    assign_known_readings(server, [row["id"] for row in known_readings()])
    shape = Box(12, 8, 6) if candidate == "filled" else own_shell(floor=3) \
        if candidate == "thick-floor" else own_shell() + Pos(6.5, 0, 0) * Box(2, 2, 2)
    result, completion, bar = bank_and_check(server, monkeypatch, shape)
    assert result["status"] == "contradicted"
    assert completion["dimension_coverage"]["unresolved"] == ["floor-dimension", "body-width"]
    assert not bar["passed"] and verification_feedback(server.work, Path(server.out)) is not None
    issues = server._verification_issues({"requirement_id": "body-and-cavity", "limit": 32})["issues"]
    assert sum(row["kind"] == "dimension" for row in issues) == 2
    assert any(row["status"] == "contradicted" and row["observations"] for row in issues)


def test_new_known_callout_survives_restart_even_when_existing_native_checks_pass(server, monkeypatch):
    server._call_ours("record_dimensions", {"dims": known_readings()})
    assign_known_readings(server, [row["id"] for row in known_readings()])
    assert bank_and_check(server, monkeypatch, own_shell())[2]["passed"]
    added = {"id": "cavity-width", "v": 8, "labels": "own cavity width", "source": known_readings()[0]["source"],
             "measurement": {"unit": "mm", "tolerance": .01, "expression": {
                 "kind": "feature", "id": "walls", "member_id": "side-walls", "metric": "gap_length", "index": 0}}}
    assert "error" not in server._call_ours("record_dimensions", {"dims": [added]})
    result, completion, bar = bank_and_check(server, monkeypatch, own_shell())
    assert result["status"] == "sampled_consistent"
    assert completion["dimension_coverage"]["unresolved"] == ["cavity-width"] and not bar["passed"]
    restarted = harness_v10.Server()
    assert {row["id"] for row in restarted.dims} == {"floor-dimension", "body-width", "cavity-width"}
    restarted._build_n = 3
    restarted._read_sheets = {1}
    restored = restarted._restore_feature_inventory()
    assert "error" not in restored and restarted.features == validate_ledger(ledger())
    result, completion, bar = bank_and_check(restarted, monkeypatch, own_shell())
    assert result["status"] == "sampled_consistent"
    assert completion["dimension_coverage"]["unresolved"] == ["cavity-width"] and not bar["passed"]
    assign_known_readings(restarted, ["floor-dimension", "body-width", "cavity-width"])
    assert bank_and_check(restarted, monkeypatch, own_shell())[2]["passed"]
