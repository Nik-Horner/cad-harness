#!/usr/bin/env python3
"""Background vision build for the Proto web app (mock-up → FreeCAD part).

The quick path (brief → recipe → FreeCAD part) runs synchronously through
scripts/project_cli.py. This script is the slow path for sculptural parts
that start from a concept image: run_v9_openai.py in hobby mode drives the
same harness_v9.py as the board, and the model builds the part through the
hobby-only `part_recipe` tool, so the run ends with a recipe FreeCAD turns
into a real feature tree. That recipe becomes a project version (hidden
.FCStd + the 3MF the maker downloads).

status.json: queued → running → done {project, version, summary} | error.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def write_status(job: Path, payload: dict) -> None:
    payload["updatedAt"] = time.time()
    (job / "status.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--job-dir", required=True, help="results/proto_job_<id>/")
    args = ap.parse_args()
    job = Path(args.job_dir).resolve()
    if not job.is_dir():
        print(f"missing job dir {job}", file=sys.stderr)
        return 2

    req_path = job / "request.json"
    if not req_path.is_file():
        write_status(job, {"state": "error", "message": "request.json missing"})
        return 2

    req = json.loads(req_path.read_text(encoding="utf-8"))
    brief = (req.get("brief") or "").strip()
    png = job / "input.png"
    if not png.is_file():
        write_status(job, {"state": "error", "message": "input.png missing"})
        return 2

    from cadai import freecad as fc

    if not fc.available():
        write_status(job, {"state": "error", "message": "FreeCAD is not installed on this host (set CADAI_FREECAD)."})
        return 2

    write_status(job, {"state": "running", "message": "Modelling from the mock-up (several minutes).", "brief": brief[:500]})

    cmd = [
        sys.executable,
        str(ROOT / "scripts" / "run_v9_openai.py"),
        "--input-png", str(png),
        "--hobby-brief", brief,
        "--out", str(job),
        "--model", os.environ.get("PROTO_BUILD_MODEL", "gpt-6-astra"),
        "--effort", os.environ.get("PROTO_BUILD_EFFORT", "high"),
        "--prompt", os.environ.get("PROTO_BUILD_PROMPT", "merged"),
        "--max-turns", os.environ.get("PROTO_MAX_TURNS", "80"),
        "--timeout", os.environ.get("PROTO_BUILD_TIMEOUT", "2400"),
    ]
    if os.environ.get("PROTO_ATTACH_PNG", "1") == "1":
        cmd.append("--attach-png")

    log_path = job / "build.log"
    env = os.environ.copy()
    env.setdefault("PYTHONPATH", str(ROOT / "vendor"))
    with open(log_path, "w", encoding="utf-8") as logf:
        logf.write(" ".join(cmd) + "\n\n")
        logf.flush()
        rc = subprocess.call(cmd, cwd=str(ROOT), env=env, stdout=logf, stderr=subprocess.STDOUT)

    recipe_path = job / "recipe.json"
    step_path = job / "output.step"
    recipe_fresh = recipe_path.is_file() and (
        not step_path.is_file() or recipe_path.stat().st_mtime >= step_path.stat().st_mtime - 5)
    if recipe_fresh:
        return finish(job, req, json.loads(recipe_path.read_text(encoding="utf-8")))
    if step_path.is_file() and step_path.stat().st_size > 0:
        # The model finished free-form (no recipe, or execute after it).
        # Keep its exact shape as the part's base feature — never worse than
        # the pre-FreeCAD pipeline, and still editable on top.
        return finish_step(job, req, step_path)
    tail = log_path.read_text(encoding="utf-8", errors="replace")[-2000:]
    write_status(job, {"state": "error", "exitCode": rc, "logTail": tail,
                       "message": "The model finished without a part."})
    return 1


def finish_step(job: Path, req: dict, step: Path) -> int:
    from cadai import project as pj

    write_status(job, {"state": "running", "message": "Wrapping the shape as an editable part…"})
    try:
        v = pj.version_from_step(req.get("projectId"), step, req.get("label") or "From mock-up",
                                 name=req.get("name") or "New part", brief=req.get("brief") or "",
                                 parent=req.get("parentVersion"))
    except Exception as e:
        write_status(job, {"state": "error", "message": f"Could not build the part: {e}"})
        return 1
    write_status(job, {"state": "done" if v.get("state") == "done" else "error",
                       "project": v["project"], "version": v["id"],
                       "message": v.get("summary") or "Built."})
    return 0 if v.get("state") == "done" else 1


def finish(job: Path, req: dict, recipe: dict) -> int:
    """Turn the harness's final recipe into a project version."""
    from cadai import project as pj

    write_status(job, {"state": "running", "message": "Building the FreeCAD part and print files…"})
    try:
        if req.get("projectId"):
            v = pj.build_version(req["projectId"], recipe, label=req.get("label") or "From mock-up",
                                 parent=req.get("parentVersion"))
        else:
            v = pj.create_project(req.get("name") or recipe.get("name") or "New part", recipe, req.get("brief") or "")
    except Exception as e:
        write_status(job, {"state": "error", "message": f"Could not build the part: {e}"})
        return 1
    write_status(job, {"state": "done" if v.get("state") == "done" else "error",
                       "project": v["project"], "version": v["id"],
                       "message": v.get("summary") or "; ".join(v.get("errors") or []) or "Built."})
    return 0 if v.get("state") == "done" else 1


if __name__ == "__main__":
    raise SystemExit(main())
