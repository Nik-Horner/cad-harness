"""Build recipe for a FreeCAD part file: assembly → components → parts → features.

This JSON is NOT the part file. It is the recipe Proto (or the vision
harness) writes to create one; `cadai.fc.builder` turns it into a native
FreeCAD `.FCStd` — PartDesign Bodies, constrained Sketcher sketches,
Pad/Pocket/Hole/Fillet/... features and a Params spreadsheet — and from
then on the `.FCStd` is the source of truth, edited in place.

`normalize_document()` is the single validation gate: whatever an LLM, the
web editor or a patch produces goes through it and comes out with ids,
defaults and types settled, or a `DocError` naming the node. Everything
downstream (regen, patch, export, FreeCAD) trusts its output.

Numbers may be expressions ("pi_w + 2*wall") — they are stored as given
and evaluated at regeneration, so the file keeps intent, not results.
"""

from __future__ import annotations

import copy
import re
import time
import uuid
from typing import Any

from .expr import ExprError, evaluate

SCHEMA_VERSION = 2

_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")


class DocError(ValueError):
    """User-facing; message names the node where possible."""


# ---------------------------------------------------------------- vocab

PLANES = ("XY", "XZ", "YZ")
DIRECTIONS = ("normal", "reverse", "symmetric")
BOOL_OPS = ("fuse", "cut")
AXES = ("X", "Y", "Z")
SELECTOR_TYPES = ("faces", "edges")
FACE_FILTERS = ("top", "bottom", "vertical", "horizontal", "planar", "cylindrical",
                "largest", "smallest", "outer", "inner", "nearest", "direction", "index", "radius<", "radius>")
EDGE_FILTERS = ("top", "bottom", "vertical", "horizontal", "circular", "line", "outer", "inner",
                "largest", "smallest", "nearest", "index", "radius<", "radius>", "length<", "length>")

# kind → {label, inputs: {name: type}, params: {name: (type, default)}}
# types: expr (number or expression), enum:<tuple>, str, xy (list of [x,y]),
# entities (sketch entities), ids (list of node ids), bodies (list of names)
KINDS: dict[str, dict[str, Any]] = {
    "sketch": {
        "label": "Sketch",
        "inputs": {"plane": "plane"},
        "params": {"entities": ("entities", [])},
    },
    "pad": {
        "label": "Pad",
        "inputs": {"sketch": "node"},
        "params": {"distance": ("expr", None), "direction": ("enum", "normal")},
    },
    "pocket": {
        "label": "Pocket",
        "inputs": {"sketch": "node"},
        "params": {"depth": ("expr", 0)},
    },
    "hole": {
        "label": "Hole",
        "inputs": {"face": "selector"},
        "params": {"diameter": ("expr", None), "depth": ("expr", 0), "points": ("xy", [[0, 0]]),
                   "counterbore_diameter": ("expr", 0), "counterbore_depth": ("expr", 0)},
    },
    "fillet": {
        "label": "Fillet",
        "inputs": {"edges": "selector"},
        "params": {"radius": ("expr", None)},
    },
    "chamfer": {
        "label": "Chamfer",
        "inputs": {"edges": "selector"},
        "params": {"size": ("expr", None)},
    },
    "shell": {
        "label": "Shell",
        "inputs": {"openings": "selector?"},
        "params": {"thickness": ("expr", None)},
    },
    "revolve": {
        "label": "Revolve",
        "inputs": {"sketch": "node"},
        "params": {"angle": ("expr", 360), "axis": ("enum_revaxis", "V")},
    },
    "groove": {
        "label": "Groove",
        "inputs": {"sketch": "node"},
        "params": {"angle": ("expr", 360), "axis": ("enum_revaxis", "V")},
    },
    "pattern_linear": {
        "label": "Linear pattern",
        "inputs": {"features": "ids"},
        "params": {"direction": ("enum_axis", "X"), "count": ("expr", 2), "spacing": ("expr", None)},
    },
    "pattern_circular": {
        "label": "Circular pattern",
        "inputs": {"features": "ids"},
        "params": {"axis": ("enum_axis", "Z"), "count": ("expr", 4), "angle": ("expr", 360)},
    },
    "mirror": {
        "label": "Mirror",
        "inputs": {"features": "ids"},
        "params": {"plane": ("enum_plane", "YZ")},
    },
    "box": {
        "label": "Box",
        "inputs": {},
        "params": {"width": ("expr", None), "depth": ("expr", None), "height": ("expr", None),
                   "position": ("xyz", [0, 0, 0]), "corner_radius": ("expr", 0), "op": ("enum_bool", "fuse")},
    },
    "cylinder": {
        "label": "Cylinder",
        "inputs": {},
        "params": {"diameter": ("expr", None), "height": ("expr", None), "position": ("xyz", [0, 0, 0]),
                   "axis": ("enum_axis", "Z"), "op": ("enum_bool", "fuse")},
    },
}

ENTITY_TYPES = {
    "rect": {"width": None, "height": None, "center": [0, 0], "corner_radius": 0, "angle": 0, "subtract": False},
    "circle": {"diameter": None, "center": [0, 0], "subtract": False},
    "slot": {"length": None, "width": None, "center": [0, 0], "angle": 0, "subtract": False},
    "polygon": {"points": None, "subtract": False},
    "ngon": {"sides": 6, "diameter": None, "center": [0, 0], "angle": 0, "subtract": False},
    # Smooth closed curve through the points (organic outlines: leaves, wings, blobs).
    "spline": {"points": None, "subtract": False},
}

REV_AXES = ("V", "H", "X", "Y", "Z")

MATE_TYPES = ("fixed", "coincident", "concentric", "distance")


# ---------------------------------------------------------------- helpers


def _id(v: Any, fallback: str) -> str:
    s = str(v or fallback).strip().lower().replace(" ", "_")
    s = re.sub(r"[^a-z0-9_-]", "", s)[:40]
    if not s or not _ID_RE.match(s):
        s = fallback
    return s


def _expr(v: Any, where: str, allow_zero: bool = True) -> Any:
    """Keep numbers as numbers and expressions as strings; check they parse."""
    if v is None:
        raise DocError(f"{where}: value is required")
    if isinstance(v, bool):
        raise DocError(f"{where}: must be a number")
    if isinstance(v, (int, float)):
        return round(float(v), 4)
    if isinstance(v, str):
        s = v.strip()
        try:
            f = float(s)
            return round(f, 4)
        except ValueError:
            pass
        try:
            evaluate(s, {})
        except ExprError as e:
            # Unknown parameter names are fine here — resolved at regen.
            if "unknown parameter" not in str(e) and "refers to itself" not in str(e):
                raise DocError(f"{where}: {e}") from e
        return s
    raise DocError(f"{where}: must be a number or expression")


def _xy_list(v: Any, where: str, dims: int = 2) -> list[list[Any]]:
    if not isinstance(v, list) or not v:
        raise DocError(f"{where}: needs a list of points")
    out = []
    for i, p in enumerate(v):
        if not isinstance(p, (list, tuple)) or len(p) != dims:
            raise DocError(f"{where}: point {i + 1} must have {dims} numbers")
        out.append([_expr(c, f"{where} point {i + 1}") for c in p])
    return out


def _selector(v: Any, where: str, optional: bool = False) -> dict[str, Any] | None:
    if v is None or v == "":
        if optional:
            return None
        raise DocError(f"{where}: a selector is required")
    if not isinstance(v, dict):
        raise DocError(f"{where}: selector must be an object")
    t = str(v.get("type") or "faces")
    if t not in SELECTOR_TYPES:
        raise DocError(f"{where}: selector type must be faces or edges")
    of = v.get("of")
    of = _id(of, "") if of else None
    where_raw = v.get("where") or []
    if isinstance(where_raw, str):
        where_raw = [where_raw]
    if not isinstance(where_raw, list):
        raise DocError(f"{where}: selector 'where' must be a list")
    filters: list[Any] = []
    i = 0
    allowed = FACE_FILTERS if t == "faces" else EDGE_FILTERS
    while i < len(where_raw):
        f = where_raw[i]
        if isinstance(f, list) and len(f) == 2:
            f, arg = f
            filters.append([str(f), arg])
            i += 1
        elif isinstance(f, str) and f in ("nearest", "direction", "index") and i + 1 < len(where_raw):
            filters.append([f, where_raw[i + 1]])
            i += 2
        elif isinstance(f, str) and re.match(r"^(radius|length)[<>]\s*[\d.]+$", f.replace(" ", "")):
            m = re.match(r"^(radius|length)([<>])([\d.]+)$", f.replace(" ", ""))
            filters.append([m.group(1) + m.group(2), float(m.group(3))])
            i += 1
        elif isinstance(f, str):
            filters.append([f, None])
            i += 1
        else:
            raise DocError(f"{where}: bad filter {f!r}")
    for f, _ in filters:
        if f not in allowed:
            raise DocError(f"{where}: unknown {t} filter '{f}' (known: {', '.join(allowed)})")
    return {"type": t, "of": of, "where": filters}


def _plane(v: Any, where: str) -> Any:
    if v is None:
        return "XY"
    if isinstance(v, str):
        s = v.upper()
        if s not in PLANES:
            raise DocError(f"{where}: plane must be XY, XZ, YZ or a face selector")
        return s
    if isinstance(v, dict):
        if "face" in v:
            return {"face": _selector(v["face"], f"{where} plane face")}
        if "offset" in v:
            return {"offset": _plane(v["offset"], where), "distance": _expr(v.get("distance", 0), f"{where} plane offset")}
    raise DocError(f"{where}: bad plane reference")


def _entities(v: Any, where: str) -> list[dict[str, Any]]:
    if not isinstance(v, list):
        raise DocError(f"{where}: entities must be a list")
    out = []
    for i, e in enumerate(v):
        if not isinstance(e, dict):
            raise DocError(f"{where}: entity {i + 1} must be an object")
        t = str(e.get("type") or "")
        spec = ENTITY_TYPES.get(t)
        if not spec:
            raise DocError(f"{where}: entity {i + 1} has unknown type '{t}'")
        ent: dict[str, Any] = {"type": t}
        for k, d in spec.items():
            raw = e.get(k, d)
            w = f"{where} entity {i + 1} {k}"
            if k == "subtract":
                ent[k] = bool(raw)
            elif k in ("center",):
                ent[k] = _xy_list([raw], w)[0]
            elif k == "points":
                pts = _xy_list(raw, w)
                if len(pts) < 3:
                    raise DocError(f"{w}: a {t} needs at least 3 points")
                ent[k] = pts
            elif k == "sides":
                n = int(evaluate(raw))
                if n < 3 or n > 64:
                    raise DocError(f"{w}: sides must be 3–64")
                ent[k] = n
            else:
                ent[k] = _expr(raw, w)
        out.append(ent)
    return out


# ---------------------------------------------------------------- nodes


def normalize_node(raw: Any, index: int, part_ids: set[str]) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise DocError(f"feature {index + 1} must be an object")
    kind = str(raw.get("kind") or "").strip()
    spec = KINDS.get(kind)
    if not spec:
        raise DocError(f"feature {index + 1}: unknown kind '{kind}' (known: {', '.join(KINDS)})")
    nid = _id(raw.get("id"), f"{kind}{index + 1}")
    if nid in part_ids:
        raise DocError(f"feature '{nid}': duplicate id")
    part_ids.add(nid)
    where = f"feature '{nid}' ({spec['label']})"
    inputs_raw = raw.get("inputs") or {}
    if not isinstance(inputs_raw, dict):
        raise DocError(f"{where}: inputs must be an object")
    inputs: dict[str, Any] = {}
    for name, itype in spec["inputs"].items():
        v = inputs_raw.get(name)
        if itype == "plane":
            inputs[name] = _plane(v, where)
        elif itype == "node":
            if not v:
                raise DocError(f"{where}: needs a {name}")
            inputs[name] = _id(v, "")
        elif itype in ("selector", "selector?"):
            inputs[name] = _selector(v, f"{where} {name}", optional=itype.endswith("?"))
        elif itype == "ids":
            if not isinstance(v, list) or not v:
                raise DocError(f"{where}: {name} needs at least one feature id")
            inputs[name] = [_id(x, "") for x in v]
    params_raw = raw.get("params") or {}
    if not isinstance(params_raw, dict):
        raise DocError(f"{where}: params must be an object")
    params: dict[str, Any] = {}
    for name, (ptype, default) in spec["params"].items():
        v = params_raw.get(name, default)
        w = f"{where} {name}"
        if ptype == "expr":
            if v is None:
                raise DocError(f"{w}: is required")
            params[name] = _expr(v, w)
        elif ptype == "enum":
            s = str(v or default).lower()
            if s not in DIRECTIONS:
                raise DocError(f"{w}: must be one of {', '.join(DIRECTIONS)}")
            params[name] = s
        elif ptype == "enum_axis":
            s = str(v or default).upper()
            if s not in AXES:
                raise DocError(f"{w}: must be X, Y or Z")
            params[name] = s
        elif ptype == "enum_revaxis":
            s = str(v or default).upper()
            if s not in REV_AXES:
                raise DocError(f"{w}: axis must be V or H (the sketch's own axes) or X, Y, Z")
            params[name] = s
        elif ptype == "enum_plane":
            s = str(v or default).upper()
            if s not in PLANES:
                raise DocError(f"{w}: must be XY, XZ or YZ")
            params[name] = s
        elif ptype == "enum_bool":
            s = str(v or default).lower()
            if s not in BOOL_OPS:
                raise DocError(f"{w}: must be fuse or cut")
            params[name] = s
        elif ptype == "str":
            params[name] = str(v if v is not None else default)
        elif ptype == "xy":
            params[name] = _xy_list(v, w)
        elif ptype == "xy1":
            params[name] = _xy_list([v], w)[0]
        elif ptype == "xyz":
            params[name] = _xy_list([v], w, dims=3)[0]
        elif ptype == "entities":
            params[name] = _entities(v, w)
    extra = set(params_raw) - set(spec["params"])
    if extra:
        raise DocError(f"{where}: unknown parameter(s) {', '.join(sorted(extra))}")
    return {
        "id": nid,
        "kind": kind,
        "name": str(raw.get("name") or spec["label"]).strip()[:60] or spec["label"],
        "suppressed": bool(raw.get("suppressed", False)),
        "inputs": inputs,
        "params": params,
        "state": raw.get("state") if isinstance(raw.get("state"), dict) else None,
    }


def _check_refs(part: dict[str, Any]) -> None:
    ids = [f["id"] for f in part["features"]]
    pos = {fid: i for i, fid in enumerate(ids)}
    for i, f in enumerate(part["features"]):
        for name, v in f["inputs"].items():
            refs: list[str] = []
            if isinstance(v, str) and KINDS[f["kind"]]["inputs"][name] == "node":
                refs = [v]
            elif isinstance(v, list) and KINDS[f["kind"]]["inputs"][name] == "ids":
                refs = v
            elif isinstance(v, dict) and v.get("of"):
                refs = [v["of"]]
            elif isinstance(v, dict) and "face" in v and v["face"].get("of"):
                refs = [v["face"]["of"]]
            for r in refs:
                if r not in pos:
                    raise DocError(f"feature '{f['id']}': {name} refers to unknown feature '{r}'")
                if pos[r] >= i:
                    raise DocError(f"feature '{f['id']}': {name} refers to '{r}' which comes later in the tree")


# ---------------------------------------------------------------- document


def normalize_part(raw: Any, index: int = 0) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise DocError(f"part {index + 1} must be an object")
    pid = _id(raw.get("id"), f"part{index + 1}")
    feats_raw = raw.get("features")
    if not isinstance(feats_raw, list):
        raise DocError(f"part '{pid}': features must be a list")
    ids: set[str] = set()
    features = [normalize_node(f, i, ids) for i, f in enumerate(feats_raw)]
    params_raw = raw.get("parameters") or {}
    if not isinstance(params_raw, dict):
        raise DocError(f"part '{pid}': parameters must be an object")
    parameters = {_id(k, k): _expr(v, f"part '{pid}' parameter {k}") for k, v in params_raw.items()}
    part = {
        "id": pid,
        "name": str(raw.get("name") or pid).strip()[:60],
        # Print colour (name or #RRGGBB): each part is its own coloured object in the 3MF.
        "color": str(raw.get("color") or "").strip()[:20] or None,
        "parameters": parameters,
        "features": features,
    }
    _check_refs(part)
    return part


def normalize_document(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise DocError("document must be an object")
    # Flat-tree shortcut: {"features": [...]} becomes a one-part document.
    if "parts" not in raw and "features" in raw:
        raw = {**raw, "parts": [{"id": "part", "name": raw.get("name") or "Part", "features": raw["features"]}]}
    parts_raw = raw.get("parts")
    if not isinstance(parts_raw, list) or not parts_raw:
        raise DocError("document needs at least one part")
    parts = []
    seen: set[str] = set()
    for i, p in enumerate(parts_raw):
        part = normalize_part(p, i)
        if part["id"] in seen:
            raise DocError(f"duplicate part id '{part['id']}'")
        seen.add(part["id"])
        parts.append(part)
    params_raw = raw.get("parameters") or {}
    if not isinstance(params_raw, dict):
        raise DocError("parameters must be an object")
    parameters = {_id(k, k): _expr(v, f"parameter {k}") for k, v in params_raw.items()}

    asm_raw = raw.get("assembly")
    assembly = normalize_assembly(asm_raw, seen) if asm_raw else default_assembly(parts)

    return {
        "version": SCHEMA_VERSION,
        "id": _id(raw.get("id"), f"doc_{uuid.uuid4().hex[:8]}"),
        "name": str(raw.get("name") or "Untitled").strip()[:80] or "Untitled",
        "units": "mm",
        "createdAt": float(raw.get("createdAt") or time.time()),
        "updatedAt": time.time(),
        "brief": str(raw.get("brief") or "")[:2000],
        "parameters": parameters,
        "parts": parts,
        "assembly": assembly,
    }


def default_assembly(parts: list[dict[str, Any]]) -> dict[str, Any]:
    comps = []
    for i, p in enumerate(parts):
        comps.append({
            "id": p["id"],
            "part": p["id"],
            "name": p["name"],
            "fixed": i == 0,
            "placement": {"position": [0, 0, 0], "rotation_deg": [0, 0, 0]},
        })
    return {"components": comps, "mates": []}


def normalize_assembly(raw: Any, part_ids: set[str]) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise DocError("assembly must be an object")
    comps_raw = raw.get("components") or []
    comps = []
    seen: set[str] = set()
    for i, c in enumerate(comps_raw):
        if not isinstance(c, dict):
            raise DocError(f"component {i + 1} must be an object")
        part = _id(c.get("part"), "")
        if part not in part_ids:
            raise DocError(f"component {i + 1}: unknown part '{c.get('part')}'")
        cid = _id(c.get("id"), f"{part}{i + 1}" if part in seen else part)
        if cid in seen:
            raise DocError(f"duplicate component id '{cid}'")
        seen.add(cid)
        pl = c.get("placement") or {}
        comps.append({
            "id": cid,
            "part": part,
            "name": str(c.get("name") or cid)[:60],
            "fixed": bool(c.get("fixed", i == 0)),
            "placement": {
                "position": _xy_list([pl.get("position", [0, 0, 0])], f"component '{cid}' position", 3)[0],
                "rotation_deg": _xy_list([pl.get("rotation_deg", [0, 0, 0])], f"component '{cid}' rotation", 3)[0],
            },
        })
    mates = []
    for i, m in enumerate(raw.get("mates") or []):
        if not isinstance(m, dict):
            raise DocError(f"mate {i + 1} must be an object")
        t = str(m.get("type") or "")
        if t not in MATE_TYPES:
            raise DocError(f"mate {i + 1}: type must be one of {', '.join(MATE_TYPES)}")
        mate: dict[str, Any] = {"id": _id(m.get("id"), f"mate{i + 1}"), "type": t, "suppressed": bool(m.get("suppressed", False))}
        for side in ("a", "b"):
            s = m.get(side)
            if t == "fixed" and side == "b":
                continue
            if not isinstance(s, dict) or _id(s.get("component"), "") not in seen:
                raise DocError(f"mate {i + 1}: side '{side}' needs a known component")
            mate[side] = {
                "component": _id(s.get("component"), ""),
                "selector": _selector(s.get("selector"), f"mate {i + 1} {side}", optional=(t == "fixed")),
            }
        if t == "distance":
            mate["value"] = _expr(m.get("value", 0), f"mate {i + 1} value")
        mates.append(mate)
    return {"components": comps, "mates": mates}


def new_document(name: str = "Untitled", brief: str = "") -> dict[str, Any]:
    return normalize_document({"name": name, "brief": brief, "parts": [{"id": "part", "name": name[:60] or "Part", "features": []}]})


def find_part(doc: dict[str, Any], part_id: str) -> dict[str, Any]:
    for p in doc["parts"]:
        if p["id"] == part_id:
            return p
    raise DocError(f"no part '{part_id}'")


def find_node(doc: dict[str, Any], ref: str) -> tuple[dict[str, Any], int, dict[str, Any]]:
    """'part/node' (or bare 'node' when the document has one part) → (part, index, node)."""
    if "/" in ref:
        pid, nid = ref.split("/", 1)
        parts = [find_part(doc, pid)]
    else:
        nid = ref
        parts = doc["parts"]
    for part in parts:
        for i, f in enumerate(part["features"]):
            if f["id"] == nid:
                return part, i, f
    raise DocError(f"no feature '{ref}'")


def clone(doc: dict[str, Any]) -> dict[str, Any]:
    return copy.deepcopy(doc)


# ---------------------------------------------------------------- describe


def _fmt(v: Any) -> str:
    if isinstance(v, (int, float)):
        return f"{v:g}"
    return str(v)


def describe_selector(sel: dict[str, Any] | None) -> str:
    if not sel:
        return "—"
    bits = []
    for f, arg in sel["where"]:
        bits.append(f if arg is None else f"{f} {arg}")
    s = " ".join(bits) or "all"
    return f"{s} {sel['type']}" + (f" of {sel['of']}" if sel.get("of") else "")


def describe_plane(p: Any) -> str:
    if isinstance(p, str):
        return f"plane {p}"
    if "face" in p:
        return f"on {describe_selector(p['face'])}"
    return f"{describe_plane(p['offset'])} + {_fmt(p['distance'])} mm"


def describe_entity(e: dict[str, Any]) -> str:
    t = e["type"]
    tail = " (cut)" if e.get("subtract") else ""
    if t == "rect":
        s = f"rectangle {_fmt(e['width'])} × {_fmt(e['height'])}"
        if e.get("corner_radius") not in (0, 0.0):
            s += f" r{_fmt(e['corner_radius'])}"
    elif t == "circle":
        s = f"circle Ø{_fmt(e['diameter'])}"
    elif t == "slot":
        s = f"slot {_fmt(e['length'])} × {_fmt(e['width'])}"
    elif t == "polygon":
        s = f"polygon ({len(e['points'])} points)"
    elif t == "spline":
        s = f"smooth curve ({len(e['points'])} points)"
    else:
        s = f"{e['sides']}-gon Ø{_fmt(e['diameter'])}"
    c = e.get("center")
    if c and t not in ("polygon", "spline") and (c[0] not in (0, 0.0) or c[1] not in (0, 0.0)):
        s += f" at ({_fmt(c[0])}, {_fmt(c[1])})"
    return s + tail


def describe_node(n: dict[str, Any]) -> str:
    k, p, i = n["kind"], n["params"], n["inputs"]
    if k == "sketch":
        ents = ", ".join(describe_entity(e) for e in p["entities"]) or "empty"
        return f"Sketch {describe_plane(i['plane'])}: {ents}"
    if k == "pad":
        d = {"normal": "", "reverse": " (reverse)", "symmetric": " (both ways)"}[p["direction"]]
        return f"Pad {i['sketch']} by {_fmt(p['distance'])} mm{d}"
    if k == "pocket":
        return f"Pocket {i['sketch']} " + ("through" if p["depth"] in (0, 0.0) else f"{_fmt(p['depth'])} mm deep")
    if k in ("revolve", "groove"):
        axis = {"V": "its vertical axis", "H": "its horizontal axis"}.get(p["axis"], f"the {p['axis']} axis")
        return f"{'Revolve' if k == 'revolve' else 'Cut a groove by turning'} {i['sketch']} {_fmt(p['angle'])}° around {axis}"
    if k == "hole":
        n_ = len(p["points"])
        s = f"{n_} hole{'s' if n_ != 1 else ''} Ø{_fmt(p['diameter'])} mm "
        s += "through" if p["depth"] in (0, 0.0) else f"{_fmt(p['depth'])} mm deep"
        if p["counterbore_diameter"] not in (0, 0.0):
            s += f", counterbore Ø{_fmt(p['counterbore_diameter'])} × {_fmt(p['counterbore_depth'])}"
        return s + f" on {describe_selector(i['face'])}"
    if k == "fillet":
        return f"Fillet {describe_selector(i['edges'])}, radius {_fmt(p['radius'])} mm"
    if k == "chamfer":
        return f"Chamfer {describe_selector(i['edges'])}, {_fmt(p['size'])} mm"
    if k == "shell":
        o = f", open at {describe_selector(i['openings'])}" if i.get("openings") else " (closed)"
        return f"Shell, walls {_fmt(p['thickness'])} mm{o}"
    if k == "pattern_linear":
        return f"Repeat {', '.join(i['features'])} ×{_fmt(p['count'])} every {_fmt(p['spacing'])} mm along {p['direction']}"
    if k == "pattern_circular":
        return f"Repeat {', '.join(i['features'])} ×{_fmt(p['count'])} around {p['axis']} over {_fmt(p['angle'])}°"
    if k == "mirror":
        return f"Mirror {', '.join(i['features'])} across {p['plane']}"
    if k == "box":
        op = {"fuse": "Box", "cut": "Cut box"}[p["op"]]
        s = f"{op} {_fmt(p['width'])} × {_fmt(p['depth'])} × {_fmt(p['height'])} mm"
        if p["corner_radius"] not in (0, 0.0):
            s += f", corners r{_fmt(p['corner_radius'])}"
        return s + _at(p["position"])
    if k == "cylinder":
        op = {"fuse": "Cylinder", "cut": "Cut cylinder"}[p["op"]]
        return f"{op} Ø{_fmt(p['diameter'])} × {_fmt(p['height'])} mm along {p['axis']}" + _at(p["position"])
    return n["name"]


def _at(pos: list[Any]) -> str:
    if all(c in (0, 0.0) for c in pos):
        return ""
    return f" at ({', '.join(_fmt(c) for c in pos)})"


def describe_part(part: dict[str, Any]) -> list[str]:
    out = []
    for i, f in enumerate(part["features"]):
        flag = " [off]" if f["suppressed"] else ""
        err = f" ⚠ {f['state']['message']}" if f.get("state") and f["state"].get("status") == "error" else ""
        out.append(f"{i + 1}. {f['name']} — {describe_node(f)}{flag}{err}")
    return out


def describe_document(doc: dict[str, Any]) -> str:
    lines = [f"{doc['name']}"]
    if doc["parameters"]:
        lines.append("parameters: " + ", ".join(f"{k} = {_fmt(v)}" for k, v in doc["parameters"].items()))
    for p in doc["parts"]:
        lines.append(f"part {p['id']} ({p['name']})")
        if p["parameters"]:
            lines.append("  parameters: " + ", ".join(f"{k} = {_fmt(v)}" for k, v in p["parameters"].items()))
        for s in describe_part(p):
            lines.append("  " + s)
    asm = doc["assembly"]
    if len(asm["components"]) > 1 or asm["mates"]:
        lines.append("assembly:")
        for c in asm["components"]:
            lines.append(f"  {c['id']} = {c['part']}{' (fixed)' if c['fixed'] else ''}")
        for m in asm["mates"]:
            if m["type"] == "fixed":
                lines.append(f"  fixed {m['a']['component']}")
            else:
                lines.append(f"  {m['type']} {m['a']['component']}.{describe_selector(m['a']['selector'])} ↔ {m['b']['component']}.{describe_selector(m['b']['selector'])}")
    return "\n".join(lines)


def schema_for_prompt() -> str:
    """Compact schema for an LLM drafting or patching a document."""
    lines = [
        'Document JSON: {"name": str, "parameters": {name: number|expr}, "parts": [{"id": str, "name": str, "parameters": {}, "features": [Node]}], "assembly": {"components": [...], "mates": [...]}}',
        "Units mm, Z up, part origin at its base centre on the bed (Z=0). Sketch coordinates are local to the plane; on a horizontal face local (x,y) == global (x,y).",
        'Node: {"id": str, "kind": str, "name": short friendly label, "inputs": {...}, "params": {...}}. Numbers may be expressions using parameter names ("pi_w + 2*wall").',
        'Selector: {"type": "faces"|"edges", "of": <node id that created the geometry>, "where": [filters]}. Face filters: top bottom vertical horizontal planar cylindrical largest smallest outer inner ["nearest",[x,y,z]] ["direction","+Z"]. Edge filters: top bottom vertical horizontal circular line outer inner largest smallest ["nearest",[x,y,z]] "radius<3".',
        'Plane: "XY"|"XZ"|"YZ" | {"face": Selector} | {"offset": Plane, "distance": expr}.',
        "Kinds (inputs → params):",
    ]
    for kind, spec in KINDS.items():
        ins = ", ".join(f"{k}:{t}" for k, t in spec["inputs"].items()) or "—"
        ps = ", ".join(f"{k}" + ("" if d is None else f"[{d}]") for k, (t, d) in spec["params"].items())
        lines.append(f"- {kind}: inputs({ins}) params({ps})")
    lines.append('Sketch entities: rect{width,height,center,corner_radius,angle} circle{diameter,center} slot{length,width,center,angle} polygon{points} ngon{sides,diameter,center} spline{points: smooth closed curve through them}; "subtract": true cuts from the sketch. Entities must not overlap; an entity inside another becomes a hole.')
    lines.append("Revolve/groove turn a sketch around one of the sketch's axes (V = its vertical axis, H = horizontal) — use a sketch on XZ with the profile at x >= 0 and axis V to make round parts (knobs, vases, bottle caps).")
    lines.append("Order matters: a node may only reference earlier nodes. Start every part with a sketch+pad or a box/cylinder. Prefer sketch+pad/pocket over primitives when the maker will want to edit the shape.")
    lines.append('Parts: split a design into several parts when pieces should be different colours or print separately (e.g. a yellow switch plate and black stripes that sit on it): {"id","name","color":"yellow"|"#RRGGBB","features":[...]}. Parts share the same origin unless the assembly places them.')
    lines.append('Assembly: components [{"id","part","name","fixed","placement":{"position":[x,y,z],"rotation_deg":[rx,ry,rz]}}]; mates [{"type":"coincident"|"concentric"|"distance"|"fixed","a":{"component","selector"},"b":{...},"value"}].')
    return "\n".join(lines)
