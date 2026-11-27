"""Owned fillet publication, saved expectations and recovery; constructed only."""
import copy
import hashlib
import json
import math
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "src"), str(ROOT / "vendor_v10")]
bd = pytest.importorskip("build123d")
from build123d_mcp.worker import InProcessSession
from cadai.v10 import fillet_trial as trial
from cadai.v10.ocp_compat import install_shape_list_alias
from scripts.harness_v10 import Server


def section(identity="corner", opposite=False):
    sign = -1 if opposite else 1
    point = lambda x, y: [sign * x, sign * y]
    return {"id": identity,
            "source": {"sheet": "edit_instruction", "view": "section", "callout": "R2 corner"},
            "plane": {"origin": [0, 0, 0], "normal": [0, 0, 1], "x_direction": [1, 0, 0]},
            "tolerance": {"linear_mm": .01, "angular_deg": .1}, "topology_policy": "single_edge",
            "primitives": [
                {"id": "round", "kind": "arc", "center": point(12, 10), "radius_mm": 2,
                 "start": point(14, 10), "midpoint": point(12 + math.sqrt(2), 10 + math.sqrt(2)),
                 "end": point(12, 12), "sweep_deg": 90},
                {"id": "side", "kind": "line", "start": point(14, -12), "end": point(14, 10)},
                {"id": "top", "kind": "line", "start": point(12, 12), "end": point(-14, 12)}],
            "tangencies": [
                {"id": "side_round", "first": "side", "second": "round", "point": point(14, 10)},
                {"id": "round_top", "first": "round", "second": "top", "point": point(12, 12)}]}


@pytest.fixture
def server(tmp_path, monkeypatch):
    install_shape_list_alias()
    monkeypatch.setenv("HARNESS_INSTRUCTION_SHA256", "a" * 64)
    worker = InProcessSession(library_path=None, allow_all_imports=False,
                              extra_allowed_imports=set(), exec_timeout=0, no_sandbox=False)
    adapter = SimpleNamespace(worker=worker)
    adapter._resolve_session = lambda: adapter.worker
    value = Server.__new__(Server)
    value._bd, value.work = adapter, tmp_path
    value.mode, value.drawings, value.png, value.input_step = "edit", [], None, None
    value._build_n, value._requirement_epoch, value._banked_revision = 4, 100, 4
    value._banked_sha256, value._needs_recovery = "prior-bank", False
    value._feature_checks = value._banked_feature_checks = {"status": "sampled_consistent"}
    value._section_checks = value._banked_section_checks = {"status": "consistent"}
    value.sections = None
    session = worker._session
    shape = bd.Box(28, 24, 16)
    declared = tmp_path / "constructed-input.step"
    bd.export_step(shape, declared)
    value.input_step = str(declared)
    save_sections(value, {"schema_version": 1, "frame": "constructed_input", "sections": [section()]})
    session.namespace.update(part=shape, result=shape, original=copy.deepcopy(shape))
    session.objects["part"] = shape
    session.current_shape = shape
    session.source_provenance = {"sha256": "input-source"}
    return value


def save_sections(server, incoming):
    incoming = copy.deepcopy(incoming)
    saved = server._read_section_inventory()
    server.sections = saved["ledger"] if saved is not None else None
    report = server._call_ours("record_sections", {"ledger": incoming})
    assert report["recorded"] == len(incoming["sections"])


def arguments(server, opposite=False):
    shape = server.bd._resolve_session()._session.namespace["part"]
    sign = -1 if opposite else 1
    index = next(i for i, edge in enumerate(shape.edges())
                 if abs(edge.center().X - sign * 14) < 1e-6
                 and abs(edge.center().Y - sign * 12) < 1e-6 and abs(edge.length - 16) < 1e-6)
    return {"radius": 2, "edge_indices": [index],
            "native_content_sha256": trial.content_sha256(shape), "section_ids": ["corner"]}


def stale(server):
    assert server._banked_revision is None
    assert server._feature_checks is server._banked_feature_checks is None
    assert server._section_checks is server._banked_section_checks is None
    assert json.loads((server.work / "verification-bar.json").read_text())["passed"] is False


def test_success_publishes_only_checked_shape_and_keeps_original_and_receipt(server):
    session = server.bd._resolve_session()._session
    before, original = session.namespace["part"], session.namespace["original"]
    digest = trial.content_sha256(before)
    session.namespace["show"] = lambda *args: pytest.fail("mutable show was invoked")
    report = server._call_ours("apply_fillet", arguments(server))
    assert report["status"] == "consistent" and report["committed"] is True
    candidate = session.namespace["part"]
    assert candidate is session.namespace["result"] is session.objects["part"] is session.current_shape
    assert candidate is not before and session.namespace["original"] is original
    assert session.source_provenance is None and trial.content_sha256(before) == digest
    path = Path(report["evidence_file"])
    assert hashlib.sha256(path.read_bytes()).hexdigest() == report["evidence_sha256"]
    saved = json.loads(path.read_text())
    assert saved["committed"] is True and saved["section_ids"] == ["corner"]
    assert saved["section_ledger_sha256"] == server._section_ledger_hash()
    assert server._build_n == 5
    stale(server)


def test_partial_profiles_leave_prior_candidate_active(server):
    incoming = copy.deepcopy(server.sections)
    incoming["sections"].append(section("other", opposite=True))
    save_sections(server, incoming)
    session = server.bd._resolve_session()._session
    before = session.namespace["part"]
    args = arguments(server)
    args["section_ids"].append("other")
    report = server._call_ours("apply_fillet", args)
    assert report["status"] == "contradicted" and report["committed"] is False
    assert report["native_completed"] is True and report["result_measurement"]["solid_count"] == 1
    assert session.namespace["part"] is session.objects["part"] is session.current_shape is before
    assert session.source_provenance == {"sha256": "input-source"}
    stale(server)


@pytest.mark.parametrize("damage", ["original", "unknown_var", "unknown_section", "empty_sections",
    "duplicate_sections", "stale_hash", "extra_arg", "missing_saved", "changed_saved",
    "changed_instruction", "symlink_saved", "pending_publication"])
def test_invalid_or_unbound_requests_never_launch_native_trial(server, monkeypatch, damage):
    session = server.bd._resolve_session()._session
    before, original = session.namespace["part"], session.namespace["original"]
    args = arguments(server)
    saved = server.work / "sections.json"
    if damage in ("original", "unknown_var"):
        args["var"] = damage
    elif damage == "unknown_section":
        args["section_ids"] = ["missing"]
    elif damage == "empty_sections":
        args["section_ids"] = []
    elif damage == "duplicate_sections":
        args["section_ids"] *= 2
    elif damage == "stale_hash":
        args["native_content_sha256"] = "0" * 64
    elif damage == "extra_arg":
        args["unrecorded_expectations"] = {}
    elif damage == "missing_saved":
        saved.unlink()
    elif damage == "changed_saved":
        data = json.loads(saved.read_text())
        data["ledger"]["sections"][0]["source"]["callout"] = "different reading"
        saved.write_text(json.dumps(data))
    elif damage == "changed_instruction":
        monkeypatch.setenv("HARNESS_INSTRUCTION_SHA256", "b" * 64)
    elif damage == "pending_publication":
        from cadai.v10 import mcp_supervisor
        native = mcp_supervisor.atomic_json

        def fail_inventory(path, payload):
            if Path(path) == saved:
                raise OSError("constructed pending section publication")
            return native(path, payload)

        incoming = copy.deepcopy(server.sections)
        incoming["sections"].append(section("other", opposite=True))
        with monkeypatch.context() as failure:
            failure.setattr(mcp_supervisor, "atomic_json", fail_inventory)
            with pytest.raises(OSError, match="pending section publication"):
                save_sections(server, incoming)
        monkeypatch.setattr(trial, "prepare", lambda *args: pytest.fail("native selection launched"))
    else:
        other = server.work / "untrusted-sections.json"
        saved.rename(other)
        saved.symlink_to(other)
    monkeypatch.setattr(trial, "run", lambda *args: pytest.fail("native trial launched"))
    report = server._call_ours("apply_fillet", args)
    assert report["committed"] is False and report["native_call_executed"] is False
    assert session.namespace["part"] is before and session.namespace["original"] is original
    stale(server)


@pytest.mark.parametrize("phase", ["initial", "committed"])
def test_evidence_failure_restores_bindings_groups_and_provenance(server, monkeypatch, phase):
    from cadai.v10 import mcp_supervisor
    session = server.bd._resolve_session()._session
    args = arguments(server)
    namespace, objects, groups = dict(session.namespace), dict(session.objects), dict(session.object_groups)
    current, explicit, provenance = session.current_shape, session._shape_explicitly_set, session.source_provenance
    native = mcp_supervisor.atomic_json

    def fault(path, report):
        if Path(path).parent.name == "fillet-trials" and bool(report.get("committed")) == (phase == "committed"):
            raise OSError("constructed evidence persistence fault")
        native(path, report)

    monkeypatch.setattr(mcp_supervisor, "atomic_json", fault)
    with pytest.raises(OSError, match="persistence fault"):
        server._call_ours("apply_fillet", args)
    assert session.namespace == namespace and session.objects == objects and session.object_groups == groups
    assert session.current_shape is current and session._shape_explicitly_set is explicit
    assert session.source_provenance is provenance
    stale(server)


def test_uncertain_native_source_requires_session_replacement_and_recovery(server, monkeypatch):
    args = arguments(server)
    calls = []
    native = trial.run

    def uncertain(*args):
        candidate, report = native(*args)
        report["source_preserved"] = False
        return candidate, report

    def reset():
        calls.append(1)
        server._bd = None
        server._needs_recovery = True

    monkeypatch.setattr(trial, "run", uncertain)
    monkeypatch.setattr(server, "reset_session", reset)
    report = server._call_ours("apply_fillet", args)
    assert calls == [1] and report["session_replaced"] is True
    assert report["committed"] is False and report["recovery_required"] is True
    assert server.call("apply_fillet", args)["error"].startswith("Geometry session was lost")


def test_edge_inspection_identity_is_accepted_by_owned_trial(server):
    report = server._call_ours("inspect_geometry", {"object_name": "part", "kind": "edges"})
    args = arguments(server)
    assert report["native_content_sha256"] == args["native_content_sha256"]
    assert args["edge_indices"][0] in [row["index"] for row in report["rows"]]
    args["native_content_sha256"] = report["native_content_sha256"]
    assert server._call_ours("apply_fillet", args)["committed"] is True


@pytest.mark.parametrize("registry", ["absent", "stale"])
def test_named_inspection_selects_the_same_editable_variable_as_fillet(server, registry):
    session = server.bd._resolve_session()._session
    if registry == "absent":
        del session.objects["part"]
    else:
        session.objects["part"] = bd.Box(4, 6, 8)
    report = server._call_ours("inspect_geometry", {"object_name": "part", "kind": "edges"})
    args = arguments(server)
    assert report["native_content_sha256"] == args["native_content_sha256"]
    assert report["summary"]["volume_mm3"] == pytest.approx(28 * 24 * 16)
    args["native_content_sha256"] = report["native_content_sha256"]
    assert server._call_ours("apply_fillet", args)["committed"] is True
