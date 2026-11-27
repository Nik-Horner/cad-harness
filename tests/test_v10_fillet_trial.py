"""Owned fillet trials use constructed solids and located analytic readings only."""
import copy
import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src")]
bd = pytest.importorskip("build123d")
from cadai.v10 import fillet_trial as trial
from cadai.v10.section_witness import evaluate


def box():
    return bd.Box(28, 24, 16)


def edge_index(shape, x=14, y=12):
    matches = [i for i, edge in enumerate(shape.edges())
               if abs(edge.center().X - x) < 1e-6 and abs(edge.center().Y - y) < 1e-6
               and abs(edge.length - 16) < 1e-6]
    assert len(matches) == 1
    return matches[0]


def section(identity="corner", opposite=False):
    sign = -1 if opposite else 1
    point = lambda x, y: [sign * x, sign * y]
    return {"id": identity,
            "source": {"sheet": "edit_instruction", "view": "section",
                       "callout": "R2 corner tangent to both adjoining straight walls"},
            "plane": {"origin": [0, 0, 0], "normal": [0, 0, 1], "x_direction": [1, 0, 0]},
            "tolerance": {"linear_mm": .01, "angular_deg": .1},
            "topology_policy": "single_edge",
            "primitives": [
                {"id": "round", "kind": "arc", "center": point(12, 10), "radius_mm": 2,
                 "start": point(14, 10), "midpoint": point(12 + math.sqrt(2), 10 + math.sqrt(2)),
                 "end": point(12, 12), "sweep_deg": 90},
                {"id": "side", "kind": "line", "start": point(14, -12), "end": point(14, 10)},
                {"id": "top", "kind": "line", "start": point(12, 12), "end": point(-14, 12)}],
            "tangencies": [
                {"id": "side_round", "first": "side", "second": "round", "point": point(14, 10)},
                {"id": "round_top", "first": "round", "second": "top", "point": point(12, 12)}]}


def ledger(*sections):
    return {"schema_version": 1, "frame": "constructed_input",
            "sections": list(sections) or [section()]}


def prepared(shape=None, radius=2, indices=None):
    shape = shape if shape is not None else box()
    return trial.prepare(shape, radius, indices if indices is not None else [edge_index(shape)],
                         trial.content_sha256(shape))


def wrap_operation(monkeypatch, **overrides):
    import OCP.BRepFilletAPI
    native = OCP.BRepFilletAPI.BRepFilletAPI_MakeFillet

    class Operation:
        def __init__(self, shape):
            self.native = native(shape)

        def __getattr__(self, name):
            return overrides.get(name, getattr(self.native, name, None))

    monkeypatch.setattr(OCP.BRepFilletAPI, "BRepFilletAPI_MakeFillet", Operation)


def test_success_binds_checked_tangent_arc_to_selected_edge_generated_face():
    selection = prepared()
    candidate, report = trial.run(selection, ledger())
    assert report["status"] == "consistent", report
    assert candidate is not None and candidate.is_valid and len(candidate.solids()) == 1
    assert candidate.wrapped.IsSame(selection.shape.wrapped) is False
    assert report["committed"] is False and report["source_preserved"] is True
    assert trial.content_sha256(selection.shape) == selection.input_sha256
    assert report["requested_edge_indices"] == list(selection.indices)
    assert report["source_native_content_sha256"] == selection.input_sha256
    assert report["native_version"] and report["native_elapsed_s"] >= 0 and report["elapsed_s"] >= 0
    assert report["native_call_executed"] is True and report["native_completed"] is True
    binding = report["edge_section_bindings"][0]
    assert binding["requested_edge_index"] == selection.indices[0]
    assert binding["checked_arcs"][0]["primitive_id"] == "round"
    assert binding["checked_arcs"][0]["generated_face_index"] in binding["generated_face_indices"]


def test_native_constructed_step_roundtrip_keeps_required_profile(tmp_path):
    candidate, report = trial.run(prepared(), ledger())
    assert report["status"] == "consistent", report
    path = tmp_path / "constructed-fillet.step"
    bd.export_step(candidate, path)
    assert evaluate(bd.import_step(path), ledger())["status"] == "consistent"


def test_every_selected_edge_needs_its_own_checked_generated_arc():
    shape = box()
    selection = prepared(shape, indices=[edge_index(shape), edge_index(shape, -14, -12)])
    candidate, report = trial.run(selection, ledger(section(), section("opposite", opposite=True)))
    assert candidate is not None and report["status"] == "consistent", report
    assert len(report["edge_section_bindings"]) == 2
    assert all(binding["checked_arcs"] for binding in report["edge_section_bindings"])
    candidate, report = trial.run(selection, ledger())
    assert candidate is None and report["status"] == "unknown"
    assert report["section_checks"]["status"] == "consistent"
    assert not report["edge_section_bindings"][1]["checked_arcs"]


@pytest.mark.parametrize("radius", [True, False, 0, -1, float("nan"), float("inf"), "2", None])
def test_invalid_radius_is_rejected_before_native_trial(radius):
    shape = box()
    with pytest.raises(ValueError, match="radius"):
        trial.prepare(shape, radius, [edge_index(shape)], trial.content_sha256(shape))


@pytest.mark.parametrize("indices", [[], (), [True], [False], [1.0], ["1"], [-1], [0, 0], [999], list(range(129))])
def test_invalid_edge_selection_is_rejected(indices):
    shape = box()
    with pytest.raises(ValueError, match="edge"):
        trial.prepare(shape, 2, indices, trial.content_sha256(shape))


@pytest.mark.parametrize("digest", [None, True, "", "x" * 64, "0" * 63, "A" * 64, "0" * 64])
def test_invalid_or_stale_content_hash_is_rejected(digest):
    shape = box()
    with pytest.raises(ValueError, match="SHA256|content changed"):
        trial.prepare(shape, 2, [edge_index(shape)], digest)


def test_loose_geometry_and_multiple_solids_are_rejected():
    for shape in (bd.Face.make_rect(20, 20), bd.Compound([box(), box().translate((40, 0, 0))])):
        with pytest.raises(ValueError):
            trial.prepare(shape, 2, [0], trial.content_sha256(shape))


def test_impossible_native_radius_returns_failure_and_preserves_source():
    selection = prepared(radius=1000)
    candidate, report = trial.run(selection, ledger())
    assert candidate is None and report["status"] == "unknown"
    assert report["native_call_executed"] is True and report["source_preserved"] is True
    assert "OCCT" in report["error"]


def test_wrong_corner_is_not_accepted_from_native_success():
    shape = box()
    candidate, report = trial.run(prepared(shape, indices=[edge_index(shape, -14, -12)]), ledger())
    assert candidate is None and report["native_completed"] is True
    assert report["status"] == "contradicted" and report["source_preserved"] is True
    assert report["section_checks"]["status"] == "contradicted"


def test_partial_required_sections_reject_a_valid_candidate():
    candidate, report = trial.run(prepared(), ledger(section(), section("opposite", opposite=True)))
    assert candidate is None and report["native_completed"] is True
    assert report["result_measurement"]["solid_count"] == 1
    assert report["status"] == "contradicted"
    assert [s["status"] for s in report["section_checks"]["sections"]] == ["consistent", "contradicted"]


@pytest.mark.parametrize("joins", [[], ["side_round"], ["round_top"]])
def test_matching_arc_requires_explicit_tangency_at_both_ends(joins):
    spec = section()
    spec["tangencies"] = [join for join in spec["tangencies"] if join["id"] in joins]
    candidate, report = trial.run(prepared(), ledger(spec))
    assert candidate is None and report["status"] == "unknown"
    assert report["section_checks"]["status"] == "consistent"
    assert not report["edge_section_bindings"][0]["checked_arcs"]


def test_unaffected_line_only_profile_cannot_approve_a_fillet():
    spec = section()
    spec["primitives"] = [{"id": "bottom", "kind": "line", "start": [-14, -12], "end": [14, -12]}]
    spec["tangencies"] = []
    candidate, report = trial.run(prepared(), ledger(spec))
    assert candidate is None and report["status"] == "unknown"
    assert report["section_checks"]["status"] == "consistent"


def test_existing_unaffected_rounded_corner_cannot_approve_another_selected_edge():
    shape = box()
    shape = shape.fillet(2, [shape.edges()[edge_index(shape)]])
    candidate, report = trial.run(prepared(shape, indices=[edge_index(shape, -14, -12)]), ledger())
    assert candidate is None and report["status"] == "unknown"
    assert report["section_checks"]["status"] == "consistent"
    assert not report["edge_section_bindings"][0]["checked_arcs"]


@pytest.mark.parametrize("generated", [lambda edge: [], lambda edge: [edge]])
def test_missing_or_nonface_generation_history_is_unresolved(monkeypatch, generated):
    wrap_operation(monkeypatch, Generated=generated)
    candidate, report = trial.run(prepared(), ledger())
    assert candidate is None and report["status"] == "unknown"
    assert report["source_preserved"] is True and "history" in report["error"]


@pytest.mark.parametrize("field", ["HasErrors", "HasWarnings"])
def test_native_error_or_warning_blocks_candidate(monkeypatch, field):
    wrap_operation(monkeypatch, **{field: lambda: True})
    candidate, report = trial.run(prepared(), ledger())
    assert candidate is None and report["status"] == "unknown"
    assert report["source_preserved"] is True and "errors or warnings" in report["error"]


def test_native_build_exception_is_reported_and_build_is_called_once(monkeypatch):
    calls = []

    def fail():
        calls.append(1)
        raise RuntimeError("constructed native fault")

    wrap_operation(monkeypatch, Build=fail)
    candidate, report = trial.run(prepared(), ledger())
    assert candidate is None and calls == [1]
    assert report["source_preserved"] is True and "constructed native fault" in report["error"]
    assert report["native_elapsed_s"] >= 0


@pytest.mark.parametrize("mode", ["mismatch", "error"])
def test_uncertain_source_check_discards_a_checked_candidate(monkeypatch, mode):
    selection, native_hash, calls = prepared(), trial.content_sha256, []

    def check(shape):
        calls.append(1)
        if len(calls) == 1:
            return native_hash(shape)
        if mode == "error":
            raise ValueError("constructed source check fault")
        return "0" * 64

    monkeypatch.setattr(trial, "content_sha256", check)
    candidate, report = trial.run(selection, ledger())
    assert candidate is None and report["source_preserved"] is False
    assert report["status"] == "unknown" and report["section_checks"]["status"] == "consistent"


def test_content_change_between_prepare_and_run_does_not_start_native_trial(monkeypatch):
    selection = prepared()
    monkeypatch.setattr(trial, "content_sha256", lambda shape: "0" * 64)
    candidate, report = trial.run(selection, ledger())
    assert candidate is None and report["native_call_executed"] is False
    assert report["source_preserved"] is False


@pytest.mark.parametrize("phase", ["build", "sections", "source"])
def test_memory_error_propagates(monkeypatch, phase):
    selection = prepared()

    def fail(*args, **kwargs):
        raise MemoryError("constructed memory fault")

    if phase == "build":
        wrap_operation(monkeypatch, Build=fail)
    elif phase == "sections":
        monkeypatch.setattr(trial, "evaluate", fail)
    else:
        monkeypatch.setattr(trial, "content_sha256", fail)
    with pytest.raises(MemoryError, match="constructed memory fault"):
        trial.run(selection, ledger())


def test_nested_native_section_memory_error_is_not_swallowed(monkeypatch):
    from cadai.v10 import section_witness

    def fail(*args, **kwargs):
        raise MemoryError("constructed native section memory fault")

    monkeypatch.setattr(section_witness, "_native_section", fail)
    with pytest.raises(MemoryError, match="constructed native section memory fault"):
        trial.run(prepared(), ledger())


@pytest.mark.parametrize("mode", ["shared_root", "missing_mapping", "duplicate_mapping"])
def test_copy_must_have_independent_unambiguous_selected_edges(monkeypatch, mode):
    import OCP.BRepBuilderAPI
    native = OCP.BRepBuilderAPI.BRepBuilderAPI_Copy
    shape = box()
    selection = prepared(shape, indices=[edge_index(shape), edge_index(shape, -14, -12)])

    class Copy:
        def __init__(self, source, copyGeom, copyMesh):
            assert copyGeom is True and copyMesh is False
            self.native = native(source, copyGeom=copyGeom, copyMesh=copyMesh)

        def Check(self):
            self.native.Check()

        def Shape(self):
            return shape.wrapped if mode == "shared_root" else self.native.Shape()

        def ModifiedShape(self, edge):
            if mode == "missing_mapping":
                return edge
            if mode == "duplicate_mapping":
                return self.native.ModifiedShape(selection.edges[0].wrapped)
            return self.native.ModifiedShape(edge)

    monkeypatch.setattr(OCP.BRepBuilderAPI, "BRepBuilderAPI_Copy", Copy)
    candidate, report = trial.run(selection, ledger())
    assert candidate is None and report["native_call_executed"] is False
    assert report["status"] == "unknown" and report["source_preserved"] is True
    assert "independent copy" in report["error"] or "copied-edge correspondence" in report["error"]


def test_empty_sections_cannot_start_native_trial():
    candidate, report = trial.run(prepared(), {"schema_version": 1, "frame": "input", "sections": []})
    assert candidate is None and report["native_call_executed"] is False
    assert report["source_preserved"] is True


def test_preparation_does_not_mutate_selection_arguments():
    shape = box()
    indices = [edge_index(shape)]
    before = copy.deepcopy(indices)
    result = trial.prepare(shape, 2, indices, trial.content_sha256(shape))
    assert indices == before and result.indices == tuple(indices)
