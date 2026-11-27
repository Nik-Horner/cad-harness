"""Real worker provenance on a constructed box; no fixture or model calls."""
import hashlib
import json
import os
from pathlib import Path
import sys

import pytest
from PIL import Image, ImageDraw

from cadai.v10.mcp_supervisor import Supervisor
from cadai.v10.native_runtime import fingerprint
from cadai.v10.runtime_evidence import prepare_expected, verify_native_evidence

ROOT = Path(__file__).resolve().parents[1]


def test_actual_worker_binds_a_constructed_step_to_loaded_native_files(tmp_path, monkeypatch):
    if sys.platform not in ("darwin", "linux"):
        pytest.skip("mapped-file provenance is explicitly unsupported on this platform")
    pytest.importorskip("build123d")
    if not (ROOT / "vendor_v10/build123d_mcp").is_dir():
        pytest.skip("v10 MCP dependency is absent")
    monkeypatch.delenv("V10_NATIVE_EXPECTED_SHA256", raising=False)
    expected = prepare_expected(tmp_path)
    output = tmp_path / "output.step"
    drawing = tmp_path / "authored.png"
    image = Image.new("RGB", (320, 160), "white")
    ImageDraw.Draw(image).text((20, 20), "Centered box: 10 x 12 x 8 mm", fill="black")
    image.save(drawing)
    source = {"sheet": 1, "view": "authored box", "callout": "10 x 12 x 8 mm"}
    dimensions = [{"id": "extent-" + axis, "v": value, "source": source,
        "measurement": {"unit": "mm", "tolerance": .01, "expression": {
            "kind": "feature", "id": "envelope", "member_id": "box", "metric": "extent", "axis": axis}}}
        for axis, value in zip("xyz", [10, 12, 8])]
    environment = {key: value for key, value in os.environ.items()
                   if not key.startswith(("HARNESS_", "V7_", "V10_"))}
    environment.update(HARNESS_WORK=str(tmp_path), HARNESS_OUT=str(output),
                       HARNESS_NATIVE_EXPECTED=str(tmp_path / "native-runtime-expected.json"),
                       V10_NATIVE_EXPECTED_SHA256=fingerprint(expected),
                       HARNESS_DRAWINGS=json.dumps([str(drawing)]), HARNESS_PNG="", HARNESS_INPUT_STEP="",
                       HARNESS_MODE="gen", HARNESS_FIXTURE="_constructed_native_unit",
                       HARNESS_EXEC_TIMEOUT="0", BUILD123D_IN_PROCESS="1",
                       PYTHONPATH=str(ROOT / "vendor_v10"))
    supervisor = Supervisor([sys.executable, str(ROOT / "scripts/harness_v10.py"), "--kernel-worker"],
                            ROOT, tmp_path, environment=environment)
    try:
        supervisor.handle({"id": 1, "method": "initialize"})
        for identity, name, arguments in (
                (4, "see_drawing", {"sheet": 1}),
                (5, "record_features", {"ledger": {"schema_version": 1, "frame": "authored-box",
                    "protected_points": [], "features": [{"id": "envelope", "datum": "authored-box",
                        "source": source, "kind": "envelope", "quantity": 1,
                        "members": [{"id": "box", "min": [-5, -6, -4], "max": [5, 6, 4], "tolerance_mm": .01}]}]}}),
                (6, "record_dimensions", {"dims": dimensions}),
                (7, "record_requirements", {"entries": [{"id": "authored-box", "source": source,
                    "requirement": "Centered box with the three authored extents", "status": "pending",
                    "dimension_ids": [row["id"] for row in dimensions],
                    "checks": [{"kind": "feature", "id": "envelope"}]}]}),
                (2, "execute", {"code": "from build123d import Box\npart = Box(10, 12, 8)\nshow(part)"}),
                (3, "bank_candidate", {"filename": str(output)})):
            response = supervisor.handle({"id": identity, "method": "tools/call",
                                          "params": {"name": name, "arguments": arguments}})
            assert "error" not in response, response
            assert response["result"].get("isError") is not True, response
    finally:
        supervisor.close()
    assert output.is_file() and output.stat().st_size > 0
    digest = hashlib.sha256(output.read_bytes()).hexdigest()
    assert verify_native_evidence(tmp_path, expected, digest)
    receipts = [json.loads(line) for line in (tmp_path / "native-runtime.jsonl").read_text().splitlines()]
    assert {receipt["pid"] for receipt in receipts} != {os.getpid()}
    assert all(receipt["generation"] == 1 for receipt in receipts)
    assert any(receipt["phase"] == "bank" and receipt["output_sha256"] == digest for receipt in receipts)
