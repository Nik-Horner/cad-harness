"""Bounded geometry inspection owned by CAD AI, independent of MCP vendors.

Uses build123d shape APIs and native OCCT analytic measurements when the wrapper
cannot expose a trimmed surface. Inspection never mutates a shape or reads a file. Face
indices describe this shape's current topology, not persistent feature ids.
"""
import math


MAX_ADJACENCY_INCIDENCES = 256
MAX_ADJACENCY_NEIGHBORS = 128
ADJACENCY_METHOD = "native TopExp edge-to-ancestor-face map with IsSame correspondence"
ADJACENCY_LIMITS = ("One-hop native edge/face incidence for this inspection page only. "
                    "Shared boundaries do not establish tangency, feature intent, "
                    "drawing coverage or preservation requirements. Indices belong "
                    "to this shape's current topology; seams can repeat one face.")


def _number(value):
    if isinstance(value, bool):
        raise ValueError("expected a finite number")
    value = float(value)
    if not math.isfinite(value):
        raise ValueError("expected a finite number")
    return value


def _vector(value):
    return [_number(value.X), _number(value.Y), _number(value.Z)]


def _read(row, field, operation, convert=lambda value: value):
    try:
        value = operation()
        if value is None:
            raise ValueError("geometry API returned no value")
        row[field] = convert(value)
    except MemoryError:
        raise
    except Exception as exc:
        row[field] = None
        row.setdefault("issues", []).append({"field": field, "error": type(exc).__name__,
                                             "reason": str(exc)[:240]})


def _valid(shape):
    value = shape.is_valid
    value = value() if callable(value) else value
    if not isinstance(value, bool):
        raise ValueError("validity predicate did not return a boolean")
    return value


def _box(shape):
    box = shape.bounding_box()
    return {"min": _vector(box.min), "max": _vector(box.max), "size": _vector(box.size)}


def _type(shape):
    value = shape.geom_type
    return value.name if hasattr(value, "name") else str(value)


def _axis(face):
    try:
        axis = face.axis_of_rotation
    except AttributeError:
        axis = None
    if axis is None:
        primitive = _primitive(face)
        native = primitive.Position().Axis()
        origin, direction = native.Location(), native.Direction()
        return {"origin": [_number(origin.X()), _number(origin.Y()), _number(origin.Z())],
                "direction": [_number(direction.X()), _number(direction.Y()), _number(direction.Z())]}
    return {"origin": _vector(axis.position), "direction": _vector(axis.direction)}


def _primitive(face):
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    adaptor = BRepAdaptor_Surface(face.wrapped)
    kind = _type(face)
    if kind == "CYLINDER":
        return adaptor.Cylinder()
    if kind == "SPHERE":
        return adaptor.Sphere()
    if kind == "TORUS":
        return adaptor.Torus()
    if kind == "CONE":
        return adaptor.Cone()
    raise ValueError("face does not expose an analytic primitive")


def _radius(face):
    value = getattr(face, "radius", None)
    return _primitive(face).Radius() if value is None else value


def _torus_radii(face):
    try:
        value = face.radii
    except AttributeError:
        value = None
    if value is None:
        torus = _primitive(face)
        return torus.MajorRadius(), torus.MinorRadius()
    return value


def _radii(value):
    if len(value) != 2:
        raise ValueError("torus radii must contain major and minor values")
    return {"major": _number(value[0]), "minor": _number(value[1])}


def _face_facts(index, face, item_type=None):
    row = {"index": index}
    if item_type is None:
        _read(row, "geometry_type", lambda: _type(face))
        item_type = row["geometry_type"] or "UNKNOWN"
    row["geometry_type"] = item_type
    _read(row, "center_mm", lambda: face.center(), _vector)
    _read(row, "box_mm", lambda: _box(face))
    _read(row, "area_mm2", lambda: face.area, _number)
    if item_type == "PLANE":
        _read(row, "normal", lambda: face.normal_at(), _vector)
    if item_type in ("CYLINDER", "CONE", "SPHERE", "TORUS"):
        _read(row, "axis", lambda: _axis(face))
    if item_type in ("CYLINDER", "SPHERE"):
        _read(row, "radius_mm", lambda: _radius(face), _number)
    if item_type == "TORUS":
        _read(row, "radii_mm", lambda: _torus_radii(face), _radii)
    return row


def _native_adjacency(shape, faces, edges, rows, kind):
    from OCP.BRep import BRep_Tool
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE
    from OCP.TopExp import TopExp
    from OCP.TopTools import (TopTools_IndexedDataMapOfShapeListOfShape,
                              TopTools_IndexedMapOfShape)

    if faces is None or edges is None:
        raise ValueError("face or edge collection is unavailable")

    def indexed(items, label):
        mapping = TopTools_IndexedMapOfShape()
        for index, item in enumerate(items):
            if mapping.Add(item.wrapped) != index + 1:
                raise ValueError(f"ambiguous duplicate native {label} identity")
        return mapping

    def index_of(native, mapping, items, label):
        position = mapping.FindIndex(native)
        if position <= 0 or not items[position - 1].wrapped.IsSame(native):
            raise ValueError(f"native {label} correspondence is missing or ambiguous")
        return position - 1

    face_map, edge_map = indexed(faces, "face"), indexed(edges, "edge")
    requested_faces = {row["index"] for row in rows} if kind == "faces" else set()
    required_faces, requested_edges = {}, set()
    if kind == "faces":
        for face_index in requested_faces:
            for edge in faces[face_index].edges():
                edge_index = index_of(edge.wrapped, edge_map, edges, "boundary edge")
                requested_edges.add(edge_index)
                required_faces.setdefault(edge_index, set()).add(face_index)
                if len(requested_edges) > MAX_ADJACENCY_INCIDENCES:
                    raise ValueError("adjacency incidence budget exceeded; inspect a smaller page")
    else:
        requested_edges.update(row["index"] for row in rows)
    if len(requested_edges) > MAX_ADJACENCY_INCIDENCES:
        raise ValueError("adjacency incidence budget exceeded; inspect a smaller page")
    native_map = TopTools_IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndAncestors_s(shape.wrapped, TopAbs_EDGE, TopAbs_FACE, native_map)
    incidence, neighbors, occurrence_count = [], set(), 0
    for edge_index in sorted(requested_edges):
        edge = edges[edge_index]
        if not native_map.Contains(edge.wrapped):
            raise ValueError("native edge ancestry is missing")
        face_indices, occurrences = set(), 0
        for ancestor in native_map.FindFromKey(edge.wrapped):
            occurrences += 1
            occurrence_count += 1
            if occurrence_count > MAX_ADJACENCY_INCIDENCES:
                raise ValueError("adjacency incidence budget exceeded; inspect a smaller page")
            face_indices.add(index_of(ancestor, face_map, faces, "ancestor face"))
        if not face_indices or not required_faces.get(edge_index, set()).issubset(face_indices):
            raise ValueError("native edge ancestry does not resolve its boundary faces")
        neighbors.update(face_indices - requested_faces)
        if len(neighbors) > MAX_ADJACENCY_NEIGHBORS:
            raise ValueError("adjacency neighbor budget exceeded; inspect a smaller page")
        seam_faces = [index for index in sorted(face_indices)
                      if BRep_Tool.IsClosed_s(edge.wrapped, faces[index].wrapped)]
        incidence.append({"edge_index": edge_index, "face_indices": sorted(face_indices),
                          "ancestor_occurrence_count": occurrences, "seam_face_indices": seam_faces})
    return {"status": "resolved", "complete": True, "method": ADJACENCY_METHOD,
            "edge_incidence": incidence,
            "neighbor_faces": [_face_facts(index, faces[index]) for index in sorted(neighbors)],
            "limits": ADJACENCY_LIMITS}


def _unknown_adjacency(reason):
    return {"status": "unknown", "complete": False, "method": ADJACENCY_METHOD,
            "edge_incidence": [], "neighbor_faces": [],
            "reason": reason, "limits": ADJACENCY_LIMITS}


def inspect(shape, *, kind="summary", offset=0, limit=32, geometry_type=None,
            include_adjacency=False):
    """Read a summary or one page of faces/edges; errors remain explicit."""
    if kind not in ("summary", "faces", "edges"):
        raise ValueError("kind must be summary, faces or edges")
    if type(include_adjacency) is not bool:
        raise ValueError("include_adjacency must be a boolean")
    if include_adjacency and kind == "summary":
        raise ValueError("include_adjacency requires a face or edge page")
    if type(offset) is not int or offset < 0:
        raise ValueError("offset must be a nonnegative integer")
    if type(limit) is not int or not 1 <= limit <= 128:
        raise ValueError("limit must be an integer from 1 to 128")
    if geometry_type is not None and (not isinstance(geometry_type, str)
                                     or not geometry_type.strip() or len(geometry_type) > 64):
        raise ValueError("geometry_type must name a surface/curve type")
    if geometry_type is not None:
        geometry_type = geometry_type.strip().upper()
    if shape is None:
        result = {"status": "unknown", "reason": "No selected geometry. Build or recover a candidate first."}
        if include_adjacency:
            result["adjacency"] = _unknown_adjacency(result["reason"])
        return result
    summary = {}
    _read(summary, "valid", lambda: _valid(shape))
    _read(summary, "volume_mm3", lambda: shape.volume, _number)
    _read(summary, "area_mm2", lambda: shape.area, _number)
    _read(summary, "box_mm", lambda: _box(shape))
    collections = {}
    for name in ("solids", "shells", "faces", "edges"):
        try:
            collections[name] = list(getattr(shape, name)())
            summary[name] = len(collections[name])
        except MemoryError:
            raise
        except Exception as exc:
            collections[name] = None
            summary[name] = None
            summary.setdefault("issues", []).append({"field": name, "error": type(exc).__name__,
                                                      "reason": str(exc)[:240]})
    result = {"schema_version": 1, "summary": summary,
              "limits": "Surface/curve inspection only. Cylindrical faces are not a hole census; envelope metrics do not prove drawing fidelity."}
    if kind == "summary":
        return result
    items = collections[kind]
    if items is None:
        if include_adjacency:
            result["adjacency"] = _unknown_adjacency(f"Cannot inspect {kind}.")
        return dict(result, status="unknown", reason=f"Cannot inspect {kind}.")
    indexed = []
    filter_issues = []
    for index, item in enumerate(items):
        try:
            item_type = _type(item)
        except MemoryError:
            raise
        except Exception as exc:
            item_type = "UNKNOWN"
            if geometry_type is not None:
                filter_issues.append({"index": index, "error": type(exc).__name__})
        if geometry_type is None or item_type == geometry_type:
            indexed.append((index, item, item_type))
    rows = []
    for index, item, item_type in indexed[offset:offset + limit]:
        if kind == "faces":
            row = _face_facts(index, item, item_type)
        else:
            row = {"index": index, "geometry_type": item_type}
            _read(row, "center_mm", lambda: item.center(), _vector)
            _read(row, "box_mm", lambda: _box(item))
            _read(row, "length_mm", lambda: item.length, _number)
            if item_type == "CIRCLE":
                _read(row, "radius_mm", lambda: item.radius, _number)
        rows.append(row)
    result.update(kind=kind, rows=rows, total=len(items), matched=len(indexed),
                  offset=offset, next_offset=offset + limit if offset + limit < len(indexed) else None,
                  filter_unknown_count=len(filter_issues), filter_issues=filter_issues[:16])
    if include_adjacency:
        try:
            adjacency = _native_adjacency(shape, collections["faces"], collections["edges"], rows, kind)
        except MemoryError:
            raise
        except Exception as exc:
            adjacency = _unknown_adjacency(f"{type(exc).__name__}: {exc}")
        result["adjacency"] = adjacency
        if adjacency["complete"]:
            incidence = adjacency["edge_incidence"]
            for row in rows:
                if kind == "faces":
                    boundary = [item for item in incidence if row["index"] in item["face_indices"]]
                    row["boundary_edge_indices"] = [item["edge_index"] for item in boundary]
                    row["adjacent_face_indices"] = sorted({index for item in boundary
                                                           for index in item["face_indices"]
                                                           if index != row["index"]})
                else:
                    row["incident_face_indices"] = next(item["face_indices"] for item in incidence
                                                         if item["edge_index"] == row["index"])
    return result
