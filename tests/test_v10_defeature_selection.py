"""Exact local removal selections use constructed geometry, never fixture data."""
import copy
import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src")]
bd = pytest.importorskip("build123d")
from cadai.v10 import defeature_trial as trial
from cadai.v10.defeaturing import normalize_selector
from cadai.v10.section_witness import evaluate


def rounded():
    shape = bd.Box(28, 24, 16)
    vertical = shape.edges().filter_by(bd.Axis.Z)
    corners = [pick(vertical, key=lambda edge: edge.center().X + edge.center().Y)
               for pick in (min, max)]
    return shape.fillet(2, corners)


def cylinder_indices(shape):
    return [i for i, face in enumerate(shape.faces()) if face.geom_type.name == "CYLINDER"]


def exact(shape, indices=None, **extra):
    return {"face_indices": cylinder_indices(shape) if indices is None else indices,
            "native_content_sha256": trial.content_sha256(shape), **extra}


def retained_corner_ledger():
    return {"schema_version": 1, "frame": "constructed_input", "sections": [{
        "id": "untouched_opposite_corner", "source": {"sheet": "edit_instruction",
            "view": "mid-height XY section", "callout": "preserve the opposite R2 corner"},
        "plane": {"origin": [0, 0, 0], "normal": [0, 0, 1], "x_direction": [1, 0, 0]},
        "tolerance": {"linear_mm": .01, "angular_deg": .1}, "topology_policy": "single_edge",
        "primitives": [{"id": "round", "kind": "arc", "center": [-12, -10], "radius_mm": 2,
            "start": [-14, -10], "midpoint": [-12 - math.sqrt(2), -10 - math.sqrt(2)],
            "end": [-12, -12], "sweep_deg": 90}], "tangencies": []}]}


def test_exact_selection_removes_one_equal_radius_corner_and_preserves_the_other():
    shape = rounded()
    indices = cylinder_indices(shape)
    assert len(indices) == 2
    centers = [shape.faces()[i].center() for i in indices]
    assert centers[0].Z == pytest.approx(centers[1].Z)
    selected = max(indices, key=lambda i: shape.faces()[i].center().X)
    selector = exact(shape, [selected])
    before = trial.content_sha256(shape)
    prepared = trial.prepare(shape, selector)
    candidate, report, reusable = trial.run(prepared)
    assert candidate is not None and reusable is False, report
    assert report["status"] == "requested_faces_removed" and report["input_preserved"] is True
    assert report["requested_face_count"] == report["deleted_face_count"] == 1
    assert len(cylinder_indices(candidate)) == 1
    assert evaluate(candidate, retained_corner_ledger())["status"] == "consistent"
    assert trial.content_sha256(shape) == before
    assert report["selector"]["face_indices"] == [selected]
    assert report["selector"]["native_content_sha256"] == before
    assert report["selected_face_indices"] == list(prepared.indices)
    assert report["face_index_origin"] == "one-based native TopExp indexed face map"


def test_legacy_same_radius_same_height_selector_still_selects_both():
    shape = rounded()
    prepared = trial.prepare(shape, {"surface_type": "CYLINDER", "radius": 2, "zmin": -.1, "zmax": .1})
    assert len(prepared.faces) == 2
    candidate, report, reusable = trial.run(prepared)
    assert candidate is not None and reusable is False, report
    assert report["deleted_face_count"] == report["requested_face_count"] == 2
    assert cylinder_indices(candidate) == []


def test_equivalent_exact_legacy_and_reordered_selections_have_identical_native_key():
    shape = rounded()
    selector = exact(shape)
    backward = {**selector, "var": "another_alias", "face_indices": list(reversed(selector["face_indices"]))}
    legacy = trial.prepare(shape, {"surface_type": "CYLINDER", "radius": 2})
    forward = trial.prepare(shape, selector)
    reverse = trial.prepare(shape, backward)
    assert legacy.indices == forward.indices == reverse.indices == tuple(sorted(forward.indices))
    assert legacy.key == forward.key == reverse.key
    assert reverse.selector["face_indices"] == backward["face_indices"]
    assert forward.selector["face_indices"] == selector["face_indices"]
    assert all(a.wrapped.IsSame(b.wrapped) for a, b in zip(forward.faces, reverse.faces))


def test_equivalent_native_failure_selection_uses_the_same_key():
    shape = bd.Solid.make_cylinder(10, 20)
    legacy = trial.prepare(shape, {"surface_type": "CYLINDER", "radius": 10})
    explicit = trial.prepare(shape, exact(shape))
    assert legacy.key == explicit.key and legacy.indices == explicit.indices
    candidate, report, reusable = trial.run(explicit)
    assert candidate is None and reusable is True
    assert report["status"] == "requested_faces_survived"


def test_legacy_normalized_dictionary_is_unchanged():
    selectors = [{}, {"surface_type": "CYLINDER", "radius": 2},
                 {"var": "editable", "surface_type": "TORUS", "minor_radius": 2, "zmin": -1, "zmax": 1}]
    for selector in selectors:
        assert trial.normalize_trial_selector(selector) == normalize_selector(**selector)


@pytest.mark.parametrize("indices", [None, [], (), [True], [False], [1.0], ["1"], [-1], [0, 0], list(range(129))])
def test_invalid_explicit_indices_are_rejected_by_normalization(indices):
    with pytest.raises(ValueError, match="face_indices"):
        trial.normalize_trial_selector({"face_indices": indices, "native_content_sha256": "a" * 64})


@pytest.mark.parametrize("digest", [None, True, "", "0" * 63, "A" * 64, "x" * 64])
def test_invalid_explicit_hash_is_rejected_by_normalization(digest):
    with pytest.raises(ValueError, match="SHA256"):
        trial.normalize_trial_selector({"face_indices": [0], "native_content_sha256": digest})


@pytest.mark.parametrize("extra", [{"surface_type": "CYLINDER"}, {"radius": 2}, {"minor_radius": None},
                                   {"zmin": None}, {"zmax": 0}, {"unknown": "value"}])
def test_mixed_and_unknown_explicit_selector_fields_are_rejected(extra):
    with pytest.raises(ValueError, match="mixed"):
        trial.normalize_trial_selector({"face_indices": [0], "native_content_sha256": "a" * 64, **extra})


@pytest.mark.parametrize("selector", [None, [], {"unknown": 2}, {"face_indices": [0]},
                                      {"native_content_sha256": "a" * 64},
                                      {"var": "original", "face_indices": [0], "native_content_sha256": "a" * 64}])
def test_incomplete_and_invalid_selector_modes_are_rejected(selector):
    with pytest.raises(ValueError):
        trial.normalize_trial_selector(selector)


def test_stale_and_out_of_range_exact_faces_are_rejected_before_run():
    shape = rounded()
    for selector in ({**exact(shape), "native_content_sha256": "0" * 64}, exact(shape, [len(shape.faces())])):
        with pytest.raises(ValueError, match="content changed|outside"):
            trial.prepare(shape, selector)


@pytest.mark.parametrize("mode", ["missing", "ambiguous"])
def test_inspected_to_native_face_correspondence_must_be_unambiguous(monkeypatch, mode):
    shape = rounded()
    selector = exact(shape, [cylinder_indices(shape)[0]])
    native_faces = trial._faces(shape)
    selected = next(pair for pair in native_faces
                    if pair[1].wrapped.IsSame(shape.faces()[selector["face_indices"][0]].wrapped))
    altered = tuple(pair for pair in native_faces if pair != selected)
    if mode == "ambiguous":
        altered = native_faces + ((len(native_faces) + 1, selected[1]),)
    monkeypatch.setattr(trial, "_faces", lambda source: altered)
    with pytest.raises(ValueError, match="unambiguous native face correspondence"):
        trial.prepare(shape, selector)


def test_explicit_normalization_copies_the_caller_selection():
    shape = rounded()
    selector = exact(shape)
    before = copy.deepcopy(selector)
    normalized = trial.normalize_trial_selector(selector)
    assert selector == before
    assert normalized["face_indices"] is not selector["face_indices"]
    assert normalized["var"] == "part"
