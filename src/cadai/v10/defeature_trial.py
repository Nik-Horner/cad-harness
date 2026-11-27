"""Owned single native trial; publication and failure reuse belong to the harness.

Binary content identity is not geometric equivalence across copies or recovery.
Only completed, valid trials with surviving requested faces are reusable errors.
"""
import hashlib
import io
import json
import re
import time
from dataclasses import dataclass

from cadai.v10.defeaturing import normalize_selector
from cadai.v10.material_measure import measure


LIMITS = ("Deletion history verifies selected faces only, not selection intent, dimensions "
          "or preservation of other geometry. Failure reuse applies only to this typed "
          "operation in the current CAD worker; raw execute and snippets are not cached. "
          "Binary content identity is not a canonical geometry hash across equivalent copies.")
OPTIONS = {"schema_version": 1, "run_parallel": False, "fill_history": True,
           "copy_geometry": True, "copy_mesh": False, "binary_formats": [3, 4]}


def content_sha256(shape):
    from OCP.BinTools import BinTools, BinTools_FormatVersion
    digest = hashlib.sha256()
    # V3 retains cached UV endpoints that V4 omits. Length-delimited binary
    # records retain exact doubles without conflating those native states.
    for number, version in ((3, BinTools_FormatVersion.BinTools_FormatVersion_VERSION_3),
                            (4, BinTools_FormatVersion.BinTools_FormatVersion_VERSION_4)):
        stream = io.BytesIO()
        BinTools.Write_s(shape.wrapped, stream, False, False, version)
        data = stream.getvalue()
        if not data:
            raise ValueError("empty native serialization")
        digest.update(number.to_bytes(1, "big"))
        digest.update(len(data).to_bytes(8, "big"))
        digest.update(data)
    return digest.hexdigest()


def _faces(shape):
    from build123d import Face
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp
    from OCP.TopTools import TopTools_IndexedMapOfShape
    from OCP.TopoDS import TopoDS
    indexed = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(shape.wrapped, TopAbs_FACE, indexed)
    return tuple((index, Face(TopoDS.Face_s(indexed.FindKey(index))))
                 for index in range(1, indexed.Extent() + 1))


@dataclass(frozen=True)
class Prepared:
    shape: object
    faces: tuple
    indices: tuple
    selector: dict
    input_measurement: dict
    input_sha256: str
    key: str
    native_version: str


def normalize_trial_selector(selector):
    """Normalize legacy predicates or an exact current-content face selection."""
    if not isinstance(selector, dict):
        raise ValueError("selector must be an object")
    explicit = "face_indices" in selector or "native_content_sha256" in selector
    if not explicit:
        if set(selector) - {"var", "surface_type", "radius", "minor_radius", "zmin", "zmax"}:
            raise ValueError("unsupported face selector argument")
        return normalize_selector(**selector)
    if set(selector) - {"var", "face_indices", "native_content_sha256"}:
        raise ValueError("exact face indices cannot be mixed with surface/radius/z selectors")
    indices = selector.get("face_indices")
    if not isinstance(indices, list) or not 1 <= len(indices) <= 128 \
            or any(type(index) is not int or index < 0 for index in indices):
        raise ValueError("face_indices must list between 1 and 128 nonnegative integer indices")
    if len(set(indices)) != len(indices):
        raise ValueError("face_indices must be unique")
    digest = selector.get("native_content_sha256")
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("native_content_sha256 must be a lowercase SHA256")
    name = normalize_selector(var=selector.get("var", "part"))["var"]
    return {"var": name, "face_indices": list(indices), "native_content_sha256": digest}


def prepare(shape, selector):
    import OCP
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Defeaturing

    selector = normalize_trial_selector(selector)
    measured = measure(shape)
    if measured["solid_count"] != 1:
        raise ValueError("defeature input must contain one positive-volume solid")
    native_faces = _faces(shape)
    indices, faces = [], []
    if "face_indices" in selector:
        digest = content_sha256(shape)
        if digest != selector["native_content_sha256"]:
            raise ValueError("native content changed; inspect current faces before selecting again")
        inspected_faces = tuple(shape.faces())
        if any(index >= len(inspected_faces) for index in selector["face_indices"]):
            raise ValueError("face index is outside the current shape.faces() list")
        for index in selector["face_indices"]:
            source = inspected_faces[index]
            matches = [(native_index, face) for native_index, face in native_faces
                       if face.wrapped.IsSame(source.wrapped)]
            if len(matches) != 1 or matches[0][0] in indices:
                raise ValueError("inspected face has no unambiguous native face correspondence")
            indices.append(matches[0][0])
            faces.append(matches[0][1])
    else:
        for index, face in native_faces:
            kind = face.geom_type.name
            if kind != selector["surface_type"]:
                continue
            if selector["radius"] is not None:
                surface = BRepAdaptor_Surface(face.wrapped)
                radius = surface.Cylinder().Radius() if kind == "CYLINDER" else surface.Sphere().Radius()
                if abs(radius - selector["radius"]) >= .05:
                    continue
            if selector["minor_radius"] is not None \
                    and abs(BRepAdaptor_Surface(face.wrapped).Torus().MinorRadius() - selector["minor_radius"]) >= .05:
                continue
            if selector["zmin"] is not None and face.center().Z < selector["zmin"]:
                continue
            if selector["zmax"] is not None and face.center().Z > selector["zmax"]:
                continue
            indices.append(index)
            faces.append(face)
    if not faces:
        raise ValueError("no faces matched the selector")
    ordered = sorted(zip(indices, faces), key=lambda item: item[0])
    indices, faces = [item[0] for item in ordered], [item[1] for item in ordered]
    digest = content_sha256(shape)
    if "face_indices" in selector and digest != selector["native_content_sha256"]:
        raise ValueError("native content changed; inspect current faces before selecting again")
    version = str(OCP.__version__)
    identity = {"input_sha256": digest, "selected_face_indices": indices,
                "options": OPTIONS, "native_version": version,
                # Failure memory never crosses worker boundaries. The loaded
                # native class identity also separates a changed adapter.
                "native_class_identity": id(BRepAlgoAPI_Defeaturing)}
    key = hashlib.sha256(json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return Prepared(shape, tuple(faces), tuple(indices), selector, measured, digest, key, version)


def run(prepared):
    """Return (candidate or None, serializable report, reusable_failure)."""
    from build123d import Compound
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Defeaturing
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
    from OCP.TopTools import TopTools_ListOfShape

    report = {"operation": "defeature", "status": "unknown", "committed": False,
              "native_call_executed": False, "cached_failure": False,
              "input_native_sha256": prepared.input_sha256, "trial_key": prepared.key,
              "selected_face_indices": list(prepared.indices), "selector": prepared.selector,
              "face_index_origin": "one-based native TopExp indexed face map",
              "input_measurement": prepared.input_measurement, "options": OPTIONS,
              "native_version": prepared.native_version, "limits": LIMITS}
    candidate, reusable = None, False
    started = time.monotonic()
    try:
        copied = BRepBuilderAPI_Copy(prepared.shape.wrapped, copyGeom=True, copyMesh=False)
        copied.Check()
        clone = Compound.cast(copied.Shape())
        if clone.wrapped.IsSame(prepared.shape.wrapped):
            raise ValueError("native trial did not obtain an independent copy")
        clone_faces, targets = [face for _, face in _faces(clone)], []
        for source_face in prepared.faces:
            mapped = copied.ModifiedShape(source_face.wrapped)
            matches = [face for face in clone_faces if face.wrapped.IsSame(mapped)]
            if len(matches) != 1 or matches[0].wrapped.IsSame(source_face.wrapped):
                raise ValueError("native copied-face correspondence is unresolved")
            targets.append(matches[0])
        operation = BRepAlgoAPI_Defeaturing()
        operation.SetShape(clone.wrapped)
        operation.SetRunParallel(False)
        operation.SetToFillHistory(True)
        requested = TopTools_ListOfShape()
        for face in targets:
            requested.Append(face.wrapped)
        operation.AddFacesToRemove(requested)
        report["native_call_executed"] = True
        operation.Build()
        report["native_completed"] = bool(operation.IsDone())
        if not operation.IsDone():
            raise ValueError("OCCT did not complete")
        errors, warnings = getattr(operation, "HasErrors", None), getattr(operation, "HasWarnings", None)
        report["error_report_available"], report["warning_report_available"] = callable(errors), callable(warnings)
        if (callable(errors) and errors()) or (callable(warnings) and warnings()):
            raise ValueError("OCCT reported errors or warnings")
        if not operation.HasHistory():
            raise ValueError("removal history is unavailable")
        raw = operation.Shape()
        if raw.IsNull():
            raise ValueError("OCCT returned a null shape")
        result = Compound.cast(raw)
        result_measurement = measure(result)
        if result_measurement["solid_count"] != 1:
            raise ValueError("native result must contain one positive-volume solid")
        result_faces = [face for _, face in _faces(result)]
        history = [{"source_face_index": index, "deleted": bool(operation.IsDeleted(face.wrapped)),
                    "retained_identity": any(face.wrapped.IsSame(other.wrapped) for other in result_faces)}
                   for index, face in zip(prepared.indices, targets)]
        report.update(result_measurement=result_measurement, selected_face_history=history,
                      requested_face_count=len(targets), deleted_face_count=sum(item["deleted"] for item in history),
                      retained_face_count=sum(item["retained_identity"] for item in history))
        if all(item["deleted"] and not item["retained_identity"] for item in history):
            candidate = result.solids()[0]
            report["status"] = "requested_faces_removed"
        else:
            report.update(status="requested_faces_survived", error="Requested faces survived; change the effective selection or method before another native trial.")
            reusable = True
    except MemoryError:
        raise
    except Exception as exc:
        report.update(error=f"{type(exc).__name__}: {exc}")
    report["elapsed_s"] = round(time.monotonic() - started, 6)
    try:
        unchanged = content_sha256(prepared.shape) == prepared.input_sha256
    except MemoryError:
        raise
    except Exception as exc:
        unchanged = False
        report["input_check_error"] = f"{type(exc).__name__}: {exc}"
    report["input_preserved"] = unchanged
    if not unchanged:
        candidate, reusable = None, False
        report.update(status="unknown", error="Native source preservation could not be established after the copied trial; this geometry must not be reused.")
    return candidate, report, reusable
