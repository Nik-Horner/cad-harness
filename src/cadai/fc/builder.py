"""Recipe JSON → native FreeCAD document (runs inside freecadcmd).

Every recipe node becomes the PartDesign object a person would have made
by hand: a Sketcher sketch with named dimensional constraints, a Pad /
Pocket / Hole / Fillet / Chamfer / Thickness / LinearPattern /
PolarPattern / Mirrored / Additive- or Subtractive- primitive. Numbers that
were expressions in the recipe become FreeCAD expressions against the
`Params` spreadsheet, so changing `wall` in the sheet moves every feature
that uses it — in FreeCAD or in our sidebar.
"""

from __future__ import annotations

import math
import re

import FreeCAD as App
import Part
import Sketcher

from .select import SelectError, created_faces, face_key, resolve

V = App.Vector
FUNCS = {"min", "max", "abs", "round", "sqrt", "floor", "ceil"}


class BuildError(ValueError):
    pass


# ---------------------------------------------------------------- expressions


class Ctx:
    """Per-document build state."""

    def __init__(self, doc, params: dict):
        self.doc = doc
        self.params = params            # name → number|expr (document + part)
        self.sheet = None
        self.created: dict[str, list] = {}   # node id → face keys it created
        self.objs: dict[str, object] = {}    # node id → FreeCAD object
        self.errors: dict[str, str] = {}

    def value(self, v, what: str) -> float:
        from cadai.doc.expr import ExprError, evaluate  # pure python, safe in FreeCAD

        try:
            return evaluate(v, self.params)
        except ExprError as e:
            raise BuildError(f"{what}: {e}") from e

    def fc_expr(self, v) -> str | None:
        """Recipe expression → FreeCAD expression (None for plain numbers).

        Idempotent: an already-translated "Params.x" is left alone, so
        helpers can pass either form without producing "Params.Params.x".
        """
        if not isinstance(v, str):
            return None
        s = v.strip()
        if "Params." in s:
            return s
        try:
            float(s)
            return None
        except ValueError:
            pass

        def sub(m):
            name = m.group(0)
            if name in FUNCS:
                return name
            if name in self.params:
                return f"Params.{name}"
            return name

        return re.sub(r"[A-Za-z_][A-Za-z0-9_]*", sub, s)

    def bind(self, obj, prop: str, v, what: str, unit_mm: bool = True):
        """Set a numeric property and, if it was an expression, bind it."""
        num = self.value(v, what)
        setattr(obj, prop, num)
        e = self.fc_expr(v)
        if e:
            obj.setExpression(prop, e)
        return num


def make_sheet(ctx: Ctx):
    sheet = ctx.doc.addObject("Spreadsheet::Sheet", "Params")
    sheet.Label = "Parameters"
    row = 1
    for name, v in ctx.params.items():
        sheet.set(f"A{row}", name)
        if isinstance(v, str):
            try:
                float(v)
                sheet.set(f"B{row}", str(v))
            except ValueError:
                sheet.set(f"B{row}", "=" + v)
        else:
            sheet.set(f"B{row}", repr(float(v)))
        sheet.setAlias(f"B{row}", name)
        row += 1
    ctx.sheet = sheet
    return sheet


# ---------------------------------------------------------------- planes


def origin_feature(body, role: str):
    for o in body.Origin.OriginFeatures:
        if getattr(o, "Role", "") == role or o.Name.startswith(role):
            return o
    raise BuildError(f"body has no {role}")


def tip_shape(body):
    t = body.Tip
    if t is None:
        return None
    try:
        s = t.Shape
    except Exception:
        return None
    return None if s.isNull() else s


def _desired_placement(face):
    """Sketch placement on a face whose local axes a maker can predict.

    Horizontal up-face: local (x, y) == global (x, y). Down-face: x = global
    X, y mirrored. Vertical faces: x runs along the face, y = +Z.
    """
    n = face.normalAt(*face.Surface.parameter(face.CenterOfMass))
    c = face.CenterOfMass
    d = n.dot(c)
    if abs(n.z) > 0.999:
        origin = V(0, 0, d / n.z)
        rot = App.Rotation() if n.z > 0 else App.Rotation(V(1, 0, 0), 180)
        return App.Placement(origin, rot)
    if abs(n.z) < 1e-3:
        x_dir = V(-n.y, n.x, 0)
        origin = V(n.x * d, n.y * d, 0)
        rot = App.Rotation(x_dir, V(0, 0, 1), n, "ZXY")
        return App.Placement(origin, rot)
    return None


def attach_sketch(ctx: Ctx, body, sk, plane, what: str):
    if isinstance(plane, str):
        sk.AttachmentSupport = [(origin_feature(body, f"{plane}_Plane"), "")]
        sk.MapMode = "FlatFace"
        return
    if "offset" in plane:
        attach_sketch(ctx, body, sk, plane["offset"], what)
        dist = ctx.value(plane["distance"], f"{what} offset")
        sk.AttachmentOffset = App.Placement(V(0, 0, dist), App.Rotation())
        e = ctx.fc_expr(plane["distance"])
        if e:
            sk.setExpression(".AttachmentOffset.Base.z", e)
        return
    shape = tip_shape(body)
    try:
        names = resolve(plane["face"], shape, ctx.created, f"{what} plane")
    except SelectError as e:
        raise BuildError(str(e)) from e
    face = shape.getElement(names[0])
    if face.Surface.__class__.__name__ != "Plane":
        raise BuildError(f"{what}: sketches need a flat face")
    sk.AttachmentSupport = [(body.Tip, names[0])]
    sk.MapMode = "FlatFace"
    ctx.doc.recompute()
    want = _desired_placement(face)
    if want is not None:
        # AttachmentOffset is applied after the attacher's own placement.
        sk.AttachmentOffset = sk.Placement.inverse().multiply(want)


# ---------------------------------------------------------------- sketches


class SketchWriter:
    """Adds geometry + named constraints; names are what the sidebar shows."""

    def __init__(self, ctx: Ctx, sk, what: str):
        self.ctx, self.sk, self.what = ctx, sk, what
        self.names: set[str] = set()

    def name(self, base: str) -> str:
        n, i = base, 2
        while n in self.names:
            n = f"{base}_{i}"
            i += 1
        self.names.add(n)
        return n

    def con(self, c, name: str | None = None, expr=None):
        idx = self.sk.addConstraint(c)
        if name:
            nm = self.name(name)
            self.sk.renameConstraint(idx, nm)
            e = self.ctx.fc_expr(expr) if expr is not None else None
            if e:
                self.sk.setExpression(f"Constraints.{nm}", e)
        return idx

    def place_point(self, geo: int, pos: int, x: float, y: float, ex=None, ey=None, label: str = ""):
        """Constrain a point to (x, y) from the sketch origin."""
        if abs(x) < 1e-9 and ex is None:
            self.con(Sketcher.Constraint("PointOnObject", geo, pos, -2))
        else:
            self.con(Sketcher.Constraint("DistanceX", -1, 1, geo, pos, x), f"{label}x", ex)
        if abs(y) < 1e-9 and ey is None:
            self.con(Sketcher.Constraint("PointOnObject", geo, pos, -1))
        else:
            self.con(Sketcher.Constraint("DistanceY", -1, 1, geo, pos, y), f"{label}y", ey)

    def center_point(self, cx, cy, ex, ey):
        """Construction point at the entity centre; returns geo index or -1 (origin)."""
        if abs(cx) < 1e-9 and abs(cy) < 1e-9 and ex is None and ey is None:
            return -1
        g = self.sk.addGeometry(Part.Point(V(cx, cy, 0)), True)
        self.place_point(g, 1, cx, cy, ex, ey, "center_")
        return g

    def lines_loop(self, pts):
        n = len(pts)
        first = None
        for i in range(n):
            g = self.sk.addGeometry(Part.LineSegment(V(*pts[i], 0), V(*pts[(i + 1) % n], 0)))
            first = g if first is None else first
        for i in range(n):
            self.con(Sketcher.Constraint("Coincident", first + i, 2, first + (i + 1) % n, 1))
        return first

    # -------------------------------------------------------- entities

    def rect(self, e):
        c = self.ctx
        w = c.value(e["width"], f"{self.what} width")
        h = c.value(e["height"], f"{self.what} height")
        cx, cy = (c.value(v, f"{self.what} center") for v in e["center"])
        r = c.value(e.get("corner_radius", 0), f"{self.what} corner radius")
        ang = c.value(e.get("angle", 0), f"{self.what} angle")
        ex, ey = (c.fc_expr(v) for v in e["center"])
        if r > 0:
            if r >= min(w, h) / 2:
                raise BuildError(f"{self.what}: corner radius must be under half the size")
            if ang:
                raise BuildError(f"{self.what}: rotated rounded rectangles are not supported yet")
            return self._rounded_rect(w, h, r, cx, cy, e, ex, ey)
        hw, hh = w / 2, h / 2
        ca, sa = math.cos(math.radians(ang)), math.sin(math.radians(ang))

        def rot(x, y):
            return (cx + x * ca - y * sa, cy + x * sa + y * ca)

        pts = [rot(-hw, -hh), rot(hw, -hh), rot(hw, hh), rot(-hw, hh)]
        g = self.lines_loop(pts)
        if ang:
            self.con(Sketcher.Constraint("Perpendicular", g, g + 1))
            self.con(Sketcher.Constraint("Parallel", g, g + 2))
            self.con(Sketcher.Constraint("Parallel", g + 1, g + 3))
            self.con(Sketcher.Constraint("Angle", g, math.radians(ang)), "angle", e.get("angle"))
            self.con(Sketcher.Constraint("Distance", g, w), "width", e["width"])
            self.con(Sketcher.Constraint("Distance", g + 1, h), "height", e["height"])
        else:
            self.con(Sketcher.Constraint("Horizontal", g))
            self.con(Sketcher.Constraint("Horizontal", g + 2))
            self.con(Sketcher.Constraint("Vertical", g + 1))
            self.con(Sketcher.Constraint("Vertical", g + 3))
            self.con(Sketcher.Constraint("DistanceX", g, 1, g, 2, w), "width", e["width"])
            self.con(Sketcher.Constraint("DistanceY", g + 1, 1, g + 1, 2, h), "height", e["height"])
        cp = self.center_point(cx, cy, ex, ey)
        self.con(Sketcher.Constraint("Symmetric", g, 1, g + 2, 1, cp, 1))

    def _rounded_rect(self, w, h, r, cx, cy, e, ex, ey):
        hw, hh = w / 2, h / 2
        sk = self.sk
        # lines: bottom, right, top, left ; arcs at BR, TR, TL, BL (CCW)
        lb = sk.addGeometry(Part.LineSegment(V(cx - hw + r, cy - hh, 0), V(cx + hw - r, cy - hh, 0)))
        lr = sk.addGeometry(Part.LineSegment(V(cx + hw, cy - hh + r, 0), V(cx + hw, cy + hh - r, 0)))
        lt = sk.addGeometry(Part.LineSegment(V(cx + hw - r, cy + hh, 0), V(cx - hw + r, cy + hh, 0)))
        ll = sk.addGeometry(Part.LineSegment(V(cx - hw, cy + hh - r, 0), V(cx - hw, cy - hh + r, 0)))

        def arc(x, y, a0):
            return sk.addGeometry(Part.ArcOfCircle(Part.Circle(V(x, y, 0), V(0, 0, 1), r),
                                                   math.radians(a0), math.radians(a0 + 90)))

        abr = arc(cx + hw - r, cy - hh + r, -90)
        atr = arc(cx + hw - r, cy + hh - r, 0)
        atl = arc(cx - hw + r, cy + hh - r, 90)
        abl = arc(cx - hw + r, cy - hh + r, 180)
        T = Sketcher.Constraint
        # arc start = CCW start (pos 1), end = pos 2
        self.con(T("Tangent", lb, 2, abr, 1))
        self.con(T("Tangent", abr, 2, lr, 1))
        self.con(T("Tangent", lr, 2, atr, 1))
        self.con(T("Tangent", atr, 2, lt, 1))
        self.con(T("Tangent", lt, 2, atl, 1))
        self.con(T("Tangent", atl, 2, ll, 1))
        self.con(T("Tangent", ll, 2, abl, 1))
        self.con(T("Tangent", abl, 2, lb, 1))
        self.con(T("Horizontal", lb))
        self.con(T("Horizontal", lt))
        self.con(T("Vertical", lr))
        self.con(T("Vertical", ll))
        for a in (atr, atl, abl):
            self.con(T("Equal", abr, a))
        self.con(T("Radius", abr, r), "corner_radius", e.get("corner_radius"))
        self.con(T("DistanceX", ll, 1, lr, 1, w), "width", e["width"])
        self.con(T("DistanceY", lb, 1, lt, 1, h), "height", e["height"])
        cp = self.center_point(cx, cy, ex, ey)
        self.con(T("Symmetric", abl, 3, atr, 3, cp, 1))

    def circle(self, e, label: str = ""):
        c = self.ctx
        d = c.value(e["diameter"], f"{self.what} diameter")
        cx, cy = (c.value(v, f"{self.what} center") for v in e["center"])
        g = self.sk.addGeometry(Part.Circle(V(cx, cy, 0), V(0, 0, 1), d / 2))
        self.con(Sketcher.Constraint("Diameter", g, d), "diameter", e["diameter"])
        ex, ey = (c.fc_expr(v) for v in e["center"])
        if abs(cx) < 1e-9 and abs(cy) < 1e-9 and ex is None and ey is None:
            self.con(Sketcher.Constraint("Coincident", g, 3, -1, 1))
        else:
            self.place_point(g, 3, cx, cy, ex, ey, label)
        return g

    def slot(self, e):
        c = self.ctx
        L = c.value(e["length"], f"{self.what} length")
        W = c.value(e["width"], f"{self.what} width")
        if W >= L:
            raise BuildError(f"{self.what}: slot length must exceed its width")
        cx, cy = (c.value(v, f"{self.what} center") for v in e["center"])
        ang = c.value(e.get("angle", 0), f"{self.what} angle")
        a = math.radians(ang)
        u, n = V(math.cos(a), math.sin(a), 0), V(-math.sin(a), math.cos(a), 0)
        half, r = (L - W) / 2, W / 2
        C = V(cx, cy, 0)
        c1, c2 = C - u * half, C + u * half
        sk = self.sk
        top = sk.addGeometry(Part.LineSegment(c1 + n * r, c2 + n * r))
        bot = sk.addGeometry(Part.LineSegment(c2 - n * r, c1 - n * r))
        a2 = sk.addGeometry(Part.ArcOfCircle(Part.Circle(c2, V(0, 0, 1), r), a - math.pi / 2, a + math.pi / 2))
        a1 = sk.addGeometry(Part.ArcOfCircle(Part.Circle(c1, V(0, 0, 1), r), a + math.pi / 2, a + 3 * math.pi / 2))
        T = Sketcher.Constraint
        self.con(T("Tangent", bot, 1, a2, 1))
        self.con(T("Tangent", a2, 2, top, 2))
        self.con(T("Tangent", top, 1, a1, 1))
        self.con(T("Tangent", a1, 2, bot, 2))
        self.con(T("Equal", a1, a2))
        self.con(T("Diameter", a1, W), "width", e["width"])
        L_expr = e["length"]
        W_expr = e["width"]
        span_expr = f"({L_expr}) - ({W_expr})" if isinstance(L_expr, str) or isinstance(W_expr, str) else L - W
        self.con(T("Distance", a1, 3, a2, 3, L - W), "centers", span_expr)
        if ang:
            self.con(T("Angle", top, a), "angle", e.get("angle"))
        else:
            self.con(T("Horizontal", top))
        ex, ey = (c.fc_expr(v) for v in e["center"])
        cp = self.center_point(cx, cy, ex, ey)
        self.con(T("Symmetric", a1, 3, a2, 3, cp, 1))

    def polygon(self, pts, label="p"):
        g = self.lines_loop(pts)
        for i, (x, y) in enumerate(pts):
            self.place_point(g + i, 1, x, y, None, None, f"{label}{i + 1}_")

    def entity(self, e):
        t = e["type"]
        if t == "rect":
            self.rect(e)
        elif t == "circle":
            self.circle(e)
        elif t == "slot":
            self.slot(e)
        elif t == "polygon":
            pts = [tuple(self.ctx.value(v, f"{self.what} point") for v in p) for p in e["points"]]
            self.polygon(pts)
        elif t == "spline":
            pts = [V(*(self.ctx.value(v, f"{self.what} point") for v in p), 0) for p in e["points"]]
            bs = Part.BSplineCurve()
            bs.interpolate(pts, PeriodicFlag=True)
            self.sk.addGeometry(bs)
        elif t == "ngon":
            n = int(e["sides"])
            d = self.ctx.value(e["diameter"], f"{self.what} diameter")
            cx, cy = (self.ctx.value(v, f"{self.what} center") for v in e["center"])
            a0 = math.radians(self.ctx.value(e.get("angle", 0), f"{self.what} angle"))
            pts = [(cx + d / 2 * math.cos(a0 + 2 * math.pi * k / n), cy + d / 2 * math.sin(a0 + 2 * math.pi * k / n)) for k in range(n)]
            self.polygon(pts, "v")
        else:
            raise BuildError(f"{self.what}: unknown sketch entity {t}")


# ---------------------------------------------------------------- features


def _track(ctx: Ctx, body, nid: str, obj, prev_shape):
    ctx.doc.recompute()
    ctx.objs[nid] = obj
    if not obj.isValid():
        raise BuildError(_status(obj))
    try:
        shape = obj.Shape
        ctx.created[nid] = [face_key(shape.Faces[i]) for i in created_faces(prev_shape, shape)]
    except Exception:
        ctx.created[nid] = []


def _status(obj) -> str:
    try:
        s = obj.getStatusString()
        if s and s != "Valid":
            return s
    except Exception:
        pass
    return f"{obj.Label} could not be computed"


def build_node(ctx: Ctx, body, node: dict):
    k, p, i = node["kind"], node["params"], node["inputs"]
    nid, what = node["id"], node["name"]
    prev = tip_shape(body)

    if k == "sketch":
        sk = body.newObject("Sketcher::SketchObject", "Sketch")
        sk.Label = what
        attach_sketch(ctx, body, sk, i["plane"], what)
        w = SketchWriter(ctx, sk, what)
        for e in p["entities"]:
            w.entity(e)
        ctx.doc.recompute()
        ctx.objs[nid] = sk
        if not sk.isValid():
            raise BuildError(f"{what}: sketch did not solve ({_status(sk)})")
        return sk

    if k in ("pad", "pocket"):
        sk = ctx.objs.get(i["sketch"])
        if sk is None:
            raise BuildError(f"{what}: sketch '{i['sketch']}' was not built")
        obj = body.newObject("PartDesign::Pad" if k == "pad" else "PartDesign::Pocket", "Pad" if k == "pad" else "Pocket")
        obj.Label = what
        obj.Profile = sk
        if k == "pad":
            ctx.bind(obj, "Length", p["distance"], f"{what} distance")
            obj.Reversed = p["direction"] == "reverse"
            obj.Midplane = p["direction"] == "symmetric"
        else:
            depth = ctx.value(p["depth"], f"{what} depth")
            if depth <= 0:
                obj.Type = "ThroughAll"
            else:
                ctx.bind(obj, "Length", p["depth"], f"{what} depth")
        sk.Visibility = False
        _track(ctx, body, nid, obj, prev)
        return obj

    if k in ("revolve", "groove"):
        sk = ctx.objs.get(i["sketch"])
        if sk is None:
            raise BuildError(f"{what}: sketch '{i['sketch']}' was not built")
        obj = body.newObject("PartDesign::Revolution" if k == "revolve" else "PartDesign::Groove",
                             "Revolution" if k == "revolve" else "Groove")
        obj.Label = what
        obj.Profile = sk
        ax = p["axis"]
        obj.ReferenceAxis = (sk, ["V_Axis" if ax == "V" else "H_Axis"]) if ax in ("V", "H") \
            else (origin_feature(body, f"{ax}_Axis"), [""])
        ctx.bind(obj, "Angle", p["angle"], f"{what} angle")
        sk.Visibility = False
        _track(ctx, body, nid, obj, prev)
        return obj

    if k == "hole":
        shape = tip_shape(body)
        sk = body.newObject("Sketcher::SketchObject", "Sketch")
        sk.Label = f"{what} positions"
        attach_sketch(ctx, body, sk, {"face": i["face"]}, what)
        w = SketchWriter(ctx, sk, what)
        dia = ctx.value(p["diameter"], f"{what} diameter")
        first = None
        for j, pt in enumerate(p["points"]):
            g = w.circle({"diameter": p["diameter"], "center": pt}, "hole1_") if first is None else None
            if first is None:
                first = g
            else:
                x, y = (ctx.value(v, f"{what} point") for v in pt)
                g = sk.addGeometry(Part.Circle(V(x, y, 0), V(0, 0, 1), dia / 2))
                w.con(Sketcher.Constraint("Equal", first, g))
                w.place_point(g, 3, x, y, ctx.fc_expr(pt[0]), ctx.fc_expr(pt[1]), f"hole{j + 1}_")
        ctx.doc.recompute()
        obj = body.newObject("PartDesign::Hole", "Hole")
        obj.Label = what
        obj.Profile = sk
        ctx.bind(obj, "Diameter", p["diameter"], f"{what} diameter")
        depth = ctx.value(p["depth"], f"{what} depth")
        if depth <= 0:
            obj.DepthType = "ThroughAll"
        else:
            obj.DepthType = "Dimension"
            ctx.bind(obj, "Depth", p["depth"], f"{what} depth")
        cbd = ctx.value(p["counterbore_diameter"], f"{what} counterbore")
        if cbd > 0:
            obj.HoleCutType = "Counterbore"
            ctx.bind(obj, "HoleCutDiameter", p["counterbore_diameter"], what)
            ctx.bind(obj, "HoleCutDepth", p["counterbore_depth"], what)
        sk.Visibility = False
        _track(ctx, body, nid, obj, shape)
        return obj

    if k in ("fillet", "chamfer", "shell"):
        base = body.Tip
        shape = tip_shape(body)
        sel = i["edges"] if k != "shell" else i.get("openings")
        if k == "shell" and sel is None:
            raise BuildError(f"{what}: choose an open side (FreeCAD cannot hollow a fully closed part)")
        try:
            names = resolve(sel, shape, ctx.created, what)
        except SelectError as e:
            raise BuildError(str(e)) from e
        typ = {"fillet": "PartDesign::Fillet", "chamfer": "PartDesign::Chamfer", "shell": "PartDesign::Thickness"}[k]
        obj = body.newObject(typ, {"fillet": "Fillet", "chamfer": "Chamfer", "shell": "Thickness"}[k])
        obj.Label = what
        obj.Base = (base, names)
        if k == "fillet":
            ctx.bind(obj, "Radius", p["radius"], f"{what} radius")
        elif k == "chamfer":
            ctx.bind(obj, "Size", p["size"], f"{what} size")
        else:
            ctx.bind(obj, "Value", p["thickness"], f"{what} thickness")
            obj.Join = "Intersection"
        _track(ctx, body, nid, obj, shape)
        return obj

    if k in ("pattern_linear", "pattern_circular", "mirror"):
        originals = []
        for fid in i["features"]:
            o = ctx.objs.get(fid)
            if o is None:
                raise BuildError(f"{what}: '{fid}' was not built")
            originals.append(o)
        typ = {"pattern_linear": "PartDesign::LinearPattern", "pattern_circular": "PartDesign::PolarPattern",
               "mirror": "PartDesign::Mirrored"}[k]
        obj = body.newObject(typ, typ.split("::")[1])
        obj.Label = what
        obj.Originals = originals
        if k == "pattern_linear":
            obj.Direction = (origin_feature(body, f"{p['direction']}_Axis"), [""])
            ctx.bind(obj, "Occurrences", p["count"], f"{what} count", unit_mm=False)
            if "Mode" in obj.PropertiesList and "Spacing" in obj.getEnumerationsOfProperty("Mode"):
                obj.Mode = "Spacing"
                ctx.bind(obj, "Offset", p["spacing"], f"{what} spacing")
            else:
                n = ctx.value(p["count"], what)
                obj.Length = ctx.value(p["spacing"], what) * max(1, n - 1)
        elif k == "pattern_circular":
            obj.Axis = (origin_feature(body, f"{p['axis']}_Axis"), [""])
            ctx.bind(obj, "Occurrences", p["count"], f"{what} count", unit_mm=False)
            ctx.bind(obj, "Angle", p["angle"], f"{what} angle", unit_mm=False)
        else:
            obj.MirrorPlane = (origin_feature(body, f"{p['plane']}_Plane"), [""])
        _track(ctx, body, nid, obj, prev)
        return obj

    if k in ("box", "cylinder"):
        add = p["op"] == "fuse"
        if not add and prev is None:
            raise BuildError(f"{what}: nothing to cut from yet — add a base first")
        typ = ("PartDesign::Additive" if add else "PartDesign::Subtractive") + ("Box" if k == "box" else "Cylinder")
        obj = body.newObject(typ, "Box" if k == "box" else "Cylinder")
        obj.Label = what
        obj.AttachmentSupport = [(origin_feature(body, "XY_Plane"), "")]
        obj.MapMode = "FlatFace"
        px, py, pz = (ctx.value(v, f"{what} position") for v in p["position"])
        ex = [ctx.fc_expr(v) for v in p["position"]]
        if k == "box":
            w = ctx.bind(obj, "Length", p["width"], f"{what} width")
            d = ctx.bind(obj, "Width", p["depth"], f"{what} depth")
            ctx.bind(obj, "Height", p["height"], f"{what} height")
            # FreeCAD boxes grow from a corner; centre them on (x, y).
            obj.AttachmentOffset = App.Placement(V(px - w / 2, py - d / 2, pz), App.Rotation())
            we, de = ctx.fc_expr(p["width"]) or repr(w), ctx.fc_expr(p["depth"]) or repr(d)
            obj.setExpression(".AttachmentOffset.Base.x", f"({ex[0] or px}) - ({we}) / 2")
            obj.setExpression(".AttachmentOffset.Base.y", f"({ex[1] or py}) - ({de}) / 2")
            if ex[2]:
                obj.setExpression(".AttachmentOffset.Base.z", ex[2])
        else:
            dia = ctx.value(p["diameter"], f"{what} diameter")
            obj.Radius = dia / 2
            e = ctx.fc_expr(p["diameter"])
            if e:
                obj.setExpression("Radius", f"({e}) / 2")
            ctx.bind(obj, "Height", p["height"], f"{what} height")
            rot = {"Z": App.Rotation(), "X": App.Rotation(V(0, 1, 0), 90), "Y": App.Rotation(V(1, 0, 0), -90)}[p["axis"]]
            obj.AttachmentOffset = App.Placement(V(px, py, pz), rot)
            for axis, ee in zip("xyz", ex):
                if ee:
                    obj.setExpression(f".AttachmentOffset.Base.{axis}", ee)
        _track(ctx, body, nid, obj, prev)
        if k == "box" and add:
            r = ctx.value(p["corner_radius"], f"{what} corner radius")
            if r > 0:
                shape = tip_shape(body)
                edges = resolve({"type": "edges", "of": nid, "where": [["vertical", None]]}, shape, ctx.created, what)
                f = body.newObject("PartDesign::Fillet", "Fillet")
                f.Label = f"{what} corners"
                f.Base = (obj, edges)
                ctx.bind(f, "Radius", p["corner_radius"], f"{what} corner radius")
                _track(ctx, body, nid + "_corners", f, shape)
                ctx.created[nid] = ctx.created[nid] + ctx.created.get(nid + "_corners", [])
        return obj

    raise BuildError(f"unknown kind {k}")


# ---------------------------------------------------------------- document


def _fc_name(s: str) -> str:
    s = re.sub(r"[^A-Za-z0-9_]", "_", s)
    return s if s and not s[0].isdigit() else f"P_{s}"


def build_document(recipe: dict, path: str, strict: bool = False) -> dict:
    """Create `path` (.FCStd) from a normalised recipe.

    A node that fails is recorded and skipped (like a red feature in the
    GUI) unless `strict`. Returns {errors: {node: msg}, bodies: {part: name}}.
    """
    doc = App.newDocument(_fc_name(recipe.get("name", "Part"))[:40])
    doc.Label = recipe.get("name", "Part")
    params = dict(recipe.get("parameters") or {})
    for part in recipe["parts"]:
        params.update(part.get("parameters") or {})
    ctx = Ctx(doc, params)
    make_sheet(ctx)
    doc.recompute()
    bodies = {}
    for part in recipe["parts"]:
        body = doc.addObject("PartDesign::Body", _fc_name(part["id"]))
        body.Label = part["name"]
        if part.get("color"):
            body.addProperty("App::PropertyString", "PrintColor", "CAD AI", "Colour of this part in the 3MF")
            body.PrintColor = part["color"]
        bodies[part["id"]] = body.Name
        for node in part["features"]:
            if node.get("suppressed"):
                continue
            try:
                build_node(ctx, body, node)
            except (BuildError, SelectError) as e:
                ctx.errors[node["id"]] = str(e)
                if strict:
                    raise
            except Exception as e:  # kernel/attacher failures
                ctx.errors[node["id"]] = f"{node['name']}: {type(e).__name__}: {str(e)[:200]}"
                if strict:
                    raise BuildError(ctx.errors[node["id"]]) from e
        doc.recompute()
    _apply_assembly(doc, recipe, bodies)
    doc.recompute()
    # Record which recipe id made which object, so edits can talk in the
    # same words the recipe used.
    for nid, obj in ctx.objs.items():
        try:
            if "CadAiId" not in obj.PropertiesList:
                obj.addProperty("App::PropertyString", "CadAiId", "CAD AI", "Recipe node id")
            obj.CadAiId = nid
        except Exception:
            pass
    doc.saveAs(path)
    return {"errors": ctx.errors, "bodies": bodies}


def _apply_assembly(doc, recipe: dict, bodies: dict):
    asm = recipe.get("assembly") or {}
    comps = asm.get("components") or []
    if len(comps) <= 1:
        for c in comps:
            b = doc.getObject(bodies.get(c["part"], ""))
            if b is not None:
                b.Placement = _placement(c["placement"])
        return
    # Multi-part: bodies stay at their own origin; an App::Part holds
    # App::Link instances placed as the recipe says (mates resolved by the
    # host before building — see cadai.project).
    container = doc.addObject("App::Part", "Assembly")
    container.Label = "Assembly"
    for c in comps:
        b = doc.getObject(bodies.get(c["part"], ""))
        if b is None:
            continue
        link = doc.addObject("App::Link", _fc_name(c["id"]) + "_link")
        link.Label = c["name"]
        link.LinkedObject = b
        link.Placement = _placement(c["placement"])
        container.addObject(link)
        b.Visibility = False


def _placement(pl: dict):
    x, y, z = (float(v) for v in pl["position"])
    rx, ry, rz = (float(v) for v in pl["rotation_deg"])
    rot = App.Rotation(rz, ry, rx)  # yaw, pitch, roll
    return App.Placement(V(x, y, z), rot)


def import_step_document(step: str, path: str, name: str) -> dict:
    """A solid built some other way (free-form harness run) as an editable part.

    The STEP becomes the Body's base feature ("Imported shape"); every
    later edit adds real PartDesign features on top of it. Nothing about
    the shape changes, so a free-form build is never worse off than before.
    """
    import Import

    doc = App.newDocument(_fc_name(name)[:40])
    doc.Label = name
    before = set(o.Name for o in doc.Objects)
    Import.insert(step, doc.Name)
    solids = [o for o in doc.Objects if o.Name not in before and hasattr(o, "Shape") and not o.Shape.isNull() and o.Shape.Volume > 0]
    if not solids:
        raise BuildError("the STEP file has no solid")
    if len(solids) > 1:
        fused = doc.addObject("Part::Feature", "Imported")
        fused.Shape = solids[0].Shape.fuse([o.Shape for o in solids[1:]]).removeSplitter()
        for o in solids:
            o.Visibility = False
        base = fused
    else:
        base = solids[0]
    base.Label = "Imported shape"
    sheet = doc.addObject("Spreadsheet::Sheet", "Params")
    sheet.Label = "Parameters"
    body = doc.addObject("PartDesign::Body", "Part")
    body.Label = name[:60] or "Part"
    body.BaseFeature = base
    base.Visibility = False
    doc.recompute()
    doc.saveAs(path)
    return {"errors": {}, "bodies": {"part": body.Name}}
