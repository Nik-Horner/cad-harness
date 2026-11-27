"""Actual fillet worker path on a constructed box; no fixtures or model calls."""
import hashlib
import json
import math
import os
from pathlib import Path
import sys

import pytest

from cadai.v10.mcp_supervisor import Supervisor
from cadai.v10.native_runtime import fingerprint
from cadai.v10.runtime_evidence import prepare_expected, verify_native_evidence
from cadai.v10.section_witness import evaluate, validate_ledger

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("repair", [False, True])
def test_actual_worker_fillets_declared_corner_and_binds_the_saved_step(tmp_path, monkeypatch, repair):
    if sys.platform not in ("darwin", "linux"):
        pytest.skip("mapped-file provenance is explicitly unsupported on this platform")
    bd = pytest.importorskip("build123d")
    if not (ROOT / "vendor_v10/build123d_mcp").is_dir():
        pytest.skip("v10 MCP dependency is absent")
    source, output = tmp_path / "input.step", tmp_path / "output.step"
    bd.export_step(bd.Box(28, 24, 16), source)
    source_bytes = source.read_bytes()
    instruction = "Round the +X/+Y vertical corner of the centered 28 x 24 x 16 mm box with R2, tangent to both adjoining straight walls."
    instruction_sha256 = hashlib.sha256(instruction.encode("utf-8")).hexdigest()
    ledger = {"schema_version": 1, "frame": "constructed_input", "sections": [{
        "id": "plus_x_plus_y_corner",
        "source": {"sheet": "edit_instruction", "view": "mid-height XY section",
                   "callout": instruction},
        "plane": {"origin": [0, 0, 0], "normal": [0, 0, 1], "x_direction": [1, 0, 0]},
        "tolerance": {"linear_mm": .01, "angular_deg": .1},
        "topology_policy": "single_edge",
        "primitives": [
            {"id": "round", "kind": "arc", "center": [12, 10], "radius_mm": 2,
             "start": [14, 10], "midpoint": [12 + math.sqrt(2), 10 + math.sqrt(2)],
             "end": [12, 12], "sweep_deg": 90},
            {"id": "plus_x_wall", "kind": "line", "start": [14, -12], "end": [14, 10]},
            {"id": "plus_y_wall", "kind": "line", "start": [12, 12], "end": [-14, 12]}],
        "tangencies": [
            {"id": "wall_x_round", "first": "plus_x_wall", "second": "round", "point": [14, 10]},
            {"id": "round_wall_y", "first": "round", "second": "plus_y_wall", "point": [12, 12]}]}]}
    ledger_before = json.dumps(ledger, sort_keys=True)
    monkeypatch.delenv("V10_NATIVE_EXPECTED_SHA256", raising=False)
    expected = prepare_expected(tmp_path)
    environment = {key: value for key, value in os.environ.items()
                   if not key.startswith(("HARNESS_", "V7_", "V10_"))}
    environment.update(HARNESS_WORK=str(tmp_path), HARNESS_OUT=str(output),
                       HARNESS_NATIVE_EXPECTED=str(tmp_path / "native-runtime-expected.json"),
                       V10_NATIVE_EXPECTED_SHA256=fingerprint(expected),
                       HARNESS_DRAWINGS="[]", HARNESS_PNG="", HARNESS_INPUT_STEP=str(source),
                       HARNESS_MODE="edit", HARNESS_FIXTURE="_constructed_fillet_native_unit",
                       HARNESS_INSTRUCTION_SHA256=instruction_sha256,
                       HARNESS_EXEC_TIMEOUT="0", BUILD123D_IN_PROCESS="1",
                       PYTHONPATH=str(ROOT / "vendor_v10"))
    supervisor = Supervisor([sys.executable, str(ROOT / "scripts/harness_v10.py"), "--kernel-worker"],
                            ROOT, tmp_path, environment=environment)

    def call(identity, name, arguments):
        response = supervisor.handle({"id": identity, "method": "tools/call",
                                      "params": {"name": name, "arguments": arguments}})
        assert "error" not in response, response
        result = response["result"]
        assert result.get("isError") is not True, response
        text = [block["text"] for block in result["content"] if block.get("type") == "text"
                and not block["text"].startswith("VERIFICATION WORKFLOW ")]
        assert len(text) == 1, response
        if name in ("execute", "analyze"):
            assert text[0].startswith("OK"), response
            return {"executed": True}
        report = json.loads(text[0])
        assert isinstance(report, dict) and not report.get("error"), report
        return report

    try:
        initialized = supervisor.handle({"id": 1, "method": "initialize"})
        assert "error" not in initialized, initialized
        call(2, "load_input", {})
        inspection = call(3, "inspect_geometry", {"object_name": "part", "kind": "edges", "limit": 128})
        assert inspection["next_offset"] is None
        assert inspection["summary"]["valid"] is True
        assert inspection["summary"]["solids"] == 1
        corners = [row for row in inspection["rows"]
                   if row["geometry_type"] == "LINE"
                   and row["center_mm"] == pytest.approx([14, 12, 0], abs=1e-6)
                   and row["length_mm"] == pytest.approx(16, abs=1e-6)]
        assert len(corners) == 1, inspection
        digest = inspection["native_content_sha256"]
        assert isinstance(digest, str) and len(digest) == 64
        call(40, "analyze", {"code": "source_reading = " + repr(ledger)})
        after_diagnostic = call(41, "inspect_geometry", {"object_name": "part"})
        assert after_diagnostic["geometry_revision"] == inspection["geometry_revision"]
        assert after_diagnostic["native_content_sha256"] == digest
        call(44, "record_requirements", {"entries": [{
            "id": "requested-corner", "source": ledger["sections"][0]["source"],
            "requirement": instruction, "status": "pending", "dimension_ids": [],
            "checks": [{"kind": "section", "id": "plus_x_plus_y_corner"}]}]})
        failed = supervisor.handle({"id": 42, "method": "tools/call", "params": {
            "name": "execute", "arguments": {"code": "debug_only = 1\nraise ValueError('constructed failure')"}}})
        assert failed["result"]["isError"] is True
        after_failure = call(43, "inspect_geometry", {"object_name": "part"})
        assert after_failure["geometry_revision"] == inspection["geometry_revision"] + 1
        assert after_failure["native_content_sha256"] == digest
        recorded = call(4, "record_sections", {"ledger_variable": "source_reading"})
        assert recorded["recorded"] == 1 and recorded["primitives"] == 3 and recorded["tangencies"] == 2
        fillet = call(5, "apply_fillet", {"var": "part", "radius": 2,
                                       "edge_indices": [corners[0]["index"]],
                                       "native_content_sha256": digest,
                                       "section_ids": ["plus_x_plus_y_corner"]})
        assert fillet["committed"] is True and fillet["status"] == "consistent", fillet
        assert fillet["native_call_executed"] is True and fillet["native_completed"] is True
        assert fillet["source_preserved"] is True
        assert fillet["source_native_content_sha256"] == digest
        assert fillet["section_checks"]["status"] == "consistent"
        assert fillet["edge_section_bindings"][0]["requested_edge_index"] == corners[0]["index"]
        evidence = Path(fillet["evidence_file"])
        assert hashlib.sha256(evidence.read_bytes()).hexdigest() == fillet["evidence_sha256"]
        assert json.loads(evidence.read_text())["committed"] is True
        if repair:
            faces = call(6, "inspect_geometry", {"object_name": "part", "kind": "faces",
                                                  "geometry_type": "CYLINDER", "include_adjacency": True})
            assert len(faces["rows"]) == 1 and faces["adjacency"]["complete"] is True
            removed = call(7, "apply_defeature", {"face_indices": [faces["rows"][0]["index"]],
                                                  "native_content_sha256": faces["native_content_sha256"]})
            assert removed["committed"] is True and removed["deleted_face_count"] == 1
            fresh = call(8, "inspect_geometry", {"object_name": "part", "kind": "edges", "limit": 128})
            targets = [row for row in fresh["rows"] if row["geometry_type"] == "LINE"
                       and row["center_mm"] == pytest.approx([14, 12, 0], abs=1e-6)
                       and row["length_mm"] == pytest.approx(16, abs=1e-6)]
            assert len(targets) == 1
            repaired = call(9, "apply_fillet", {"radius": 2, "edge_indices": [targets[0]["index"]],
                                                "native_content_sha256": fresh["native_content_sha256"],
                                                "section_ids": ["plus_x_plus_y_corner"]})
            assert repaired["committed"] is True and repaired["section_checks"]["status"] == "consistent"
            original = call(10, "inspect_geometry", {"source": "input", "kind": "faces",
                                                     "geometry_type": "CYLINDER", "include_adjacency": True})
            assert original["matched"] == 0 and original["inspection_source"] == "input"
            assert original["source_inputs"] == json.loads((tmp_path / "sections.json").read_text())["inputs"]
        banked = call(11, "bank_candidate", {"filename": str(output)})
        assert banked["banked"] is True, banked
    finally:
        supervisor.close()

    assert source.read_bytes() == source_bytes
    assert output.is_file() and output.stat().st_size > 0
    output_sha256 = hashlib.sha256(output.read_bytes()).hexdigest()
    assert verify_native_evidence(tmp_path, expected, output_sha256)
    receipts = [json.loads(line) for line in (tmp_path / "native-runtime.jsonl").read_text().splitlines()]
    worker_pids = {receipt["pid"] for receipt in receipts}
    assert len(worker_pids) == 1 and os.getpid() not in worker_pids
    assert all(receipt["generation"] == 1 for receipt in receipts)
    assert any(receipt["tool"] == "apply_fillet" and receipt["phase"] == "after" for receipt in receipts)
    if repair:
        assert any(receipt["tool"] == "apply_defeature" and receipt["phase"] == "after" for receipt in receipts)
    assert any(receipt["phase"] == "bank" and receipt["output_sha256"] == output_sha256 for receipt in receipts)
    saved = json.loads((tmp_path / "sections.json").read_text())
    assert saved["ledger"] == validate_ledger(ledger)
    assert {"kind": "edit_instruction", "sheet": None, "sha256": instruction_sha256} in saved["inputs"]
    report = evaluate(bd.import_step(output), ledger)
    assert report["status"] == "consistent", report
    assert all(item["status"] == "consistent"
               for section in report["sections"] for item in section["primitives"] + section["tangencies"])
    assert json.dumps(ledger, sort_keys=True) == ledger_before
