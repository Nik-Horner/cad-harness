"""3MF writer/reader — pure Python, runs in FreeCAD's Python and in the venv.

The 3MF we hand a maker is a structured assembly, not a single blob:

  * one named mesh object per part (body), each with its own colour from a
    <basematerials> group, so a slicer shows separate, individually
    colourable parts (multi-colour / multi-material printing);
  * build items with transforms, so assembly components arrive placed;
  * per-object metadata (part id, parameters it uses, the feature steps in
    plain words) and model metadata (title, designer, application);
  * extra package parts under Metadata/cadai/: the FreeCAD source
    (part.FCStd), the feature tree (tree.json) and project info — slicers
    ignore them, Proto reads them back.

Meshes come straight from FreeCAD's tessellation of the B-rep; nothing
goes through STEP.
"""

from __future__ import annotations

import json
import re
import time
import uuid
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape, quoteattr

CORE_NS = "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"
EMBED_DIR = "Metadata/cadai"

# Friendly default palette; a part may name its own colour.
PALETTE = ["#4CA8E8", "#F2C14E", "#E8574C", "#6BCB77", "#A06CD5", "#F28C38", "#2E2E2E", "#EDEDED"]
NAMED_COLORS = {
    "black": "#1E1E1E", "white": "#F2F2F2", "yellow": "#F5C518", "red": "#D64545", "blue": "#3B7DD8",
    "green": "#4CAF50", "orange": "#F28C38", "purple": "#8E5CC4", "pink": "#F48FB1", "grey": "#9E9E9E",
    "gray": "#9E9E9E", "brown": "#8D6E63", "cyan": "#26C6DA", "gold": "#D4AF37", "silver": "#C0C0C0",
    "clear": "#DDEEFF", "natural": "#EFE6D2",
}


def color_hex(c: str | None, index: int) -> str:
    if c:
        s = str(c).strip().lower()
        if s in NAMED_COLORS:
            return NAMED_COLORS[s]
        if re.fullmatch(r"#?[0-9a-f]{6}", s):
            return "#" + s.lstrip("#").upper()
    return PALETTE[index % len(PALETTE)]


@dataclass
class MeshObject:
    name: str
    vertices: list[tuple[float, float, float]]
    triangles: list[tuple[int, int, int]]
    color: str = "#4CA8E8"
    metadata: dict[str, str] = field(default_factory=dict)
    part_number: str = ""


@dataclass
class BuildItem:
    object_index: int                       # index into objects
    transform: tuple[float, ...] | None = None   # 12 numbers, 3MF row-major 3x4
    name: str = ""


def _fmt(v: float) -> str:
    s = f"{v:.6f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def write_3mf(path: Path | str, objects: list[MeshObject], items: list[BuildItem] | None = None,
              title: str = "", extras: dict[str, bytes | str] | None = None,
              model_metadata: dict[str, str] | None = None) -> None:
    """Write a 3MF package (mm units)."""
    items = items if items is not None else [BuildItem(i) for i in range(len(objects))]
    meta = {
        "Title": title or (objects[0].name if objects else "Part"),
        "Designer": "Proto",
        "Application": "Proto (FreeCAD)",
        "CreationDate": time.strftime("%Y-%m-%d"),
        **(model_metadata or {}),
    }
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           f'<model unit="millimeter" xml:lang="en-US" xmlns="{CORE_NS}">']
    for k, v in meta.items():
        out.append(f"  <metadata name={quoteattr(k)}>{escape(str(v))}</metadata>")
    out.append("  <resources>")
    out.append('    <basematerials id="1">')
    for o in objects:
        out.append(f'      <base name={quoteattr(o.name)} displaycolor="{o.color}FF"/>')
    out.append("    </basematerials>")
    for i, o in enumerate(objects):
        oid = i + 2
        pn = o.part_number or o.name
        out.append(f'    <object id="{oid}" type="model" name={quoteattr(o.name)} partnumber={quoteattr(pn)} pid="1" pindex="{i}">')
        if o.metadata:
            out.append("      <metadatagroup>")
            for k, v in o.metadata.items():
                out.append(f"        <metadata name={quoteattr(k)}>{escape(str(v))}</metadata>")
            out.append("      </metadatagroup>")
        out.append("      <mesh>")
        out.append("        <vertices>")
        out.extend(f'          <vertex x="{_fmt(x)}" y="{_fmt(y)}" z="{_fmt(z)}"/>' for x, y, z in o.vertices)
        out.append("        </vertices>")
        out.append("        <triangles>")
        out.extend(f'          <triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in o.triangles)
        out.append("        </triangles>")
        out.append("      </mesh>")
        out.append("    </object>")
    out.append("  </resources>")
    out.append("  <build>")
    for it in items:
        attrs = f'objectid="{it.object_index + 2}"'
        if it.transform:
            attrs += f' transform="{" ".join(_fmt(t) for t in it.transform)}"'
        out.append(f"    <item {attrs} partnumber={quoteattr(it.name or objects[it.object_index].name)}/>")
    out.append("  </build>")
    out.append("</model>")

    content_types = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>'
        '<Default Extension="png" ContentType="image/png"/>'
        '<Default Extension="FCStd" ContentType="application/vnd.freecad.fcstd"/>'
        '<Default Extension="json" ContentType="application/json"/>'
        "</Types>"
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        f'<Relationship Target="/3D/3dmodel.model" Id="rel-{uuid.uuid4().hex[:8]}" '
        'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>'
        "</Relationships>"
    )
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", content_types)
        z.writestr("_rels/.rels", rels)
        z.writestr("3D/3dmodel.model", "\n".join(out) + "\n")
        for name, data in (extras or {}).items():
            z.writestr(name, data)
    tmp.replace(path)


# ---------------------------------------------------------------- reading

_VERT = re.compile(r'<vertex\s+x="([^"]+)"\s+y="([^"]+)"\s+z="([^"]+)"')
_TRI = re.compile(r'<triangle\s+v1="(\d+)"\s+v2="(\d+)"\s+v3="(\d+)"')


def read_3mf(path: Path | str) -> dict[str, Any]:
    """Objects (with build transforms applied), model metadata and embedded extras.

    Enough of the spec for files we wrote and for simple slicer exports;
    not a general 3MF implementation (no components/production extension).
    """
    import xml.etree.ElementTree as ET

    with zipfile.ZipFile(path) as z:
        xml = z.read("3D/3dmodel.model").decode("utf-8")
        extras = {n: z.read(n) for n in z.namelist() if n.startswith(EMBED_DIR + "/")}
    root = ET.fromstring(xml)
    ns = {"m": root.tag.split("}")[0].strip("{")} if root.tag.startswith("{") else {"m": ""}
    q = (lambda t: f"{{{ns['m']}}}{t}") if ns["m"] else (lambda t: t)
    colors: list[str] = []
    for bm in root.iter(q("basematerials")):
        colors = [b.get("displaycolor", "#999999FF")[:7] for b in bm.iter(q("base"))]
    objs: dict[str, dict[str, Any]] = {}
    for o in root.iter(q("object")):
        mesh = o.find(q("mesh"))
        if mesh is None:
            continue
        verts = [(float(v.get("x")), float(v.get("y")), float(v.get("z"))) for v in mesh.iter(q("vertex"))]
        tris = [(int(t.get("v1")), int(t.get("v2")), int(t.get("v3"))) for t in mesh.iter(q("triangle"))]
        md = {}
        grp = o.find(q("metadatagroup"))
        if grp is not None:
            md = {m.get("name"): (m.text or "") for m in grp.iter(q("metadata"))}
        pindex = o.get("pindex")
        objs[o.get("id")] = {
            "name": o.get("name") or f"object {o.get('id')}",
            "vertices": verts,
            "triangles": tris,
            "color": colors[int(pindex)] if pindex is not None and colors and int(pindex) < len(colors) else None,
            "metadata": md,
        }
    placed = []
    build = root.find(q("build"))
    for it in (build.iter(q("item")) if build is not None else []):
        o = objs.get(it.get("objectid"))
        if o is None:
            continue
        t = it.get("transform")
        verts = o["vertices"]
        if t:
            m = [float(x) for x in t.split()]
            verts = [(x * m[0] + y * m[3] + z * m[6] + m[9], x * m[1] + y * m[4] + z * m[7] + m[10],
                      x * m[2] + y * m[5] + z * m[8] + m[11]) for x, y, z in verts]
        placed.append({**o, "vertices": verts})
    model_md = {m.get("name"): (m.text or "") for m in root.findall(q("metadata"))}
    return {"objects": placed, "metadata": model_md, "extras": extras}


def transform_from_placement(matrix_rows: list[list[float]]) -> tuple[float, ...]:
    """4x4 row-major (FreeCAD Placement.toMatrix()) → 3MF 3x4 transform."""
    r = matrix_rows
    return (r[0][0], r[1][0], r[2][0],
            r[0][1], r[1][1], r[2][1],
            r[0][2], r[1][2], r[2][2],
            r[0][3], r[1][3], r[2][3])


def embed_json(obj: Any) -> str:
    return json.dumps(obj, indent=2, default=str)
