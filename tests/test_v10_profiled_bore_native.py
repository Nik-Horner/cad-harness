"""Own constructed axial bore controls and saved-output verification.

These use native material classification, with no drawings, fixture geometry,
model calls or grading. Passing finite profile probes is not full conicity or
surface proof; located section checks still establish those separate claims.
"""
import copy
import hashlib
import json
import sys
from pathlib import Path

import pytest

bd = pytest.importorskip("build123d")

from cadai.v10.defeature_trial import content_sha256
from cadai.v10.feature_witness import evaluate_inventory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import harness_v10  # noqa: E402

ALIGN = (bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN)
WALLS = [[1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0]]


def segment(start, end, first, last=None):
    return {"start_depth": start, "end_depth": end,
            "start_diameter": first, "end_diameter": first if last is None else last}


def member(identity="first", entry=(0, 0, 0), *, tapered=False, blind=False, small=False):
    shoulder, mouth, shaft = (3, 8, 4) if small else (5, 12, 6)
    depth = 12 if blind else 20
    result = {"id": identity, "entry": list(entry), "axis": [0, 0, 1],
              "opening": "blind" if blind else "through", "depth": depth,
              "radial_tolerance": .02, "axial_tolerance": .02,
              "wall_directions": copy.deepcopy(WALLS),
              "profile": [segment(0, shoulder, mouth, shaft if tapered else mouth),
                          segment(shoulder, depth, shaft)], "witnesses": []}
    if blind:
        result["floor_thickness"] = 8
    return result


def ledger(*members):
    return {"schema_version": 1, "frame": "own_block", "features": [{
        "id": "mounting-bores", "source": {"sheet": 1, "view": "own axial section", "callout": "Stepped bore profile"},
        "datum": "own_block", "kind": "profiled_bore", "quantity": len(members),
        "members": list(members)}], "protected_points": []}


def block():
    return bd.Box(72, 36, 20, align=ALIGN)


def passage(*, entry=(0, 0, 0), tapered=False, blind=False, small=False,
            shoulder=None, mouth=None, shaft=None, shaft_start=0, shaft_end=None,
            cone_only=False):
    default_shoulder, default_mouth, default_shaft = (3, 8, 4) if small else (5, 12, 6)
    shoulder = default_shoulder if shoulder is None else shoulder
    mouth = default_mouth if mouth is None else mouth
    shaft = default_shaft if shaft is None else shaft
    shaft_end = (12 if blind else 20) if shaft_end is None else shaft_end
    opening = (bd.Cone(mouth / 2, shaft / 2, shoulder, align=ALIGN) if tapered
               else bd.Cylinder(mouth / 2, shoulder, align=ALIGN))
    if not cone_only:
        straight = bd.Cylinder(shaft / 2, shaft_end - shaft_start, align=ALIGN).moved(
            bd.Location((0, 0, shaft_start)))
        opening = opening + straight
    return opening.moved(bd.Location(entry))


def drilled(*passages):
    source = block()
    before = content_sha256(source)
    result = source
    for cut in passages:
        result = result - cut
    assert source.is_valid and len(source.solids()) == 1
    assert content_sha256(source) == before
    assert result.is_valid and len(result.solids()) == 1 and result.volume > 0
    return result


def check(shape, expected):
    before = content_sha256(shape)
    report = evaluate_inventory(shape, expected, probe_budget=512)
    assert shape.is_valid and len(shape.solids()) == 1
    assert content_sha256(shape) == before
    return report


@pytest.mark.parametrize("tapered,blind", [(False, False), (True, False), (False, True), (True, True)])
def test_native_profile_accepts_stepped_and_tapered_through_and_blind_controls(tapered, blind):
    shape = drilled(passage(tapered=tapered, blind=blind))
    report = check(shape, ledger(member(tapered=tapered, blind=blind)))
    assert report["status"] == "sampled_consistent", report
    assert report["features"][0]["members"][0]["status"] == "sampled_consistent"


def test_native_profile_follows_a_rotated_axis_and_translated_entry():
    shape = drilled(passage(tapered=True)).moved(bd.Location((12, -8, 5), (0, 90, 0)))
    expected = member(entry=(12, -8, 5), tapered=True)
    expected["axis"] = [1, 0, 0]
    expected["wall_directions"] = [[0, 0, -1], [0, 0, 1], [0, 1, 0], [0, -1, 0]]
    report = check(shape, ledger(expected))
    assert report["status"] == "sampled_consistent", report


@pytest.mark.parametrize("damage", [
    "omitted_step", "oversized_mouth", "wrong_step_depth", "wrong_taper",
    "cone_only", "disconnected_shaft", "wrong_location", "through_is_blind", "blind_floor_breached",
])
def test_native_profile_rejects_known_axial_and_located_failures(damage):
    expected = member(tapered=damage in {"wrong_taper", "cone_only", "disconnected_shaft"},
                      blind=damage == "blind_floor_breached")
    if damage == "omitted_step":
        cut = bd.Cylinder(3, 20, align=ALIGN)
    elif damage == "oversized_mouth":
        cut = passage(mouth=14)
    elif damage == "wrong_step_depth":
        cut = passage(shoulder=7)
    elif damage == "wrong_taper":
        cut = passage(tapered=True, shoulder=7)
    elif damage == "cone_only":
        cut = passage(tapered=True, cone_only=True)
    elif damage == "disconnected_shaft":
        cut = passage(tapered=True, shaft_start=6)
    elif damage == "wrong_location":
        cut = passage(entry=(14, 0, 0))
    elif damage == "through_is_blind":
        cut = passage(shaft_end=18)
    else:
        cut = passage()
    report = check(drilled(cut), ledger(expected))
    assert report["status"] == "contradicted", report
    assert report["features"][0]["members"][0]["status"] == "contradicted"


def family_control(*, missing_small=False):
    first = member(entry=(-14, 0, 0), tapered=True)
    second = member("small-second", entry=(14, 0, 0), small=True)
    cuts = [passage(entry=(-14, 0, 0), tapered=True)]
    if not missing_small:
        cuts.append(passage(entry=(14, 0, 0), small=True))
    return drilled(*cuts), ledger(first, second)


def test_native_profile_requires_every_distinct_family_member():
    good, expected = family_control()
    positive = check(good, expected)
    assert positive["status"] == "sampled_consistent", positive
    bad, _ = family_control(missing_small=True)
    negative = check(bad, expected)
    assert negative["status"] == "contradicted", negative
    members = {item["id"]: item["status"] for item in negative["features"][0]["members"]}
    assert members == {"first": "sampled_consistent", "small-second": "contradicted"}


@pytest.mark.parametrize("missing_small", [False, True])
def test_native_profile_step_roundtrip_controls_requirement_completion(monkeypatch, tmp_path, missing_small):
    shape, expected = family_control(missing_small=missing_small)
    drawing = tmp_path / "own-declared-drawing.png"
    drawing.write_bytes(b"own synthetic profile source identity; no fixture image")
    output = tmp_path / "output.step"
    for key, value in {
        "HARNESS_WORK": str(tmp_path), "HARNESS_OUT": str(output),
        "HARNESS_DRAWINGS": json.dumps([str(drawing)]), "HARNESS_MODE": "gen", "HARNESS_INPUT_STEP": "",
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("HARNESS_DIMS", raising=False)
    monkeypatch.delenv("HARNESS_INSTRUCTION_SHA256", raising=False)
    monkeypatch.setattr(harness_v10.Server, "_build_tools", lambda self: [])
    server = harness_v10.Server()
    server._build_n = 1
    server._read_sheets = {1}
    recorded = server._call_ours("record_features", {"ledger": expected, "baseline_frame": expected["frame"]})
    assert "error" not in recorded
    bd.export_step(shape, output)
    digest = hashlib.sha256(output.read_bytes()).hexdigest()
    server._banked_revision = server._build_n
    server._banked_sha256 = digest
    receipt = {"output_path": str(output.resolve()), "sha256": digest}
    (tmp_path / "bank-receipt.json").write_text(json.dumps(receipt))

    def reimport_owned_candidate():
        saved = json.loads((tmp_path / "bank-receipt.json").read_text())
        assert saved == receipt
        assert hashlib.sha256(output.read_bytes()).hexdigest() == saved["sha256"]
        imported = bd.import_step(output)
        assert imported.is_valid and len(imported.solids()) == 1
        return imported, saved["sha256"]

    monkeypatch.setattr(server, "_read_banked_shape", reimport_owned_candidate)
    report = server._call_ours("verify_banked_features", {"probe_budget": 512})
    expected_status = "contradicted" if missing_small else "sampled_consistent"
    assert report["status"] == expected_status, report
    saved = json.loads((tmp_path / "feature-checks.json").read_text())
    assert saved["output_sha256"] == digest
    assert saved["ledger_sha256"] == server._feature_ledger_hash()
    assert {item["id"] for item in saved["features"][0]["members"]} == {"first", "small-second"}
    completion = server._record_requirements([{
        "id": "both-profiled-bores", "source": {"sheet": 1, "view": "own axial section"},
        "requirement": "Both recorded axial profiles agree with the saved candidate", "status": "checked",
        "evidence": "The saved-STEP profile report covers both distinct members",
        "checks": [{"kind": "feature", "id": "mounting-bores"}],
    }])
    if missing_small:
        assert completion["status"] == "unresolved"
        assert completion["entries"][0]["status"] == "unverified"
        assert completion["entries"][0]["verification"]["status"] == "contradicted"
    else:
        assert completion["status"] == "reported_checked", completion
    bar = server._write_verification_bar()
    assert bar["passed"] is (not missing_small), bar
    assert hashlib.sha256(output.read_bytes()).hexdigest() == digest
