"""Typed native face-removal transactions and failure reuse, constructed only."""
import copy
import hashlib
import io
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
from cadai.v10 import defeature_trial as trial
from cadai.v10.ocp_compat import install_shape_list_alias
from scripts.harness_v10 import Server


def rounded():
    box = bd.Solid.make_box(20, 20, 20)
    return box.fillet(2, [box.edges().filter_by(bd.Axis.Z)[0]])


@pytest.fixture
def server(tmp_path):
    install_shape_list_alias()
    worker = InProcessSession(library_path=None, allow_all_imports=False,
                              extra_allowed_imports=set(), exec_timeout=0, no_sandbox=False)
    adapter = SimpleNamespace(worker=worker)
    adapter._resolve_session = lambda: adapter.worker
    adapter.configure = lambda replacement: setattr(adapter, "worker", replacement)
    value = Server.__new__(Server)
    value._bd, value.work = adapter, tmp_path
    value.mode, value.drawings, value.png, value.hobby = "edit", [], None, False
    value._build_n, value._banked_revision, value._requirement_epoch = 4, 4, 100
    value._banked_sha256, value._needs_recovery = "saved-receipt", False
    value._feature_checks = value._banked_feature_checks = {"status": "sampled_consistent"}
    value._section_checks = value._banked_section_checks = {"status": "consistent"}
    return value


def register(server, shape):
    session = server.bd._resolve_session()._session
    session.namespace["part"] = shape
    session.namespace["original"] = original = copy.deepcopy(shape)
    session.namespace["result"] = shape
    session.objects.update(part=shape, original=original)
    session.current_shape = shape
    return session, original


def check_stale(server):
    assert server._banked_revision is None
    assert server._feature_checks is server._banked_feature_checks is None
    assert server._section_checks is server._banked_section_checks is None
    assert json.loads((server.work / "verification-bar.json").read_text())["passed"] is False


def test_equivalent_completed_failure_reuses_evidence_without_another_native_call(server, monkeypatch):
    shape = bd.Solid.make_cylinder(10, 20)
    session, original = register(server, shape)
    session.namespace["alias"] = shape
    before = trial.content_sha256(shape)
    session.source_provenance = {"sha256": "original-source"}
    calls, native = [], trial.run
    monkeypatch.setattr(trial, "run", lambda prepared: (calls.append(prepared.indices), native(prepared))[1])
    first = server._call_ours("apply_defeature", {"surface_type": "CYLINDER", "radius": 10})
    second = server._call_ours("apply_defeature", {
        "var": "alias", "surface_type": "CYLINDER", "radius": 10.001, "zmin": 0, "zmax": 20})
    assert len(calls) == 1
    assert first["status"] == second["status"] == "requested_faces_survived"
    assert first["native_call_executed"] is True and second["native_call_executed"] is False
    assert second["cached_failure"] is True and second["committed"] is False
    assert second["evidence_file"] == first["evidence_file"]
    assert second["previous_selector"]["var"] == "part" and second["selector"]["var"] == "alias"
    assert session.namespace["part"] is session.objects["part"] is session.current_shape is shape
    assert session.namespace["original"] is original
    assert session.source_provenance == {"sha256": "original-source"}
    assert trial.content_sha256(shape) == before
    assert server._build_n == 6
    check_stale(server)


def test_complete_removal_commits_only_the_checked_independent_candidate(server):
    shape = rounded()
    session, original = register(server, shape)
    before = trial.content_sha256(shape)
    session.source_provenance = {"sha256": "original-source"}
    # The owned registration must not invoke a user-rebound show function.
    session.namespace["show"] = lambda *args: pytest.fail("mutable show was called")
    report = server._call_ours("apply_defeature", {"surface_type": "CYLINDER", "radius": 2})
    assert report["committed"] is True and report["status"] == "requested_faces_removed"
    after = session.namespace["part"]
    assert after is session.objects["part"] is session.current_shape and after is not shape
    assert after.volume == pytest.approx(8000, abs=1e-6)
    assert session.namespace["original"] is original and session.namespace["result"] is after
    assert session.source_provenance is None
    assert trial.content_sha256(shape) == before
    saved = Path(report["evidence_file"])
    assert hashlib.sha256(saved.read_bytes()).hexdigest() == report["evidence_sha256"]
    assert json.loads(saved.read_text())["committed"] is True
    assert not server._defeature_failures
    check_stale(server)


def test_partial_history_failure_never_publishes_and_is_reusable(server):
    shape = rounded().fuse(bd.Solid.make_cylinder(3, 10, bd.Plane(origin=(10, 10, 15))))
    session, _ = register(server, shape)
    report = server._call_ours("apply_defeature", {"surface_type": "CYLINDER"})
    assert report["status"] == "requested_faces_survived" and report["committed"] is False
    assert report["requested_face_count"] == 2 and report["deleted_face_count"] == 1
    assert report["retained_face_count"] == 0
    assert session.namespace["part"] is session.objects["part"] is session.current_shape is shape
    assert len(server._defeature_failures) == 1


def test_different_effective_face_selection_receives_a_fresh_trial(server, monkeypatch):
    shape = rounded().fuse(bd.Solid.make_cylinder(3, 10, bd.Plane(origin=(10, 10, 15))))
    register(server, shape)
    calls, native = [], trial.run
    monkeypatch.setattr(trial, "run", lambda prepared: (calls.append(prepared.indices), native(prepared))[1])
    first = server._call_ours("apply_defeature", {"surface_type": "CYLINDER"})
    second = server._call_ours("apply_defeature", {"surface_type": "CYLINDER", "radius": 2})
    assert first["committed"] is False and second["committed"] is True
    assert len(calls) == 2 and calls[0] != calls[1]


def test_changed_native_content_receives_a_fresh_trial(server, monkeypatch):
    shape = bd.Solid.make_cylinder(10, 20)
    session, _ = register(server, shape)
    calls, native = [], trial.run
    monkeypatch.setattr(trial, "run", lambda prepared: (calls.append(prepared.key), native(prepared))[1])
    first = server._call_ours("apply_defeature", {"surface_type": "CYLINDER"})
    session.namespace["part"] = shape.moved(bd.Location((1e-12, 0, 0)))
    second = server._call_ours("apply_defeature", {"surface_type": "CYLINDER"})
    assert first["committed"] is second["committed"] is False
    assert len(calls) == 2 and calls[0] != calls[1]
    assert second["cached_failure"] is False


def test_exact_selection_reuses_a_completed_legacy_failure_without_native_replay(server, monkeypatch):
    shape = bd.Solid.make_cylinder(10, 20)
    register(server, shape)
    first = server._call_ours("apply_defeature", {"surface_type": "CYLINDER", "radius": 10})
    inspection = server._call_ours("inspect_geometry", {"object_name": "part", "kind": "faces",
                                                         "geometry_type": "CYLINDER"})
    monkeypatch.setattr(trial, "run", lambda prepared: pytest.fail("native trial was replayed"))
    args = {"face_indices": [row["index"] for row in inspection["rows"]],
            "native_content_sha256": inspection["native_content_sha256"]}
    second = server._call_ours("apply_defeature", args)
    assert second["cached_failure"] is True and second["native_call_executed"] is False
    assert second["trial_key"] == first["trial_key"]
    assert second["selector"]["face_indices"] == args["face_indices"]
    assert second["previous_selector"]["radius"] == 10
    assert second["evidence_file"] == first["evidence_file"]
    check_stale(server)


def test_exact_inspection_selects_one_of_two_equal_radius_same_height_rounds(server):
    shape = bd.Box(28, 24, 16)
    edges = shape.edges().filter_by(bd.Axis.Z)
    shape = shape.fillet(2, [pick(edges, key=lambda edge: edge.center().X + edge.center().Y)
                             for pick in (min, max)])
    session, original = register(server, shape)
    inspection = server._call_ours("inspect_geometry", {"object_name": "part", "kind": "faces",
                                                         "geometry_type": "CYLINDER"})
    assert len(inspection["rows"]) == 2
    selected = max(inspection["rows"], key=lambda row: row["center_mm"][0])
    other = min(inspection["rows"], key=lambda row: row["center_mm"][0])
    assert selected["center_mm"][2] == pytest.approx(other["center_mm"][2])
    report = server._call_ours("apply_defeature", {"face_indices": [selected["index"]],
        "native_content_sha256": inspection["native_content_sha256"]})
    assert report["committed"] is True and report["deleted_face_count"] == 1
    after = server._call_ours("inspect_geometry", {"object_name": "part", "kind": "faces",
                                                    "geometry_type": "CYLINDER"})
    assert len(after["rows"]) == 1
    assert after["rows"][0]["center_mm"] == pytest.approx(other["center_mm"])
    assert after["rows"][0]["radius_mm"] == pytest.approx(2)
    assert session.namespace["original"] is original
    assert trial.content_sha256(shape) == inspection["native_content_sha256"]
    check_stale(server)


@pytest.mark.parametrize("damage", ["empty", "no_hash", "no_indices", "mixed", "stale"])
def test_invalid_exact_tool_selection_does_not_launch_removal(server, monkeypatch, damage):
    shape = rounded()
    session, original = register(server, shape)
    inspection = server._call_ours("inspect_geometry", {"object_name": "part", "kind": "faces",
                                                         "geometry_type": "CYLINDER"})
    args = {"face_indices": [inspection["rows"][0]["index"]],
            "native_content_sha256": inspection["native_content_sha256"]}
    if damage == "empty":
        args = {}
    elif damage == "no_hash":
        del args["native_content_sha256"]
    elif damage == "no_indices":
        del args["face_indices"]
    elif damage == "mixed":
        args["surface_type"] = "CYLINDER"
    else:
        args["native_content_sha256"] = "0" * 64
    monkeypatch.setattr(trial, "run", lambda prepared: pytest.fail("native trial launched"))
    report = server._call_ours("apply_defeature", args)
    assert report["committed"] is False and report["native_call_executed"] is False
    assert session.namespace["part"] is shape and session.namespace["original"] is original
    check_stale(server)


def test_default_source_is_editable_part_even_when_current_is_original(server):
    shape = rounded()
    session, original = register(server, shape)
    session.source_provenance = {"sha256": "original-source"}
    del session.objects["part"]
    session.current_shape = original
    report = server._call_ours("apply_defeature", {"surface_type": "CYLINDER", "radius": 2})
    assert report["committed"] is True and session.namespace["original"] is original
    assert session.namespace["part"] is not original


@pytest.mark.parametrize("damage", ["original", "unknown", "no_match", "bad_selector"])
def test_invalid_request_never_mutates_or_launches_a_native_trial(server, monkeypatch, damage):
    shape = rounded()
    session, original = register(server, shape)
    monkeypatch.setattr(trial, "run", lambda prepared: pytest.fail("native trial launched"))
    args = {"surface_type": "CYLINDER", "radius": 2}
    if damage in ("original", "unknown"):
        args["var"] = damage
    elif damage == "no_match":
        args["radius"] = 99
    else:
        args["radius"] = float("nan")
    report = server._call_ours("apply_defeature", args)
    assert report["committed"] is False and report["native_call_executed"] is False
    assert session.namespace["part"] is shape and session.namespace["original"] is original
    check_stale(server)


def test_missing_or_changed_failure_record_prevents_unverified_reuse(server, monkeypatch):
    register(server, bd.Solid.make_cylinder(10, 20))
    first = server._call_ours("apply_defeature", {"surface_type": "CYLINDER"})
    Path(first["evidence_file"]).write_text("changed evidence")
    monkeypatch.setattr(trial, "run", lambda prepared: pytest.fail("native trial launched"))
    second = server._call_ours("apply_defeature", {"surface_type": "CYLINDER"})
    assert second["committed"] is False and second["native_call_executed"] is False
    assert "changed or is missing" in second["error"]


def test_evidence_failure_rolls_back_successful_candidate_registration(server, monkeypatch):
    from cadai.v10 import mcp_supervisor
    shape = rounded()
    session, original = register(server, shape)
    session.source_provenance = {"sha256": "original-source"}
    session.objects.update(result=shape, old_result_child=shape)
    session.object_groups["result"] = ("old_result_child",)
    write_json = mcp_supervisor.atomic_json

    def fail_commit(path, report):
        if report.get("committed") is True:
            raise OSError("disk failure")
        return write_json(path, report)

    monkeypatch.setattr(mcp_supervisor, "atomic_json", fail_commit)
    with pytest.raises(OSError, match="disk failure"):
        server._call_ours("apply_defeature", {"surface_type": "CYLINDER", "radius": 2})
    assert session.namespace["part"] is session.objects["part"] is session.current_shape is shape
    assert session.namespace["original"] is original
    assert session.namespace["result"] is session.objects["result"] is shape
    assert session.objects["old_result_child"] is shape
    assert session.object_groups["result"] == ("old_result_child",)
    assert session.source_provenance == {"sha256": "original-source"}
    check_stale(server)


def test_session_replacement_clears_only_failure_memory(server, monkeypatch):
    register(server, bd.Solid.make_cylinder(10, 20))
    first = server._call_ours("apply_defeature", {"surface_type": "CYLINDER"})
    assert server._defeature_failures
    monkeypatch.setattr(server, "_make_session", lambda: InProcessSession(
        library_path=None, allow_all_imports=False, extra_allowed_imports=set(), exec_timeout=0, no_sandbox=False))
    server.reset_session()
    assert not server._defeature_failures and Path(first["evidence_file"]).is_file()


def test_exact_binary_key_distinguishes_adjacent_tolerance_doubles():
    from OCP.BRep import BRep_Builder
    from OCP.BRepTools import BRepTools
    from OCP.TopTools import TopTools_FormatVersion
    shapes = [bd.Solid.make_cylinder(10, 20), bd.Solid.make_cylinder(10, 20)]
    for shape, tolerance in zip(shapes, [1e-6, math.nextafter(1e-6, math.inf)]):
        BRep_Builder().UpdateFace(shape.faces()[0].wrapped, tolerance)
    ascii_bytes = []
    for shape in shapes:
        stream = io.BytesIO()
        BRepTools.Write_s(shape.wrapped, stream, False, False, TopTools_FormatVersion.TopTools_FormatVersion_VERSION_3)
        ascii_bytes.append(stream.getvalue())
    assert ascii_bytes[0] == ascii_bytes[1]
    assert trial.content_sha256(shapes[0]) != trial.content_sha256(shapes[1])


def test_native_exception_is_an_uncached_failure_and_preserves_the_source(monkeypatch):
    install_shape_list_alias()
    import OCP.BRepAlgoAPI
    shape = rounded()
    prepared = trial.prepare(shape, {"surface_type": "CYLINDER"})
    class Broken:
        def SetShape(self, shape):
            raise RuntimeError("native setup failure")
    monkeypatch.setattr(OCP.BRepAlgoAPI, "BRepAlgoAPI_Defeaturing", Broken)
    candidate, report, reusable = trial.run(prepared)
    assert candidate is None and reusable is False
    assert report["status"] == "unknown" and report["input_preserved"] is True
    assert "native setup failure" in report["error"]


@pytest.mark.parametrize("fault", ["incomplete", "missing_history", "null", "loose_topology", "two_solids", "errors", "warnings"])
def test_unresolved_native_outcomes_are_never_published_or_memoized(server, monkeypatch, fault):
    import OCP.BRepAlgoAPI
    from OCP.TopoDS import TopoDS_Shape
    shape = rounded()
    session, original = register(server, shape)
    calls = []
    class Operation:
        def SetShape(self, native):
            self.shape = native
        def SetRunParallel(self, value):
            pass
        def SetToFillHistory(self, value):
            pass
        def AddFacesToRemove(self, faces):
            pass
        def Build(self):
            calls.append(fault)
        def IsDone(self):
            return fault != "incomplete"
        def HasErrors(self):
            return fault == "errors"
        def HasWarnings(self):
            return fault == "warnings"
        def HasHistory(self):
            return fault != "missing_history"
        def Shape(self):
            if fault == "null":
                return TopoDS_Shape()
            if fault == "loose_topology":
                return bd.Compound([bd.Compound.cast(self.shape), bd.Edge.make_line((40, 0, 0), (41, 0, 0))]).wrapped
            if fault == "two_solids":
                return bd.Compound([bd.Compound.cast(self.shape), bd.Solid.make_box(1, 1, 1, bd.Plane(origin=(40, 0, 0)))]).wrapped
            return self.shape
        def IsDeleted(self, face):
            return False
    monkeypatch.setattr(OCP.BRepAlgoAPI, "BRepAlgoAPI_Defeaturing", Operation)
    before = trial.content_sha256(shape)
    expected = {"incomplete": "OCCT did not complete", "missing_history": "removal history is unavailable",
                "null": "OCCT returned a null shape", "loose_topology": "contains a loose shell",
                "two_solids": "native result must contain one positive-volume solid",
                "errors": "OCCT reported errors or warnings", "warnings": "OCCT reported errors or warnings"}
    for _ in range(2):
        report = server._call_ours("apply_defeature", {"surface_type": "CYLINDER", "radius": 2})
        assert report["status"] == "unknown" and report["committed"] is False
        assert expected[fault] in report["error"]
        assert report["input_preserved"] is True and report["cached_failure"] is False
        assert not server._defeature_failures
        assert session.namespace["part"] is session.objects["part"] is session.current_shape is shape
        assert session.namespace["original"] is original
    assert len(calls) == 2 and trial.content_sha256(shape) == before


@pytest.mark.parametrize("fault", ["shared_root", "unmapped_face"])
def test_uncertain_copy_correspondence_cannot_start_native_removal(monkeypatch, fault):
    install_shape_list_alias()
    import OCP.BRepAlgoAPI
    import OCP.BRepBuilderAPI
    shape = rounded()
    prepared = trial.prepare(shape, {"surface_type": "CYLINDER"})
    independent = copy.deepcopy(shape)
    class Copy:
        def __init__(self, *args, **kwargs):
            pass
        def Check(self):
            pass
        def Shape(self):
            return shape.wrapped if fault == "shared_root" else independent.wrapped
        def ModifiedShape(self, face):
            return face
    monkeypatch.setattr(OCP.BRepBuilderAPI, "BRepBuilderAPI_Copy", Copy)
    monkeypatch.setattr(OCP.BRepAlgoAPI, "BRepAlgoAPI_Defeaturing", lambda: pytest.fail("native removal started"))
    candidate, report, reusable = trial.run(prepared)
    assert candidate is None and reusable is False
    assert report["status"] == "unknown" and report["native_call_executed"] is False
    assert report["input_preserved"] is True


@pytest.mark.parametrize("outcome", ["success", "no_op"])
@pytest.mark.parametrize("fault", ["changed", "unreadable"])
def test_late_source_uncertainty_revokes_success_and_reusable_failure(monkeypatch, outcome, fault):
    install_shape_list_alias()
    shape = rounded() if outcome == "success" else bd.Solid.make_cylinder(10, 20)
    prepared = trial.prepare(shape, {"surface_type": "CYLINDER"})
    def uncertain(shape):
        if fault == "unreadable":
            raise OSError("source serialization unavailable")
        return "changed-native-content"
    monkeypatch.setattr(trial, "content_sha256", uncertain)
    candidate, report, reusable = trial.run(prepared)
    assert candidate is None and reusable is False
    assert report["status"] == "unknown" and report["input_preserved"] is False
    assert report["deleted_face_count"] == (1 if outcome == "success" else 0)
    assert "could not be established" in report["error"]
    if fault == "unreadable":
        assert "serialization unavailable" in report["input_check_error"]


@pytest.mark.parametrize("banked", [False, True])
def test_source_uncertainty_discards_native_aliases_before_another_edit(server, monkeypatch, banked):
    from OCP.BRep import BRep_Builder
    session, _ = register(server, rounded())
    if banked:
        (server.work / "bank-receipt.json").write_text("{}")
    monkeypatch.setattr(server, "_make_session", lambda: InProcessSession(
        library_path=None, allow_all_imports=False, extra_allowed_imports=set(), exec_timeout=0, no_sandbox=False))
    native_hash, calls = trial.content_sha256, []
    def mutate_at_final_check(shape):
        calls.append(shape)
        if len(calls) == 2:
            BRep_Builder().UpdateFace(shape.faces()[0].wrapped, 1e-3)
        return native_hash(shape)
    monkeypatch.setattr(trial, "content_sha256", mutate_at_final_check)
    report = server._call_ours("apply_defeature", {"surface_type": "CYLINDER", "radius": 2})
    replacement = server.bd._resolve_session()._session
    assert replacement is not session and replacement.current_shape is None
    assert "part" not in replacement.namespace and "result" not in replacement.objects
    assert report["committed"] is False and report["input_preserved"] is False
    assert report["session_replaced"] is True and report["recovery_required"] is banked
    assert report["session_revision"] == report["geometry_revision"] + 1
    assert report["next_action"] == ("recover_candidate" if banked else "load_input")
    assert not server._defeature_failures and server._needs_recovery is banked
    if banked:
        blocked = server.call("apply_defeature", {"surface_type": "CYLINDER"})
        assert "recover_candidate" in blocked["error"]
    check_stale(server)


def test_untrusted_source_reset_failure_exits_instead_of_serving_suspect_geometry(server, monkeypatch):
    import scripts.harness_v10 as harness
    register(server, rounded())
    monkeypatch.setattr(trial, "run", lambda prepared: (None, {
        "input_preserved": False, "status": "unknown", "committed": False}, False))
    monkeypatch.setattr(server, "_make_session", lambda: (_ for _ in ()).throw(RuntimeError("cannot replace session")))
    monkeypatch.setattr(harness.os, "_exit", lambda code: (_ for _ in ()).throw(SystemExit(code)))
    with pytest.raises(SystemExit) as stopped:
        server._call_ours("apply_defeature", {"surface_type": "CYLINDER", "radius": 2})
    assert stopped.value.code == 71 and server._needs_recovery is True
    assert not list((server.work / "defeature-trials").iterdir())


@pytest.mark.parametrize("location", ["native_setup", "source_check"])
def test_memory_error_keeps_the_worker_fatal_policy(monkeypatch, location):
    install_shape_list_alias()
    import OCP.BRepAlgoAPI
    prepared = trial.prepare(rounded(), {"surface_type": "CYLINDER"})
    if location == "native_setup":
        class Broken:
            def SetShape(self, shape):
                raise MemoryError("native allocation failure")
        monkeypatch.setattr(OCP.BRepAlgoAPI, "BRepAlgoAPI_Defeaturing", Broken)
    else:
        monkeypatch.setattr(trial, "content_sha256", lambda shape: (_ for _ in ()).throw(MemoryError("native allocation failure")))
    with pytest.raises(MemoryError, match="native allocation failure"):
        trial.run(prepared)


def test_next_read_only_execute_does_not_revert_the_published_current_shape(server):
    session, _ = register(server, rounded())
    report = server._call_ours("apply_defeature", {"surface_type": "CYLINDER", "radius": 2})
    assert report["committed"] is True
    candidate = session.current_shape
    server.bd._resolve_session().execute("print(part.volume)")
    assert session.current_shape is session.namespace["result"] is candidate


def test_explicit_result_export_writes_the_committed_candidate(server):
    from build123d_mcp.tools.export import _resolve_shape
    shape = rounded()
    session, original = register(server, shape)
    session.objects.update(result=shape, old_result_child=shape)
    session.object_groups["result"] = ("old_result_child",)
    report = server._call_ours("apply_defeature", {"surface_type": "CYLINDER", "radius": 2})
    assert report["committed"] is True
    exported = server.work / "explicit-result.step"
    bd.export_step(_resolve_shape(session, "result"), exported)
    saved = bd.import_step(exported)
    assert saved.volume == pytest.approx(8000, abs=1e-6)
    assert session.objects["result"] is session.namespace["result"] is session.current_shape
    assert "result" not in session.object_groups and "old_result_child" not in session.objects
    assert session.objects["original"] is original


def test_recovery_guard_blocks_typed_operation_before_dispatch(server, monkeypatch):
    server._needs_recovery = True
    monkeypatch.setattr(server, "_apply_defeature", lambda args: pytest.fail("dispatched without recovery"))
    reply = server.call("apply_defeature", {"surface_type": "CYLINDER"})
    assert "recover_candidate" in reply["error"]
