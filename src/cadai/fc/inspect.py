"""Read the feature tree out of a .FCStd (runs inside freecadcmd).

Output is what the sidebar renders: parameters (the Params sheet), bodies
with their features in tree order, each feature's editable properties
(value + bound expression), sketch constraints by name, suppressed / tip /
error state, and a plain-English line so a non-technical maker can read
the tree without knowing what a "Pad" is.
"""

from __future__ import annotations

# type → [(property, friendly label, unit)]
EDITABLE = {
    "PartDesign::Pad": [("Length", "Distance", "mm"), ("Reversed", "Flip direction", "bool"), ("Midplane", "Both ways", "bool")],
    "PartDesign::Pocket": [("Length", "Depth", "mm"), ("Type", "Depth type", "enum"), ("Reversed", "Flip direction", "bool")],
    "PartDesign::Hole": [("Diameter", "Diameter", "mm"), ("DepthType", "Depth type", "enum"), ("Depth", "Depth", "mm"),
                         ("HoleCutType", "Head", "enum"), ("HoleCutDiameter", "Head diameter", "mm"), ("HoleCutDepth", "Head depth", "mm")],
    "PartDesign::Fillet": [("Radius", "Radius", "mm")],
    "PartDesign::Chamfer": [("Size", "Size", "mm")],
    "PartDesign::Thickness": [("Value", "Wall thickness", "mm"), ("Reversed", "Inward", "bool")],
    "PartDesign::LinearPattern": [("Occurrences", "Copies", "count"), ("Offset", "Spacing", "mm"), ("Length", "Overall length", "mm")],
    "PartDesign::PolarPattern": [("Occurrences", "Copies", "count"), ("Angle", "Angle", "deg")],
    "PartDesign::Mirrored": [],
    "PartDesign::AdditiveBox": [("Length", "Width", "mm"), ("Width", "Depth", "mm"), ("Height", "Height", "mm")],
    "PartDesign::SubtractiveBox": [("Length", "Width", "mm"), ("Width", "Depth", "mm"), ("Height", "Height", "mm")],
    "PartDesign::AdditiveCylinder": [("Radius", "Radius", "mm"), ("Height", "Height", "mm")],
    "PartDesign::SubtractiveCylinder": [("Radius", "Radius", "mm"), ("Height", "Height", "mm")],
    "PartDesign::Revolution": [("Angle", "Angle", "deg"), ("Reversed", "Flip direction", "bool")],
    "PartDesign::Groove": [("Angle", "Angle", "deg"), ("Reversed", "Flip direction", "bool")],
    "PartDesign::FeatureBase": [],
}

FRIENDLY = {
    "Sketcher::SketchObject": "Sketch",
    "PartDesign::Pad": "Extrude",
    "PartDesign::Pocket": "Cut",
    "PartDesign::Hole": "Hole",
    "PartDesign::Fillet": "Round edges",
    "PartDesign::Chamfer": "Bevel edges",
    "PartDesign::Thickness": "Hollow",
    "PartDesign::LinearPattern": "Repeat in a line",
    "PartDesign::PolarPattern": "Repeat in a circle",
    "PartDesign::Mirrored": "Mirror",
    "PartDesign::AdditiveBox": "Box",
    "PartDesign::SubtractiveBox": "Cut box",
    "PartDesign::AdditiveCylinder": "Cylinder",
    "PartDesign::SubtractiveCylinder": "Cut cylinder",
    "PartDesign::Revolution": "Revolve",
    "PartDesign::Groove": "Groove",
    "PartDesign::FeatureBase": "Imported shape",
}

DIMENSIONAL = {"Distance", "DistanceX", "DistanceY", "Radius", "Diameter", "Angle"}


def _num(q):
    try:
        return round(float(q.Value), 4)
    except AttributeError:
        return round(float(q), 4) if isinstance(q, (int, float)) and not isinstance(q, bool) else q


def _expr_map(obj) -> dict:
    out = {}
    for path, e in getattr(obj, "ExpressionEngine", []) or []:
        out[path.lstrip(".")] = e
    return out


def _status(obj) -> tuple[str, str]:
    try:
        if "Suppressed" in obj.PropertiesList and obj.Suppressed:
            return "suppressed", ""
    except Exception:
        pass
    if obj.isValid():
        return "ok", ""
    msg = ""
    try:
        msg = obj.getStatusString()
    except Exception:
        pass
    return "error", friendly_error(obj, msg)


def friendly_error(obj, msg: str) -> str:
    """FreeCAD's messages are for CAD people; say what to do instead."""
    m = (msg or "").lower()
    kind = FRIENDLY.get(obj.TypeId, "This step")
    if "invalid edge link" in m or "invalid face link" in m or "missing" in m and "link" in m:
        return f"{kind}: the edges or faces it used changed after an earlier edit — pick them again or remove this step."
    if "fillet" in m or "chamfer" in m or "bRepFilletAPI".lower() in m:
        return f"{kind}: too big for these edges — try a smaller size."
    if "thickness" in m or "offset" in m:
        return f"{kind}: walls too thick for this shape — try thinner walls."
    if "sketch" in m and ("solve" in m or "conflict" in m or "redundant" in m):
        return f"{kind}: the drawing's dimensions contradict each other."
    if "resulting shape is not a solid" in m or "multiple solids" in m:
        return f"{kind}: this would split the part into separate pieces."
    if "support" in m and "invalid" in m:
        return f"{kind}: an earlier step failed, so this one cannot run."
    return f"{kind}: {msg}" if msg else f"{kind} could not be computed."


def _sketch_info(sk) -> dict:
    ex = _expr_map(sk)
    cons = []
    for idx, c in enumerate(sk.Constraints):
        if c.Type not in DIMENSIONAL:
            continue
        name = c.Name or f"#{idx + 1}"
        val = c.Value
        unit = "deg" if c.Type == "Angle" else "mm"
        if unit == "deg":
            import math

            val = math.degrees(val)
        cons.append({
            "index": idx,
            "name": name,
            "type": c.Type,
            "value": round(float(val), 4),
            "unit": unit,
            "expression": ex.get(f"Constraints.{c.Name}") if c.Name else None,
            "driving": bool(getattr(c, "Driving", True)),
        })
    try:
        dof = sk.solve()
    except Exception:
        dof = None
    return {
        "constraints": cons,
        "geometry": sk.GeometryCount if hasattr(sk, "GeometryCount") else len(sk.Geometry),
        "fully_constrained": bool(getattr(sk, "FullyConstrained", False)),
        "solve": dof,
        "attached_to": _attach_text(sk),
    }


def _attach_text(obj) -> str:
    try:
        sup = obj.AttachmentSupport
    except Exception:
        return ""
    bits = []
    for o, subs in sup or []:
        subs = [s for s in (subs if isinstance(subs, (list, tuple)) else [subs]) if s]
        role = getattr(o, "Role", "")
        name = role or o.Label
        bits.append(f"{name}" + (f" {', '.join(subs)}" if subs else ""))
    return "; ".join(bits)


def _refs(obj) -> list[str]:
    out = []
    for prop in ("Profile", "Base", "Originals"):
        if prop not in obj.PropertiesList:
            continue
        v = getattr(obj, prop)
        if v is None:
            continue
        if isinstance(v, tuple) and v and hasattr(v[0], "Name"):
            out.append(v[0].Name)
        elif isinstance(v, list):
            out.extend(o.Name for o in v if hasattr(o, "Name"))
        elif hasattr(v, "Name"):
            out.append(v.Name)
    return out


def _describe(obj, props: list[dict], sketch: dict | None) -> str:
    t = obj.TypeId
    get = {p["prop"]: p["value"] for p in props}

    def mm(k):
        v = get.get(k)
        return f"{v:g} mm" if isinstance(v, (int, float)) else "?"

    if t == "Sketcher::SketchObject" and sketch:
        dims = ", ".join(f"{c['name']} {c['value']:g}{'°' if c['unit'] == 'deg' else ' mm'}" for c in sketch["constraints"] if not c["name"].startswith("#"))
        return f"Shape drawn on {sketch['attached_to'] or 'a plane'}" + (f": {dims}" if dims else "")
    if t == "PartDesign::Pad":
        return f"Extrude {mm('Length')}" + (" both ways" if get.get("Midplane") else "") + (" (flipped)" if get.get("Reversed") else "")
    if t == "PartDesign::Pocket":
        return "Cut all the way through" if get.get("Type") == "ThroughAll" else f"Cut {mm('Length')} deep"
    if t == "PartDesign::Hole":
        s = f"Ø{get.get('Diameter', 0):g} mm hole" + (" through" if get.get("DepthType") == "ThroughAll" else f", {mm('Depth')} deep")
        if get.get("HoleCutType") not in (None, "None"):
            s += f", {str(get['HoleCutType']).lower()} Ø{get.get('HoleCutDiameter', 0):g}"
        try:
            n = len([g for g in obj.Profile[0].Geometry if g.__class__.__name__ == "Circle"])
            if n > 1:
                s = f"{n} × " + s
        except Exception:
            pass
        return s
    if t == "PartDesign::Fillet":
        return f"Round {len(obj.Base[1]) if obj.Base else 0} edge(s), radius {mm('Radius')}"
    if t == "PartDesign::Chamfer":
        return f"Bevel {len(obj.Base[1]) if obj.Base else 0} edge(s) by {mm('Size')}"
    if t == "PartDesign::Thickness":
        return f"Hollow out, walls {mm('Value')}"
    if t == "PartDesign::LinearPattern":
        return f"{get.get('Occurrences', '?')} copies, {mm('Offset')} apart"
    if t == "PartDesign::PolarPattern":
        return f"{get.get('Occurrences', '?')} copies around {get.get('Angle', 360):g}°"
    if t == "PartDesign::Mirrored":
        return "Mirror copy"
    if t in ("PartDesign::Revolution", "PartDesign::Groove"):
        return f"{'Turn' if t.endswith('Revolution') else 'Cut a groove'} {get.get('Angle', 360):g}° around an axis"
    if t == "PartDesign::FeatureBase":
        return "Shape modelled freely — add steps after it to change it"
    if t.endswith("Box"):
        return f"{'Cut ' if 'Subtractive' in t else ''}box {get.get('Length', 0):g} × {get.get('Width', 0):g} × {get.get('Height', 0):g} mm"
    if t.endswith("Cylinder"):
        return f"{'Cut ' if 'Subtractive' in t else ''}cylinder Ø{2 * (get.get('Radius') or 0):g} × {get.get('Height', 0):g} mm"
    return FRIENDLY.get(t, t.split("::")[-1])


def _irrelevant(obj, prop: str) -> bool:
    """Hide settings that do nothing in the current mode (less to confuse a maker)."""
    t = obj.TypeId
    try:
        if t == "PartDesign::Hole":
            if prop == "Depth" and obj.DepthType != "Dimension":
                return True
            if prop in ("HoleCutDiameter", "HoleCutDepth") and obj.HoleCutType == "None":
                return True
        if t == "PartDesign::Pocket" and prop == "Length" and obj.Type != "Length":
            return True
        if t == "PartDesign::LinearPattern" and "Mode" in obj.PropertiesList:
            if prop == "Offset" and obj.Mode != "Spacing":
                return True
            if prop == "Length" and obj.Mode == "Spacing":
                return True
    except Exception:
        return False
    return False


def feature_info(obj, tip_name: str | None) -> dict:
    t = obj.TypeId
    ex = _expr_map(obj)
    props = []
    for prop, label, unit in EDITABLE.get(t, []):
        if prop not in obj.PropertiesList or _irrelevant(obj, prop):
            continue
        v = getattr(obj, prop)
        entry = {"prop": prop, "label": label, "unit": unit, "value": _num(v), "expression": ex.get(prop)}
        if unit == "enum":
            entry["value"] = str(v)
            try:
                entry["options"] = list(obj.getEnumerationsOfProperty(prop))
            except Exception:
                entry["options"] = []
        elif unit == "bool":
            entry["value"] = bool(v)
        props.append(entry)
    sketch = _sketch_info(obj) if t == "Sketcher::SketchObject" else None
    status, msg = _status(obj)
    info = {
        "name": obj.Name,
        "label": obj.Label,
        "type": t,
        "kind": FRIENDLY.get(t, t.split("::")[-1]),
        "recipeId": getattr(obj, "CadAiId", None) if "CadAiId" in obj.PropertiesList else None,
        "status": status,
        "message": msg,
        "isTip": obj.Name == tip_name,
        "suppressible": "Suppressed" in obj.PropertiesList,
        "props": props,
        "sketch": sketch,
        "refs": _refs(obj),
        "summary": "",
    }
    info["summary"] = _describe(obj, props, sketch)
    return info


def inspect_document(doc) -> dict:
    params = []
    sheet = doc.getObject("Params")
    if sheet is not None:
        for row in range(1, 200):
            name = sheet.getContents(f"A{row}")
            if not name:
                break
            raw = sheet.getContents(f"B{row}")
            try:
                val = float(sheet.get(f"B{row}"))
            except Exception:
                val = None
            params.append({"name": name.lstrip("'"), "value": val, "formula": raw[1:] if raw.startswith("=") else None, "cell": f"B{row}"})
    bodies = []
    for body in [o for o in doc.Objects if o.TypeId == "PartDesign::Body"]:
        tip = body.Tip.Name if body.Tip else None
        feats = [feature_info(o, tip) for o in body.Group if o.TypeId != "App::Origin"]
        # Children: a sketch belongs under the feature that consumes it (as in FreeCAD's tree).
        consumed = {}
        for f in feats:
            if f["type"] != "Sketcher::SketchObject":
                for r in f["refs"]:
                    consumed.setdefault(r, f["name"])
        for f in feats:
            f["parent"] = consumed.get(f["name"]) if f["type"] == "Sketcher::SketchObject" else None
        try:
            shape = body.Shape
            try:  # BoundBox is loose around curved faces; the maker wants real size
                bb = shape.optimalBoundingBox(False, False)
            except Exception:
                bb = shape.BoundBox
            size = [round(bb.XLength, 2), round(bb.YLength, 2), round(bb.ZLength, 2)]
            vol = round(shape.Volume / 1000.0, 3)
        except Exception:
            size, vol = None, None
        bodies.append({
            "name": body.Name,
            "label": body.Label,
            "color": getattr(body, "PrintColor", None) if "PrintColor" in body.PropertiesList else None,
            "tip": tip,
            "size_mm": size,
            "volume_cm3": vol,
            "features": feats,
            "errors": [f"{f['label']}: {f['message']}" for f in feats if f["status"] == "error"],
        })
    components = []
    asm = doc.getObject("Assembly")
    if asm is not None:
        for o in asm.Group:
            if o.TypeId == "App::Link":
                pl = o.Placement
                components.append({"name": o.Name, "label": o.Label, "part": o.LinkedObject.Name if o.LinkedObject else None,
                                   "position": [round(pl.Base.x, 3), round(pl.Base.y, 3), round(pl.Base.z, 3)]})
    return {"name": doc.Label, "parameters": params, "bodies": bodies, "components": components}
