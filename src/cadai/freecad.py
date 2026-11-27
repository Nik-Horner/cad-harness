"""Host side of the FreeCAD bridge: run `cadai/fc/worker.py` in freecadcmd.

The part file of record is a native FreeCAD .FCStd. The maker never sees
it — they download a 3MF (with the .FCStd tucked inside, see
`cadai.project`) — but every build and edit is a real FreeCAD operation.

Locate FreeCAD with CADAI_FREECAD (path to freecadcmd) or the usual
install locations.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

SRC = Path(__file__).resolve().parents[1]
WORKER = SRC / "cadai" / "fc" / "worker.py"

CANDIDATES = [
    "/Applications/FreeCAD.app/Contents/Resources/bin/freecadcmd",
    "/Applications/FreeCAD.app/Contents/MacOS/FreeCADCmd",
    "/usr/bin/freecadcmd",
    "/usr/local/bin/freecadcmd",
    "/snap/bin/freecad.cmd",
    r"C:\Program Files\FreeCAD 1.1\bin\freecadcmd.exe",
    r"C:\Program Files\FreeCAD 1.0\bin\freecadcmd.exe",
]


class FreeCADError(RuntimeError):
    pass


def freecadcmd() -> str | None:
    env = os.environ.get("CADAI_FREECAD", "").strip()
    if env and Path(env).exists():
        return env
    for name in ("freecadcmd", "FreeCADCmd"):
        hit = shutil.which(name)
        if hit:
            return hit
    for c in CANDIDATES:
        if Path(c).exists():
            return c
    return None


def available() -> bool:
    return freecadcmd() is not None


def run(request: dict[str, Any], timeout: float = 180) -> dict[str, Any]:
    exe = freecadcmd()
    if exe is None:
        raise FreeCADError("FreeCAD is not installed (set CADAI_FREECAD to freecadcmd)")
    with tempfile.TemporaryDirectory(prefix="cadai_fc_") as tmp:
        req = Path(tmp) / "req.json"
        resp = Path(tmp) / "resp.json"
        req.write_text(json.dumps(request), encoding="utf-8")
        env = {**os.environ, "CADAI_FC_REQUEST": str(req), "CADAI_FC_RESPONSE": str(resp)}
        # FreeCAD's own Python must not pick up the venv's site-packages.
        env.pop("PYTHONPATH", None)
        env.pop("PYTHONHOME", None)
        env.pop("VIRTUAL_ENV", None)
        try:
            p = subprocess.run([exe, str(WORKER)], env=env, capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired as e:
            raise FreeCADError(f"FreeCAD timed out after {timeout:.0f}s") from e
        if not resp.exists():
            tail = (p.stdout or "")[-1500:] + (p.stderr or "")[-1500:]
            raise FreeCADError(f"FreeCAD produced no response (exit {p.returncode}): {tail}")
        out = json.loads(resp.read_text(encoding="utf-8"))
    if not out.get("ok") and out.get("error"):
        raise FreeCADError(out["error"])
    return out


def create(recipe: dict, path: Path, export_dir: Path | None = None, strict: bool = False,
           info: dict | None = None) -> dict:
    return run({"cmd": "create", "recipe": recipe, "path": str(path), "info": info,
                "export_dir": str(export_dir) if export_dir else None, "strict": strict})


def edit(path: Path, ops: list[dict], out_path: Path | None = None, export_dir: Path | None = None,
         info: dict | None = None) -> dict:
    return run({"cmd": "edit", "path": str(path), "out_path": str(out_path or path), "ops": ops, "info": info,
                "export_dir": str(export_dir) if export_dir else None})


def inspect(path: Path) -> dict:
    return run({"cmd": "inspect", "path": str(path)})["tree"]


def export(path: Path, export_dir: Path, info: dict | None = None) -> dict:
    return run({"cmd": "export", "path": str(path), "export_dir": str(export_dir), "info": info})


def import_step(step: Path, path: Path, name: str, export_dir: Path | None = None, info: dict | None = None) -> dict:
    """Only for the vision harness's free-form fallback (its board export is STEP)."""
    return run({"cmd": "import_step", "step": str(step), "path": str(path), "name": name, "info": info,
                "export_dir": str(export_dir) if export_dir else None})
