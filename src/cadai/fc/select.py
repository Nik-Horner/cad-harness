"""Resolve recipe selectors to FreeCAD sub-element names ("Face6", "Edge12").

Only used while BUILDING from a recipe. Once a feature exists, its
references are FreeCAD's own (Base = (Pad, ["Edge3", ...])) and FreeCAD's
topological naming keeps them attached through later edits — exactly as
if a person had clicked the edges in the GUI.

"of": <node> restricts to faces that node created: faces on the feature's
shape with no geometric twin on the previous feature's shape.
"""

from __future__ import annotations

import math

EPS = 1e-3
TOL = 0.5


class SelectError(ValueError):
    pass


def _surf(face) -> str:
    return face.Surface.__class__.__name__  # Plane, Cylinder, Cone, ...


def _curve(edge) -> str:
    return edge.Curve.__class__.__name__  # Line, Circle, BSplineCurve, ...


def _n(face):
    return face.normalAt(*face.Surface.parameter(face.CenterOfMass)) if _surf(face) == "Plane" else None


def face_key(face):
    c = face.CenterOfMass
    k = {"surf": _surf(face), "c": (c.x, c.y, c.z), "area": face.Area}
    if k["surf"] == "Plane":
        n = _n(face)
        k["n"] = (n.x, n.y, n.z)
    elif k["surf"] == "Cylinder":
        a = face.Surface.Axis
        k["axis"] = (a.x, a.y, a.z)
        k["r"] = face.Surface.Radius
    return k


def _same(a, b) -> bool:
    if a["surf"] != b["surf"]:
        return False
    if math.dist(a["c"], b["c"]) > EPS * 10:
        return False
    return abs(a["area"] - b["area"]) <= 1e-3 * max(1.0, a["area"])


def created_faces(prev_shape, shape) -> list[int]:
    """Indices (0-based) of faces in `shape` that are new relative to `prev_shape`."""
    old = [face_key(f) for f in prev_shape.Faces] if prev_shape is not None and not prev_shape.isNull() else []
    out = []
    for i, f in enumerate(shape.Faces):
        k = face_key(f)
        if not any(_same(k, o) for o in old):
            out.append(i)
    return out


def _on_boundary(pt, bb) -> bool:
    return (abs(pt.x - bb.XMin) < TOL or abs(pt.x - bb.XMax) < TOL
            or abs(pt.y - bb.YMin) < TOL or abs(pt.y - bb.YMax) < TOL)


def _axis(s: str):
    import FreeCAD as App

    sign = -1.0 if str(s).startswith("-") else 1.0
    a = str(s).strip("+-").upper()
    return {"X": App.Vector(sign, 0, 0), "Y": App.Vector(0, sign, 0), "Z": App.Vector(0, 0, sign)}[a]


def _filter_faces(items, filters, shape):
    import FreeCAD as App

    bb = shape.BoundBox
    out = list(items)  # list of (index, face)
    for name, arg in filters:
        if name == "planar":
            out = [(i, f) for i, f in out if _surf(f) == "Plane"]
        elif name == "cylindrical":
            out = [(i, f) for i, f in out if _surf(f) == "Cylinder"]
        elif name in ("top", "bottom"):
            want = 1.0 if name == "top" else -1.0
            pl = [(i, f) for i, f in out if _surf(f) == "Plane" and _n(f).z * want > 0.999]
            if pl:
                ext = (max if name == "top" else min)(f.CenterOfMass.z for _, f in pl)
                out = [(i, f) for i, f in pl if abs(f.CenterOfMass.z - ext) < EPS * 10]
            else:
                out = []
        elif name == "vertical":
            out = [(i, f) for i, f in out if (_surf(f) == "Plane" and abs(_n(f).z) < 1e-3)
                   or (_surf(f) == "Cylinder" and abs(f.Surface.Axis.z) > 0.999)]
        elif name == "horizontal":
            out = [(i, f) for i, f in out if _surf(f) == "Plane" and abs(_n(f).z) > 0.999]
        elif name == "direction":
            d = _axis(arg)
            out = [(i, f) for i, f in out if _surf(f) == "Plane" and _n(f).dot(d) > 0.999]
        elif name == "largest":
            out = [max(out, key=lambda t: t[1].Area)] if out else []
        elif name == "smallest":
            out = [min(out, key=lambda t: t[1].Area)] if out else []
        elif name == "nearest":
            p = App.Vector(*[float(x) for x in arg])
            out = [min(out, key=lambda t: (t[1].CenterOfMass - p).Length)] if out else []
        elif name == "outer":
            out = [(i, f) for i, f in out if _on_boundary(f.CenterOfMass, bb) or (_surf(f) == "Plane" and abs(_n(f).z) > 0.999)]
        elif name == "inner":
            out = [(i, f) for i, f in out if not _on_boundary(f.CenterOfMass, bb)]
        elif name == "index":
            k = int(arg)
            out = [out[k]] if -len(out) <= k < len(out) else []
        elif name == "radius<":
            out = [(i, f) for i, f in out if _surf(f) == "Cylinder" and f.Surface.Radius < float(arg)]
        elif name == "radius>":
            out = [(i, f) for i, f in out if _surf(f) == "Cylinder" and f.Surface.Radius > float(arg)]
    return out


def _edge_zs(e):
    return [v.Point.z for v in e.Vertexes] or [e.CenterOfMass.z]


def _filter_edges(items, filters, shape):
    import FreeCAD as App

    bb = shape.BoundBox
    out = list(items)
    for name, arg in filters:
        if name == "circular":
            out = [(i, e) for i, e in out if _curve(e) == "Circle"]
        elif name == "line":
            out = [(i, e) for i, e in out if _curve(e) == "Line"]
        elif name == "vertical":
            out = [(i, e) for i, e in out if _curve(e) == "Line" and len(e.Vertexes) == 2
                   and abs((e.Vertexes[1].Point - e.Vertexes[0].Point).normalize().z) > 0.999]
        elif name == "horizontal":
            out = [(i, e) for i, e in out if max(_edge_zs(e)) - min(_edge_zs(e)) < EPS
                   and abs(e.BoundBox.ZLength) < EPS]
        elif name in ("top", "bottom"):
            zs = [(max if name == "top" else min)(_edge_zs(e)) for _, e in out]
            if zs:
                ext = (max if name == "top" else min)(zs)
                out = [(i, e) for i, e in out if abs(e.BoundBox.ZMax - ext) < EPS * 10 and abs(e.BoundBox.ZMin - ext) < EPS * 10]
        elif name == "largest":
            out = [max(out, key=lambda t: t[1].Length)] if out else []
        elif name == "smallest":
            out = [min(out, key=lambda t: t[1].Length)] if out else []
        elif name == "nearest":
            p = App.Vector(*[float(x) for x in arg])
            out = [min(out, key=lambda t: (t[1].CenterOfMass - p).Length)] if out else []
        elif name == "outer":
            out = [(i, e) for i, e in out if _on_boundary(e.CenterOfMass, bb)]
        elif name == "inner":
            out = [(i, e) for i, e in out if not _on_boundary(e.CenterOfMass, bb)]
        elif name == "index":
            k = int(arg)
            out = [out[k]] if -len(out) <= k < len(out) else []
        elif name == "radius<":
            out = [(i, e) for i, e in out if _curve(e) == "Circle" and e.Curve.Radius < float(arg)]
        elif name == "radius>":
            out = [(i, e) for i, e in out if _curve(e) == "Circle" and e.Curve.Radius > float(arg)]
        elif name == "length<":
            out = [(i, e) for i, e in out if e.Length < float(arg)]
        elif name == "length>":
            out = [(i, e) for i, e in out if e.Length > float(arg)]
    return out


def resolve(sel, shape, created: dict[str, list] | None, what: str = "selector") -> list[str]:
    """Selector → ["Face3", ...] or ["Edge7", ...] on `shape` (the current tip)."""
    if shape is None or shape.isNull():
        raise SelectError(f"{what}: no solid to select from yet")
    created = created or {}
    faces = list(enumerate(shape.Faces))
    of = sel.get("of")
    if of:
        if of not in created:
            raise SelectError(f"{what}: '{of}' has not been built yet")
        keys = created[of]
        # A face "belongs" to `of` if it lies on a surface `of` created.
        faces = [(i, f) for i, f in faces if any(_loose_same(face_key(f), k) for k in keys)]
    if sel["type"] == "faces":
        out = _filter_faces(faces, sel["where"], shape)
        if not out:
            raise SelectError(f"{what}: no faces match")
        return [f"Face{i + 1}" for i, _ in out]
    if of:
        want = set()
        for _, f in faces:
            for e in f.Edges:
                for j, e2 in enumerate(shape.Edges):
                    if e2.isSame(e):
                        want.add(j)
        edges = [(j, shape.Edges[j]) for j in sorted(want)]
    else:
        edges = list(enumerate(shape.Edges))
    out = _filter_edges(edges, sel["where"], shape)
    if not out:
        raise SelectError(f"{what}: no edges match")
    return [f"Edge{i + 1}" for i, _ in out]


def _loose_same(a, b) -> bool:
    """Same underlying surface (plane/axis) even if a later feature trimmed it."""
    if a["surf"] != b["surf"]:
        return False
    if a["surf"] == "Plane":
        if sum(x * y for x, y in zip(a["n"], b["n"])) < 0.999:
            return False
        off_a = sum(x * y for x, y in zip(a["n"], a["c"]))
        off_b = sum(x * y for x, y in zip(b["n"], b["c"]))
        return abs(off_a - off_b) < EPS * 10 and math.dist(a["c"], b["c"]) < max(TOL * 4, math.sqrt(max(a["area"], b["area"])))
    if a["surf"] == "Cylinder":
        return abs(a["r"] - b["r"]) < EPS * 10 and abs(abs(sum(x * y for x, y in zip(a["axis"], b["axis"]))) - 1) < 1e-3 \
            and math.dist(a["c"][:2], b["c"][:2]) < EPS * 100
    return math.dist(a["c"], b["c"]) < TOL * 4
