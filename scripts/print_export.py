#!/usr/bin/env python3
"""FreeCAD part → print files, straight from FreeCAD (no STEP).

    print_export.py part.FCStd out_dir/   # → out_dir/part.3mf (FCStd inside), part.stl, print_report.json
    print_export.py part.3mf              # printability report for an existing 3MF

Bed size from PROTO_BED_MM (e.g. 220x220x250).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cadai import print_export as pe  # noqa: E402
from cadai.threemf import read_3mf  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("source", help="part.FCStd or part.3mf")
    ap.add_argument("out_dir", nargs="?")
    a = ap.parse_args()
    src = Path(a.source).resolve()
    if not src.is_file():
        print(f"missing {src}", file=sys.stderr)
        return 2
    if src.suffix.lower() == ".3mf":
        rep = pe.report_from_parts(read_3mf(src)["objects"], bed_mm=pe.bed_from_env())
        print(json.dumps(rep, indent=2) if a.out_dir == "-" else rep["summary"])
        return 0
    if not a.out_dir:
        print("out_dir required for a .FCStd", file=sys.stderr)
        return 2
    from cadai import freecad as fc
    from cadai.project import make_print_files

    out = Path(a.out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    r = fc.export(src, out / "_out", info={"name": src.stem, "generator": "proto"})
    res = make_print_files(out, r.get("exports") or {})
    import shutil

    shutil.rmtree(out / "_out", ignore_errors=True)
    if not res["report"]:
        print("FreeCAD exported no solid", file=sys.stderr)
        return 1
    print(res["report"]["summary"])
    for w in res["report"]["warnings"][1:]:
        print(f"- {w}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
