"""freecadcmd entry point: one JSON request in, one JSON response out.

    CADAI_FC_REQUEST=req.json CADAI_FC_RESPONSE=resp.json freecadcmd worker.py

Commands:
  create   {recipe, path, export_dir}       build a new .FCStd from a recipe
  edit     {path, out_path, ops, export_dir} copy → apply ops → recompute → save
  import_step {step, path, name, export_dir} free-form solid → part with it as base feature
  inspect  {path}                           feature tree only
  export   {path, export_dir}               part.3mf + .brep per body

Every command that writes a file also returns the inspected tree and writes
part.3mf (FCStd inside) + per-body .brep, so no second FreeCAD run is needed.
"""

import json
import os
import shutil
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))  # .../src


MESH_LINEAR_MM = 0.02    # chord error; below any FDM nozzle can resolve
MESH_ANGULAR_RAD = 0.2


def _matrix_rows(pl):
    m = pl.toMatrix()
    return [[m.A11, m.A12, m.A13, m.A14], [m.A21, m.A22, m.A23, m.A24],
            [m.A31, m.A32, m.A33, m.A34], [m.A41, m.A42, m.A43, m.A44]]


def _export(doc, export_dir, fcstd=None, tree=None, info=None):
    """part.3mf straight from FreeCAD's B-rep (no STEP), plus exact .brep per body.

    One coloured, named 3MF object per body; assembly links become placed
    build items. The .FCStd, the feature tree and project info ride inside
    the 3MF. The .brep files are OpenCascade's native exact format, used
    only internally (the vision harness loads the solid from them).
    """
    import FreeCAD as App
    import MeshPart

    from cadai.threemf import BuildItem, MeshObject, color_hex, embed_json, transform_from_placement, write_3mf

    os.makedirs(export_dir, exist_ok=True)
    out = {"brep": {}}
    bodies = []
    for b in [o for o in doc.Objects if o.TypeId == "PartDesign::Body"]:
        try:
            if b.Shape.isNull() or b.Shape.Volume <= 0:
                continue
        except Exception:
            continue
        bodies.append(b)
    if not bodies:
        return out
    feats = {}
    for tb in (tree or {}).get("bodies", []):
        feats[tb["name"]] = [f"{f['label']}: {f['summary']}" for f in tb["features"]
                             if f["type"] != "Sketcher::SketchObject" and f["status"] == "ok"]
    objects, index = [], {}
    for i, b in enumerate(bodies):
        shape = b.Shape.copy()
        shape.Placement = App.Placement()  # object in its own frame; placement goes on the build item
        mesh = MeshPart.meshFromShape(Shape=shape, LinearDeflection=MESH_LINEAR_MM,
                                      AngularDeflection=MESH_ANGULAR_RAD, Relative=False)
        pts, facets = mesh.Topology
        color = getattr(b, "PrintColor", None) if "PrintColor" in b.PropertiesList else None
        objects.append(MeshObject(
            name=b.Label,
            part_number=b.Name,
            vertices=[(p.x, p.y, p.z) for p in pts],
            triangles=[tuple(f) for f in facets],
            color=color_hex(color, i),
            metadata={"proto:part": b.Name, "proto:steps": " | ".join(feats.get(b.Name, []))[:4000]},
        ))
        index[b.Name] = i
        f = os.path.join(export_dir, f"{b.Name}.brep")
        shape.exportBrep(f)
        out["brep"][b.Name] = f
    items = []
    asm = doc.getObject("Assembly")
    links = [o for o in (asm.Group if asm is not None else []) if o.TypeId == "App::Link" and o.LinkedObject]
    if links:
        for l in links:
            k = index.get(l.LinkedObject.Name)
            if k is not None:
                pl = l.Placement.multiply(l.LinkedObject.Placement)
                items.append(BuildItem(k, transform_from_placement(_matrix_rows(pl)), l.Label))
    else:
        for b in bodies:
            items.append(BuildItem(index[b.Name], transform_from_placement(_matrix_rows(b.Placement)), b.Label))
    extras = {}
    if fcstd and os.path.isfile(fcstd):
        with open(fcstd, "rb") as fh:
            extras["Metadata/cadai/part.FCStd"] = fh.read()
    if tree is not None:
        extras["Metadata/cadai/tree.json"] = embed_json(tree)
    extras["Metadata/cadai/project.json"] = embed_json(info or {"generator": "proto"})
    params = {p["name"]: p["value"] for p in (tree or {}).get("parameters", [])}
    threemf = os.path.join(export_dir, "part.3mf")
    write_3mf(threemf, objects, items, title=doc.Label, extras=extras,
              model_metadata={"proto:parameters": json.dumps(params)} if params else None)
    out["3mf"] = threemf
    return out


def run(req):
    import FreeCAD as App

    from cadai.fc.inspect import inspect_document

    cmd = req["cmd"]
    if cmd == "create":
        from cadai.doc.model import normalize_document
        from cadai.fc.builder import build_document

        recipe = normalize_document(req["recipe"])
        r = build_document(recipe, req["path"], strict=bool(req.get("strict")))
        doc = App.getDocument(App.ActiveDocument.Name)
        tree = inspect_document(doc)
        return {"ok": True, "errors": r["errors"], "tree": tree,
                "exports": _export(doc, req["export_dir"], req["path"], tree, req.get("info")) if req.get("export_dir") else None}
    if cmd == "edit":
        from cadai.fc.edit import apply_ops

        src, dst = req["path"], req.get("out_path") or req["path"]
        if src != dst:
            shutil.copyfile(src, dst)
        doc = App.openDocument(dst)
        log = apply_ops(doc, req.get("ops") or [])
        doc.save()
        tree = inspect_document(doc)
        return {"ok": all(x["ok"] for x in log), "log": log, "tree": tree,
                "exports": _export(doc, req["export_dir"], dst, tree, req.get("info")) if req.get("export_dir") else None}
    if cmd == "import_step":
        from cadai.fc.builder import import_step_document

        import_step_document(req["step"], req["path"], req.get("name") or "Part")
        doc = App.getDocument(App.ActiveDocument.Name)
        tree = inspect_document(doc)
        return {"ok": True, "errors": {}, "tree": tree,
                "exports": _export(doc, req["export_dir"], req["path"], tree, req.get("info")) if req.get("export_dir") else None}
    if cmd == "inspect":
        doc = App.openDocument(req["path"])
        return {"ok": True, "tree": inspect_document(doc)}
    if cmd == "export":
        doc = App.openDocument(req["path"])
        tree = inspect_document(doc)
        return {"ok": True, "tree": tree, "exports": _export(doc, req["export_dir"], req["path"], tree, req.get("info"))}
    return {"ok": False, "error": f"unknown command {cmd}"}


def main():
    req_path = os.environ["CADAI_FC_REQUEST"]
    resp_path = os.environ["CADAI_FC_RESPONSE"]
    try:
        with open(req_path, encoding="utf-8") as f:
            req = json.load(f)
        resp = run(req)
    except Exception as e:
        resp = {"ok": False, "error": f"{type(e).__name__}: {e}", "trace": traceback.format_exc()[-3000:]}
    with open(resp_path, "w", encoding="utf-8") as f:
        json.dump(resp, f, default=str)


main()
