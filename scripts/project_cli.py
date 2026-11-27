#!/usr/bin/env python3
"""CLI for the web app (and humans): projects backed by hidden FreeCAD part files.

    project_cli.py list
    project_cli.py get <project> [--version v3]
    project_cli.py create --name "Pi case" --recipe recipe.json [--brief "..."]
    project_cli.py edit <project> --ops ops.json [--parent v2] [--label "thicker walls"]
    project_cli.py rebuild <project> --recipe recipe.json [--parent v2] [--label "..."]
    project_cli.py import <file.3mf>
    project_cli.py rename <project> --name "..."
    project_cli.py delete <project>
    project_cli.py schema             # recipe schema + printing rules (for the planner prompt)
    project_cli.py validate --recipe r.json
    project_cli.py freecad            # is FreeCAD available?

Prints one JSON object on stdout; errors as {"error": "..."} with exit 1.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cadai import freecad as fc  # noqa: E402
from cadai import project as pj  # noqa: E402
from cadai.doc.model import DocError  # noqa: E402


def _json_arg(v: str):
    p = Path(v)
    if p.is_file():
        return json.loads(p.read_text(encoding="utf-8"))
    return json.loads(v)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd")
    ap.add_argument("project", nargs="?")
    ap.add_argument("--name")
    ap.add_argument("--brief", default="")
    ap.add_argument("--recipe")
    ap.add_argument("--ops")
    ap.add_argument("--parent")
    ap.add_argument("--label", default="")
    ap.add_argument("--version")
    a = ap.parse_args()
    try:
        if a.cmd == "list":
            out = {"projects": pj.list_projects(), "freecad": fc.available()}
        elif a.cmd == "get":
            out = pj.get_project(a.project, a.version)
        elif a.cmd == "create":
            v = pj.create_project(a.name or "Untitled", _json_arg(a.recipe), a.brief)
            out = {"version": v, "project": pj.get_project(v["project"])}
        elif a.cmd == "edit":
            v = pj.edit_version(a.project, _json_arg(a.ops), a.label or "Edit", a.parent)
            out = {"version": v, "project": pj.get_project(a.project)}
        elif a.cmd == "rebuild":
            v = pj.build_version(a.project, _json_arg(a.recipe), a.label or "Redesign", a.parent)
            out = {"version": v, "project": pj.get_project(a.project)}
        elif a.cmd == "import":
            v = pj.import_3mf(Path(a.project), a.name)
            out = {"version": v, "project": pj.get_project(v["project"])}
        elif a.cmd == "rename":
            out = pj.rename_project(a.project, a.name or "")
        elif a.cmd == "delete":
            pj.delete_project(a.project)
            out = {"deleted": a.project}
        elif a.cmd == "schema":
            from cadai.doc.model import schema_for_prompt
            from cadai.doc.rules import BOARD_PATTERNS_MM, rules_for_prompt

            out = {"schema": schema_for_prompt(), "rules": rules_for_prompt(), "boards": BOARD_PATTERNS_MM}
        elif a.cmd == "validate":
            from cadai.doc.model import normalize_document

            out = {"recipe": normalize_document(_json_arg(a.recipe))}
        elif a.cmd == "freecad":
            out = {"available": fc.available(), "path": fc.freecadcmd()}
        else:
            out = {"error": f"unknown command {a.cmd}"}
    except (pj.ProjectError, DocError, fc.FreeCADError, ValueError) as e:
        print(json.dumps({"error": str(e)}))
        return 1
    print(json.dumps(out, default=str))
    return 0 if "error" not in out else 1


if __name__ == "__main__":
    raise SystemExit(main())
