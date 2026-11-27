"""Winning hand-built constructions, callable as functions.

The corpus transfer ladder, with measured results at each rung: distilled
prompt RULES recovered one fixture of six; served EXAMPLES require the model
to re-implement the technique; a TOOL hands back working geometry. This module
is the third rung â€” the machinery out of the winning scripts, executable.

First entry: the sheet-metal fold walker from fixture 108's hand-built script
(beat the leaderboard #1 by +0.381). It develops an entire bend chain into one
closed cross-section, so every face of the extruded strip is a PLANE or a
CYLINDER â€” no lofts, no tapers, and every printed inside radius lands on the
correct surface.
"""
import math


def sheet_section(thickness, segments):
    """Walk a bend chain; return the closed section as lines and arcs.

    Local 2D frame: u along travel, w along the sheet normal. p tracks the
    BOTTOM (w=0) surface; the top surface rides at +thickness along the local
    normal. An "up" bend curls toward +w: its centre sits at p+(T+R)*n so the
    printed INSIDE radius R lands on the top face. "down" mirrors that.
    Faithful port of results/runs/108/v2/cand.py section().

    segments: [{"flat": mm} | {"bend": "up"/"down", "angle_deg": a, "radius": r}]
    returns {"bottom": [...], "top": [...], "start_cap": (p0, p1),
             "end_cap": (p0, p1)} where each edge is ("l", p0, p1) or
             ("a", centre, radius, start_angle_deg, arc_size_deg).
    """
    T = float(thickness)
    bot, top = [], []
    u = w = phi = 0.0
    start = ((0.0, 0.0), (0.0, T))
    for s in segments:
        ez = (-math.sin(phi), math.cos(phi))
        ex = (math.cos(phi), math.sin(phi))
        if "flat" in s:
            L = float(s["flat"])
            if L <= 0:
                raise ValueError(f"flat length must be positive, got {L}")
            u2, w2 = u + L * ex[0], w + L * ex[1]
            bot.append(("l", (u, w), (u2, w2)))
            top.append(("l", (u + T * ez[0], w + T * ez[1]),
                        (u2 + T * ez[0], w2 + T * ez[1])))
            u, w = u2, w2
        elif "bend" in s:
            ang, R = float(s["angle_deg"]), float(s["radius"])
            if ang <= 0 or R < 0:
                raise ValueError(f"bad bend {s}")
            if s["bend"] == "up":
                C = (u + (T + R) * ez[0], w + (T + R) * ez[1])
                a0 = math.degrees(math.atan2(w - C[1], u - C[0]))
                bot.append(("a", C, T + R, a0, ang))
                top.append(("a", C, R, a0, ang))
                phi += math.radians(ang)
                e2 = (-math.sin(phi), math.cos(phi))
                u, w = C[0] - (T + R) * e2[0], C[1] - (T + R) * e2[1]
            else:
                C = (u - R * ez[0], w - R * ez[1])
                a0 = math.degrees(math.atan2(w - C[1], u - C[0]))
                bot.append(("a", C, R, a0, -ang))
                top.append(("a", C, R + T, a0, -ang))
                phi -= math.radians(ang)
                e2 = (-math.sin(phi), math.cos(phi))
                u, w = C[0] + R * e2[0], C[1] + R * e2[1]
        else:
            raise ValueError(f"segment needs 'flat' or 'bend': {s}")
    ez = (-math.sin(phi), math.cos(phi))
    end = ((u, w), (u + T * ez[0], w + T * ez[1]))
    return {"bottom": bot, "top": top, "start_cap": start, "end_cap": end}


def bend_allowances(thickness, segments, k_factor=0.5):
    """Neutral-axis arc length per bend: (R + k*T) * theta.

    Printed chained dimensions measure to bend lines; flat segment lengths in
    the chain are those dims minus HALF the allowance at each adjoining bend.
    108's k was SOLVED at 0.33 from flange-length feasibility (two lengths go
    negative at 0.5); solve yours the same way when the sheet gives you the
    constraint, and say which value you used.
    """
    out = []
    for s in segments:
        if "bend" in s:
            theta = math.radians(float(s["angle_deg"]))
            out.append(round((float(s["radius"]) + k_factor * float(thickness))
                             * theta, 4))
    return out


def neutral_length(thickness, segments):
    """Developed length along the mid-surface â€” for the volume cross-check."""
    tot = 0.0
    for s in segments:
        if "flat" in s:
            tot += float(s["flat"])
        else:
            tot += (float(s["radius"]) + float(thickness) / 2.0) \
                * math.radians(float(s["angle_deg"]))
    return tot


def hole_profile(part, diameter, tol=0.05):
    """Every face COUPLED to a hole wall, with the constraint that couples it.

    Winning-combination item 5, ported from the hand-built 214 script, which
    knew "the r2 top fillet has to MOVE with the wall: its major radius is
    (bore R + 2)". The harness resized that bore and left the fillet at the
    old radius — a 2.5mm ledge, and the whole 0.943 -> 0.470 loss. This
    function makes the coupling VISIBLE: give it the bore diameter and it
    walks the faces adjacent to the wall and reports, for each torus, the
    rebuild rule for a resize.
    """
    r_wall = diameter / 2.0
    walls = []
    for f in part.faces():
        try:
            if f.geom_type.name == "CYLINDER" and abs(f.radius - r_wall) <= tol:
                walls.append(f)
        except Exception:
            pass
    if not walls:
        return {"error": f"no cylindrical wall at Ø{diameter}"}

    wall_edges = set()
    for w in walls:
        for e in w.edges():
            wall_edges.add(hash(e.wrapped))

    coupled = []
    seen = set()
    for f in part.faces():
        try:
            t = f.geom_type.name
        except Exception:
            continue
        if t == "CYLINDER":
            try:
                if abs(f.radius - r_wall) <= tol:
                    continue                    # the wall itself
            except Exception:
                pass
        shared = [e for e in f.edges() if hash(e.wrapped) in wall_edges]
        if not shared:
            continue
        k = hash(f.wrapped)
        if k in seen:
            continue
        seen.add(k)
        entry = {"type": t, "z": round(f.center().Z, 3)}
        if t == "TORUS":
            from OCP.BRepAdaptor import BRepAdaptor_Surface
            a = BRepAdaptor_Surface(f.wrapped)
            tor = a.Torus()
            Rmaj, rmin = tor.MajorRadius(), tor.MinorRadius()
            entry["Rmaj"] = round(Rmaj, 3)
            entry["rmin"] = round(rmin, 3)
            if abs(Rmaj - (r_wall + rmin)) < 0.1:
                entry["coupling"] = (f"convex mouth fillet: Rmaj = wall_R + "
                                     f"{rmin:g}. RESIZING THE WALL to R_new "
                                     f"requires rebuilding this torus at "
                                     f"Rmaj = R_new + {rmin:g}")
            elif abs(Rmaj - (r_wall - rmin)) < 0.1:
                entry["coupling"] = (f"concave root fillet: Rmaj = wall_R - "
                                     f"{rmin:g}. Resize requires Rmaj = "
                                     f"R_new - {rmin:g}")
        elif t == "CONE":
            entry["coupling"] = ("chamfer/countersink on this wall — a "
                                 "resize moves its edge circle with the wall")
        elif t == "PLANE":
            entry["coupling"] = "end face / ledge; check it stays flush"
        coupled.append(entry)

    return {"wall_diameter": diameter, "wall_faces": len(walls),
            "coupled_faces": coupled,
            "note": ("EVERY face listed here moves when the wall moves. An "
                     "edit that resizes the bore but leaves a coupled torus "
                     "at the old Rmaj ships a ledge the shape axis punishes "
                     "across the whole changed region.")}


def defeature_snippet(var="part", surface_type="TORUS", radius=None,
                      minor_radius=None, zmin=None, zmax=None):
    """Ready-to-run code that REMOVES faces properly, via OCCT defeaturing.

    Why this exists (winning-combination item 2): the leader scores 0.987 on
    fixture 218 ("remove the fillet") against our 0.400, and his log shows
    BRepAlgoAPI_Defeaturing — the algorithm that deletes the blend faces and
    EXTENDS THE NEIGHBOURS to heal the gap. Our runs instead patched over
    fillets with booleans, which leaves seam edges and near-tangent slivers
    on the exact surfaces the shape axis samples.

    The OCP potholes are pre-solved in the emitted code: check IsDone() (not
    HasErrors), append TopoDS faces to one TopTools_ListOfShape, and rewrap
    through Shape.cast. The snippet self-verifies: result must be one valid
    solid, and it prints the volume delta so the caller can assert it against
    an analytic prediction — removing a convex blend ADDS the corner ring
    back, removing a concave one subtracts; the sign is part of the check.

    Select faces by surface type plus optional radius (cylinder/sphere),
    minor_radius (torus), and a z window. `var` is the solid's variable name
    in the session.
    """
    conds = [f"_ft == '{surface_type}'"]
    if radius is not None:
        conds.append(f"abs(_f.radius - {float(radius)!r}) < 0.05")
    if minor_radius is not None:
        conds.append("abs(_f.wrapped and _minor(_f) - "
                     f"{float(minor_radius)!r}) < 0.05")
    if zmin is not None:
        conds.append(f"_f.center().Z >= {float(zmin)!r}")
    if zmax is not None:
        conds.append(f"_f.center().Z <= {float(zmax)!r}")
    cond = " and ".join(conds)

    return f'''
from OCP.BRepAlgoAPI import BRepAlgoAPI_Defeaturing
from OCP.TopTools import TopTools_ListOfShape
from OCP.TopAbs import TopAbs_ShapeEnum
from build123d import Solid, Compound

def _minor(f):
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import GeomAbs_SurfaceType
    a = BRepAdaptor_Surface(f.wrapped)
    return a.Torus().MinorRadius() \\
        if a.GetType() == GeomAbs_SurfaceType.GeomAbs_Torus else -1.0

_v0 = {var}.volume
_targets = []
for _f in {var}.faces():
    try:
        _ft = _f.geom_type.name
    except Exception:
        continue
    if {cond}:
        _targets.append(_f)
assert _targets, "defeature: no faces matched the selector"
_algo = BRepAlgoAPI_Defeaturing()
_algo.SetShape({var}.wrapped)
_lst = TopTools_ListOfShape()
for _f in _targets:
    _lst.Append(_f.wrapped)
_algo.AddFacesToRemove(_lst)
_algo.Build()
assert _algo.IsDone(), "defeature: OCCT could not extend the neighbour faces"
_raw = _algo.Shape()
_res = (Solid(_raw) if _raw.ShapeType() == TopAbs_ShapeEnum.TopAbs_SOLID
        else Compound(_raw))
_sols = _res.solids()
assert len(_sols) == 1, f"defeature left {{len(_sols)}} solids"
{var} = _sols[0]
_ok = {var}.is_valid
_ok = _ok() if callable(_ok) else _ok
assert _ok, "defeature: result invalid"
print(f"defeatured {{len(_targets)}} faces; volume {{_v0:.1f}} -> "
      f"{{{var}.volume:.1f}} (delta {{{var}.volume - _v0:+.1f}}) — check "
      f"the SIGN and size against your analytic prediction")
'''


def sheet_snippet(thickness, segments, width, plane="Plane.XZ"):
    """A ready-to-run build123d fragment for the folded strip.

    Every edge from the walker, in order, as Line/CenterArc inside one
    BuildLine â€” so the sketch is a single closed loop and the extrusion's
    faces are all planes and cylinders.
    """
    sec = sheet_section(thickness, segments)

    IND = " " * 12          # inside BuildPart > BuildSketch > BuildLine

    def emit(e):
        if e[0] == "l":
            return (f"{IND}Line(({e[1][0]:.12g}, {e[1][1]:.12g}), "
                    f"({e[2][0]:.12g}, {e[2][1]:.12g}))")
        return (f"{IND}CenterArc(center=({e[1][0]:.12g}, {e[1][1]:.12g}), "
                f"radius={e[2]:.12g}, start_angle={e[3]:.12g}, "
                f"arc_size={e[4]:.12g})")

    lines = []
    for e in sec["bottom"]:
        lines.append(emit(e))
    sc = sec["end_cap"]
    lines.append(f"{IND}Line(({sc[0][0]:.12g}, {sc[0][1]:.12g}), "
                 f"({sc[1][0]:.12g}, {sc[1][1]:.12g}))")
    for e in reversed(sec["top"]):
        if e[0] == "l":
            lines.append(f"{IND}Line(({e[2][0]:.12g}, {e[2][1]:.12g}), "
                         f"({e[1][0]:.12g}, {e[1][1]:.12g}))")
        else:
            lines.append(f"{IND}CenterArc(center=({e[1][0]:.12g}, "
                         f"{e[1][1]:.12g}), radius={e[2]:.12g}, "
                         f"start_angle={e[3] + e[4]:.12g}, arc_size={-e[4]:.12g})")
    st = sec["start_cap"]
    lines.append(f"{IND}Line(({st[1][0]:.12g}, {st[1][1]:.12g}), "
                 f"({st[0][0]:.12g}, {st[0][1]:.12g}))")

    body = "\n".join(lines)
    return (f"with BuildPart() as strip:\n"
            f"    with BuildSketch({plane}):\n"
            f"        with BuildLine():\n{body}\n"
            f"        make_face()\n"
            f"    extrude(amount={float(width):.12g})\n")
