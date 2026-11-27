"""Own geometry adapter with synthetic API objects; no CAD runtime imported."""
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from cadai.v10.geometry_inspection import inspect


def vector(x, y, z):
    return SimpleNamespace(X=x, Y=y, Z=z)


def shape(faces=()):
    box = SimpleNamespace(min=vector(0, 0, 0), max=vector(4, 5, 6), size=vector(4, 5, 6))
    return SimpleNamespace(is_valid=True, volume=120, area=148,
        bounding_box=lambda: box, solids=lambda: [object()], shells=lambda: [object()],
        faces=lambda: list(faces), edges=lambda: [])


def face(kind, **values):
    source = shape()
    values = {"geom_type": SimpleNamespace(name=kind), "center": lambda: vector(1, 2, 3),
              "bounding_box": source.bounding_box, "area": 3, **values}
    return SimpleNamespace(**values)


@pytest.mark.parametrize("predicate", [True, lambda: True])
def test_validity_supports_property_and_callable_without_guessing(predicate):
    source = shape()
    source.is_valid = predicate
    assert inspect(source)["summary"]["valid"] is True


def test_filtered_pages_retain_actual_face_indices_and_torus_radii():
    torus = face("TORUS", radii=(7, 2), axis_of_rotation=SimpleNamespace(
        position=vector(0, 0, 0), direction=vector(0, 0, 1)))
    source = shape([face("PLANE"), torus, face("PLANE"), torus])
    first = inspect(source, kind="faces", geometry_type="torus", limit=1)
    second = inspect(source, kind="faces", geometry_type="torus", limit=1,
                     offset=first["next_offset"])
    assert first["total"] == 4 and first["matched"] == 2
    assert first["rows"][0]["index"] == 1 and second["rows"][0]["index"] == 3
    assert first["rows"][0]["radii_mm"] == {"major": 7, "minor": 2}
    assert second["next_offset"] is None


def test_unavailable_face_fields_are_unknown_with_explicit_issues():
    cylinder = face("CYLINDER")
    report = inspect(shape([cylinder]), kind="faces")
    row = report["rows"][0]
    assert row["radius_mm"] is None and row["axis"] is None
    assert {issue["field"] for issue in row["issues"]} == {"radius_mm", "axis"}


def test_nonfinite_metrics_and_nonboolean_validity_cannot_be_reported_as_good():
    source = shape()
    source.volume = float("nan")
    source.is_valid = "valid"
    report = inspect(source)
    assert report["summary"]["volume_mm3"] is None
    assert report["summary"]["valid"] is None
    assert len(report["summary"]["issues"]) == 2


@pytest.mark.parametrize("kwargs", [{"limit": 129}, {"offset": True}, {"kind": "invented"}])
def test_invalid_or_unbounded_inspection_requests_are_refused(kwargs):
    with pytest.raises(ValueError):
        inspect(shape(), **kwargs)


@pytest.mark.parametrize("phase", ["metric", "collection", "type"])
def test_native_allocation_failure_is_not_hidden_as_an_unknown_field(monkeypatch, phase):
    from cadai.v10 import geometry_inspection

    def exhausted(*args):
        raise MemoryError("native allocation refused")

    source = shape([face("PLANE")])
    if phase == "metric":
        source.bounding_box = exhausted
    elif phase == "collection":
        source.faces = exhausted
    else:
        monkeypatch.setattr(geometry_inspection, "_type", exhausted)
    with pytest.raises(MemoryError):
        inspect(source, kind="faces")
