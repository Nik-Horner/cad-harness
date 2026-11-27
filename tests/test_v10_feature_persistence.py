"""Recorded feature obligations survive transport restarts and artifact loss."""
import copy
import hashlib
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from cadai.v10.session_state import input_fingerprints

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import harness_v10  # noqa: E402
from completion_report import write_saved_checks, synthetic_material_report


def family(identity="bores", x=0):
    return {"id": identity, "source": {"sheet": 1, "view": "side", "callout": "bore"},
            "datum": "part", "kind": "plain_bore", "quantity": 1,
            "members": [{"id": "first", "entry": [x, 0, 0], "axis": [0, 0, 1],
                         "diameter": 2, "opening": "through", "depth": 10,
                         "witnesses": [{"point": [x + 2, 0, 5], "expected": "material"}]}]}


def ledger(*features, protected=()):
    return {"schema_version": 1, "frame": "part", "features": list(features),
            "protected_points": list(protected)}


def point():
    return {"id": "wall", "datum": "part", "point": [2, 0, 5], "expected": "material"}


def correction():
    return {"reason": "The detail view corrects the earlier bore reading",
            "source": {"sheet": 1, "view": "detail", "callout": "corrected bore"}}


@pytest.fixture
def factory(monkeypatch, tmp_path):
    drawing, step = tmp_path / "drawing.png", tmp_path / "input.step"
    drawing.write_bytes(b"own constructed drawing")
    step.write_bytes(b"own declared input")
    monkeypatch.setenv("HARNESS_WORK", str(tmp_path))
    monkeypatch.setenv("HARNESS_OUT", str(tmp_path / "output.step"))
    monkeypatch.setenv("HARNESS_DRAWINGS", json.dumps([str(drawing)]))
    monkeypatch.setenv("HARNESS_MODE", "gen")
    monkeypatch.setenv("HARNESS_INPUT_STEP", "")
    monkeypatch.delenv("HARNESS_DIMS", raising=False)
    monkeypatch.delenv("HARNESS_INSTRUCTION_SHA256", raising=False)
    monkeypatch.setattr(harness_v10.Server, "_build_tools", lambda self: [])

    def make(*, edit=False, recover=False):
        monkeypatch.setenv("HARNESS_MODE", "edit" if edit else "gen")
        monkeypatch.setenv("HARNESS_INPUT_STEP", str(step) if edit else "")
        if edit and not os.environ.get("HARNESS_INSTRUCTION_SHA256"):
            monkeypatch.setenv("HARNESS_INSTRUCTION_SHA256", hashlib.sha256(b"own edit instruction").hexdigest())
        return harness_v10.Server(recover_session=recover)

    return make


def record(server, inventory=None):
    return server._call_ours("record_features", {
        "ledger": inventory or ledger(family(), protected=[point()]), "baseline_frame": "part"})


def checked_output(server):
    server._build_n = server._banked_revision = 3
    server._read_sheets = {1}
    Path(server.out).write_bytes(b"banked own STEP")
    server._banked_sha256 = hashlib.sha256(Path(server.out).read_bytes()).hexdigest()
    (server.work / "bank-receipt.json").write_text(json.dumps({
        "output_path": str(Path(server.out).resolve()), "sha256": server._banked_sha256}))
    server._banked_feature_checks = {
        "schema_version": 1, "geometry_revision": 3, "session_epoch": server._requirement_epoch,
        "output_sha256": server._banked_sha256, "ledger_sha256": server._feature_ledger_hash(),
        "frame": server.features["frame"], "status": "sampled_consistent",
        "scope": {"all_features": True},
        "features": [{"id": feature["id"], "quantity": feature["quantity"], "status": "sampled_consistent",
                      "members": [{"id": member["id"], "status": "sampled_consistent"}
                                  for member in feature["members"]]}
                     for feature in server.features["features"]],
        "protected_points": [{"id": protected["id"], "status": "sampled_consistent"}
                             for protected in server.features["protected_points"]]}
    write_saved_checks(server)
    if server.mode == "edit":
        synthetic_material_report(server)
    checks = [{"kind": "feature", "id": feature["id"]} for feature in server.features["features"]]
    checks.extend({"kind": "protected_point", "id": point["id"]}
                  for point in server.features["protected_points"])
    server._record_requirements([{
        "id": "details", "source": {"sheet": 1, "view": "detail"},
        "requirement": "The recorded details agree with the drawing", "status": "checked",
        "evidence": "Independent saved-output checks cover all recorded details", "checks": checks}])


def test_saved_inventory_binds_the_declared_inputs_and_baseline_frame(factory):
    server = factory(edit=True)
    record(server)
    saved = json.loads((server.work / "features.json").read_text())
    assert saved == {"schema_version": 1, "inputs": input_fingerprints(server.drawings, server.input_step),
                     "ledger": server.features, "baseline_frame": "part"}


def test_fresh_server_partial_update_keeps_prior_families_and_points(factory):
    first = factory()
    record(first)
    restarted = factory()
    record(restarted, ledger(family("mounting", x=20)))
    assert [feature["id"] for feature in restarted.features["features"]] == ["bores", "mounting"]
    assert restarted.features["protected_points"] == first.features["protected_points"]
    assert restarted._baseline_frame == first._baseline_frame


@pytest.mark.parametrize("damage", ["missing", "unreadable", "malformed", "different_ledger",
                                    "different_inputs", "legacy_unbound", "symlink"])
def test_gate_refuses_lost_or_changed_persisted_inventory(factory, damage):
    server = factory()
    record(server)
    checked_output(server)
    assert server._write_verification_bar()["passed"]
    path = server.work / "features.json"
    saved = json.loads(path.read_text())
    if damage == "missing":
        path.unlink()
    elif damage == "unreadable":
        path.write_text("{")
    elif damage == "malformed":
        path.write_text("[]")
    elif damage == "different_ledger":
        saved["ledger"]["features"][0]["members"][0]["diameter"] = 3
        path.write_text(json.dumps(saved))
    elif damage == "different_inputs":
        saved["inputs"] = []
        path.write_text(json.dumps(saved))
    elif damage == "legacy_unbound":
        path.write_text(json.dumps({"ledger": saved["ledger"], "baseline_frame": "part"}))
    else:
        target = server.work / "other.json"
        target.write_text(json.dumps(saved))
        path.unlink()
        path.symlink_to(target)
    assert not server._write_verification_bar()["passed"]


def test_gate_cannot_ignore_a_saved_inventory_when_memory_is_absent(factory):
    server = factory()
    record(server)
    checked_output(server)
    server.features = None
    assert not server._write_verification_bar()["passed"]


@pytest.mark.parametrize("changed", ["drawing", "step", "instruction"])
def test_restore_refuses_changed_declared_input(factory, monkeypatch, changed):
    first = factory(edit=True)
    record(first)
    if changed == "instruction":
        monkeypatch.setenv("HARNESS_INSTRUCTION_SHA256", hashlib.sha256(b"changed instruction").hexdigest())
    else:
        Path(first.drawings[0] if changed == "drawing" else first.input_step).write_bytes(b"changed declared source")
    restarted = factory(edit=True)
    result = restarted._restore_feature_inventory()
    assert result.get("error")
    assert restarted.features is None


@pytest.mark.parametrize("changed", ["drawing", "step", "instruction"])
def test_gate_refuses_source_changed_during_the_session(factory, monkeypatch, changed):
    server = factory(edit=True)
    record(server)
    checked_output(server)
    assert server._write_verification_bar()["passed"]
    if changed == "instruction":
        monkeypatch.setenv("HARNESS_INSTRUCTION_SHA256", hashlib.sha256(b"changed instruction").hexdigest())
    else:
        Path(server.drawings[0] if changed == "drawing" else server.input_step).write_bytes(b"changed declared source")
    assert not server._write_verification_bar()["passed"]


@pytest.mark.parametrize("damage", ["legacy", "wrong_version", "wrong_frame", "symlink"])
def test_restore_refuses_unbound_or_invalid_saved_inventory(factory, damage):
    first = factory()
    record(first)
    path = first.work / "features.json"
    saved = json.loads(path.read_text())
    if damage == "legacy":
        saved = {"ledger": saved["ledger"], "baseline_frame": "part"}
    elif damage == "wrong_version":
        saved["schema_version"] = True
    elif damage == "wrong_frame":
        saved["baseline_frame"] = "other"
    if damage == "symlink":
        target = first.work / "other.json"
        target.write_text(json.dumps(saved))
        path.unlink()
        path.symlink_to(target)
    else:
        path.write_text(json.dumps(saved))
    restarted = factory()
    assert restarted._restore_feature_inventory().get("error")
    assert restarted.features is None


def test_unchanged_restore_does_not_rewrite_or_duplicate_history(factory):
    first = factory()
    record(first)
    path = first.work / "features.json"
    data, stamp = path.read_bytes(), path.stat().st_mtime_ns
    history = {entry.name: entry.read_bytes() for entry in (first.work / "feature-history").iterdir()}
    restarted = factory(recover=True)
    assert restarted.features == first.features
    assert restarted._baseline_frame == first._baseline_frame
    assert path.read_bytes() == data and path.stat().st_mtime_ns == stamp
    assert {entry.name: entry.read_bytes() for entry in (first.work / "feature-history").iterdir()} == history
    assert restarted._feature_checks is None and restarted._banked_feature_checks is None


@pytest.mark.parametrize("memory", [True, False])
def test_missing_inventory_with_known_memory_or_history_is_not_absence(factory, memory):
    first = factory()
    record(first)
    (first.work / "features.json").unlink()
    server = first if memory else factory()
    assert server._restore_feature_inventory().get("error")


def test_empty_directory_has_no_previous_feature_obligation(factory):
    server = factory()
    assert server._restore_feature_inventory() == {"restored": False}


def test_explicit_correction_and_retirement_survive_restart(factory):
    first = factory()
    record(first, ledger(family(), family("mounting", x=20), protected=[point()]))
    amended = family("mounting", x=20)
    amended["members"][0]["diameter"] = 3
    result = first._call_ours("record_features", {
        "ledger": ledger(amended), "correction": correction(), "retire": ["feature:bores"]})
    assert result["changes"]["retired"] == ["feature:bores"]
    restarted = factory(recover=True)
    assert restarted.features == first.features
    assert [feature["id"] for feature in restarted.features["features"]] == ["mounting"]
    assert restarted.features["protected_points"] == [point()]
    before = (first.work / "features.json").read_bytes()
    record(restarted, ledger())
    assert (first.work / "features.json").read_bytes() == before


def test_explicit_retirement_of_every_expectation_keeps_the_saved_empty_inventory(factory):
    first = factory()
    record(first)
    result = first._call_ours("record_features", {
        "ledger": ledger(), "correction": correction(), "retire": ["feature:bores", "point:wall"]})
    assert result["changes"]["retired"] == ["feature:bores", "point:wall"]
    assert first.features == ledger()
    restarted = factory(recover=True)
    assert restarted.features == ledger()
    checked_output(restarted)
    restarted._banked_feature_checks = None
    status = restarted._completion_status()
    assert status["status"] == "unresolved" and status["entries"][0]["status"] == "unverified"
    assert not restarted._write_verification_bar()["passed"]
    (restarted.work / "features.json").unlink()
    assert not restarted._write_verification_bar()["passed"]


def test_unknown_saved_output_witnesses_cannot_pass(factory, monkeypatch):
    from cadai.v10 import feature_witness
    server = factory()
    record(server)
    checked_output(server)
    monkeypatch.setattr(server, "_read_banked_shape", lambda: (object(), server._banked_sha256))
    monkeypatch.setattr(feature_witness, "_prepare_classifier", lambda *args: lambda point: "unknown")
    result = server._verify_features(banked=True)
    assert result["status"] == "unknown"
    assert not server._write_verification_bar()["passed"]


def test_consistent_saved_output_checks_can_satisfy_the_gate(factory, monkeypatch):
    from cadai.v10 import feature_witness
    server = factory()
    record(server)
    checked_output(server)
    shape = object()
    server._original_baseline = shape
    monkeypatch.setattr(server, "_read_banked_shape", lambda: (shape, server._banked_sha256))

    def classify(point):
        x, y, z = point
        if not (-5 < x < 5 and -5 < y < 5 and 0 < z < 10):
            return "void"
        return "void" if x * x + y * y < 1 else "material"

    monkeypatch.setattr(feature_witness, "_prepare_classifier", lambda *args: classify)
    result = server._verify_features(banked=True)
    assert result["status"] == "sampled_consistent"
    assert result["schema_version"] == 1
    assert result["session_epoch"] == server._requirement_epoch
    assert server._write_verification_bar()["passed"]


@pytest.mark.parametrize("damage", ["missing", "malformed", "changed_inputs"])
def test_unreadable_inventory_clears_prior_banked_evidence_before_native_import(factory, monkeypatch, damage):
    server = factory()
    record(server)
    checked_output(server)
    path = server.work / "features.json"
    if damage == "missing":
        path.unlink()
    elif damage == "malformed":
        path.write_text("[]")
    else:
        Path(server.drawings[0]).write_bytes(b"changed source")

    def unexpected_import():
        pytest.fail("A refused inventory must not import or evaluate CAD")

    monkeypatch.setattr(server, "_read_banked_shape", unexpected_import)
    result = server._verify_features(banked=True)
    assert result["status"] == "unknown"
    assert server._banked_feature_checks is None
    assert not server._write_verification_bar()["passed"]


@pytest.mark.parametrize("phase", ["inventory", "saved_shape"])
def test_feature_verification_allocation_failure_is_not_an_unknown_result(factory, monkeypatch, phase):
    server = factory()
    record(server)
    checked_output(server)

    def failed_allocation():
        raise MemoryError("synthetic allocation failure")

    monkeypatch.setattr(server, "_read_feature_inventory" if phase == "inventory"
                        else "_read_banked_shape", failed_allocation)
    with pytest.raises(MemoryError, match="synthetic allocation failure"):
        server._verify_features(banked=True)
    assert server._banked_feature_checks is None


def test_previous_session_witnesses_cannot_approve_the_same_saved_bytes(factory):
    server = factory()
    record(server)
    checked_output(server)
    assert server._write_verification_bar()["passed"]
    server._banked_feature_checks["session_epoch"] -= 1
    assert not server._write_verification_bar()["passed"]


def test_invalid_source_correction_preserves_saved_inventory(factory):
    server = factory()
    record(server)
    path = server.work / "features.json"
    before = path.read_bytes()
    incoming = copy.deepcopy(server.features)
    incoming["features"][0]["members"][0]["diameter"] = 3
    invalid = correction()
    invalid["source"]["sheet"] = 2
    result = server._call_ours("record_features", {"ledger": incoming, "correction": invalid})
    assert result.get("error")
    assert path.read_bytes() == before


def request(identity, name):
    return {"id": identity, "method": "tools/call", "params": {"name": name, "arguments": {}}}


def consistent_checker(factory, monkeypatch):
    from cadai.v10 import feature_witness
    server = factory()
    record(server)
    checked_output(server)
    shape = object()
    server._original_baseline = shape
    server._bd = SimpleNamespace(_resolve_session=lambda: SimpleNamespace(
        _session=SimpleNamespace(objects={}, current_shape=shape)))
    monkeypatch.setattr(server, "_read_banked_shape", lambda: (shape, server._banked_sha256))

    def classify(point):
        x, y, z = point
        if not (-5 < x < 5 and -5 < y < 5 and 0 < z < 10):
            return "void"
        return "void" if x * x + y * y < 1 else "material"

    monkeypatch.setattr(feature_witness, "_prepare_classifier", lambda *args: classify)
    result = server.handle(request(1, "verify_banked_features"))
    assert not result.get("isError")
    assert server._feature_checks["status"] == "sampled_consistent"
    assert server._banked_feature_checks["status"] == "sampled_consistent"
    assert json.loads((server.work / "verification-bar.json").read_text())["passed"]
    return server


@pytest.mark.parametrize("failure", ["symlink_directory", "evidence_file", "latest_report"])
def test_failed_banked_feature_evidence_write_cannot_publish_positive_checks(factory, monkeypatch, failure):
    server = consistent_checker(factory, monkeypatch)
    evidence = server.work / "feature-checks"
    if failure == "symlink_directory":
        target = server.work / "old-feature-checks"
        evidence.rename(target)
        evidence.symlink_to(target)
    elif failure == "evidence_file":
        original_open = Path.open

        def failed_open(path, mode="r", *args, **kwargs):
            if path.parent == evidence and mode == "x":
                raise OSError("synthetic evidence file write failure")
            return original_open(path, mode, *args, **kwargs)

        monkeypatch.setattr(Path, "open", failed_open)
    else:
        original_replace = harness_v10.os.replace

        def failed_replace(source, destination):
            if Path(destination) == server.work / "feature-checks.json":
                raise OSError("synthetic latest report replacement failure")
            return original_replace(source, destination)

        monkeypatch.setattr(harness_v10.os, "replace", failed_replace)
    result = server.handle(request(2, "verify_banked_features"))
    assert result["isError"]
    assert server._feature_checks is None
    assert server._banked_feature_checks is None
    assert not json.loads((server.work / "verification-bar.json").read_text())["passed"]
    followup = server.handle(request(3, "completion_status"))
    assert not followup.get("isError")
    assert not json.loads((server.work / "verification-bar.json").read_text())["passed"]


def test_failed_live_check_revokes_the_stop_report_without_erasing_independent_banked_proof(factory, monkeypatch):
    server = consistent_checker(factory, monkeypatch)
    banked = server._banked_feature_checks
    evidence = server.work / "feature-checks"
    target = server.work / "old-feature-checks"
    evidence.rename(target)
    evidence.symlink_to(target)
    result = server.handle(request(2, "verify_features"))
    assert result["isError"]
    assert server._feature_checks is None
    assert server._banked_feature_checks is banked
    assert not json.loads((server.work / "verification-bar.json").read_text())["passed"]
