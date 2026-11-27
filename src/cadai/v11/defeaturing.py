"""General face-removal recipe with checked OCCT operation postconditions.

Selectors are caller interpretations. Deletion history does not establish edit
intent, dimensions, or preservation of surfaces outside the requested feature.
"""
import keyword
import math
import re


def _finite(value, name, *, positive=False):
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a finite number")
    try:
        value = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a finite number") from None
    if not math.isfinite(value) or (positive and value <= 0):
        raise ValueError(f"{name} must be finite" + (" and positive" if positive else ""))
    return value


def normalize_selector(var="part", surface_type="TORUS", radius=None,
                       minor_radius=None, zmin=None, zmax=None):
    if (not isinstance(var, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", var)
            or keyword.iskeyword(var) or var == "original" or var.startswith("_cadai_defeature_")):
        raise ValueError("var must name an editable shape, preserving original and recipe locals")
    if surface_type not in ("TORUS", "CYLINDER", "CONE", "SPHERE", "BSPLINE"):
        raise ValueError("unsupported face surface type")
    if radius is not None and surface_type not in ("CYLINDER", "SPHERE"):
        raise ValueError("radius selects cylindrical or spherical faces")
    if minor_radius is not None and surface_type != "TORUS":
        raise ValueError("minor_radius selects toroidal faces")
    radius = _finite(radius, "radius", positive=True) if radius is not None else None
    minor_radius = _finite(minor_radius, "minor_radius", positive=True) if minor_radius is not None else None
    zmin = _finite(zmin, "zmin") if zmin is not None else None
    zmax = _finite(zmax, "zmax") if zmax is not None else None
    if zmin is not None and zmax is not None and zmin > zmax:
        raise ValueError("zmin must not exceed zmax")
    return {"var": var, "surface_type": surface_type, "radius": radius,
            "minor_radius": minor_radius, "zmin": zmin, "zmax": zmax}


def defeature_snippet(var="part", surface_type="TORUS", radius=None,
                      minor_radius=None, zmin=None, zmax=None):
    selector = normalize_selector(var, surface_type, radius, minor_radius, zmin, zmax)
    var, surface_type, radius, minor_radius, zmin, zmax = (
        selector[key] for key in ("var", "surface_type", "radius", "minor_radius", "zmin", "zmax"))
    conditions = [f"_cadai_defeature_face.geom_type.name == {surface_type!r}"]
    if radius is not None:
        conditions.append(f"abs(_cadai_defeature_radius(_cadai_defeature_face) - {radius!r}) < 0.05")
    if minor_radius is not None:
        conditions.append(f"abs(_cadai_defeature_minor(_cadai_defeature_face) - {minor_radius!r}) < 0.05")
    if zmin is not None:
        conditions.append(f"_cadai_defeature_face.center().Z >= {zmin!r}")
    if zmax is not None:
        conditions.append(f"_cadai_defeature_face.center().Z <= {zmax!r}")
    condition = " and ".join(conditions)
    return f'''
from OCP.BRepAlgoAPI import BRepAlgoAPI_Defeaturing as _cadai_defeature_algorithm
from OCP.TopTools import TopTools_ListOfShape as _cadai_defeature_list
from OCP.BRepAdaptor import BRepAdaptor_Surface as _cadai_defeature_surface
from OCP.TopAbs import TopAbs_ShapeEnum as _cadai_defeature_types
from build123d import Compound as _cadai_defeature_wrapper
import math as _cadai_defeature_math
import json as _cadai_defeature_json

def _cadai_defeature_minor(face):
    return _cadai_defeature_surface(face.wrapped).Torus().MinorRadius()

def _cadai_defeature_radius(face):
    surface = _cadai_defeature_surface(face.wrapped)
    if face.geom_type.name == "CYLINDER":
        return surface.Cylinder().Radius()
    return surface.Sphere().Radius()

_cadai_defeature_before = {var}
assert len(_cadai_defeature_before.solids()) == 1, "defeature: input must contain one solid"
_cadai_defeature_input_parts = _cadai_defeature_before.get_top_level_shapes()
assert len(_cadai_defeature_input_parts) == 1 and _cadai_defeature_input_parts[0].wrapped.ShapeType() == _cadai_defeature_types.TopAbs_SOLID, "defeature: input must contain only one solid"
_cadai_defeature_valid_before = _cadai_defeature_before.is_valid
_cadai_defeature_valid_before = _cadai_defeature_valid_before() if callable(_cadai_defeature_valid_before) else _cadai_defeature_valid_before
assert _cadai_defeature_valid_before, "defeature: input invalid"
_cadai_defeature_v0 = _cadai_defeature_before.volume
assert _cadai_defeature_math.isfinite(_cadai_defeature_v0) and _cadai_defeature_v0 > 0, "defeature: input volume invalid"
_cadai_defeature_targets = []
for _cadai_defeature_face in _cadai_defeature_before.faces():
    if {condition}:
        _cadai_defeature_targets.append(_cadai_defeature_face)
assert _cadai_defeature_targets, "defeature: no faces matched the selector"
_cadai_defeature_op = _cadai_defeature_algorithm()
_cadai_defeature_op.SetShape(_cadai_defeature_before.wrapped)
_cadai_defeature_op.SetToFillHistory(True)
_cadai_defeature_faces = _cadai_defeature_list()
for _cadai_defeature_face in _cadai_defeature_targets:
    _cadai_defeature_faces.Append(_cadai_defeature_face.wrapped)
_cadai_defeature_op.AddFacesToRemove(_cadai_defeature_faces)
_cadai_defeature_op.Build()
assert _cadai_defeature_op.IsDone(), "defeature: OCCT did not complete"
_cadai_defeature_errors_available = hasattr(_cadai_defeature_op, "HasErrors")
_cadai_defeature_warnings_available = hasattr(_cadai_defeature_op, "HasWarnings")
assert not _cadai_defeature_errors_available or not _cadai_defeature_op.HasErrors(), "defeature: OCCT reported errors"
assert not _cadai_defeature_warnings_available or not _cadai_defeature_op.HasWarnings(), "defeature: OCCT reported warnings"
assert _cadai_defeature_op.HasHistory(), "defeature: removal history unavailable"
_cadai_defeature_raw = _cadai_defeature_op.Shape()
assert not _cadai_defeature_raw.IsNull(), "defeature: null result"
_cadai_defeature_result = _cadai_defeature_wrapper.cast(_cadai_defeature_raw)
_cadai_defeature_solids = _cadai_defeature_result.solids()
assert len(_cadai_defeature_solids) == 1, "defeature: result must contain one solid"
_cadai_defeature_result_parts = _cadai_defeature_result.get_top_level_shapes()
assert len(_cadai_defeature_result_parts) == 1 and _cadai_defeature_result_parts[0].wrapped.ShapeType() == _cadai_defeature_types.TopAbs_SOLID, "defeature: result contains extra geometry"
_cadai_defeature_valid = _cadai_defeature_result.is_valid
_cadai_defeature_valid = _cadai_defeature_valid() if callable(_cadai_defeature_valid) else _cadai_defeature_valid
assert _cadai_defeature_valid, "defeature: invalid result"
_cadai_defeature_v1 = _cadai_defeature_result.volume
assert _cadai_defeature_math.isfinite(_cadai_defeature_v1) and _cadai_defeature_v1 > 0, "defeature: result volume invalid"
_cadai_defeature_deleted = [_cadai_defeature_op.IsDeleted(face.wrapped) for face in _cadai_defeature_targets]
_cadai_defeature_retained = [any(face.wrapped.IsSame(other.wrapped) for other in _cadai_defeature_result.faces()) for face in _cadai_defeature_targets]
assert all(_cadai_defeature_deleted) and not any(_cadai_defeature_retained), "defeature: requested faces survived; IsDone is not proof of removal"
{var} = _cadai_defeature_solids[0]
show({var}, {var!r})
print(_cadai_defeature_json.dumps({{
    "operation": "defeature", "status": "requested_faces_removed",
    "requested_face_count": len(_cadai_defeature_targets),
    "deleted_face_count": sum(_cadai_defeature_deleted),
    "retained_face_count": sum(_cadai_defeature_retained),
    "error_report_available": _cadai_defeature_errors_available,
    "warning_report_available": _cadai_defeature_warnings_available,
    "before_volume_mm3": _cadai_defeature_v0, "after_volume_mm3": _cadai_defeature_v1,
    "volume_delta_mm3": _cadai_defeature_v1 - _cadai_defeature_v0,
    "limits": "Deletion history verifies these selected faces only. Check intended dimensions, material change and protected geometry before banking."
}}))
'''
