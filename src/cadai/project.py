"""Projects and versions — the maker's side of the file system.

A project is a folder under results/projects/<id>/. Each version is a
sub-folder holding the hidden source (part.FCStd, a native FreeCAD part
with its feature tree) and what the maker actually handles:

    part.3mf            the print file: one named, coloured object per part,
                        placed as an assembly; part.FCStd + tree tucked inside
    part.stl            fallback for old slicers
    print_report.json   fits bed / watertight / supports / orientation
    tree.json           the feature tree as the sidebar shows it

Every edit makes a new version whose parent is the one edited, so the
version list is a tree (branch from any version). Nothing is overwritten.
Dropping a 3MF we made back into the app reopens its FCStd with the full
feature tree (`import_3mf`).
"""

from __future__ import annotations

import json
import re
import shutil
import time
import uuid
import zipfile
from pathlib import Path
from typing import Any

from . import freecad as fc
from .doc.model import normalize_document
from .threemf import EMBED_DIR

ROOT = Path(__file__).resolve().parents[2]
_ID = re.compile(r"^[a-z0-9_-]{4,64}$")


class ProjectError(ValueError):
    pass


def projects_root() -> Path:
    import os

    root = Path(os.environ.get("CADAI_PROJECTS") or ROOT / "results" / "projects")
    root.mkdir(parents=True, exist_ok=True)
    return root


def _pdir(pid: str) -> Path:
    if not _ID.match(pid):
        raise ProjectError("bad project id")
    d = projects_root() / pid
    if not d.is_dir():
        raise ProjectError(f"no project {pid}")
    return d


def _load(pid: str) -> dict:
    return json.loads((_pdir(pid) / "project.json").read_text(encoding="utf-8"))


def _save(meta: dict) -> None:
    meta["updatedAt"] = time.time()
    d = projects_root() / meta["id"]
    tmp = d / "project.json.tmp"
    tmp.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    tmp.replace(d / "project.json")


def _vid(meta: dict) -> str:
    return f"v{len(meta['versions']) + 1}"


# ---------------------------------------------------------------- print files


def make_print_files(vdir: Path, exports: dict) -> dict:
    """FreeCAD's 3MF → part.3mf (kept as written) + part.stl + print_report.json.

    The report reads the very meshes inside the 3MF, so it describes exactly
    what the slicer gets. No STEP anywhere.
    """
    from . import print_export as pe
    from .threemf import read_3mf

    src = (exports or {}).get("3mf")
    if not src or not Path(src).is_file():
        return {"files": {}, "report": None}
    shutil.copyfile(src, vdir / "part.3mf")
    parts = read_3mf(vdir / "part.3mf")["objects"]
    report = pe.report_from_parts(parts, bed_mm=pe.bed_from_env())
    pe.write_stl_from_parts(vdir / "part.stl", parts)
    (vdir / "print_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return {"files": {"3mf": "part.3mf", "stl": "part.stl", "report": "print_report.json"}, "report": report}


def _info(meta: dict, vid: str) -> dict:
    return {"project": meta["id"], "name": meta["name"], "version": vid, "generator": "proto"}


# ---------------------------------------------------------------- versions


def _finish_version(meta: dict, vdir: Path, v: dict, fc_result: dict) -> dict:
    tree = fc_result.get("tree") or {}
    (vdir / "tree.json").write_text(json.dumps(tree, indent=2), encoding="utf-8")
    errors = []
    for b in tree.get("bodies", []):
        errors.extend(b.get("errors") or [])
    v["errors"] = errors
    try:
        pf = make_print_files(vdir, fc_result.get("exports") or {})
    except Exception as e:  # export failure is a real failure, say so
        pf = {"files": {}, "report": None}
        v["errors"].append(f"Print export failed: {e}")
    v["files"] = pf["files"]
    v["summary"] = (pf["report"] or {}).get("summary")
    v["state"] = "done" if pf["files"] else "error"
    meta["versions"].append(v)
    meta["head"] = v["id"]
    _save(meta)
    return {**v, "project": meta["id"]}


def create_project(name: str, recipe: dict, brief: str = "") -> dict:
    """New project; v1 is built from a recipe (Proto's plan or the harness)."""
    recipe = normalize_document({**recipe, "name": recipe.get("name") or name, "brief": brief})
    pid = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:32] or "part"
    pid = f"{pid}-{uuid.uuid4().hex[:6]}"
    d = projects_root() / pid
    d.mkdir(parents=True)
    meta = {"id": pid, "name": name.strip()[:80] or "Untitled", "brief": brief[:2000],
            "createdAt": time.time(), "updatedAt": time.time(), "head": None, "versions": []}
    _save(meta)
    return build_version(pid, recipe, label="First version")


def build_version(pid: str, recipe: dict, label: str, parent: str | None = None) -> dict:
    """A fresh FreeCAD part from a recipe, as a new version (e.g. a redesign)."""
    meta = _load(pid)
    recipe = normalize_document(recipe)
    vid = _vid(meta)
    vdir = _pdir(pid) / vid
    vdir.mkdir()
    (vdir / "recipe.json").write_text(json.dumps(recipe, indent=2), encoding="utf-8")
    r = fc.create(recipe, vdir / "part.FCStd", vdir / "_out", info=_info(meta, vid))
    v = {"id": vid, "parent": parent, "label": label[:80], "createdAt": time.time(), "source": "recipe",
         "log": [{"ok": not bool(r.get("errors")), "message": f"built {sum(len(p['features']) for p in recipe['parts'])} steps"}]}
    out = _finish_version(meta, vdir, v, r)
    shutil.rmtree(vdir / "_out", ignore_errors=True)
    return out


def version_from_step(pid: str | None, step: Path, label: str, name: str = "New part", brief: str = "",
                      parent: str | None = None) -> dict:
    """A free-form solid (harness run without a recipe) as a project version.

    Becomes a FreeCAD part whose base feature is the solid, so the maker can
    still add steps on top; nothing about the printed shape changes.
    """
    if pid is None:
        pid = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:32] or "part"
        pid = f"{pid}-{uuid.uuid4().hex[:6]}"
        (projects_root() / pid).mkdir(parents=True)
        _save({"id": pid, "name": name.strip()[:80] or "Untitled", "brief": brief[:2000],
               "createdAt": time.time(), "updatedAt": time.time(), "head": None, "versions": []})
    meta = _load(pid)
    vid = _vid(meta)
    vdir = _pdir(pid) / vid
    vdir.mkdir()
    r = fc.import_step(Path(step), vdir / "part.FCStd", meta["name"], vdir / "_out", info=_info(meta, vid))
    v = {"id": vid, "parent": parent, "label": label[:80], "createdAt": time.time(), "source": "import",
         "log": [{"ok": True, "message": "free-form shape kept as the base of the part"}]}
    out = _finish_version(meta, vdir, v, r)
    shutil.rmtree(vdir / "_out", ignore_errors=True)
    return out


def edit_version(pid: str, ops: list[dict], label: str, parent: str | None = None) -> dict:
    """Apply edit ops to `parent` (default: head) and save as a new version."""
    meta = _load(pid)
    parent = parent or meta.get("head")
    if not parent:
        raise ProjectError("project has no version to edit")
    src = _pdir(pid) / parent / "part.FCStd"
    if not src.is_file():
        raise ProjectError(f"version {parent} has no part file")
    vid = _vid(meta)
    vdir = _pdir(pid) / vid
    vdir.mkdir()
    r = fc.edit(src, ops, out_path=vdir / "part.FCStd", export_dir=vdir / "_out", info=_info(meta, vid))
    v = {"id": vid, "parent": parent, "label": label[:80], "createdAt": time.time(), "source": "edit",
         "ops": ops, "log": r.get("log") or []}
    out = _finish_version(meta, vdir, v, r)
    shutil.rmtree(vdir / "_out", ignore_errors=True)
    return out


def import_3mf(path: Path, name: str | None = None) -> dict:
    """Reopen a 3MF we made: its embedded FCStd becomes a new project."""
    with zipfile.ZipFile(path) as z:
        member = f"{EMBED_DIR}/part.FCStd"
        if member not in z.namelist():
            raise ProjectError("this 3MF has no editable source inside (it was not made here)")
        info = {}
        if f"{EMBED_DIR}/project.json" in z.namelist():
            info = json.loads(z.read(f"{EMBED_DIR}/project.json"))
        data = z.read(member)
    nm = name or info.get("name") or Path(path).stem
    pid = f"{re.sub(r'[^a-z0-9]+', '-', nm.lower()).strip('-')[:32] or 'part'}-{uuid.uuid4().hex[:6]}"
    d = projects_root() / pid
    d.mkdir(parents=True)
    meta = {"id": pid, "name": nm, "brief": "", "createdAt": time.time(), "updatedAt": time.time(),
            "head": None, "versions": [], "importedFrom": info or None}
    _save(meta)
    vdir = d / "v1"
    vdir.mkdir()
    (vdir / "part.FCStd").write_bytes(data)
    r = fc.export(vdir / "part.FCStd", vdir / "_out", info=_info(meta, "v1"))
    v = {"id": "v1", "parent": None, "label": "Imported", "createdAt": time.time(), "source": "import", "log": []}
    out = _finish_version(meta, vdir, v, r)
    shutil.rmtree(vdir / "_out", ignore_errors=True)
    return out


# ---------------------------------------------------------------- reading


def list_projects() -> list[dict]:
    out = []
    for d in projects_root().iterdir():
        f = d / "project.json"
        if not f.is_file():
            continue
        try:
            m = json.loads(f.read_text(encoding="utf-8"))
        except ValueError:
            continue
        head = next((v for v in m["versions"] if v["id"] == m.get("head")), None)
        out.append({"id": m["id"], "name": m["name"], "updatedAt": m.get("updatedAt"),
                    "versions": len(m["versions"]), "summary": (head or {}).get("summary")})
    out.sort(key=lambda p: p.get("updatedAt") or 0, reverse=True)
    return out


def get_project(pid: str, version: str | None = None) -> dict:
    meta = _load(pid)
    vid = version or meta.get("head")
    tree, report = None, None
    if vid:
        vdir = _pdir(pid) / vid
        if (vdir / "tree.json").is_file():
            tree = json.loads((vdir / "tree.json").read_text(encoding="utf-8"))
        if (vdir / "print_report.json").is_file():
            report = json.loads((vdir / "print_report.json").read_text(encoding="utf-8"))
    return {**meta, "version": vid, "tree": tree, "report": report}


def file_path(pid: str, vid: str, kind: str) -> Path:
    if kind not in ("3mf", "stl"):
        raise ProjectError("kind must be 3mf or stl")
    if not re.match(r"^v\d+$", vid):
        raise ProjectError("bad version id")
    p = _pdir(pid) / vid / f"part.{kind}"
    if not p.is_file():
        raise ProjectError(f"{kind.upper()} not ready")
    return p


def rename_project(pid: str, name: str) -> dict:
    meta = _load(pid)
    meta["name"] = name.strip()[:80] or meta["name"]
    _save(meta)
    return meta


def delete_project(pid: str) -> None:
    shutil.rmtree(_pdir(pid))
