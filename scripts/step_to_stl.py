#!/usr/bin/env python3
"""Convert a harness STEP export to binary STL for the web preview."""

from __future__ import annotations

import struct
import sys
from pathlib import Path


def _v3(v) -> tuple[float, float, float]:
    if hasattr(v, "X"):
        return (float(v.X), float(v.Y), float(v.Z))
    return (float(v[0]), float(v[1]), float(v[2]))


def _normal(a, b, c) -> tuple[float, float, float]:
    ax, ay, az = a
    bx, by, bz = b
    cx, cy, cz = c
    ux, uy, uz = bx - ax, by - ay, bz - az
    vx, vy, vz = cx - ax, cy - ay, cz - az
    nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
    mag = (nx * nx + ny * ny + nz * nz) ** 0.5 or 1.0
    return nx / mag, ny / mag, nz / mag


def write_binary_stl(path: Path, vertices, triangles) -> None:
    verts = [_v3(v) for v in vertices]
    tris = [tuple(int(i) for i in t) for t in triangles]
    with path.open("wb") as f:
        f.write(b"\0" * 80)
        f.write(struct.pack("<I", len(tris)))
        for i0, i1, i2 in tris:
            a, b, c = verts[i0], verts[i1], verts[i2]
            n = _normal(a, b, c)
            f.write(struct.pack("<3f", *n))
            f.write(struct.pack("<3f", *a))
            f.write(struct.pack("<3f", *b))
            f.write(struct.pack("<3f", *c))
            f.write(struct.pack("<H", 0))


def main() -> int:
    if len(sys.argv) != 3:
        print("usage: step_to_stl.py input.step output.stl", file=sys.stderr)
        return 2
    step = Path(sys.argv[1]).resolve()
    stl = Path(sys.argv[2]).resolve()
    if not step.is_file():
        print(f"missing {step}", file=sys.stderr)
        return 2
    try:
        from build123d import import_step
    except ImportError as e:
        print(f"build123d unavailable: {e}", file=sys.stderr)
        return 2
    shape = import_step(str(step))
    verts, tris = shape.tessellate(0.35)
    if not tris:
        print("tessellation produced no triangles", file=sys.stderr)
        return 1
    stl.parent.mkdir(parents=True, exist_ok=True)
    write_binary_stl(stl, verts, tris)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
