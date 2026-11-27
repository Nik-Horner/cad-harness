"""Bound reports for pure driver fakes, without a CAD or model operation."""
import hashlib
import copy
import json
import math
from pathlib import Path

from cadai.v11.completion_evidence import capture


def bound_report(work, output, *, passed=True, reasons=()):
    work, output = Path(work), Path(output)
    config = work / "mcp.json"
    env = json.loads(config.read_text())["mcpServers"]["cad"]["env"] if config.exists() else {}
    drawings = json.loads(env.get("HARNESS_DRAWINGS", "[]"))
    step = env.get("HARNESS_INPUT_STEP") or None
    instruction = env.get("HARNESS_INSTRUCTION_SHA256", "")
    return {"schema_version": 1, "passed": passed, "reasons": list(reasons),
            "output_sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
            "completion_evidence": capture(work, drawings, step, instruction)}


def write_saved_checks(server):
    for kind in ("feature", "section"):
        report = getattr(server, f"_banked_{kind}_checks", None)
        if report is not None:
            (server.work / f"{kind}-checks.json").write_text(json.dumps(report))
    report = getattr(server, "_banked_edit_checks", None)
    if report is not None:
        (server.work / "edit-checks.json").write_text(json.dumps(report))


def synthetic_material_report(server):
    """Supply current preservation evidence for non-native persistence tests."""
    from cadai.v11.edit_preservation import normalize_policy, policy_hash
    assert server.mode == "edit"
    policy = normalize_policy("own-part", [{"id": "requested-change", "min": [0, 0, 0],
        "max": [1, 1, 1], "source": {"sheet": "edit_instruction", "view": "input datum",
                                    "callout": "own synthetic intended edit region"}}])
    (server.work / "edit-policy.json").write_text(json.dumps(policy))
    report = {"schema_version": 1, "status": "consistent", "frame": policy["frame"],
              "geometry_revision": server._build_n, "session_epoch": server._requirement_epoch,
              "output_sha256": server._banked_sha256, "policy_sha256": policy_hash(policy)}
    server._banked_edit_checks = report
    (server.work / "edit-checks.json").write_text(json.dumps(report))
    return report


def synthetic_section_report(server):
    """Supply a full bound report for persistence tests, without native CAD."""
    assert server._read_section_inventory()["ledger"] == server.sections
    sections = []
    for section in server.sections["sections"]:
        curves, primitives = [], []
        for i, item in enumerate(section["primitives"]):
            curve = {key: copy.deepcopy(value) for key, value in item.items() if key != "id"}
            if item["kind"] == "line":
                curve["midpoint"] = [(a + b) / 2 for a, b in zip(item["start"], item["end"])]
            length = math.dist(item["start"], item["end"]) if item["kind"] == "line" \
                else item["radius_mm"] * math.radians(item["sweep_deg"])
            curve.update(index=i, length_mm=length, native_resolution_mm=1e-7)
            curves.append(curve)
            primitives.append({"id": item["id"], "status": "consistent", "kind": item["kind"],
                               "edge_index": i, "expected": copy.deepcopy(item), "observed": curve})
        row = {key: copy.deepcopy(section[key]) for key in ("id", "source", "plane", "tolerance", "topology_policy")}
        row.update(status="consistent", section_status="resolved", observed_curves=curves,
                   observed_edge_count=len(curves), unsupported_edge_count=0, primitives=primitives,
                   tangencies=[{"id": item["id"], "status": "consistent"} for item in section["tangencies"]])
        sections.append(row)
    report = {
        "schema_version": 1, "geometry_revision": server._build_n,
        "session_epoch": server._requirement_epoch, "output_sha256": server._banked_sha256,
        "ledger_sha256": server._section_ledger_hash(), "frame": server.sections["frame"],
        "scope": {"all_sections": True}, "status": "consistent",
        "sections": sections,
    }
    server._banked_section_checks = report
    write_saved_checks(server)
    return report


def synthetic_requirement_evidence(server):
    """Publish one own analytic round reading and fresh synthetic bank evidence."""
    identity = "requirement-round"
    server._build_n = getattr(server, "_build_n", 0)
    if getattr(server, "sections", None) is None:
        saved = server._read_section_inventory()
        if saved is not None:
            server.sections = saved["ledger"]
    if getattr(server, "sections", None) is None:
        result = server._record_sections({"ledger": {
            "schema_version": 1, "frame": "own-part", "sections": [{
                "id": identity, "source": {"sheet": 1, "view": "detail", "callout": "R2 tangent corner"},
                "plane": {"origin": [0, 0, 0], "normal": [0, 0, 1], "x_direction": [1, 0, 0]},
                "tolerance": {"linear_mm": .01, "angular_deg": .1}, "topology_policy": "single_edge",
                "primitives": [
                    {"id": "round", "kind": "arc", "center": [0, 0], "radius_mm": 2,
                     "start": [2, 0], "midpoint": [math.sqrt(2), math.sqrt(2)],
                     "end": [0, 2], "sweep_deg": 90},
                    {"id": "side", "kind": "line", "start": [2, -4], "end": [2, 0]},
                    {"id": "top", "kind": "line", "start": [0, 2], "end": [-4, 2]}],
                "tangencies": [
                    {"id": "side-join", "first": "side", "second": "round", "point": [2, 0]},
                    {"id": "top-join", "first": "round", "second": "top", "point": [0, 2]}],
            }]}})
        assert "error" not in result
    assert identity in {section["id"] for section in server.sections["sections"]}
    output = Path(server.out)
    if not output.exists():
        output.write_bytes(b"own synthetic banked checkpoint; not native CAD")
    server._banked_revision = server._build_n
    server._banked_sha256 = hashlib.sha256(output.read_bytes()).hexdigest()
    (server.work / "bank-receipt.json").write_text(json.dumps({
        "output_path": str(output.resolve()), "sha256": server._banked_sha256}))
    synthetic_section_report(server)
    return [{"kind": "section", "id": identity}]
