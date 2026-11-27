"""Source readings for stepped/tapered bores remain durable and explicit."""
import copy
import json
import sys
from pathlib import Path

import pytest

from cadai.v10.feature_witness import validate_ledger

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import harness_v10  # noqa: E402


def ledger():
    return {"schema_version": 1, "frame": "authored-part", "protected_points": [],
            "features": [{"id": "stepped-holes", "source": {
                "sheet": 1, "view": "section", "callout": "Authored stepped-hole profile"},
                "datum": "authored-part", "kind": "profiled_bore", "quantity": 1,
                "members": [{"id": "first", "entry": [0, 0, 0], "axis": [0, 0, 1],
                    "opening": "through", "depth": 12, "axial_tolerance": .02,
                    "radial_tolerance": .02, "wall_directions": [[1, 0, 0], [0, 1, 0]],
                    "profile": [
                        {"start_depth": 0, "end_depth": 3, "start_diameter": 10, "end_diameter": 10},
                        {"start_depth": 3, "end_depth": 12, "start_diameter": 4, "end_diameter": 4}],
                    "witnesses": []}]}]}


def test_profile_reading_retains_every_segment_and_normalizes_the_axis():
    reading = ledger()
    reading["features"][0]["members"][0]["axis"] = [0, 0, 5]
    before = copy.deepcopy(reading)
    normalized = validate_ledger(reading)
    member = normalized["features"][0]["members"][0]
    assert reading == before
    assert member["profile"] == reading["features"][0]["members"][0]["profile"]
    assert member["axis"] == [0, 0, 1]
    assert "diameter" not in member
    assert json.loads(json.dumps(normalized, allow_nan=False)) == normalized


@pytest.mark.parametrize("field,value", [
    ("diameter", 10), ("axial_tolerance", None), ("axial_tolerance", .75),
    ("radial_tolerance", None), ("radial_tolerance", 2),
    ("wall_directions", []), ("wall_directions", [[0, 0, 1]]),
    ("wall_directions", [[1, 0, 0], [2, 0, 0]]),
    ("depth", 11), ("profile", []),
])
def test_incomplete_or_ambiguous_profile_members_are_refused(field, value):
    reading = ledger()
    reading["features"][0]["members"][0][field] = value
    with pytest.raises(ValueError):
        validate_ledger(reading)


def test_plain_bore_cannot_silently_drop_profile_expectations():
    reading = ledger()
    reading["features"][0]["kind"] = "plain_bore"
    reading["features"][0]["members"][0]["diameter"] = 4
    with pytest.raises(ValueError, match="require kind profiled_bore"):
        validate_ledger(reading)


def test_identical_profile_members_in_different_families_cannot_count_twice():
    reading = ledger()
    duplicate = copy.deepcopy(reading["features"][0])
    duplicate["id"] = "duplicate-family"
    reading["features"].append(duplicate)
    with pytest.raises(ValueError, match="identical member"):
        validate_ledger(reading)


def test_profile_correction_retains_old_depths_and_restores_after_restart(monkeypatch, tmp_path):
    drawing = tmp_path / "drawing.png"
    drawing.write_bytes(b"independently authored drawing reading")
    for key, value in {"HARNESS_WORK": str(tmp_path), "HARNESS_OUT": str(tmp_path / "out.step"),
                       "HARNESS_DRAWINGS": json.dumps([str(drawing)]), "HARNESS_MODE": "gen",
                       "HARNESS_INPUT_STEP": ""}.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("HARNESS_DIMS", raising=False)
    monkeypatch.setattr(harness_v10.Server, "_build_tools", lambda self: [])
    server = harness_v10.Server()
    initial = ledger()
    assert "error" not in server._call_ours("record_features", {"ledger": initial})
    before = (tmp_path / "features.json").read_bytes()
    changed = copy.deepcopy(initial)
    profile = changed["features"][0]["members"][0]["profile"]
    profile[0]["end_depth"] = profile[1]["start_depth"] = 4
    with pytest.raises(ValueError, match="correction"):
        server._call_ours("record_features", {"ledger": changed})
    assert (tmp_path / "features.json").read_bytes() == before
    response = server._call_ours("record_features", {"ledger": changed, "correction": {
        "reason": "Corrected the authored shoulder-depth reading",
        "source": initial["features"][0]["source"]}})
    history = json.loads(Path(response["history_file"]).read_text())
    assert history["previous"]["features"][0]["members"][0]["profile"][0]["end_depth"] == 3
    assert history["current"]["features"][0]["members"][0]["profile"][0]["end_depth"] == 4
    restarted = harness_v10.Server()
    assert restarted._read_feature_inventory()["ledger"] == validate_ledger(changed)
    assert restarted._banked_feature_checks is None


def test_profile_changes_require_different_ledger_digest():
    server = harness_v10.Server.__new__(harness_v10.Server)
    server.features = validate_ledger(ledger())
    previous = server._feature_ledger_hash()
    server.features["features"][0]["members"][0]["profile"][0]["end_diameter"] = 8
    assert server._feature_ledger_hash() != previous
