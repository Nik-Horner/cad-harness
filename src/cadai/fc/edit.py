"""Edit a .FCStd in place with small ops (runs inside freecadcmd).

These are the same edits a person makes in the FreeCAD GUI — change a pad
length, retype a sketch dimension, suppress a fillet, roll the tip back,
insert a feature after another — so the file stays a normal FreeCAD part.

Features are named by FreeCAD object Name ("Pad001"), Label ("Base plate")
or the recipe id that created them ("floor").
"""

from __future__ import annotations

import FreeCAD as App

from .builder import BuildError, Ctx, build_node
from .select import SelectError, created_faces, face_key


class EditError(ValueError):
    pass


def _bodies(doc):
    return [o for o in doc.Objects if o.TypeId == "PartDesign::Body"]


def find_feature(doc, ref: str):
    ref = str(ref)
    o = doc.getObject(ref)
    if o is not None:
        return o
    for o in doc.Objects:
        if o.Label == ref or ("CadAiId" in o.PropertiesList and o.CadAiId == ref):
            return o
    for o in doc.Objects:
        if o.Label.lower() == ref.lower():
            return o
    raise EditError(f"no feature called '{ref}'")


def body_of(doc, obj):
    for b in _bodies(doc):
        if obj in b.Group:
            return b
    raise EditError(f"'{obj.Label}' is not inside a part body")


def _sheet_params(doc) -> dict:
    sheet = doc.getObject("Params")
    out = {}
    if sheet is None:
        return out
    for row in range(1, 200):
        name = sheet.getContents(f"A{row}")
        if not name:
            break
        try:
            out[name.lstrip("'")] = float(sheet.get(f"B{row}"))
        except Exception:
            pass
    return out


def _ctx_for(doc, body) -> Ctx:
    """Rebuild the build context from an existing body, so inserted features
    can use the same selectors ("of": <feature>) as the recipe did."""
    ctx = Ctx(doc, _sheet_params(doc))
    ctx.sheet = doc.getObject("Params")
    prev = None
    for o in body.Group:
        if o.TypeId == "App::Origin":
            continue
        keys = [o.Name]
        if "CadAiId" in o.PropertiesList and o.CadAiId:
            keys.append(o.CadAiId)
        for k in keys:
            ctx.objs[k] = o
        if o.TypeId.startswith("PartDesign::") and o.TypeId != "PartDesign::Body":
            try:
                s = o.Shape
                faces = [face_key(s.Faces[i]) for i in created_faces(prev, s)]
                for k in keys:
                    ctx.created[k] = faces
                prev = s
            except Exception:
                pass
    return ctx


def _translate(doc, expr: str) -> str:
    ctx = Ctx(doc, _sheet_params(doc))
    return ctx.fc_expr(expr) or expr


def _set_param(doc, name: str, value):
    sheet = doc.getObject("Params")
    if sheet is None:
        sheet = doc.addObject("Spreadsheet::Sheet", "Params")
        sheet.Label = "Parameters"
    row = None
    for r in range(1, 200):
        n = sheet.getContents(f"A{r}")
        if not n:
            row = row or r
            break
        if n.lstrip("'") == name:
            row = r
            break
    if row is None:
        raise EditError("parameter sheet is full")
    sheet.set(f"A{row}", name)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        sheet.set(f"B{row}", repr(float(value)))
    else:
        s = str(value).strip()
        try:
            float(s)
            sheet.set(f"B{row}", s)
        except ValueError:
            sheet.set(f"B{row}", "=" + s.lstrip("="))
    try:
        sheet.setAlias(f"B{row}", name)
    except Exception:
        pass


def _bound_param(obj, path: str) -> str | None:
    """'Params.hole' → 'hole' when a property is tied to exactly one parameter."""
    import re

    for p, e in getattr(obj, "ExpressionEngine", []) or []:
        if p.lstrip(".") == path:
            m = re.fullmatch(r"\s*Params\.([A-Za-z_][A-Za-z0-9_]*)\s*", e)
            return m.group(1) if m else None
    return None


def _quantity(value, unit: str):
    if unit == "deg":
        return App.Units.Quantity(f"{float(value)} deg")
    return App.Units.Quantity(f"{float(value)} mm")


def apply_op(doc, op: dict) -> str:
    kind = op.get("op")
    if kind in ("set_param", "add_param"):
        _set_param(doc, str(op["name"]), op["value"])
        return f"parameter {op['name']} = {op['value']}"

    if kind == "set_prop":
        obj = find_feature(doc, op["feature"])
        prop = op["prop"]
        if prop not in obj.PropertiesList:
            raise EditError(f"'{obj.Label}' has no setting '{prop}'")
        if op.get("expression"):
            obj.setExpression(prop, _translate(doc, op["expression"]))
            return f"{obj.Label}.{prop} = {op['expression']}"
        v = op.get("value")
        bound = _bound_param(obj, prop)
        if bound and not op.get("unlink") and isinstance(v, (int, float)) and not isinstance(v, bool):
            # Keep the design parametric: change the parameter this size is
            # tied to, so every step that shares it moves together.
            _set_param(doc, bound, v)
            return f"{bound} = {v} (drives {obj.Label}.{prop})"
        obj.setExpression(prop, None)
        cur = getattr(obj, prop)
        if isinstance(cur, bool):
            setattr(obj, prop, bool(v))
        elif isinstance(cur, str):
            setattr(obj, prop, str(v))
        elif isinstance(cur, int) and not hasattr(cur, "Value"):
            setattr(obj, prop, int(v))
        else:
            setattr(obj, prop, float(v))
        return f"{obj.Label}.{prop} = {v}"

    if kind == "set_constraint":
        sk = find_feature(doc, op["sketch"])
        if sk.TypeId != "Sketcher::SketchObject":
            raise EditError(f"'{sk.Label}' is not a sketch")
        ref = op["constraint"]
        idx = None
        for i, c in enumerate(sk.Constraints):
            if (isinstance(ref, int) and i == ref) or (isinstance(ref, str) and (c.Name == ref or ref == f"#{i + 1}")):
                idx = i
                break
        if idx is None:
            raise EditError(f"'{sk.Label}' has no dimension '{ref}'")
        c = sk.Constraints[idx]
        if not c.Name:
            sk.renameConstraint(idx, f"c{idx + 1}")
            c = sk.Constraints[idx]
        path = f"Constraints.{c.Name}"
        bound = _bound_param(sk, path)
        if bound and not op.get("expression") and not op.get("unlink"):
            _set_param(doc, bound, op["value"])
            return f"{bound} = {op['value']} (drives {sk.Label}.{c.Name})"
        if op.get("expression"):
            sk.setExpression(path, _translate(doc, op["expression"]))
            return f"{sk.Label}.{c.Name} = {op['expression']}"
        sk.setExpression(path, None)
        sk.setDatum(idx, _quantity(op["value"], "deg" if c.Type == "Angle" else "mm"))
        return f"{sk.Label}.{c.Name} = {op['value']}"

    if kind == "suppress":
        obj = find_feature(doc, op["feature"])
        if "Suppressed" not in obj.PropertiesList:
            raise EditError(f"'{obj.Label}' cannot be switched off")
        obj.Suppressed = bool(op.get("on", True))
        return f"{obj.Label} {'off' if obj.Suppressed else 'on'}"

    if kind == "set_color":
        obj = find_feature(doc, op["part"])
        if obj.TypeId != "PartDesign::Body":
            obj = body_of(doc, obj)
        if "PrintColor" not in obj.PropertiesList:
            obj.addProperty("App::PropertyString", "PrintColor", "CAD AI", "Colour of this part in the 3MF")
        obj.PrintColor = str(op["color"])[:20]
        return f"{obj.Label} colour {obj.PrintColor}"

    if kind == "rename":
        obj = find_feature(doc, op["feature"])
        obj.Label = str(op["label"])[:60]
        return f"renamed to {obj.Label}"

    if kind == "delete":
        obj = find_feature(doc, op["feature"])
        body = body_of(doc, obj)
        # Deleting a feature also deletes the sketch only it used, as the GUI offers.
        profile = getattr(obj, "Profile", None)
        sk = profile[0] if isinstance(profile, tuple) and profile else profile
        body.removeObject(obj)
        doc.removeObject(obj.Name)
        if sk is not None and hasattr(sk, "InList") and not [u for u in sk.InList if u.TypeId != "PartDesign::Body"]:
            body.removeObject(sk)
            doc.removeObject(sk.Name)
        return "deleted"

    if kind == "set_tip":
        obj = find_feature(doc, op["feature"])
        body = body_of(doc, obj)
        body.Tip = obj
        return f"rolled to {obj.Label}"

    if kind == "add":
        body = doc.getObject(op["part"]) if op.get("part") else None
        if body is None and op.get("after"):
            body = body_of(doc, find_feature(doc, op["after"]))
        if body is None:
            bodies = _bodies(doc)
            if not bodies:
                raise EditError("no part to add to")
            body = bodies[0]
        from cadai.doc.model import normalize_node

        existing = set()
        for o in body.Group:
            if "CadAiId" in o.PropertiesList and o.CadAiId:
                existing.add(o.CadAiId)
        node = normalize_node(op["node"], len(body.Group), existing)
        ctx = _ctx_for(doc, body)
        old_tip = body.Tip
        if op.get("after"):
            body.Tip = find_feature(doc, op["after"])
        try:
            obj = build_node(ctx, body, node)
        except (BuildError, SelectError) as e:
            body.Tip = old_tip
            raise EditError(str(e)) from e
        if "CadAiId" not in obj.PropertiesList:
            obj.addProperty("App::PropertyString", "CadAiId", "CAD AI", "Recipe node id")
        obj.CadAiId = node["id"]
        if op.get("after") and old_tip is not None and old_tip != body.Tip:
            # Inserting mid-tree: keep the rest of the tree after the new feature.
            body.Tip = old_tip
        return f"added {obj.Label}"

    if kind == "move_component":
        link = find_feature(doc, op["component"])
        x, y, z = (float(v) for v in op["position"])
        link.Placement.Base = App.Vector(x, y, z)
        return f"moved {link.Label}"

    raise EditError(f"unknown edit '{kind}'")


def apply_ops(doc, ops: list[dict]) -> list[dict]:
    log = []
    for i, op in enumerate(ops):
        try:
            msg = apply_op(doc, op)
            doc.recompute()
            log.append({"op": op, "ok": True, "message": msg})
        except (EditError, BuildError, SelectError, KeyError, ValueError, TypeError) as e:
            log.append({"op": op, "ok": False, "message": str(e)})
        except Exception as e:  # FreeCAD C++ exceptions
            log.append({"op": op, "ok": False, "message": f"{type(e).__name__}: {str(e)[:200]}"})
    doc.recompute()
    return log

