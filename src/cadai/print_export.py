"""Printability report + STL fallback, computed on the exported meshes.

The maker's file is the 3MF FreeCAD writes directly (cadai.threemf, via
cadai.fc.worker). This module reads those meshes back and says, in plain
English: does it fit the bed, is it watertight, is any part in loose
pieces, will it need supports, which way up should it print. The numbers
describe exactly what the slicer will see.
"""

from __future__ import annotations

import itertools
import json
import math
import struct
from pathlib import Path
from typing import Any

import numpy as np

# Common hobby bed (Ender-3 / Prusa MINI class). Override per user later.
DEFAULT_BED_MM = (220.0, 220.0, 250.0)
PLA_DENSITY_G_CM3 = 1.24
OVERHANG_DEG = 45.0
# Below this the mesh is "touching the bed" for contact / overhang purposes.
_BED_EPS = 0.05

_ORIENTATIONS: list[tuple[str, np.ndarray]] = []


def _rot(axis: str, deg: float) -> np.ndarray:
    a = math.radians(deg)
    c, s = math.cos(a), math.sin(a)
    if axis == "x":
        return np.array([[1, 0, 0], [0, c, -s], [0, s, c]])
    if axis == "y":
        return np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])
    return np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])


_ORIENTATIONS = [
    ("as designed", np.eye(3)),
    ("upside down (rotate 180° about X)", _rot("x", 180)),
    ("on its front (rotate 90° about X)", _rot("x", 90)),
    ("on its back (rotate -90° about X)", _rot("x", -90)),
    ("on its right side (rotate 90° about Y)", _rot("y", 90)),
    ("on its left side (rotate -90° about Y)", _rot("y", -90)),
]


# ---------------------------------------------------------------- mesh


def tessellate(shape, tolerance: float = 0.1) -> tuple[np.ndarray, np.ndarray]:
    """(V[n,3], T[m,3]) float64/int64 from a build123d shape."""
    verts, tris = shape.tessellate(tolerance, 0.2)
    if not tris:
        raise ValueError("tessellation produced no triangles")
    V = np.array([(float(v.X), float(v.Y), float(v.Z)) for v in verts], dtype=float)
    T = np.array(tris, dtype=np.int64)
    return V, T


def _tri_normals_areas(V: np.ndarray, T: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    a, b, c = V[T[:, 0]], V[T[:, 1]], V[T[:, 2]]
    n = np.cross(b - a, c - a)
    mag = np.linalg.norm(n, axis=1)
    area = mag / 2.0
    with np.errstate(invalid="ignore", divide="ignore"):
        unit = np.where(mag[:, None] > 0, n / np.where(mag[:, None] > 0, mag[:, None], 1), 0)
    return unit, area


def is_watertight(V: np.ndarray, T: np.ndarray, tol: float = 1e-4) -> tuple[bool, int]:
    """Every edge of the merged mesh shared by exactly two triangles.

    Faces tessellate separately, so boundary vertices are duplicated; merge
    by quantised position first or a perfectly good box reports open edges.
    """
    q = np.round(V / tol).astype(np.int64)
    _, inv = np.unique(q, axis=0, return_inverse=True)
    inv = inv.reshape(-1)
    Tm = inv[T]
    edges = np.concatenate([Tm[:, [0, 1]], Tm[:, [1, 2]], Tm[:, [2, 0]]])
    edges = np.sort(edges, axis=1)
    _, counts = np.unique(edges, axis=0, return_counts=True)
    bad = int(np.sum(counts != 2))
    return bad == 0, bad


def overhang_stats(V: np.ndarray, T: np.ndarray, R: np.ndarray | None = None) -> dict[str, float]:
    """Area facing down steeper than 45° (excluding bed contact) for one orientation."""
    Vr = V @ R.T if R is not None else V
    n, area = _tri_normals_areas(Vr, T)
    zmin = float(Vr[:, 2].min())
    on_bed = np.all(np.abs(Vr[T][:, :, 2] - zmin) < _BED_EPS, axis=1)
    down = n[:, 2] < -math.cos(math.radians(OVERHANG_DEG)) + 1e-9
    total = float(area.sum())
    overhang = float(area[down & ~on_bed].sum())
    contact = float(area[on_bed & (n[:, 2] < 0)].sum())
    height = float(Vr[:, 2].max() - zmin)
    return {
        "total_area_mm2": total,
        "overhang_area_mm2": overhang,
        "overhang_fraction": overhang / total if total else 0.0,
        "bed_contact_mm2": contact,
        "height_mm": height,
    }


def suggest_orientation(V: np.ndarray, T: np.ndarray) -> dict[str, Any]:
    """Cheapest of six axis-aligned orientations: least overhang, then most
    bed contact, then lowest height. Good enough for brackets and boxes; a
    slicer's auto-orient does the fine search."""
    best = None
    rows = []
    for label, R in _ORIENTATIONS:
        s = overhang_stats(V, T, R)
        key = (round(s["overhang_area_mm2"], 1), -round(s["bed_contact_mm2"], 1), round(s["height_mm"], 2))
        rows.append({"label": label, **s})
        if best is None or key < best[0]:
            best = (key, label, s)
    assert best is not None
    return {"label": best[1], "stats": best[2], "candidates": rows}


# ---------------------------------------------------------------- report


def mesh_volume(V: np.ndarray, T: np.ndarray) -> float:
    a, b, c = V[T[:, 0]], V[T[:, 1]], V[T[:, 2]]
    return float(np.einsum("ij,ij->i", a, np.cross(b, c)).sum() / 6.0)


def islands(V: np.ndarray, T: np.ndarray, tol: float = 1e-4) -> int:
    """Separate pieces in one mesh (union-find over triangles sharing vertices)."""
    q = np.round(V / tol).astype(np.int64)
    _, inv = np.unique(q, axis=0, return_inverse=True)
    inv = inv.reshape(-1)
    parent = list(range(int(inv.max()) + 1 if inv.size else 0))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for a, b, c in inv[T]:
        ra, rb, rc = find(int(a)), find(int(b)), find(int(c))
        parent[rb] = ra
        parent[find(rc)] = ra
    used = set(int(v) for v in inv[T].reshape(-1))
    return len({find(v) for v in used})


def report_from_parts(parts: list[dict[str, Any]], bed_mm: tuple[float, float, float] = DEFAULT_BED_MM) -> dict[str, Any]:
    """Printability report for the meshes that actually go into the 3MF.

    `parts`: [{"name", "vertices", "triangles"}], already placed. Several
    parts are expected for an assembly / multi-colour print; loose pieces
    *inside* one part are what gets flagged.
    """
    if not parts:
        raise ValueError("no parts to report on")
    Vs, Ts, off = [], [], 0
    per_part = []
    for p in parts:
        V = np.asarray(p["vertices"], dtype=float)
        T = np.asarray(p["triangles"], dtype=np.int64)
        if V.size == 0 or T.size == 0:
            continue
        wt, open_edges = is_watertight(V, T)
        per_part.append({"name": p.get("name", "part"), "volume_mm3": mesh_volume(V, T),
                         "watertight": wt, "open_edges": open_edges, "pieces": islands(V, T)})
        Vs.append(V)
        Ts.append(T + off)
        off += len(V)
    if not Vs:
        raise ValueError("parts have no triangles")
    V, T = np.vstack(Vs), np.vstack(Ts)
    size = tuple(float(x) for x in (V.max(axis=0) - V.min(axis=0)))
    volume_mm3 = sum(p["volume_mm3"] for p in per_part)
    volume_cm3 = volume_mm3 / 1000.0
    watertight = all(p["watertight"] for p in per_part)
    open_edges = sum(p["open_edges"] for p in per_part)
    as_designed = overhang_stats(V, T)
    orient = suggest_orientation(V, T)
    fits = all(size[i] <= bed_mm[i] + 1e-6 for i in range(3))
    # Any axis-aligned turn of the part that fits the bed.
    fits_rotated = any(
        all(size[p[i]] <= bed_mm[i] + 1e-6 for i in range(3))
        for p in itertools.permutations(range(3))
    )

    warnings: list[str] = []
    for p in per_part:
        if p["pieces"] > 1:
            warnings.append(
                f"“{p['name']}” is {p['pieces']} separate pieces — they will print loose unless they touch."
            )
    if not watertight:
        warnings.append(
            f"Mesh is not watertight ({open_edges} open edges) — the slicer may need to repair it."
        )
    if not fits:
        warnings.append(
            f"Too big for a {bed_mm[0]:g} × {bed_mm[1]:g} × {bed_mm[2]:g} mm bed as designed"
            + (" — turn it on its side or split it." if fits_rotated else " — scale it down or split it.")
        )
    if as_designed["overhang_fraction"] > 0.02 and as_designed["overhang_area_mm2"] > 25:
        pct = round(as_designed["overhang_fraction"] * 100)
        msg = f"About {pct}% of the surface overhangs more than {OVERHANG_DEG:g}° — expect supports"
        if orient["label"] != "as designed" and orient["stats"]["overhang_area_mm2"] < as_designed["overhang_area_mm2"] * 0.5:
            msg += f"; printing {orient['label']} needs far fewer."
        else:
            msg += "."
        warnings.append(msg)
    min_dim = min(size)
    if 0 < min_dim < 1.2:
        warnings.append(f"Thinnest overall dimension is {min_dim:.2f} mm — under three nozzle widths, may be fragile.")
    if as_designed["bed_contact_mm2"] < 20 and volume_mm3 > 500:
        warnings.append("Very little touches the bed — use a brim so it does not pop off.")

    return {
        "version": 2,
        "units": "mm",
        "size_mm": [round(s, 2) for s in size],
        "bed_mm": list(bed_mm),
        "fits_bed": fits,
        "fits_bed_rotated": fits_rotated,
        "volume_cm3": round(volume_cm3, 2),
        "mass_g_pla_solid": round(volume_cm3 * PLA_DENSITY_G_CM3, 1),
        "mass_g_pla_typical": round(volume_cm3 * PLA_DENSITY_G_CM3 * 0.35, 1),  # 2 walls + 15% infill, rough
        "parts": [{"name": p["name"], "volume_cm3": round(p["volume_mm3"] / 1000, 2), "pieces": p["pieces"]} for p in per_part],
        "solid_count": sum(p["pieces"] for p in per_part),
        "watertight": watertight,
        "open_edges": open_edges,
        "triangles": int(T.shape[0]),
        "overhang_fraction": round(as_designed["overhang_fraction"], 4),
        "overhang_area_mm2": round(as_designed["overhang_area_mm2"], 1),
        "bed_contact_mm2": round(as_designed["bed_contact_mm2"], 1),
        "needs_supports": bool(as_designed["overhang_fraction"] > 0.02 and as_designed["overhang_area_mm2"] > 25),
        "suggested_orientation": orient["label"],
        "orientation_candidates": [
            {"label": r["label"], "overhang_area_mm2": round(r["overhang_area_mm2"], 1),
             "bed_contact_mm2": round(r["bed_contact_mm2"], 1), "height_mm": round(r["height_mm"], 2)}
            for r in orient["candidates"]
        ],
        "warnings": warnings,
        "summary": summarize(size, volume_cm3, warnings),
    }


def print_report(shape, bed_mm: tuple[float, float, float] = DEFAULT_BED_MM, tolerance: float = 0.1) -> dict[str, Any]:
    """Report for a build123d shape (each solid counted as one piece)."""
    V, T = tessellate(shape, tolerance)
    return report_from_parts([{"name": "part", "vertices": V, "triangles": T}], bed_mm)


def summarize(size, volume_cm3: float, warnings: list[str]) -> str:
    s = f"{size[0]:.0f} × {size[1]:.0f} × {size[2]:.0f} mm, {volume_cm3:.1f} cm³ (~{volume_cm3 * PLA_DENSITY_G_CM3 * 0.35:.0f} g of PLA)."
    if not warnings:
        return s + " Ready to slice — no problems found."
    return s + " " + warnings[0]


# ---------------------------------------------------------------- export


def write_binary_stl(path: Path, V: np.ndarray, T: np.ndarray) -> None:
    n, _ = _tri_normals_areas(V, T)
    with path.open("wb") as f:
        f.write(b"CAD AI print export".ljust(80, b"\0"))
        f.write(struct.pack("<I", int(T.shape[0])))
        for i in range(T.shape[0]):
            a, b, c = V[T[i, 0]], V[T[i, 1]], V[T[i, 2]]
            f.write(struct.pack("<3f", *n[i]))
            f.write(struct.pack("<3f", *a))
            f.write(struct.pack("<3f", *b))
            f.write(struct.pack("<3f", *c))
            f.write(struct.pack("<H", 0))


def write_stl_from_parts(path: Path, parts: list[dict[str, Any]]) -> None:
    """One binary STL of all parts (fallback for slicers without 3MF)."""
    Vs, Ts, off = [], [], 0
    for p in parts:
        V = np.asarray(p["vertices"], dtype=float)
        T = np.asarray(p["triangles"], dtype=np.int64)
        Vs.append(V)
        Ts.append(T + off)
        off += len(V)
    write_binary_stl(Path(path), np.vstack(Vs), np.vstack(Ts))


def bed_from_env(env: dict[str, str] | None = None) -> tuple[float, float, float]:
    """PROTO_BED_MM="220x220x250" → tuple; silently falls back to the default."""
    import os

    raw = (env or os.environ).get("PROTO_BED_MM", "")
    try:
        parts = [float(p) for p in raw.lower().replace(",", "x").split("x")]
        if len(parts) == 3 and all(p > 0 for p in parts):
            return (parts[0], parts[1], parts[2])
    except ValueError:
        pass
    return DEFAULT_BED_MM
