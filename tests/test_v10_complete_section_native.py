"""Complete source sections on independently constructed, saved own solids.

These controls verify boundary coverage in a declared plane. They use no CAD
fixtures, model calls or grading, and do not claim fidelity between planes.
"""
import copy
import hashlib
import json
import math
import sys
from pathlib import Path

import pytest

bd = pytest.importorskip("build123d")

from cadai.v10.completion_evidence import declare_inputs  # noqa: E402
from cadai.v10.section_witness import evaluate, report_covers_inventory, validate_ledger  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import harness_v10  # noqa: E402
from verification_loop_v10 import verification_feedback  # noqa: E402


SOURCE = {"sheet": 1, "view": "own transverse section", "callout": "20 by 12 body at height 5"}


def rectangle_primitives(prefix="", bounds=(0, 0, 20, 12), *, clockwise=False):
    x0, y0, x1, y1 = bounds
    points = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    names = ["bottom", "right", "top", "left"]
    if clockwise:
        points = [(x0, y0), (x0, y1), (x1, y1), (x1, y0)]
        names = ["left", "top", "right", "bottom"]
    return [{"id": prefix + name, "kind": "line", "start": list(start), "end": list(end)}
            for name, start, end in zip(names, points, points[1:] + points[:1])]


def circle_primitive(identity="hole-circle", *, center=(10, 6), radius=2, phase=0):
    angle = math.radians(phase)
    start = [center[0] + radius * math.cos(angle), center[1] + radius * math.sin(angle)]
    midpoint = [center[0] - radius * math.cos(angle), center[1] - radius * math.sin(angle)]
    return {"id": identity, "kind": "arc", "center": list(center), "radius_mm": radius,
            "start": start, "midpoint": midpoint, "end": list(start), "sweep_deg": 360}


def source_ledger(*, cavity=None, complete=True, phase=0, radius=2, center=(10, 6)):
    primitives = rectangle_primitives()
    loops = [{"id": "outer", "primitives": [item["id"] for item in primitives]}]
    if cavity == "rectangle":
        inner = rectangle_primitives("hole-", (8, 4, 12, 8), clockwise=True)
    elif cavity == "circle":
        inner = [circle_primitive(radius=radius, phase=phase, center=center)]
    else:
        inner = []
    if inner:
        primitives.extend(inner)
        loops.append({"id": "hole", "primitives": [item["id"] for item in inner]})
    section = {"id": "body-profile", "source": dict(SOURCE),
               "plane": {"origin": [0, 0, 5], "normal": [0, 0, 1], "x_direction": [1, 0, 0]},
               "tolerance": {"linear_mm": .01, "angular_deg": .1},
               "topology_policy": "single_edge", "primitives": primitives, "tangencies": []}
    if complete:
        section.update(coverage="complete_profile", loops=loops)
    return {"schema_version": 1, "frame": "own-body", "sections": [section]}


def body(*, cavity=None, radius=2, center=(10, 6), bounds=(8, 4, 12, 8)):
    block = bd.Solid.make_box(20, 12, 10)
    if cavity == "rectangle":
        x0, y0, x1, y1 = bounds
        cutter = bd.Solid.make_box(x1 - x0, y1 - y0, 12, bd.Plane(origin=(x0, y0, -1)))
    elif cavity == "circle":
        cutter = bd.Solid.make_cylinder(radius, 12, bd.Plane(origin=(*center, -1)))
    elif cavity == "ellipse":
        edge = bd.Edge.make_ellipse(3, 1.5, plane=bd.Plane(origin=(10, 6, -1)))
        cutter = bd.Solid.extrude(bd.Face(bd.Wire([edge])), (0, 0, 12))
    else:
        return block
    return block.cut(cutter)


def native_report(shape, expected):
    assert shape.is_valid and len(shape.solids()) == 1 and shape.volume > 0
    before = shape.volume
    report = evaluate(shape, expected)
    assert shape.volume == pytest.approx(before)
    assert report_covers_inventory(validate_ledger(expected), report)
    return report


def test_complete_rectangle_accounts_for_every_native_boundary_and_closed_join():
    report = native_report(body(), source_ledger())
    assert report["status"] == "consistent", report
    section = report["sections"][0]
    coverage = section["profile_coverage"]
    assert coverage["status"] == "consistent"
    assert coverage["expected_edge_count"] == coverage["observed_edge_count"] == coverage["matched_edge_count"] == 4
    assert coverage["unmatched_edge_indices"] == []
    loop = coverage["loops"][0]
    assert loop["id"] == "outer" and loop["status"] == "consistent"
    assert loop["primitives"] == ["bottom", "right", "top", "left"]
    assert set(loop["edge_indices"]) == {row["index"] for row in section["observed_curves"]}
    assert len(loop["joins"]) == 4 and all(join["status"] == "consistent" for join in loop["joins"])


@pytest.mark.parametrize("cavity", ["rectangle", "circle"])
def test_undeclared_analytic_cavity_contradicts_complete_profile(cavity):
    report = native_report(body(cavity=cavity), source_ledger())
    assert report["status"] == "contradicted", report
    section = report["sections"][0]
    assert all(item["status"] == "consistent" for item in section["primitives"])
    assert section["profile_coverage"]["status"] == "contradicted"
    assert section["profile_coverage"]["unmatched_edge_indices"]


def test_added_material_island_connected_above_the_section_cannot_hide_its_extra_loop():
    island = bd.Solid.make_box(3, 4, 10, bd.Plane(origin=(23, 4, 0)))
    bridge = bd.Solid.make_box(6, 4, 2, bd.Plane(origin=(19, 4, 8)))
    shape = body().fuse(bridge, island)
    report = native_report(shape, source_ledger())
    assert report["status"] == "contradicted", report
    section = report["sections"][0]
    assert all(item["status"] == "consistent" for item in section["primitives"])
    assert section["profile_coverage"]["observed_edge_count"] == 8


def test_unsupported_extra_ellipse_keeps_complete_profile_unknown():
    report = native_report(body(cavity="ellipse"), source_ledger())
    assert report["status"] == "unknown", report
    section = report["sections"][0]
    assert all(item["status"] == "consistent" for item in section["primitives"])
    assert section["unsupported_edge_count"] > 0
    assert section["profile_coverage"]["status"] == "unknown"
    assert section["profile_coverage"]["unmatched_edge_indices"]


@pytest.mark.parametrize("cavity", ["rectangle", "circle", "ellipse"])
def test_existing_local_detail_contract_still_allows_unrelated_extra_boundaries(cavity):
    expected = source_ledger(complete=False)
    expected["sections"][0]["primitives"] = expected["sections"][0]["primitives"][:1]
    report = native_report(body(cavity=cavity), expected)
    assert report["status"] == "consistent", report
    assert report["sections"][0]["observed_edge_count"] > 1


@pytest.mark.parametrize("cavity", ["rectangle", "circle"])
def test_sourced_nested_loops_accept_the_correct_hole_and_cover_all_edges(cavity):
    report = native_report(body(cavity=cavity), source_ledger(cavity=cavity))
    assert report["status"] == "consistent", report
    coverage = report["sections"][0]["profile_coverage"]
    assert coverage["status"] == "consistent" and coverage["unmatched_edge_indices"] == []
    assert [loop["id"] for loop in coverage["loops"]] == ["outer", "hole"]
    assert all(loop["status"] == "consistent" for loop in coverage["loops"])


@pytest.mark.parametrize("damage", ["missing", "shifted", "wrong-radius"])
def test_missing_or_wrong_circular_hole_cannot_satisfy_the_source_loops(damage):
    shape = body() if damage == "missing" else body(cavity="circle", center=(11, 6)) \
        if damage == "shifted" else body(cavity="circle", radius=2.5)
    report = native_report(shape, source_ledger(cavity="circle"))
    assert report["status"] == "contradicted", report
    assert report["sections"][0]["profile_coverage"]["status"] != "consistent"


@pytest.mark.parametrize("damage", ["missing", "shifted", "wrong-width"])
def test_missing_or_wrong_rectangular_hole_cannot_satisfy_the_source_loops(damage):
    shape = body() if damage == "missing" else body(cavity="rectangle", bounds=(9, 4, 13, 8)) \
        if damage == "shifted" else body(cavity="rectangle", bounds=(8, 4, 13, 8))
    report = native_report(shape, source_ledger(cavity="rectangle"))
    assert report["status"] != "consistent", report
    assert report["sections"][0]["profile_coverage"]["status"] != "consistent"


@pytest.mark.parametrize("phase", [17, 83, 173])
def test_complete_circle_hole_is_independent_of_native_seam_phase(phase):
    report = native_report(body(cavity="circle"), source_ledger(cavity="circle", phase=phase))
    assert report["status"] == "consistent", report
    circle = report["sections"][0]["primitives"][-1]
    assert circle["status"] == "consistent"


def test_local_circle_preserves_its_existing_endpoint_phase_contract():
    expected = source_ledger(cavity="circle", complete=False, phase=37)
    expected["sections"][0]["primitives"] = expected["sections"][0]["primitives"][-1:]
    report = native_report(body(cavity="circle"), expected)
    assert report["status"] == "contradicted", report


@pytest.mark.parametrize("height", [0, 1e-8, 10])
def test_coincident_or_numerically_coincident_face_plane_remains_unknown(height):
    expected = source_ledger()
    expected["sections"][0]["plane"]["origin"][2] = height
    report = native_report(body(), expected)
    assert report["status"] == "unknown", report
    assert report["sections"][0]["section_status"] == "unknown"
    assert report["sections"][0]["profile_coverage"]["status"] == "unknown"


def test_tangent_plane_cannot_establish_a_complete_material_profile():
    shape = bd.Solid.make_cylinder(2, 10)
    expected = source_ledger()
    expected["sections"][0]["plane"] = {
        "origin": [2, 0, 5], "normal": [1, 0, 0], "x_direction": [0, 1, 0]}
    report = native_report(shape, expected)
    assert report["status"] == "unknown", report
    assert report["sections"][0]["section_status"] == "unknown"


def test_split_native_arc_stays_unknown_under_the_explicit_single_edge_policy():
    plane = bd.Plane(origin=(18, 10, 0))
    arcs = [bd.Edge.make_circle(2, plane, start_angle=0, end_angle=45),
            bd.Edge.make_circle(2, plane, start_angle=45, end_angle=90)]
    points = [(18, 12, 0), (0, 12, 0), (0, 0, 0), (20, 0, 0), (20, 10, 0)]
    edges = arcs + [bd.Edge.make_line(start, end) for start, end in zip(points, points[1:])]
    shape = bd.Solid.extrude(bd.Face(bd.Wire(edges)), (0, 0, 10))
    expected = source_ledger()
    section = expected["sections"][0]
    section["primitives"] = [
        {"id": "round", "kind": "arc", "center": [18, 10], "radius_mm": 2,
         "start": [20, 10], "midpoint": [18 + math.sqrt(2), 10 + math.sqrt(2)],
         "end": [18, 12], "sweep_deg": 90},
        {"id": "top", "kind": "line", "start": [18, 12], "end": [0, 12]},
        {"id": "left", "kind": "line", "start": [0, 12], "end": [0, 0]},
        {"id": "bottom", "kind": "line", "start": [0, 0], "end": [20, 0]},
        {"id": "right", "kind": "line", "start": [20, 0], "end": [20, 10]},
    ]
    section["loops"] = [{"id": "outer", "primitives": [item["id"] for item in section["primitives"]]}]
    report = native_report(shape, expected)
    assert report["status"] == "unknown", report
    observed = report["sections"][0]
    assert observed["observed_edge_count"] == 6
    assert "split" in observed["primitives"][0]["reason"]
    assert observed["profile_coverage"]["status"] == "unknown"


@pytest.fixture
def server(monkeypatch, tmp_path):
    drawing = tmp_path / "own-reading.png"
    drawing.write_bytes(b"independently authored complete 20 by 12 section with a radius 2 hole")
    for key, value in {"HARNESS_WORK": str(tmp_path), "HARNESS_OUT": str(tmp_path / "own-output.step"),
                       "HARNESS_DRAWINGS": json.dumps([str(drawing)]), "HARNESS_MODE": "gen",
                       "HARNESS_INPUT_STEP": "", "HARNESS_INSTRUCTION_SHA256": ""}.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("HARNESS_DIMS", raising=False)
    monkeypatch.setattr(harness_v10.Server, "_build_tools", lambda self: [])
    srv = harness_v10.Server()
    assert "error" not in srv._call_ours("record_dimensions", {"dims": []})
    assert "error" not in srv._record_sections({"ledger": source_ledger(cavity="circle")})
    srv._build_n = 3
    srv._read_sheets = {1}
    assert srv._record_requirements([requirement("pending")])["status"] == "unresolved"
    return srv


def requirement(status):
    return {"id": "whole-section", "source": {"sheet": 1, "view": SOURCE["view"]},
            "requirement": "The complete body outline and located circular hole at height 5",
            "status": status, "checks": [{"kind": "section", "id": "body-profile"}],
            "evidence": "Checked every source loop against the saved own STEP" if status == "checked" else ""}


def bind_private_import(server, monkeypatch):
    def private_import():
        output = Path(server.out)
        receipt = json.loads((server.work / "bank-receipt.json").read_text())
        digest = hashlib.sha256(output.read_bytes()).hexdigest()
        if receipt.get("sha256") != digest or receipt.get("output_path") != str(output.resolve()):
            raise ValueError("The saved own STEP differs from its banking receipt")
        return bd.import_step(str(output)), digest

    # Stub only the MCP import boundary. The geometry, STEP roundtrip, sourced
    # publication, full report and stop binding below remain real.
    monkeypatch.setattr(server, "_read_banked_shape", private_import)


def bank_and_check(server, monkeypatch, shape):
    output = Path(server.out)
    assert bd.export_step(shape, str(output))
    digest = hashlib.sha256(output.read_bytes()).hexdigest()
    server._banked_revision = server._build_n
    server._banked_sha256 = digest
    (server.work / "bank-receipt.json").write_text(json.dumps({
        "output_path": str(output.resolve()), "sha256": digest}))
    bind_private_import(server, monkeypatch)
    report = server._verify_sections(banked=True)
    completion = server._record_requirements([requirement("checked")])
    return report, completion, server._write_verification_bar()


def feedback(server):
    declaration = declare_inputs(server.drawings, server.input_step, "")
    return verification_feedback(server.work, Path(server.out), declaration)


def test_complete_source_loops_pass_real_saved_step_and_current_completion_binding(server, monkeypatch):
    report, completion, bar = bank_and_check(server, monkeypatch, body(cavity="circle"))
    assert report["status"] == "consistent", report
    assert completion["status"] == "reported_checked" and bar["passed"], bar
    assert feedback(server) is None
    saved = json.loads((server.work / "section-checks.json").read_text())
    assert saved["output_sha256"] == hashlib.sha256(Path(server.out).read_bytes()).hexdigest()
    assert saved["ledger_sha256"] == server._section_ledger_hash()
    assert saved["sections"][0]["profile_coverage"]["status"] == "consistent"
    assert [loop["id"] for loop in saved["sections"][0]["profile_coverage"]["loops"]] == ["outer", "hole"]


def test_written_step_change_cannot_reuse_complete_profile_proof(server, monkeypatch):
    assert bank_and_check(server, monkeypatch, body(cavity="circle"))[2]["passed"]
    assert bd.export_step(body(cavity="circle", center=(11, 6)), server.out)
    assert feedback(server) is not None
    result = server._verify_sections(banked=True)
    assert result["status"] == "unknown" and "banking receipt" in result["reason"]
    assert server._write_verification_bar()["passed"] is False


def test_report_missing_complete_coverage_cannot_approve_the_owned_complete_ledger(server, monkeypatch):
    assert bank_and_check(server, monkeypatch, body(cavity="circle"))[2]["passed"]
    report = copy.deepcopy(server._banked_section_checks)
    del report["sections"][0]["profile_coverage"]
    assert not report_covers_inventory(server.sections, report)
    server._banked_section_checks = report
    (server.work / "section-checks.json").write_text(json.dumps(report))
    assert server._write_verification_bar()["passed"] is False
    assert feedback(server) is not None


def test_sourced_loop_correction_survives_restart_and_requires_new_saved_geometry_checks(server, monkeypatch):
    assert bank_and_check(server, monkeypatch, body(cavity="circle"))[2]["passed"]
    original = (server.work / "sections.json").read_bytes()
    corrected = source_ledger(cavity="circle", radius=2.5, phase=41)
    with pytest.raises(ValueError, match="correction"):
        server._record_sections({"ledger": corrected})
    assert (server.work / "sections.json").read_bytes() == original
    change = server._record_sections({"ledger": corrected, "correction": {
        "reason": "Corrected the independently authored hole radius to 2.5",
        "source": {"sheet": 1, "view": SOURCE["view"], "callout": "complete section hole R2.5"}}})
    assert "error" not in change
    history = json.loads(Path(change["history_file"]).read_text())
    assert history["previous"]["sections"][0]["primitives"][-1]["radius_mm"] == 2
    assert history["current"]["sections"][0]["primitives"][-1]["radius_mm"] == 2.5
    assert history["current"]["sections"][0]["loops"] == corrected["sections"][0]["loops"]
    assert server._completion_status()["status"] == "unresolved"
    assert feedback(server) is not None

    restarted = harness_v10.Server(recover_session=True)
    restarted._build_n = 3
    restarted._read_sheets = {1}
    assert restarted.sections == validate_ledger(corrected)
    assert restarted._banked_section_checks is None
    assert restarted._write_verification_bar()["passed"] is False
    wrong_report, wrong_completion, wrong_bar = bank_and_check(restarted, monkeypatch, body(cavity="circle"))
    assert wrong_report["status"] == "contradicted", wrong_report
    assert wrong_completion["status"] == "unresolved" and not wrong_bar["passed"]
    assert feedback(restarted) is not None
    report, completion, bar = bank_and_check(restarted, monkeypatch, body(cavity="circle", radius=2.5))
    assert report["status"] == "consistent", report
    assert completion["status"] == "reported_checked" and bar["passed"], bar
    assert feedback(restarted) is None
