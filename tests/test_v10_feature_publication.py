"""Failed reading publication cannot erase newly identified feature obligations."""
import copy
import hashlib
import json
import os
import sys
from pathlib import Path

import pytest

from cadai.v10.session_state import input_fingerprints

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import harness_v10  # noqa: E402
from verification_loop_v10 import verification_feedback  # noqa: E402
from completion_report import synthetic_material_report


def family(identity="old-bore", x=0, diameter=2):
    return {"id": identity, "source": {"sheet": 1, "view": "side", "callout": "bore"},
            "datum": "part", "kind": "plain_bore", "quantity": 1,
            "members": [{"id": "first", "entry": [x, 0, 0], "axis": [0, 0, 1],
                         "diameter": diameter, "opening": "through", "depth": 10,
                         "witnesses": [{"point": [x + 2, 0, 5], "expected": "material"}]}]}


def point(identity="old-wall", x=2):
    return {"id": identity, "datum": "part", "point": [x, 0, 5], "expected": "material"}


def ledger(*features, points=()):
    return {"schema_version": 1, "frame": "part", "features": list(features),
            "protected_points": list(points)}


def added_ledger():
    return ledger(family("missing-bore", x=20), points=[point("missing-wall", x=22)])


def request(server, name, arguments=None):
    return server.handle({"id": 1, "method": "tools/call", "params": {
        "name": name, "arguments": arguments or {}}})


@pytest.fixture
def factory(monkeypatch, tmp_path):
    drawing, step = tmp_path / "drawing.png", tmp_path / "input.step"
    drawing.write_bytes(b"own constructed drawing identity")
    step.write_bytes(b"own declared edit input identity")
    monkeypatch.setenv("HARNESS_WORK", str(tmp_path))
    monkeypatch.setenv("HARNESS_OUT", str(tmp_path / "output.step"))
    monkeypatch.setenv("HARNESS_DRAWINGS", json.dumps([str(drawing)]))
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


def record(server, inventory):
    return request(server, "record_features", {"ledger": inventory, "baseline_frame": "part"})


def positive_checkpoint(server, *, previous=True):
    server._build_n = server._banked_revision = 3
    server._read_sheets = {1}
    Path(server.out).write_bytes(b"own synthetic banked bytes; no CAD geometry")
    server._banked_sha256 = hashlib.sha256(Path(server.out).read_bytes()).hexdigest()
    if previous:
        assert not record(server, ledger(family(), points=[point()])).get("isError")
    server._record_requirements([{
        "id": "details", "source": {"sheet": 1, "view": "detail"},
        "requirement": "Check the recorded feature inventory", "status": "checked",
        "evidence": "Synthetic saved checks cover the earlier recorded inventory",
        "checks": ([{"kind": "feature", "id": "old-bore"},
                    {"kind": "protected_point", "id": "old-wall"}] if previous else [])}])
    if previous:
        checks = {
            "schema_version": 1, "geometry_revision": 3, "session_epoch": server._requirement_epoch,
            "output_sha256": server._banked_sha256, "ledger_sha256": server._feature_ledger_hash(),
            "frame": "part", "status": "sampled_consistent", "scope": {"all_features": True},
            "features": [{"id": "old-bore", "quantity": 1, "status": "sampled_consistent",
                          "members": [{"id": "first", "status": "sampled_consistent"}]}],
            "protected_points": [{"id": "old-wall", "status": "sampled_consistent"}]}
        server._banked_feature_checks = checks
        (server.work / "feature-checks.json").write_text(json.dumps(checks))
    (server.work / "bank-receipt.json").write_text(json.dumps({
        "output_path": str(Path(server.out).resolve()), "sha256": server._banked_sha256}))
    if server.mode == "edit":
        synthetic_material_report(server)
    assert server._write_verification_bar()["passed"] is previous


def identities(inventory):
    return ({feature["id"] for feature in inventory["features"]},
            {protected["id"] for protected in inventory["protected_points"]})


def publication_fault(monkeypatch, server, phase):
    replace, mkdir = os.replace, Path.mkdir

    def failed_replace(source, target):
        target = Path(target)
        if (phase == "inventory" and target == server.work / "features.json"
                or phase == "history" and target.parent == server.work / "feature-history"
                or phase == "commit" and target == server.work / "features-state.json"
                and json.loads(Path(source).read_text()).get("committed") is True):
            raise OSError("constructed feature publication failure: " + phase)
        return replace(source, target)

    def failed_mkdir(path, *args, **kwargs):
        if phase == "history_mkdir" and path == server.work / "feature-history":
            raise OSError("constructed feature history mkdir failure")
        return mkdir(path, *args, **kwargs)

    monkeypatch.setattr("cadai.v10.mcp_supervisor.os.replace", failed_replace)
    monkeypatch.setattr(Path, "mkdir", failed_mkdir)


@pytest.mark.parametrize("fresh", [False, True])
@pytest.mark.parametrize("previous", [False, True])
@pytest.mark.parametrize("phase", ["inventory", "history", "history_mkdir", "commit"])
def test_failed_feature_publication_keeps_pending_readings_through_partial_retry(
        factory, monkeypatch, fresh, previous, phase):
    first = factory()
    positive_checkpoint(first, previous=previous)
    checkpoint = Path(first.out).read_bytes()
    inventory_path = first.work / "features.json"
    inventory = inventory_path.read_bytes() if inventory_path.exists() else None
    with monkeypatch.context() as fault:
        publication_fault(fault, first, phase)
        response = record(first, added_ledger())
    assert response["isError"]
    pending = json.loads((first.work / "features-state.json").read_text())
    assert pending["committed"] is False
    assert pending["inputs"] == input_fingerprints(first.drawings, first.input_step)
    assert pending["baseline_frame"] == "part"
    expected = ({"missing-bore", "old-bore"} if previous else {"missing-bore"},
                {"missing-wall", "old-wall"} if previous else {"missing-wall"})
    assert identities(pending["ledger"]) == expected
    if phase != "commit":
        assert (inventory_path.read_bytes() if inventory_path.exists() else None) == inventory
    else:
        assert json.loads(inventory_path.read_text())["ledger"] == pending["ledger"]
    assert not first._write_verification_bar()["passed"]
    assert verification_feedback(first.work, Path(first.out)) is not None
    assert Path(first.out).read_bytes() == checkpoint

    resumed = factory(recover=True) if fresh else first
    assert not resumed._write_verification_bar()["passed"]
    response = record(resumed, ledger(family("unrelated", x=30)))
    assert not response.get("isError")
    expected[0].add("unrelated")
    assert identities(resumed.features) == expected
    committed = json.loads((first.work / "features-state.json").read_text())
    assert committed["committed"] is True
    assert committed["ledger"] == json.loads(inventory_path.read_text())["ledger"] == resumed.features
    assert committed["inputs"] == pending["inputs"]
    assert committed["events"]
    assert not resumed._write_verification_bar()["passed"]
    assert Path(first.out).read_bytes() == checkpoint


@pytest.mark.parametrize("fresh", [False, True])
@pytest.mark.parametrize("changed", ["drawing", "step", "instruction"])
def test_pending_feature_publication_refuses_changed_source_identity(factory, monkeypatch, fresh, changed):
    first = factory(edit=True)
    positive_checkpoint(first)
    with monkeypatch.context() as fault:
        publication_fault(fault, first, "inventory")
        assert record(first, added_ledger())["isError"]
    inventory = (first.work / "features.json").read_bytes()
    state = (first.work / "features-state.json").read_bytes()
    checkpoint = Path(first.out).read_bytes()
    if changed == "instruction":
        monkeypatch.setenv("HARNESS_INSTRUCTION_SHA256", hashlib.sha256(b"changed own instruction").hexdigest())
    else:
        Path(first.drawings[0] if changed == "drawing" else first.input_step).write_bytes(b"changed own source")
    resumed = factory(edit=True) if fresh else first
    assert record(resumed, ledger(family("unrelated", x=30)))["isError"]
    assert not resumed._write_verification_bar()["passed"]
    assert (first.work / "features.json").read_bytes() == inventory
    assert (first.work / "features-state.json").read_bytes() == state
    assert Path(first.out).read_bytes() == checkpoint


@pytest.mark.parametrize("fresh", [False, True])
@pytest.mark.parametrize("phase", ["inventory", "history", "commit"])
def test_pending_feature_correction_history_survives_partial_retry(factory, monkeypatch, fresh, phase):
    first = factory()
    positive_checkpoint(first)
    correction = {"reason": "The detail leader corrects the earlier diameter",
                  "source": {"sheet": 1, "view": "detail", "callout": "diameter correction"}}
    incoming = ledger(family(diameter=3), family("missing-bore", x=20),
                      points=[point("missing-wall", x=22)])
    with monkeypatch.context() as fault:
        publication_fault(fault, first, phase)
        response = request(first, "record_features", {
            "ledger": incoming, "baseline_frame": "part", "correction": correction})
    assert response["isError"]
    pending = json.loads((first.work / "features-state.json").read_text())
    events = copy.deepcopy(pending["events"])
    assert correction["reason"] in json.dumps(events)
    assert correction["source"]["callout"] in json.dumps(events)
    resumed = factory(recover=True) if fresh else first
    assert not record(resumed, ledger(family("unrelated", x=30))).get("isError")
    committed = json.loads((first.work / "features-state.json").read_text())
    assert committed["events"][:len(events)] == events
    by_id = {feature["id"]: feature for feature in resumed.features["features"]}
    assert by_id["old-bore"]["members"][0]["diameter"] == 3
    assert by_id["old-bore"]["source"] == incoming["features"][0]["source"]
    assert {"old-bore", "missing-bore", "unrelated"} == set(by_id)
    assert {"old-wall", "missing-wall"} == identities(resumed.features)[1]


@pytest.mark.parametrize("fresh", [False, True])
@pytest.mark.parametrize("previous", [False, True])
def test_failed_initial_pending_receipt_is_terminal_and_retains_attempted_features(
        factory, monkeypatch, fresh, previous):
    from cadai.v10 import infrastructure_failure
    first = factory()
    positive_checkpoint(first, previous=previous)
    checkpoint = Path(first.out).read_bytes()
    files = {name: (first.work / name).read_bytes() if (first.work / name).exists() else None
             for name in ("features.json", "features-state.json")}
    replace = os.replace

    def fail_pending(source, target):
        if (Path(target) == first.work / "features-state.json"
                and json.loads(Path(source).read_text()).get("committed") is False):
            raise OSError("constructed initial pending feature receipt failure")
        return replace(source, target)

    with monkeypatch.context() as fault:
        fault.setattr("cadai.v10.mcp_supervisor.os.replace", fail_pending)
        assert record(first, added_ledger())["isError"]
    marker = first.work / "infrastructure-failure.json"
    report = json.loads(marker.read_text())
    assert report["terminal"] is True and report["operation"] == "feature_inventory"
    attempted = report["details"]["features"]
    assert attempted["inputs"] == input_fingerprints(first.drawings, first.input_step)
    assert "missing-bore" in identities(attempted["ledger"])[0]
    assert "missing-wall" in identities(attempted["ledger"])[1]
    marker_bytes = marker.read_bytes()
    infrastructure_failure.clear(first.work)
    assert marker.read_bytes() == marker_bytes
    resumed = factory() if fresh else first
    assert not resumed._write_verification_bar()["passed"]
    assert record(resumed, ledger(family("unrelated", x=30)))["isError"]
    assert "terminal infrastructure failure" in verification_feedback(first.work, Path(first.out))
    assert {name: (first.work / name).read_bytes() if (first.work / name).exists() else None
            for name in files} == files
    assert Path(first.out).read_bytes() == checkpoint
    assert not list(first.work.glob("features-state-*.tmp"))


def test_feature_pending_and_failure_marker_write_errors_use_terminal_exit(factory, monkeypatch):
    first = factory()
    positive_checkpoint(first)
    checkpoint = Path(first.out).read_bytes()
    inventory = (first.work / "features.json").read_bytes()
    state = (first.work / "features-state.json").read_bytes()
    replace = os.replace

    def fail_pending_and_marker(source, target):
        target = Path(target)
        if (target == first.work / "features-state.json"
                and json.loads(Path(source).read_text()).get("committed") is False
                or target == first.work / "infrastructure-failure.json"):
            raise OSError("constructed feature publication setup failure")
        return replace(source, target)

    with monkeypatch.context() as fault:
        fault.setattr("cadai.v10.mcp_supervisor.os.replace", fail_pending_and_marker)
        with pytest.raises(SystemExit) as error:
            record(first, added_ledger())
    assert error.value.code == 73
    assert (first.work / "features.json").read_bytes() == inventory
    assert (first.work / "features-state.json").read_bytes() == state
    assert Path(first.out).read_bytes() == checkpoint
    assert not (first.work / "infrastructure-failure.json").exists()
    assert not list(first.work.glob("features-state-*.tmp"))
