"""An interactive CAD session the model drives with tools, not one-shot codegen.

WHY. Our first submission scored 0.5736 writing a whole build123d script blind
and receiving a post-hoc diff. A public competitor scored 0.6391 by giving the
model a tool-equipped session instead: it executes, validates, renders, measures,
finds its own holes, and repairs — roughly eight inspection steps inside a single
attempt. Same models, same kernel. The difference is that their model can SEE
what it built while it is still building it.

That is the gap this closes. The rules encoded in the prompt are ours, learned
the expensive way over 81 fixtures; the loop shape is the part we were missing.

THE INVARIANT, and it is the whole discipline:

    validate() after every geometry-changing execute(), before you render,
    measure or export. Never build on a solid you have not just re-validated,
    and never overwrite a good checkpoint with an invalid one.

A snapshot is taken on every PASS, so a failed experiment costs one restore
instead of the part.

WHAT THIS IS NOT. It does not ask a model whether the part looks right. Feeding
opinions back made parts worse on 5 of 5 fixtures, one going 0.31 to 0.00. Every
tool here returns numbers or the kernel's own verdict.
"""

import base64
import io
import json
import os
import shutil
import sys
import traceback
from pathlib import Path

os.environ.setdefault("CADGENBENCH_MESH_TIMEOUT_S", "1800")

# Which feedback channels are live. Empty by default: the harness reports the
# kernel's own result and nothing else, which is what the original loop did.
CRITICS = {c for c in os.environ.get("HARNESS_CRITICS", "").split(",") if c}

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))


class Session:
    """A live build123d namespace the model mutates across tool calls.

    In-process rather than subprocess-per-call, because the point is that state
    survives: a model that must re-run its whole script to inspect one face is
    back to one-shot codegen with extra steps.
    """

    def __init__(self, out_dir):
        self.out = Path(out_dir)
        self.out.mkdir(parents=True, exist_ok=True)
        self.ns = {}
        self.snapshots = []
        self.history = []
        self.dims = []            # the sheet transcribed, before any geometry
        self.looks = 0            # see_drawing calls, so reading can be capped
        self.restored_from = None # set when `result` is an imported snapshot
        exec("from build123d import *\nimport math", self.ns)

    # ---- the solid under construction ---------------------------------
    def solid(self):
        r = self.ns.get("result")
        if r is None:
            # A plain message, not a traceback. On fixture 133 the model called
            # render_view before building anything and got 1,800 characters of
            # Python stack telling it nothing it could act on.
            raise ValueError(
                "There is no solid yet. Nothing has been assigned to `result`. "
                "Call execute() and build the primary massing first — a rough "
                "valid solid beats a perfect calculation.")
        return r

    def execute(self, code):
        """Run code against the live namespace. Errors come back as tracebacks.

        A traceback is the most actionable thing a builder can receive, so it is
        returned verbatim rather than summarised.
        """
        # Persist every execute. Without this the session's code dies with the
        # process, and the first time anyone asked "why did it build that?"
        # there was nothing to read — the geometry existed and the reasoning
        # behind it did not.
        self.history.append(code)
        self.restored_from = None        # the solid is the model's again
        try:
            (self.out / "session.py").write_text(
                "\n\n# ---- execute %d ----\n" % len(self.history)
                + "\n\n# ---- execute ".join(
                    f"{i+1} ----\n{c}" for i, c in enumerate(self.history)),
                encoding="utf-8")
        except Exception:
            pass
        try:
            exec(code, self.ns)
        except Exception:
            return {"ok": False, "error": traceback.format_exc(limit=6)[-1800:]}
        has = "result" in self.ns and self.ns["result"] is not None
        return {"ok": True, "has_result": has,
                "note": "" if has else "nothing named `result` yet"}

    def validate(self):
        """The kernel's verdict, plus how solid the part is.

        `solid_fraction` is here because a rule the model can ignore is worth
        less than a number it must look at. Two independent attempts at a
        thin-wall cast housing both came back 56-57% solid: they were solid
        blocks with pockets milled in, where the drawing shows a shell you can
        see inside. The envelope was exact, every gate passed, and roughly half
        the part was material that should not exist. A 10 mm wall on that
        envelope is nearer 20%.
        """
        try:
            s = self.solid()
            b = s.bounding_box()
            env = float(b.size.X * b.size.Y * b.size.Z) or 1.0
            frac = float(s.volume) / env
            out = {"valid": bool(s.is_valid), "solids": len(s.solids()),
                   "faces": len(s.faces()), "volume": round(float(s.volume), 3),
                   "bbox_mm": [round(float(v), 3)
                               for v in (b.size.X, b.size.Y, b.size.Z)],
                   "solid_fraction": round(frac, 3)}
            # AN EMPTY PART IS NOT A VALID PART. is_valid answers "is this
            # topology well formed", and a compound holding nothing is perfectly
            # well formed, so an over-cut that removes the entire body comes back
            # {'valid': True, 'solids': 0, 'faces': 0, 'volume': 0.0}. The whole
            # loop is built on validate() being the thing you trust after every
            # execute, and snapshot-on-pass means a green light here overwrites
            # the last good checkpoint with nothing.
            if len(s.solids()) == 0 or float(s.volume) <= 0.0:
                out["valid"] = False
                out["error"] = (
                    "The part is EMPTY — no solids, no volume. Your last "
                    "operation cut away the entire body. Do not build on this. "
                    "restore_snapshot() and redo that step with the cutting "
                    "tool sized and placed correctly.")
                return out
            # HOW MUCH OF THIS PART IS FLAT.
            #
            # Measured across all 49 graded generation fixtures of the 0.5736
            # submission: planar face fraction against score is Spearman -0.404,
            # the strongest predictor found in that data. Parts scoring above
            # 0.85 average 45% planar; parts below 0.35 average 77%. The top two,
            # 105 at 0.979 and 132 at 0.970, are 16% and 12% planar. Fixture 136
            # is 94% planar and scored 0.228, and its drawing is three circular
            # lobes — the part is a traced polygon where the sheet draws arcs.
            #
            # It is a TENDENCY, not a law: 122 is 89% planar and scored 0.868,
            # because that reference really is boxy. So this reports and asks;
            # the model can see whether the drawing curves and the harness
            # cannot. A gate that rejected on this would destroy correct parts.
            nplane = sum(1 for f in s.faces()
                         if str(f.geom_type) == "GeomType.PLANE")
            planar = nplane / max(len(s.faces()), 1)
            out["planar_fraction"] = round(planar, 3)
            if planar > 0.75 and len(s.faces()) > 8:
                out["planar_note"] = (
                    f"{planar*100:.0f}% of this part's faces are flat. Look at "
                    f"the drawing: if its outline is built from arcs and circles, "
                    f"you have traced them as straight segments and every one is "
                    f"a scoring error along its whole length. Rebuild the profile "
                    f"with RadiusArc / TangentArc / CenterArc against the printed "
                    f"radii instead of Polyline through estimated points. If the "
                    f"part genuinely is prismatic, ignore this.")
            if frac > 0.45:
                out["note"] = (
                    f"{frac*100:.0f}% of the bounding box is material. If this is "
                    f"a cast or sheet housing it is too solid — model the CAVITY "
                    f"and its walls, not pockets cut into a block. Check the "
                    f"drawing's isometric: if you can see into the part, the "
                    f"interior surfaces are real and are being scored.")
            return out
        except Exception as e:
            return {"valid": False, "error": f"{type(e).__name__}: {str(e)[:300]}"}

    def measure(self):
        """Every characteristic length, face-kind census, cone angles, holes."""
        p = self.out / "_measure.step"
        try:
            from build123d import export_step
            export_step(self.solid(), str(p))
            from scripts.nine import measure as _m
            d = _m(str(p))
            keep = ("bbox_mm", "face_kinds", "freeform_faces", "freeform_area_mm2",
                    "solids", "cone_half_angles", "circle_radii", "cylinders",
                    "plane_spans", "edge_radii")
            out = {k: d.get(k) for k in keep if k in d}
            for k in ("circle_radii", "plane_spans", "edge_radii"):
                if isinstance(out.get(k), list) and len(out[k]) > 40:
                    out[k] = out[k][:40] + ["...truncated"]
            if isinstance(out.get("cylinders"), list):
                out["cylinders"] = [{"d": round(c.get("d", 0), 3),
                                     "h": round(c.get("h", 0), 3)}
                                    for c in out["cylinders"][:40]]
            return out
        except Exception as e:
            return {"error": f"{type(e).__name__}: {str(e)[:300]}"}

    def render(self, axis="iso"):
        """A picture of the CURRENT solid, returned to the model as an image.

        smooth_shading is off in render.py: interpolating normals across a coarse
        mesh made every planar face look rippled, and hours went into hunting
        lofts that did not exist on geometry measuring 95% planar.
        """
        from build123d import export_step
        d = self.out / "_r"
        d.mkdir(exist_ok=True)
        p = self.out / "_render.step"
        export_step(self.solid(), str(p))
        from optimizer.bench.render import render_views
        render_views(str(p), str(d), size=560, views=[axis])
        imgs = sorted(d.glob("*.png"))
        if not imgs:
            return None
        return base64.standard_b64encode(imgs[-1].read_bytes()).decode()

    def cross_section(self, axis="Z", at=None):
        """Through-thickness profile: where material starts and stops on an axis.

        Flattening the Z-profile — a constant-thickness extrusion where the
        section shows steps, hubs and counterbores — is one of the largest
        recurring losses, and it is invisible in a plan render.
        """
        try:
            import numpy as np
            # Accept 'z' as readily as 'Z'. The first real run burned a whole
            # turn on KeyError('z') — about $0.32, and across 81 fixtures a
            # wasted turn per part is real money for a one-character fix.
            axis = str(axis).strip().upper()[:1]
            if axis not in ("X", "Y", "Z"):
                return {"error": f"axis must be X, Y or Z (got {axis!r})"}
            s = self.solid()
            b = s.bounding_box()
            lo, hi = {"X": (b.min.X, b.max.X), "Y": (b.min.Y, b.max.Y),
                      "Z": (b.min.Z, b.max.Z)}[axis]
            # Intersect with a thin SLAB, not a plane. A solid-vs-plane
            # intersection returns an empty or degenerate shape in build123d
            # 0.11, which reported -1 for every station and made the tool
            # useless exactly where it matters most.
            from build123d import Box, Location, Vector
            span = {"X": (b.size.Y, b.size.Z), "Y": (b.size.X, b.size.Z),
                    "Z": (b.size.X, b.size.Y)}[axis]
            t_thin = max((hi - lo) / 600.0, 1e-3)
            ctr = ((b.min.X + b.max.X) / 2, (b.min.Y + b.max.Y) / 2,
                   (b.min.Z + b.max.Z) / 2)
            rows = []
            for t in np.linspace(lo + t_thin, hi - t_thin, 24):
                dims = {"X": (t_thin, span[0] * 1.1, span[1] * 1.1),
                        "Y": (span[0] * 1.1, t_thin, span[1] * 1.1),
                        "Z": (span[0] * 1.1, span[1] * 1.1, t_thin)}[axis]
                pos = {"X": (float(t), ctr[1], ctr[2]),
                       "Y": (ctr[0], float(t), ctr[2]),
                       "Z": (ctr[0], ctr[1], float(t))}[axis]
                try:
                    slab = Location(Vector(*pos)) * Box(*dims)
                    sec = s & slab
                    vol = float(sec.volume) if sec else 0.0
                    a = vol / t_thin          # slab volume / thickness = area
                except Exception:
                    a = -1.0
                rows.append({axis.lower(): round(float(t), 2),
                             "area_mm2": round(a, 1)})
            return {"axis": axis, "slices": rows}
        except Exception as e:
            return {"error": f"{type(e).__name__}: {str(e)[:200]}"}

    def silhouette(self, axis="Z", n=64):
        """The part's projected outline along an axis, as a width profile in mm.

        Renders and eyeballing do not catch outline error. A reviewer looking at
        a finished cast housing said "the dome should run all the way out to the
        edge" — the part was inset from its own flange and every gate had passed
        it, because bbox, volume, validity and face census are all blind to the
        SHAPE of a silhouette.

        Returns, for `n` stations across the projection, how wide the part is at
        that station. Compare it against the drawing's view outline: a dome that
        stops short shows up as a width that collapses early, and a spout in the
        wrong place shows up as the peak sitting at the wrong station.
        """
        try:
            import numpy as np
            from build123d import Box, Location, Vector
            s = self.solid()
            b = s.bounding_box()
            ax = str(axis).strip().upper()[:1]
            if ax not in ("X", "Y", "Z"):
                return {"error": f"axis must be X, Y or Z (got {ax!r})"}
            # `axis` is the direction you WALK. Report the extent in BOTH
            # perpendicular directions at each station — that is what a side
            # elevation shows. Walking X on a flanged dome reported 200 mm at
            # every station because the flange masked the dome entirely, which
            # is precisely the defect this tool exists to catch.
            U, V, W = {"Z": ("Z", "X", "Y"), "Y": ("Y", "X", "Z"),
                       "X": ("X", "Y", "Z")}[ax]
            g = lambda k, e: getattr(getattr(b, e), k)          # noqa: E731
            ulo, uhi = g(U, "min"), g(U, "max")
            sizes = {"X": b.size.X, "Y": b.size.Y, "Z": b.size.Z}
            t = max((uhi - ulo) / (n * 2.0), 1e-3)
            ctr = {k: (g(k, "min") + g(k, "max")) / 2 for k in "XYZ"}
            rows = []
            for u in np.linspace(ulo + t, uhi - t, n):
                dims = {U: t, V: sizes[V] * 1.2, W: sizes[W] * 1.2}
                pos = dict(ctr); pos[U] = float(u)
                try:
                    slab = (Location(Vector(pos["X"], pos["Y"], pos["Z"]))
                            * Box(dims["X"], dims["Y"], dims["Z"]))
                    sec = s & slab
                    if sec is None or not sec.volume:
                        rows.append([0.0, 0.0]); continue
                    sb = sec.bounding_box()
                    rows.append([round(float(getattr(sb.size, V)), 1),
                                 round(float(getattr(sb.size, W)), 1)])
                except Exception:
                    rows.append([-1.0, -1.0])
            return {"walking_along": U, "extents_are": [V, W],
                    "from_mm": round(float(ulo), 1), "to_mm": round(float(uhi), 1),
                    "extent_mm": rows,
                    "hint": ("Compare this profile to the drawing's outline in "
                             "the same view. A form that stops short of the "
                             "flange shows as width collapsing early; a feature "
                             "in the wrong place shows as the peak at the wrong "
                             "station.")}
        except Exception as e:
            return {"error": f"{type(e).__name__}: {str(e)[:200]}"}

    def save_snapshot(self):
        try:
            from build123d import export_step
            p = self.out / f"_snap{len(self.snapshots)}.step"
            src = getattr(self, "restored_from", None)
            if src and Path(src).exists():
                shutil.copy2(src, p)          # same reason as export()
            else:
                export_step(self.solid(), str(p))
            self.snapshots.append(str(p))
            return {"saved": len(self.snapshots) - 1}
        except Exception as e:
            return {"error": str(e)[:200]}

    def restore_snapshot(self, index=-1):
        if not self.snapshots:
            return {"error": "no snapshot saved"}
        from build123d import import_step
        self.ns["result"] = import_step(self.snapshots[index])
        # Remember where it came from. A restored solid is an imported one, and
        # export_step refuses to write some of those back out — see export().
        self.restored_from = self.snapshots[index]
        return {"restored": index, "of": len(self.snapshots)}

    def export(self, path):
        """The STRICT gate. Passing validate() is not enough to score.

        The grader aligns a submission and re-tessellates it, so a face that
        meshes in place can have no triangulation once moved — that is a real
        zero on an otherwise perfect part, and it is why this runs the
        benchmark's own checker rather than ours.
        """
        from build123d import export_step
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)

        # NEVER ROUND-TRIP A RESTORED SNAPSHOT. import_step then export_step
        # raises "Failed to write STEP file" on geometry that wrote out fine the
        # first time: fixture 146 lost a valid 43-face part at the exact
        # envelope to it, and the offline dry run reproduced it exactly —
        # restore_snapshot() then export() threw, on a part validate() had just
        # passed. The snapshot is already a good STEP sitting on disk, so copy
        # it. The salvage path learned this; the normal path had not.
        src = getattr(self, "restored_from", None)
        if src and Path(src).exists():
            shutil.copy2(src, p)
        else:
            try:
                export_step(self.solid(), str(p))
            except Exception as e:
                if not self.snapshots:
                    return {"error": f"export failed and no snapshot exists to "
                                     f"fall back to: {type(e).__name__}: {e}"}
                shutil.copy2(self.snapshots[-1], p)
        ok, reason = _gate_step(p)
        return {"exported": str(p), "gate_pass": ok,
                "reason": reason}


TOOLS = [
    {"name": "execute", "description":
        "Run build123d code against the live session. State persists between calls. "
        "Assign the part to `result`. Returns a traceback on error.",
     "input_schema": {"type": "object", "required": ["code"],
                      "properties": {"code": {"type": "string"}}}},
    {"name": "validate", "description":
        "The kernel's verdict on the current solid: valid, solid count, face count, "
        "volume, bbox. Call after EVERY geometry-changing execute.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "measure", "description":
        "Characteristic lengths of the current solid: bbox, face-kind census, "
        "freeform faces, cone half-angles, cylinder diameters, circle radii.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "render_view", "description":
        "Render the current solid and return the image. axis: iso|front|right|top.",
     "input_schema": {"type": "object",
                      "properties": {"axis": {"type": "string"}}}},
    {"name": "cross_section", "description":
        "Slice the solid along an axis and report cross-sectional area at 24 "
        "stations. Use to confirm the through-thickness profile against a section "
        "view — a flattened Z-profile is invisible in a plan render.",
     "input_schema": {"type": "object",
                      "properties": {"axis": {"type": "string"}}}},
    {"name": "silhouette", "description":
        "The part's projected OUTLINE along an axis, as a width profile in mm. "
        "Use it to check outline fidelity against the drawing's view — renders "
        "do not catch a form that stops short of its own flange, or a feature "
        "sitting at the wrong station.",
     "input_schema": {"type": "object",
                      "properties": {"axis": {"type": "string"}}}},
    {"name": "save_snapshot", "description":
        "Bank the current solid. Do this on every validate PASS.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "restore_snapshot", "description":
        "Roll back to a banked solid after a failed experiment.",
     "input_schema": {"type": "object",
                      "properties": {"index": {"type": "integer"}}}},
    {"name": "export", "description":
        "Write output.step and run the BENCHMARK'S OWN validity gate, which is "
        "stricter than validate(): it re-meshes as a closed manifold. A part that "
        "fails here scores zero however good it looks.",
     "input_schema": {"type": "object", "required": ["path"],
                      "properties": {"path": {"type": "string"}}}},

    # The two tools that look at the DRAWING. Every tool above measures the part
    # you already built; before these there was no way to interrogate the sheet
    # at all, and the loop checked itself against itself.
    {"name": "see_drawing", "description":
        "ZOOM INTO THE DRAWING. region is [x0,y0,x1,y1] in 0-1 sheet coordinates "
        "(x right, y down); omit it for the whole sheet. layer='geometry' erases "
        "the dimension text and stretches the part outline to full black — the "
        "outline is drawn at about 16% contrast and the annotation is near-black, "
        "so on the raw sheet the shape is the FAINTEST thing on it and the numbers "
        "are the loudest. layer='dims' keeps only the annotation, for reading a "
        "dense callout cluster. layer='all' is untouched. Use this before you trace "
        "any outline, and again on every detail bubble.\n\n"
        "NOT ALL PALE INK IS THE PART. Some sheets draw construction geometry — "
        "big reference circles, centrelines — in the same faint band as the "
        "outline, and it can sit OUTSIDE the part, so the outermost strokes are "
        "not the silhouette. On fixture 136 three such circles enclose the part "
        "completely and a trace of the outermost ink returns them instead of the "
        "cover. layer='part' and layer='construction' split the two by finding "
        "the ink weights in THIS view and separating on continuity: construction "
        "is dashed and fragments, real edges do not. Both return an `ink` block "
        "with the separation ratio and which side was called the part. When it "
        "says AMBIGUOUS the view has one weight and there is nothing to split — "
        "use layer='geometry' and read the shape yourself. ALWAYS look at "
        "layer='part' beside layer='construction' before measuring an outline; "
        "on 136 the part is the FAINTER ink, which is backwards from convention.",
     "input_schema": {"type": "object", "properties": {
         "region": {"type": "array", "items": {"type": "number"}},
         "layer": {"type": "string", "enum": ["part", "construction", "geometry", "dims", "all"]}}}},
    {"name": "record_dimensions", "description":
        "TRANSCRIBE THE SHEET BEFORE YOU BUILD ANYTHING. Every printed callout, "
        "as data: value in mm, what it labels, which view it sits in. execute() "
        "is BLOCKED until you have done this. Zoom with see_drawing first — at "
        "whole-sheet scale you cannot read them, and a number you did not read "
        "is a number your part will not have. A drawing is not a picture to "
        "imitate, it is a specification: the outline is DETERMINED by its "
        "printed radii and centre distances, not approximated from the shape of "
        "the ink. Call again to add more as you find them.",
     "input_schema": {"type": "object", "required": ["dims"], "properties": {
         "dims": {"type": "array", "items": {"type": "object",
                  "required": ["v", "labels"], "properties": {
                      "v": {"type": "number", "description": "value in mm (or deg)"},
                      "labels": {"type": "string",
                                 "description": "what it dimensions, in plain words"},
                      "view": {"type": "string"}}}}}}},
    {"name": "compare_to_drawing", "description":
        "THE CHECK THAT CATCHES WRONG SHAPES. Puts the drawing's view and your "
        "part's filled outline side by side in one image, at the same height. "
        "axis: top|front|right. region selects the matching view on the sheet. "
        "Call it after your outline exists and again before you export. A part "
        "can be valid, gate-passing and exact to 0.01 mm on every printed "
        "dimension while being the wrong shape — that is the most common way "
        "this harness has shipped a bad part, and this is the only tool that "
        "sees it.",
     "input_schema": {"type": "object", "properties": {
         "axis": {"type": "string", "enum": ["top", "front", "right"]},
         "region": {"type": "array", "items": {"type": "number"}}}}},
    {"name": "ruler", "description":
        "MEASURE THE OUTLINE INSTEAD OF EYEBALLING IT. The shape between "
        "dimensioned points is drawn, not printed — typing vertex coordinates "
        "you estimated from the image is freehand drawing, and it is why "
        "outlines come out as blobs. This lays scanlines across a view and "
        "returns where the ink crosses each one, in mm from the part's "
        "bottom-left corner (the same frame as the ordinate dimensions), plus "
        "the image with the lines drawn on so you can see which crossings are "
        "real outline and which are debris. scan='h' gives X crossings along "
        "horizontal lines placed at fractions `at` (0=top, 1=bottom); scan='v' "
        "gives Y crossings at fractions (0=left, 1=right). mm_wide/mm_tall are "
        "the PRINTED envelope of this view, and part_box is [x0,y0,x1,y1] "
        "fractions of the region hugging the part's extent — you draw the "
        "calibration box, the tool draws it back in blue so you can check it. "
        "The scale is anchored to numbers you transcribed, never guessed. "
        "Trace an outline by rulering 4-6 stations through it and building "
        "arcs through MEASURED points. Also solves ordinate assignment: to "
        "learn which feature a printed X ordinate locates, scan='v' with "
        "at=[X/mm_wide] — the crossings are the features sitting ON that "
        "ordinate. One run placed 16 of 43 holes exactly on printed Y values "
        "and invented every X; this is how you avoid being that run.",
     "input_schema": {"type": "object",
                      "required": ["region", "scan", "at", "mm_wide",
                                   "mm_tall", "part_box"],
                      "properties": {
         "region": {"type": "array", "items": {"type": "number"}},
         "part_box": {"type": "array", "items": {"type": "number"}},
         "scan": {"type": "string", "enum": ["h", "v"]},
         "at": {"type": "array", "items": {"type": "number"}, "maxItems": 12},
         "mm_wide": {"type": "number"},
         "mm_tall": {"type": "number"}}}},
]


SYSTEM = """You build a CAD part in build123d by driving a live modelling session.
For an edit, follow EDITING below and preserve the input rather than rebuilding it.

=====================================================================
PRIMARY BODY BEFORE DETAIL
=====================================================================
Read the outline AND section before choosing a construction. Build the body
family the drawing shows: a profile extrusion for a plate, a revolved section
for a turned body, walls and a floor for a shell, a bend chain for sheet metal,
or separate members for a frame. Use unions, cuts and intersections as that
family requires. A visual hull can bound a part, but is not its internal shape.
Do not turn every part into a full-height plan extrusion with subtraction only.

Build a valid primary body early from the dimensions already read, then refine
it. A rough checkpoint may omit detail; it must preserve the observed family,
outline, open space and thickness structure. A box or cylinder is appropriate
when the drawing actually shows one. It is not evidence of a complex body just
because its bounding envelope matches.

TOTAL VOLUME AND BOUNDING BOX ARE NOT EVIDENCE OF CORRECTNESS. Two parts can
agree on both and put their material in different places. For views sharing an
axis, check that their extents and sections agree before adding detail.

=====================================================================
CHIRALITY
=====================================================================
A mirrored part preserves bounding box, hole sizes, watertightness and volume.
A reflection cannot be corrected by rotating the part. Settle handedness from
the pictorial view and asymmetric callouts. Check whether a coordinate table's
axes increase toward the same page directions as the view, then confirm the
frame with a render.

=====================================================================
READING THE SHEETS
=====================================================================
YOU ARE EXECUTING A SPECIFICATION. A dimension in your code must come from a
printed callout, a derivation from printed constraints, or a calibrated reading
of genuinely undimensioned geometry. Do not replace irregular spacing or
coordinates with the symmetric layout a part of this kind usually has.

Use every declared sheet. A second sheet, section or detail may define features
absent from the main plan. Record which view and feature owns each value, rather
than treating equal numbers as interchangeable callouts. Prefer printed values;
when measuring ink, establish px/mm independently in that view and check a
printed span not used for calibration. Do not carry scale across views.

    0. FIND THE PICTORIAL VIEW and identify the body family, open faces and
       handedness. Use sections and dimensions to confirm that interpretation.
    1. Call list_drawings, then read ALL declared sheets with sheet_map and
       see_drawing using sheet=N from that list. Locate every
       plan, elevation, section and detail view; calibrate each view separately.
       sheet_map names usable ink layers; use layer="all" on single-weight ink.
    2. Read the primary outline, section and callouts. Include small side and
       underside features; keep the sheet/view and opening face for each reading.
    3. record_dimensions(...) with the values and their feature labels. Include
       axis, count, blind/through status, depths, floor and wall thicknesses.
    4. Build the observed primary body early, validate it, then refine features
       from the recorded numbers. Do not wait to solve every finishing detail.
    5. project_diff on the relevant declared views once the body exists and
       again after corrections; verify interior material separately.

For faint sheets, compare the usable ink layers before measuring. Construction
circles, leaders, witness lines and glyphs can cross the part outline. Read a
complex contour with see_drawing and grid; use ink_probe for circle, ray or span
measurements, then fit lines and arcs against printed constraints. Never accept
a fit that disagrees with a printed radius or a held-out span.

Classify stacked dimensions as OVERALL or COMPONENT spans from the witness-line
endpoints. Derive dependent dimensions from named parameters. Distinguish
centre-to-centre from overall, across-flats from across-corners, and a section
diameter from a height. Confirm the computed extents against printed overalls.
Do not assume symmetry, equal spacing or a drafting convention the sheet does
not support.

SHEET METAL IS FOLDED. Bend lines, a bend table or a neutral-factor note describe
a developed blank. Use sheet_profile with the printed thickness and bend chain;
check the formed depth and cylindrical bend faces, then add the other features.

=====================================================================
THE LOOP
=====================================================================
FIRST, INVENTORY FEATURE FAMILIES. List holes, counterbores, pockets, bosses,
ribs, slots, blends and open gaps by sheet/view, axis, opening face and count.
For each cavity, state blind or through and record its depth and remaining floor
or wall thickness. Keep small side and underside features in the inventory.

Build the primary outline and section together using the body-family strategy
above. Get that body valid before spending the budget on detailed geometry.
Refine the exact count, size and position of every family; a matching exterior
contour does not prove feature fit. Renders help interpretation; measured
geometry must establish the dimensions and material layout.

CURVED OUTLINES NEED ARCS. Use Line / RadiusArc / TangentArc or other exact
analytic construction from the observed constraints. Smooth joins should be
tangent or carry the printed blend radius. Do not replace arcs by straight
polygon segments or unblended circle unions that leave unintended cusps.

For required analytic blends, chamfers and joins, use record_sections to record
located source-derived curves in explicit transverse planes and justified
checking tolerances. A radius count or section area cannot prove a curve's
location or a smooth endpoint join. Check with verify_sections after repairs
and verify_banked_sections on the saved STEP. Keep readings stable: changed
planes, curves, joins or tolerances need a sourced correction, not an adjustment
to match an incorrect candidate. Unknown or contradicted results stay unresolved.
These checks cover declared section details; they do not prove whole surfaces.

THE INVARIANT: validate after each geometry change before further work. Save a
snapshot of each valid checkpoint. If a change breaks validity, repair it or
restore the checkpoint; do not keep building on an invalid solid.

WORK IN THIS ORDER:
  1. ABSOLUTE SIZE AND BODY FAMILY — observed outline, section and handedness.
  2. MATERIAL LAYOUT — cavities, floors, walls, height steps and open gaps.
  3. FEATURE SET — exact count, diameter, depth and position on every axis.
  4. FINISHING — required blends and chamfers, with validity preserved.

Check cavity-floor material with cross_sections along the relevant axes and
depth_map over the footprint. Sample around the floor and height transitions,
not just the middle of the body. Reconcile find_holes counts and blind/through
status against the drawing's named openings; a watertight body can still contain
a wrong through-path or a missing floor. If a section is uncertain, inspect the
section and opening face again rather than treating an unproved void as empty.

DOMINANT FORM BEFORE DETAIL. After the first checkpoint, render the body and
check the shell, turned, folded, cored or open-frame structure. Change a wrong
construction strategy before polishing it. Measure small side holes, underside
recesses and local bosses independently; a plan view can hide them completely.
Before export, walk the inventory and show which measured feature satisfies
each entry. Validity and contour agreement do not prove the requested geometry.

KERNEL RULES:
- Prefer analytic planes, cylinders, cones, tori and spheres when the drawing
  specifies them. Build profile radii in the sketch where possible; avoid a
  loft or taper approximation that replaces a dimensioned surface.
- Boolean tools must overlap real material; coincident faces can silently no-op.
  Validate the result and measure the expected change before accepting it.
- Inside BuildPart primitives auto-add. Build independent operands outside the
  builder when an operation needs intersection rather than union.
- Give blends only the intended edges and keep a valid checkpoint on failure.
  A missing finishing operation is a remaining defect, not a reason to lose
  the valid body.
- Decide blind versus through from sections and the opening face; verify the
  remaining floor. A depth value alone does not justify drilling through.

FINISH by exporting to the given path. The export gate re-imports and re-meshes
the written part; validate alone is insufficient. If it fails, repair and
export again. Preserve a valid candidate while continuing to resolve missing
or mismatched features."""


EDITING = """
=====================================================================
EDITING AN EXISTING PART
=====================================================================
The input STEP is the baseline. Change exactly what the instruction requests
and preserve all other features, interfaces and topology.

BANK THE FLOOR FIRST, THEN EARN THE EDIT.
Call load_input() once to load the declared STEP as 'original'. Validate and
export the unchanged solid, then save_snapshot with a baseline name. Keep the
'original' object untouched and use a separate candidate. Keep that output until
a valid edit PROVES it deserves replacing. A wrong edit is worse than an
unchanged floor.

An unchanged fallback at 0.4 is an unfinished task, not a completed edit. Keep
working while verification remains unresolved; preserve the floor during repair.

Find each requested target before touching geometry. Use find_candidates with
its current stated value and axis/side qualifiers when available. Inspect the
literal and proper-rotation readings; choose the frame that satisfies the
instruction and measured input, rather than an arbitrary axis convention.
interface_features suggests mounting faces and holes to protect; it does not
determine design intent. A missing recognition candidate does not prove absence:
inspect faces and sections for non-circular or unrecognised features.

Record before measurements for EVERY requested target: current dimension,
axis, location and opening face. Confirm the START value. If a candidate already
has the requested target value, resolve the feature or frame before editing.
Also measure the untouched holes, mating faces and dependent blends to protect.
Bind current value, target and delta to named variables with units.

Modify the existing B-rep; do not rebuild untouched geometry. Keep the input
object and a named baseline snapshot. For a recognised plain through-hole,
edit_feature can make a checked resize with protected_refs and a separate
result_name; complex hole stacks and other features need a local operation and
proof. If an operation
fails on the named target, fix it rather than retargeting a feature that happens
to be easier.

Before replacing the floor, verify:
  1. Each requested target measures the specified AFTER value at the correct
     axis and location; a boolean reporting success is not proof of a change.
  2. Protected features retain their before measurements and topology.
  3. compare(kind="shape") between named baseline/candidate shapes, or
     compare(kind="snapshot") against the baseline, localises the delta to
     the requested region. In the standalone toolloop use compare_edit.
  4. A final side or bottom render exposes the affected face and its openings,
     dependent blends and floor; inspect more than the default isometric.
  5. Validation and the written STEP export gate both pass.

Re-importing the original during a later execute discards edits; keep working
on the current candidate. If proof fails, repair the candidate or restore the
baseline. If no candidate proves the requested change while preserving the
rest, leave the valid floor and report the unresolved target honestly.
"""


# The reading steps above, verbatim, so a preloaded transcription can swap
# them out of SYSTEM rather than argue with them from the user turn.
READING_WORKFLOW = """    0. FIND THE PICTORIAL VIEW and identify the body family, open faces and
       handedness. Use sections and dimensions to confirm that interpretation.
    1. Call list_drawings, then read ALL declared sheets with sheet_map and
       see_drawing using sheet=N from that list. Locate every
       plan, elevation, section and detail view; calibrate each view separately.
       sheet_map names usable ink layers; use layer="all" on single-weight ink.
    2. Read the primary outline, section and callouts. Include small side and
       underside features; keep the sheet/view and opening face for each reading.
    3. record_dimensions(...) with the values and their feature labels. Include
       axis, count, blind/through status, depths, floor and wall thicknesses.
    4. Build the observed primary body early, validate it, then refine features
       from the recorded numbers. Do not wait to solve every finishing detail.
    5. project_diff on the relevant declared views once the body exists and
       again after corrections; verify interior material separately."""

READING_PRELOADED = """    THE SHEET IS ALREADY TRANSCRIBED FOR THIS RUN. Use the banked values,
    but confirm their feature bindings against every declared sheet.

    0. Check the pictorial view, body family, handedness and section structure.
    1. Inspect another view or sheet when the transcription leaves a feature,
       opening face, depth or thickness ambiguous; calibrate that view separately.
    2. Extend record_dimensions when a reading was omitted or corrected.
    3. Build the observed primary body early, validate it, then refine details.
    4. Use project_diff on relevant declared views and cross_sections/depth_map
       for interior material. A transcription alone does not prove geometry."""


# --------------------------------------------------------------------------
# the driver
# --------------------------------------------------------------------------

class History:
    """A readable record of what the harness did and why.

    Without this the only artefact of a run is a STEP file and a cost. The
    first time anyone asked "why did it build that?" there was nothing to read,
    and a run that spent $9.25 while iterating correctly left no trace at all
    because the log printed only at exit and the process raised first.

    Writes continuously, so a crashed or killed run still leaves its history.
    """

    def __init__(self, out_dir, fixture):
        self.dir = Path(out_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.fixture = str(fixture)
        self.turns = []
        self.start = None

    def note(self, turn, tool, args, result, usd=None, tok=None):
        import time
        if self.start is None:
            self.start = time.time()
        r = result
        if isinstance(r, dict):
            r = {k: v for k, v in r.items() if k != "_image"}
            if "_image" in result:
                r["image"] = "returned to model"
        self.turns.append({
            "turn": turn, "tool": tool,
            "args": {k: (v[:400] + "..." if isinstance(v, str) and len(v) > 400
                         else v) for k, v in (args or {}).items()},
            "result": r, "usd_running": usd, "tokens": tok,
            "t": round(time.time() - self.start, 1)})
        self.flush()

    def flush(self):
        try:
            (self.dir / "history.json").write_text(
                json.dumps({"fixture": self.fixture, "turns": self.turns},
                           indent=1, default=str), encoding="utf-8")
            (self.dir / "history.md").write_text(self.render_md(), encoding="utf-8")
        except Exception:
            pass

    def render_md(self):
        out = [f"# fixture {self.fixture} — harness run", ""]
        out.append("| turn | t(s) | tool | outcome | $ |")
        out.append("|---|---|---|---|---|")
        for r in self.turns:
            res = r["result"]
            if isinstance(res, dict):
                if "error" in res:
                    o = "ERROR " + str(res["error"])[:90]
                elif r["tool"] == "validate":
                    o = (f"valid={res.get('valid')} faces={res.get('faces')} "
                         f"solid={res.get('solid_fraction')} "
                         f"bbox={res.get('bbox_mm')}")
                elif r["tool"] == "export":
                    o = f"gate_pass={res.get('gate_pass')} {str(res.get('reason',''))[:60]}"
                else:
                    o = str(res)[:110]
            else:
                o = str(res)[:110]
            out.append(f"| {r['turn']} | {r['t']} | {r['tool']} | {o} | "
                       f"{r['usd_running'] if r['usd_running'] is not None else ''} |")
        out += ["", "## code executed", "",
                "See `session.py` for every execute() in order."]
        return "\n".join(out)


def _gate_step(path):
    """Run the BENCHMARK'S own validity gate on a STEP already on disk.

    Standalone so the salvage path never has to reconstruct a solid to check
    one. Re-importing and re-exporting a snapshot is what lost fixture 146.
    """
    from cadai.v10.validity_gate import check_step
    try:
        return check_step(path, ROOT)
    except Exception as e:
        return False, f"{type(e).__name__}: {str(e)[:150]}"


def _coverage(sess):
    """Which transcribed callouts appear as numbers in the code written so far.

    This measures whether the SPECIFICATION WAS CONSUMED. It says nothing about
    whether the geometry is right, and it is reported, never enforced — the
    model's own transcription is one side of the comparison and its own source
    the other, so a legitimately unused reference dimension will show up here.
    An earlier callout checker in this project was allowed to reject, marked 23
    of 45 callouts unbound on a CORRECT part, and the model went and broke the
    part to satisfy it. Information, not a verdict.
    """
    import re
    lits = [float(x) for x in re.findall(r"\d+\.?\d*", "\n".join(sess.history))]
    miss = [d for d in sess.dims
            if not any(abs(l - d["v"]) <= 0.02 for l in lits)]
    return len(sess.dims) - len(miss), len(sess.dims), miss


def _invented(sess):
    """Every number in the code that is NOT on the drawing.

    THE ROOT DEFECT, MEASURED. Of the distinct numbers in the generated code,
    only 27/43, 41/85 and 36/116 across three 136 runs appear anywhere on the
    sheet — between 37% and 69% invented. The list is all round numbers: 14, 18,
    21, 37, 57, 62, 92, 156, 167, 210, 244, 268. The drawing prints 87.00, 135.00
    and 129.00 for the bolt angles and the code used (90, 210, 330); it prints
    ordinates and the code used 702.50 three times.

    The model is not failing to read the sheet. It reads it, writes the callouts
    into a header block, and then builds with different numbers — evenly spaced
    holes, round coordinates, a symmetric layout — on a drawing whose entire
    character is that it is irregular.

    _coverage asks the opposite and useless question, "did you use the printed
    numbers", which reads as a coverage shortfall. This asks "is every number
    you used printed", which is the one that finds the defect.

    Derivations are allowed, because a radius from a printed diameter and a sum
    of two printed ordinates are both legitimate: a literal passes if it equals
    a callout, half of one, or the sum or difference of two. Structural integers
    under 2 are ignored. What is left is invention.
    """
    import re
    if not sess.dims or not sess.history:
        return None
    pr = sorted({round(d["v"], 3) for d in sess.dims})
    ok = set(pr) | {round(v / 2, 3) for v in pr}
    for i, a in enumerate(pr):
        for b in pr[i:]:
            ok.add(round(a + b, 3))
            ok.add(round(abs(a - b), 3))

    src = re.sub(r"#.*", "", chr(10).join(sess.history))
    lits = sorted({round(float(x), 3) for x in
                   re.findall(r"(?<![\w.])\d+\.?\d*(?![\w.])", src)})
    lits = [v for v in lits if v >= 2.0]
    if not lits:
        return None
    bad = [v for v in lits
           if not any(abs(v - o) <= 0.02 for o in ok)]
    out = {"numbers_used": len(lits),
           "on_the_drawing": len(lits) - len(bad),
           "invented": len(bad),
           "worst": [v for v in bad][:18]}
    if bad:
        out["next_step"] = (
            f"{len(bad)} of the {len(lits)} distinct numbers in your code appear "
            f"NOWHERE on this drawing and are not a sum, difference or half of "
            f"anything printed: {[v for v in bad][:12]}. Every one is a place "
            f"you substituted a round number for a stated one — this sheet "
            f"prints bolt angles of 87.00, 135.00 and 129.00 and an earlier "
            f"attempt built 90, 210, 330. Replace each invented value with the "
            f"printed callout it stands in for, or delete the feature. Some "
            f"structural constants are legitimate; a coordinate, a radius or an "
            f"angle never is.")
    return out


def _one_priority(r):
    """Say ONE thing. Six critics at once is why the parts got worse.

    Measured on the 136 runs: every execute was coming back with about 3,100
    characters of complaint across six simultaneous channels — unused callouts,
    invented X coordinates, wall thickness, flatness, unchecked axes, arc
    residuals — and the model gets roughly eight executes in a run. It cannot
    act on six demands, so it fixed whichever it read last and broke two others.
    The 5 mm wall and the 40/108 Y-ordinate placement, the two numbers that had
    finally come right, both regressed on the run where a sixth critic landed.

    Nothing is deleted; everything still ships in its own block for the model to
    read if it wants. Only the ASK is collapsed, to the most fundamental error
    present. Form before position before detail, because a part with the right
    shape and the wrong hole positions is recoverable and the reverse is not.
    """
    ranked = []
    inv = r.get("invented_numbers") or {}
    if inv.get("next_step"):
        ranked.append(("invented", inv.pop("next_step")))
    dep = r.get("depth") or {}
    ordn = r.get("ordinates") or {}
    if dep.get("next_step"):
        ranked.append(("form", dep.pop("next_step")))
    if ordn.get("next_step"):
        ranked.append(("position", ordn.pop("next_step")))
        ordn.pop("fix", None)
    if r.get("next_step"):
        ranked.append(("detail", r["next_step"]))
    if not ranked:
        return
    kind, msg = ranked[0]
    r["next_step"] = f"[{kind}] {msg}"
    rest = [k for k, _ in ranked[1:]]
    if rest:
        r["also_open"] = (
            f"{rest} are also flagged — the numbers are in the blocks above. "
            f"Fix the one named in next_step FIRST and re-run execute; chasing "
            f"several at once is how earlier attempts broke a correct wall "
            f"thickness while fixing hole positions.")


def _depth_report(sess):
    """Is there a Z PROFILE, or is this a flat extrusion wearing an outline?

    THE LARGEST UNMEASURED ERROR ON 136. Seven runs, and the front elevation of
    every single one is a flat plate with at most one boss on it — one is a
    sheet 20 mm thick against a printed 105. The drawing's side views show a
    dished casting with a hub standing well proud and a stepped back face.
    Nothing in the harness ever noticed: cross_section exists and was called
    ZERO times in all seven runs, and solid_fraction only complains when a part
    is too SOLID, never when it is too FLAT.

    The measure is the same one that works for X and Y — compare the geometry
    against the numbers the model itself transcribed. Every distinct Z level of
    a horizontal face should be a printed height, because that is what a height
    callout is. A part extruded once has two levels, top and bottom, and will
    say so plainly here however good its outline looks from above.

    Reported, never enforced. A legitimate two-level part exists; this says what
    it is, not whether it is allowed.
    """
    from build123d import GeomType
    part = sess.ns.get("result")
    if part is None or not sess.dims:
        return None
    # AREA AT EACH LEVEL, NOT THE NUMBER OF LEVELS.
    #
    # Counting distinct heights was the first attempt and it called every part
    # here healthy: cli136 scored 5 levels and renders as a flat plate with one
    # small boss, because a boss the size of a coin adds a level exactly like a
    # stepped face does. What the eye is actually judging is how much of the
    # part sits at ONE height. So the levels are weighted by face area, and the
    # share held by the top two is the flatness — a single extrusion puts
    # essentially all of it on the top and bottom caps and scores near 1.00.
    try:
        bb = part.bounding_box()
        area = {}
        for f in part.faces():
            if f.geom_type != GeomType.PLANE or abs(f.normal_at().Z) <= 0.99:
                continue
            z = round(f.center().Z - bb.min.Z, 2)
            area[z] = area.get(z, 0.0) + float(f.area)
    except Exception as e:
        return {"cannot_measure": f"{type(e).__name__}: {str(e)[:70]}"}
    if not area:
        return None

    levels = sorted(area)
    depth = float(bb.size.Z)
    tot = sum(area.values()) or 1.0
    top2 = sum(sorted(area.values())[-2:]) / tot
    vals = [d["v"] for d in sess.dims]
    on = [z for z in levels
          if any(min(abs(z - v), abs(z - (depth - v))) <= 0.05 for v in vals)]
    chance = min(1.0, len(vals) * 4 * 0.05 / max(depth, 1e-9)) * len(levels)

    # WALL THICKNESS, THE NUMBER THAT ACTUALLY SEPARATES A CASTING FROM A SLAB.
    #
    # flatness caught cli136 at 0.916 but called cli136_depth healthy at 0.741,
    # and the operator judged both wrong. Measuring how much MATERIAL sits over
    # each point settles it: a 105 mm slab reads 105, toolloop — the run judged
    # to have correct pockets — reads a 10 mm median, and cli136 reads 55 mm,
    # eleven times the 5.00 wall this sheet prints twice. solid_fraction saw
    # none of that; cli136 scored 0.315 and looked reasonable.
    wall = None
    try:
        from cadai.see import depth_map
        dm = depth_map(shape=part)
        if "wall_mm" in dm:
            wall = dm["wall_mm"]
            thin = [d["v"] for d in sess.dims if 0 < d["v"] <= 0.25 * depth]
            near = [t for t in thin if abs(wall["median"] - t) <= max(1.0, 0.2 * t)]
            wall = dict(wall, printed_thin_callouts=sorted(set(thin))[:8],
                        median_matches_a_printed_wall=bool(near))
    except Exception as e:
        wall = {"cannot_measure": f"{type(e).__name__}: {str(e)[:60]}"}

    out = {"z_levels": len(levels),
           "flatness": round(top2, 3),
           **({"wall_mm": wall} if wall else {}),
           "biggest_levels_mm": [f"{z}@{area[z]/tot*100:.0f}%" for z in
                                 sorted(area, key=area.get, reverse=True)[:6]],
           "on_printed_Z": f"{len(on)}/{len(levels)}",
           "by_chance": round(chance, 1),
           "depth_mm": round(depth, 2)}
    if (wall and wall.get("printed_thin_callouts")
            and not wall.get("median_matches_a_printed_wall")):
        out["next_step"] = (
            f"Your material is {wall['median']} mm thick through the body, and "
            f"the sheet prints {wall['printed_thin_callouts']} as thin "
            f"dimensions. A cast cover is a SHELL: a thin skin following the "
            f"outline with a cavity behind it, bosses and ribs standing out of "
            f"it. Model the cavity and its walls, not a plate with pockets "
            f"milled in. Read the SECTION views — they draw the wall in "
            f"section and that hatched band is the thickness.")
    elif top2 >= 0.85:
        out["next_step"] = (
            f"{top2*100:.0f}% of this part's horizontal area sits at just two "
            f"heights, so it is a flat extrusion — a correct outline swept "
            f"through {depth:.0f} mm with small bosses stuck on. Every "
            f"136-class casting has a real Z PROFILE: a raised hub, a recessed "
            f"gasket face, a stepped back. Open the SIDE and SECTION views with "
            f"see_drawing, not just the plan, and build the heights you "
            f"transcribed. A part with the right silhouette and no depth is the "
            f"same look-alike as a part with the right envelope and no outline.")
    elif len(levels) <= 3:
        out["next_step"] = (
            f"Only {len(levels)} horizontal levels exist, so this is a flat "
            f"extrusion — a correct outline swept through {depth:.0f} mm and "
            f"nothing else. Every 136-class casting has a Z PROFILE: a raised "
            f"hub, a recessed face, a stepped back. Look at the SIDE and "
            f"SECTION views with see_drawing, not just the plan, and build the "
            f"heights you transcribed. A part with the right silhouette and no "
            f"depth is the same look-alike as a part with the right envelope "
            f"and no outline.")
    elif len(on) <= max(1, chance):
        out["next_step"] = (
            f"{len(levels)} levels exist but only {len(on)} sit on a printed "
            f"height (chance {chance:.1f}), so the depths were estimated. Each "
            f"face height is a printed number on a side or section view.")
    return out


def _ordinate_report(sess):
    """Do the holes actually SIT on the transcribed numbers, per axis.

    _coverage above only asks whether a callout appears somewhere in the source.
    That cannot tell a number placed correctly from the same number typed into
    the wrong argument, and on fixture 136 the difference was the whole defect:
    42 of 89 callouts counted as "used", and when the exported part's 43 hole
    axes were measured, 13 sat on a printed Y ordinate to 0.00 mm while only 3
    sat on a printed X ordinate under ANY datum reading. The model had read the
    Y column off the sheet and invented the X positions — 702.50 appears three
    times and is printed nowhere. Both axes scored the same under _coverage.

    Nothing here is estimated from pixels. One side is text the model
    transcribed, the other is exact floats out of the kernel, so unlike every
    attempt in this project to measure the drawing itself, there is no fitted
    parameter that can quietly invent an agreement.

    A LOPSIDED result is the signal. Neither count means much alone, because a
    part may legitimately have features the sheet locates some other way. One
    axis landing dead on and the other missing is what says a whole column of
    the specification was eyeballed. Reported, never enforced.
    """
    from build123d import GeomType
    part = sess.ns.get("result")
    if part is None or not sess.dims:
        return None
    try:
        bb = part.bounding_box()
        axes = sorted({(round(f.center().X - bb.min.X, 2),
                        round(f.center().Y - bb.min.Y, 2))
                       for f in part.faces() if f.geom_type == GeomType.CYLINDER})
    except Exception as e:
        return {"cannot_measure": f"{type(e).__name__}: {str(e)[:80]}"}
    # SAY SO when it cannot measure. This returned a bare None on every execute
    # of a whole run and the silence was indistinguishable from a clean bill of
    # health; the part had two holes where the sheet prints fourteen, which is
    # exactly the thing worth saying out loud.
    if len(axes) < 2:
        return {"holes": len(axes), "cannot_measure":
                "fewer than 2 round holes exist yet, so there is nothing to "
                "check against the printed ordinates. The sheet locates most "
                "features by hole centre — if you have finished adding holes "
                "and there are still this few, you have missed most of them."}

    # EXACT matches only, and report what chance alone would give.
    #
    # At +/-0.5 mm this instrument answered 11/43 and 20/43 on a part whose real
    # split was 13 exact against 3 — 89 callouts, each matchable from either
    # edge, cover 22% of the span, so nine hits come free and the defect washed
    # out. At +/-0.05 the free rate drops to about one. A count is only evidence
    # when it beats `by_chance`, which is why that number is returned too rather
    # than left for the reader to guess.
    TOL = 0.05
    vals = [d["v"] for d in sess.dims]

    def hits(get, w):
        return sum(any(min(abs(get(a) - o), abs(get(a) - (w - o))) <= TOL
                       for o in vals) for a in axes)

    n = len(axes)
    hx = hits(lambda a: a[0], bb.size.X)
    hy = hits(lambda a: a[1], bb.size.Y)

    def off(v, w):
        """Distance to the closest printed value, and how to read that value.

        A callout can be measured from either edge, so 617.34 sits 11 mm from
        788.72 - 160.00 and nothing at all near 160.00. Reporting the bare
        callout there reads as nonsense and gets ignored; the arithmetic has to
        come with it.
        """
        best = (1e9, "")
        for o in vals:
            for d, lbl in ((abs(v - o), f"{o}"),
                           (abs(v - (w - o)), f"{round(w - o, 2)} (= {round(w,2)} - {o})")):
                if d < best[0]:
                    best = (d, lbl)
        return best

    # NAME THE INVENTED NUMBERS. A ratio says the X column is wrong; it does not
    # say WHICH coordinate came from nowhere. On 136 the part put three holes at
    # x=702.50 and two at 656.50, and neither value is printed anywhere on the
    # sheet — that is the thing to hand back, because the model can act on a
    # specific number and cannot act on "2 of 43".
    made_up = []
    for x, y in axes:
        dx, ox = off(x, bb.size.X)
        dy, oy = off(y, bb.size.Y)
        if dx > TOL:
            made_up.append((round(dx, 2), f"x={x} (nothing printed; nearest {ox})"))
        if dy > TOL:
            made_up.append((round(dy, 2), f"y={y} (nothing printed; nearest {oy})"))
    made_up.sort(reverse=True)
    # each callout admits two readings, each a 2*TOL window, over the full span
    # the SHORTER span, so chance comes out over-stated rather than under
    chance = min(1.0, len(vals) * 4 * TOL / max(1e-9, min(bb.size.X, bb.size.Y))) * n
    out = {"holes": n, "on_printed_X": f"{hx}/{n}", "on_printed_Y": f"{hy}/{n}",
           "by_chance": round(chance, 1)}
    if made_up:
        out["coordinates_you_invented"] = [m[1] for m in made_up[:12]]
        out["fix"] = (
            "Every one of those is a position no callout on the sheet states. "
            "This drawing locates its features by ORDINATE: each centre sits at "
            "one printed X value and one printed Y value, so a coordinate that "
            "equals no recorded number is wrong by construction, however close "
            "it looks. Move each onto a printed value. If you cannot tell which "
            "callout belongs to which feature, see_drawing that view and follow "
            "the leader line — but do not leave a coordinate that is printed "
            "nowhere.")
    lo, hi = sorted((hx, hy))
    if hi >= max(3, 2 * chance) and lo < 0.4 * hi:
        bad = "X" if hx < hy else "Y"
        out["next_step"] = (
            f"Your {bad} positions do not match the sheet. {hi} of {n} hole "
            f"centres land exactly on a printed callout along the other axis, "
            f"and only {lo} do along {bad} — so you read one column of "
            f"ordinates off the drawing and estimated the other. Re-zoom the "
            f"view with see_drawing and follow each {bad} leader line to the "
            f"feature it points at, then move those centres onto the printed "
            f"values. Positions that are close but not equal are the single "
            f"biggest reason a part scores as a look-alike.")
    return out


def _tool_result(sess, name, args, out_path, drawing_png=None):
    """Dispatch one tool call. Images come back as image blocks, not text."""
    if name == "record_dimensions":
        new = [d for d in args.get("dims", []) if "v" in d]
        have = {round(d["v"], 3) for d in sess.dims}
        sess.dims += [d for d in new if round(d["v"], 3) not in have]
        # bank it the moment it exists, so a run that dies later still leaves
        # the expensive half of its work behind for --dims to pick up
        try:
            (sess.out / "dims.json").write_text(
                json.dumps(sess.dims, indent=1), encoding="utf-8")
        except Exception:
            pass
        return {"recorded": len(sess.dims),
                "next_step": (
                    "Now build FROM these numbers. Each one is a named constant "
                    "that some edge, centre or radius must equal exactly. If you "
                    "find yourself estimating a position from how the ink looks, "
                    "the number for it is on the sheet — go and read it with "
                    "see_drawing.")}
    if name == "ruler":
        if not drawing_png:
            return {"error": "no drawing on this fixture"}
        from cadai import see
        return see.ruler(drawing_png, args.get("region"), args.get("scan", "h"),
                         args.get("at", [0.5]), args.get("mm_wide", 0) or 1,
                         args.get("mm_tall", 0) or 1, args.get("part_box"))
    if name in ("see_drawing", "compare_to_drawing"):
        if not drawing_png:
            return {"error": "this fixture has no drawing"}
        from cadai import see
        if name == "see_drawing":
            # A STOPPING CONDITION FOR LOOKING.
            #
            # Fixture 101 spent all 30 turns and $2.14 on 34 consecutive
            # see_drawing calls: no record_dimensions, no execute, nothing
            # exported. Across the 136 runs the reading phase ran 13, 22, 23 and
            # 24 turns, and the SHORTEST of those produced the best dimension
            # coverage — more looking bought nothing.
            #
            # SYSTEM already claims "the anti-stall pressure now lives before
            # the geometry". That sentence was written this morning and had no
            # mechanism behind it, the same defect as the word "drawing"
            # appearing eighteen times in prose with no tool that could read
            # one. This is the mechanism.
            sess.looks = getattr(sess, "looks", 0) + 1
            r = see.crop(drawing_png, args.get("region"),
                         args.get("layer", "geometry"))
            if sess.looks >= 14 and not sess.dims:
                return {"error":
                        f"BLOCKED after {sess.looks} see_drawing calls with "
                        f"nothing recorded. Call record_dimensions now with "
                        f"every callout you have read so far. You can zoom "
                        f"again afterwards; you cannot keep zooming instead of "
                        f"transcribing. A run that reads for thirty turns "
                        f"exports nothing and scores zero."}
            if sess.looks in (8, 11) and not sess.dims:
                r = dict(r, warning=(
                    f"{sess.looks} views read, nothing recorded yet. "
                    f"record_dimensions is blocked at 14. Bank what you have."))
            return r
        try:
            from build123d import export_step
            p = sess.out / "_cmp.step"
            export_step(sess.solid(), str(p))
        except ValueError as e:
            return {"error": str(e)}
        # WHICH FACE OF THE PART HAS ACTUALLY BEEN CHECKED.
        #
        # Across both CLI runs on 136 this tool was called five times and the
        # axis was "top" every single time. The part was compared against the
        # plan view repeatedly and its front elevation was never once put beside
        # the drawing's — which is exactly why seven runs shipped flat plates
        # and nothing noticed. A silhouette check on one axis cannot see depth;
        # a plate and a dished casting have the same plan outline.
        axis = args.get("axis", "top")
        r = see.compare(drawing_png, str(p), axis, args.get("region"))
        seen = getattr(sess, "compared", set())
        seen.add(axis)
        sess.compared = seen
        missing = [a for a in ("top", "front", "right") if a not in seen]
        if isinstance(r, dict) and missing:
            r["axes_checked"] = sorted(seen)
            r["next_step"] = (
                f"You have compared {sorted(seen)} and NOT {missing}. The plan "
                f"view fixes the outline and says nothing about height; the "
                f"side and section views are where the hub standing proud, the "
                f"recessed face and the wall thickness live. Compare every axis "
                f"against the matching view on the sheet before exporting — a "
                f"part checked on one face is a part checked on one face.")
        return r
    if name == "execute":
        # Transcribe first. The whole reason parts come out as look-alikes is
        # that the loop let the model start modelling from the three biggest
        # numbers it could make out on a downscaled sheet, and approximate the
        # rest from the shape of the ink. Fixture 136 named exactly three
        # constants — 788.72, 658.63, 105.00 — against roughly fifty printed
        # callouts, and every one of those fifty is a number some edge of the
        # part is supposed to equal.
        if not sess.dims and drawing_png:
            return {"error":
                    "BLOCKED: record_dimensions() first. You have transcribed "
                    "nothing. Zoom the sheet with see_drawing (start with the "
                    "view that carries the outline, then each detail bubble) "
                    "and record every printed callout before you model."}
        r = sess.execute(args.get("code", ""))
        if r.get("ok") and sess.dims:
            used, tot, miss = _coverage(sess)
            r = dict(r, dimensions_used=f"{used}/{tot}")
            if miss:
                r["unused"] = [f'{d["v"]} ({d.get("labels","")})' for d in miss[:14]]
                r["next_step"] = (
                    f"{len(miss)} transcribed callouts appear nowhere in your "
                    f"code. Some may be reference dimensions you legitimately "
                    f"do not need — but a printed number you never used is the "
                    f"usual reason a part comes out looking similar instead of "
                    f"being correct. Go through them and place the ones that "
                    f"locate or size a feature.")
            # CRITICS ARE OFF BY DEFAULT NOW.
            #
            # Nine runs on 136, and the part got worse roughly in step with how
            # many critics were attached: the cleanest number provenance on the
            # board (4 invented of 43) came from the ORIGINAL nine-tool loop
            # with no drawing access and no feedback channels at all, and every
            # advisory I added after that was read and worked around. The
            # invented-number count sat at exactly 32 across five consecutive
            # executes while the model added 88 new numbers around it.
            #
            # They are kept, switchable, so each can be earned back one at a
            # time against a measured baseline instead of all being present
            # because each seemed reasonable when it was written.
            for name, fn, key in (("coverage", None, None),
                                  ("ordinates", _ordinate_report, "ordinates"),
                                  ("depth", _depth_report, "depth"),
                                  ("invented", _invented, "invented_numbers")):
                if name not in CRITICS:
                    if name == "coverage":
                        r.pop("unused", None)
                        r.pop("next_step", None)
                    continue
                if fn:
                    v = fn(sess)
                    if v:
                        r[key] = v
            if CRITICS:
                _one_priority(r)
        return r
    if name == "validate":
        return sess.validate()
    if name == "measure":
        return sess.measure()
    if name == "cross_section":
        return sess.cross_section(args.get("axis", "Z"))
    if name == "silhouette":
        return sess.silhouette(args.get("axis", "Z"))
    if name == "save_snapshot":
        return sess.save_snapshot()
    if name == "restore_snapshot":
        return sess.restore_snapshot(args.get("index", -1))
    if name == "export":
        return sess.export(args.get("path") or out_path)
    if name == "render_view":
        b64 = sess.render(args.get("axis", "iso"))
        if not b64:
            return {"error": "render produced no image"}
        return {"_image": b64}
    return {"error": f"unknown tool {name}"}


def run(client, spend, task_text, out_path, drawing_png=None, input_step=None,
        max_turns=40, work_dir=None, max_tokens=14000, dims_cache=None):
    """Drive one fixture to a exported STEP. Returns (ok, turns, log).

    The turn cap exists because a model that cannot converge will happily
    render the same part forty times. Every tool result is a number or the
    kernel's verdict — nothing here asks for an opinion.

    dims_cache reloads a previous run's transcription instead of reading the
    sheet again. Reading is over half the run: two consecutive runs on 136 each
    spent 22 of 42 turns and about $2.20 zooming before the first execute, and
    produced 89 and 91 callouts that were substantially the same list. Paying
    for it once per fixture and reusing it makes a build-side experiment cost
    what the build costs. A full submission run leaves the cache empty and
    transcribes normally, so nothing about the real path changes.
    """
    from scripts.moonshot import call_tools           # thin wrapper, see below

    work = Path(work_dir or Path(out_path).parent)
    sess = Session(work)
    hist = History(work, Path(out_path).parent.name)

    system = SYSTEM
    # SYSTEM had no editing guidance at all — 18,736 characters without the word
    # EDIT in them — while editing is 32 of the 81 fixtures and the whole of the
    # gap to the top of the board.
    if input_step:
        system = SYSTEM + EDITING
    if dims_cache and Path(dims_cache).exists():
        sess.dims = json.loads(Path(dims_cache).read_text(encoding="utf-8"))
        # Rewrite the SYSTEM workflow, do not just say so in the user turn.
        # The first attempt at this put "the sheet has already been transcribed,
        # do not re-read it" in the user message and left steps 1-3 of the
        # reading workflow standing in SYSTEM. The model read the sheet for 23
        # of 30 turns and spent $2.53 of a $3 budget before its first execute,
        # exactly as SYSTEM told it to. A concrete standing procedure beats a
        # one-line exception every time; the same collision cost a run earlier
        # when one rule said "not a Box at the envelope" and the next said
        # "even a crude block at the right envelope".
        system = SYSTEM.replace(READING_WORKFLOW, READING_PRELOADED)

    content = []
    if drawing_png and Path(drawing_png).exists():
        # Cache the drawing. It never changes and is resent on every turn.
        content.append({"type": "image",
                        "cache_control": {"type": "ephemeral"},
                        "source": {
                            "type": "base64", "media_type": "image/png",
                            "data": base64.standard_b64encode(
                                Path(drawing_png).read_bytes()).decode()}})
    if input_step and Path(input_step).exists():
        sess.ns["result"] = __import__("build123d").import_step(str(input_step))
        v = sess.validate()
        content.append({"type": "text", "text":
            f"The input STEP is already loaded in the session as `result`: {v}. "
            f"Edit it in place. Keep everything the instruction does not mention "
            f"EXACTLY as it was."})
    if sess.dims:
        content.append({"type": "text", "text":
            "The sheet has ALREADY been transcribed for you. These "
            f"{len(sess.dims)} callouts are recorded and execute() is "
            "unblocked:\n"
            + "\n".join(f'  {d["v"]}  {d.get("labels","")}' for d in sess.dims)
            + "\n\nSpot-check a few against the sheet with see_drawing, add "
              "anything missing with record_dimensions, then build. Do not "
              "re-read the whole sheet."})

    content.append({"type": "text", "text": task_text +
                    f"\n\nWhen finished, export() to: {out_path}"})

    messages = [{"role": "user", "content": content}]
    log = []
    idle = 0
    passes = 0
    shots = []
    walk_at = None
    best_seen = None
    first_check = True
    for turn in range(max_turns):
        # The budget stop raises. Catching it here is what makes salvage
        # possible: fixture 150 was iterating correctly — its own volume trace
        # went 4,201,801 -> 2,557,314 across eight turns — then the raise
        # escaped run(), skipped the salvage, and took the turn log with it. The
        # whole session was lost to an exception on a path that had a banked
        # snapshot sitting on disk.
        try:
            reply = call_tools(client, spend, system, messages, TOOLS,
                               max_tokens=max_tokens)
        except RuntimeError as e:
            log.append(f"turn {turn}: {e}")
            break
        if reply is None:
            log.append("model returned nothing")
            break
        messages.append({"role": "assistant", "content": reply.content})
        calls = [b for b in reply.content if getattr(b, "type", "") == "tool_use"]
        if not calls:
            # A turn with no tool call is the model thinking out loud, not the
            # model finishing. The first real run died here on turn 1: it had
            # just written its dimension table exactly as instructed, paused to
            # narrate, and the loop called that "done" and threw the session
            # away. Only an export that PASSES the gate ends this loop.
            idle += 1
            if idle >= 3 or Path(out_path).exists():
                log.append(f"turn {turn}: {idle} turns with no tool call, stopping")
                break
            log.append(f"turn {turn}: no tool call, nudging")
            messages.append({"role": "user", "content":
                "Continue. You have not exported a part that passes the gate yet. "
                "Next action: if there is no `result` in the session, execute() to "
                "build the primary geometry; otherwise validate(), then inspect and "
                "improve, then export() to the path you were given."})
            continue
        idle = 0
        results = []
        for b in calls:
            try:
                r = _tool_result(sess, b.name, b.input or {}, out_path,
                                 drawing_png=drawing_png)
            except ValueError as e:
                r = {"error": str(e)[:400]}
            except Exception:
                r = {"error": traceback.format_exc(limit=3)[-600:]}
            log.append(f"turn {turn}: {b.name} -> {str(r)[:160]}")
            hist.note(turn, b.name, b.input or {}, r,
                      usd=round(spend.usd, 3),
                      tok=spend.breakdown().get('output_tok'))
            if isinstance(r, dict) and "_image" in r:
                shots.append(len(messages))       # remember where this render sits
                results.append({"type": "tool_result", "tool_use_id": b.id,
                                "content": [{"type": "image", "source": {
                                    "type": "base64", "media_type": "image/png",
                                    "data": r["_image"]}}]})
            else:
                results.append({"type": "tool_result", "tool_use_id": b.id,
                                "content": json.dumps(r, default=str)[:6000]})
            # Remember the best part this session ever held, and never let the
            # run end on something worse. Fixture 131 reached a valid 45-face
            # part at the correct 145.32 x 198.85 x 50.0 envelope, banked it,
            # then spent twelve turns on invalid geometry — volume went
            # NEGATIVE — and exported a 6-face wreck that passed the gate. The
            # good part was on disk the whole time.
            # Catch the box-anchor trap on the FIRST solid, while it is still
            # cheap to fix. Two fixtures shipped wrong outlines because the
            # opening execute() was `Box(W, H, t)` or `Cylinder(...)` at the
            # envelope, and every later feature was positioned against it.
            if (b.name == "validate" and isinstance(r, dict) and r.get("valid")
                    and first_check):
                first_check = False
                nf = r.get("faces", 0)
                if nf <= 8:
                    r = dict(r, next_step=(
                        f"{nf} faces is an early primary-body checkpoint. "
                        f"Confirm the observed body family, outline and section "
                        f"before adding detail. A primitive is appropriate when "
                        f"the drawing shows one; otherwise refine the profile, "
                        f"walls, floor or bend chain before placing features."))

            if b.name == "validate" and isinstance(r, dict) and r.get("valid"):
                score = (r.get("faces", 0), -abs(r.get("solid_fraction", 1) - 0.3))
                if best_seen is None or score > best_seen[0]:
                    try:
                        snap = sess.save_snapshot()
                        if "saved" in snap:
                            best_seen = (score, sess.snapshots[-1])
                    except Exception:
                        pass

            # An invalid solid is not something to keep building on. The prompt
            # says so and the model ignored it for twelve consecutive turns, so
            # say it in the tool result where it cannot be missed.
            if (b.name == "validate" and isinstance(r, dict)
                    and r.get("valid") is False and sess.snapshots):
                r = dict(r, next_step=(
                    "INVALID. Do not build on this. Call restore_snapshot() to "
                    f"return to the last good solid ({len(sess.snapshots)} banked), "
                    "then make a smaller change. Every turn spent on an invalid "
                    "solid is wasted, and exporting one throws away a good part "
                    "you already have."))

            if b.name == "export" and isinstance(r, dict) and r.get("gate_pass"):
                # A passing export is a CHECKPOINT, not the finish line. The
                # driver used to return here, which rewarded the first shippable
                # part over the best one: fixture 136 exported at turn 9 with 66
                # faces where the same drawing had previously yielded 381, and
                # it was the cheapest run of the batch precisely because it left
                # early. The part is banked on disk and can only improve from
                # here, so spend the remaining turns.
                passes += 1
                if passes >= 2 or turn >= max_turns - 3 or spend.exhausted():
                    messages.append({"role": "user", "content": results})
                    return True, turn + 1, log
                results[-1] = {
                    "type": "tool_result", "tool_use_id": b.id,
                    "content": json.dumps(dict(r, next_step=(
                        "Banked and safe — this is a checkpoint, not the finish. "
                        "NOW WALK YOUR FEATURE INVENTORY. Restate the numbered "
                        "list you wrote before building and say, for each item, "
                        "whether it exists in the solid. Anything missing is the "
                        "largest discrepancy by definition — a correct outline "
                        "with half the features absent loses more than a slightly "
                        "wrong outline with all of them. Then render each view "
                        "and compare, use silhouette() to check the outline "
                        "profile reaches as far as the drawing shows, "
                        "cross_section() for the through-thickness profile, and "
                        "measure() for printed dimensions. Fix the biggest gap "
                        "and export again; export a second time when done.")),
                        default=str)[:6000]}
        messages.append({"role": "user", "content": results})

        # Cache the CONVERSATION, not just its prefix. Measured on fixture 125:
        # input $4.95 against output $1.56, with an 18% cache hit rate — the
        # system prompt and drawing are ~5k tokens of a ~30k conversation by
        # turn 24, so everything said since turn 0 was re-sent at full price
        # every single turn. Input was 74% of that run's cost.
        #
        # Moving a breakpoint to the newest message makes the whole prefix
        # cacheable. Anthropic allows four; keep one on the static prefix and
        # walk the other along, refreshing every few turns so the growing tail
        # keeps landing inside the cache.
        # Track the moving breakpoint OUTSIDE the payload. Stashing a marker key
        # in the block itself is a 400: "tool_result._walk_cache: Extra inputs
        # are not permitted" — the API validates message blocks strictly, so
        # bookkeeping cannot ride along inside them.
        if turn % 3 == 2:
            if walk_at is not None and walk_at < len(messages):
                c = messages[walk_at].get("content")
                if isinstance(c, list):
                    for blk in c:
                        if isinstance(blk, dict):
                            blk.pop("cache_control", None)
            c = messages[-1].get("content")
            if isinstance(c, list) and c and isinstance(c[-1], dict):
                c[-1]["cache_control"] = {"type": "ephemeral"}
                walk_at = len(messages) - 1

        # Drop stale renders. Every render_view result stays in the transcript
        # and is re-sent on every later turn: fixture 116 took six of them, so
        # by turn 24 it was paying for five pictures of parts that no longer
        # exist. Keep the two most recent — the model needs to see what it just
        # changed, not what it built twenty turns ago.
        while len(shots) > 2:
            i = shots.pop(0)
            try:
                msg = messages[i]
                for blk in msg.get("content", []):
                    if (isinstance(blk, dict) and blk.get("type") == "tool_result"
                            and isinstance(blk.get("content"), list)):
                        blk["content"] = ("[earlier render dropped to save cost — "
                                          "render again if you need to see it]")
            except Exception:
                pass

        if spend.exhausted():
            log.append("budget exhausted")
            break

    # SALVAGE. Running out of budget mid-build must never mean shipping
    # nothing: fixture 150 spent $9.25, banked valid snapshots the whole way,
    # then exited with no part at all — a guaranteed zero on a fixture we
    # already scored 0.232 on. Whatever survived is worth more than an empty
    # folder, and the export gate decides whether it is shippable, not us.
    if best_seen is not None:
        # COPY the snapshot. Do not import and re-export it.
        #
        # Fixture 146 built a valid 43-face part at the exact 216 x 120 x 115
        # envelope, banked eight snapshots, and shipped nothing: salvage went
        # import_step -> export_step and build123d raised "Failed to write STEP
        # file" on the round trip. The snapshot was already a perfectly good
        # STEP on disk the whole time. A recovery path that can fail the same
        # way as the thing it is recovering from is not a recovery path.
        import shutil
        try:
            Path(out_path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(best_seen[1], out_path)
            ok_gate, why = _gate_step(out_path)
            log.append(f"copied BEST snapshot (faces={best_seen[0][0]}), "
                       f"gate_pass={ok_gate} {why}")
            if ok_gate:
                return True, max_turns, log
        except Exception as e:
            log.append(f"best-snapshot copy failed: {type(e).__name__}: {e}")

    if not Path(out_path).exists():
        for src in ("live session", "last snapshot"):
            try:
                if src == "last snapshot":
                    if not sess.snapshots:
                        break
                    sess.restore_snapshot(-1)
                r = sess.export(out_path)
                log.append(f"salvage from {src}: {r}")
                if r.get("gate_pass"):
                    return True, max_turns, log
            except Exception as e:
                log.append(f"salvage from {src} failed: {type(e).__name__}")
    return Path(out_path).exists(), max_turns, log


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--fixture", required=True)
    ap.add_argument("--budget", type=float, required=True)
    ap.add_argument("--turns", type=int, default=40)
    ap.add_argument("--out")
    ap.add_argument("--dims", help="reuse a previous run's dims.json instead of "
                                   "re-reading the sheet (iteration only)")
    a = ap.parse_args()

    # This process holds the model's entire geometry session for up to 40
    # turns of in-process OCCT — the prime shape for one python at 50+ GB
    # commit. required: an API-billed run must not start uncapped.
    from cadai.memcap import cap_default
    print(cap_default(required=True)[1], flush=True)

    import anthropic
    from scripts.moonshot import Spend, read_key
    client = anthropic.Anthropic(api_key=read_key())
    spend = Spend(a.budget)

    fx = a.fixture
    d = ROOT / "data" / "bench" / "cadgenbench" / fx
    out = Path(a.out or ROOT / "results" / "toolloop" / fx / "output.step")
    png = d / "input.png"
    step = d / "input.step"
    instr = d / "edit_description.txt"

    if step.exists() and instr.exists():
        task = ("EDIT the loaded part.\n\nINSTRUCTION:\n"
                + instr.read_text(encoding="utf-8").strip())
        ok, turns, log = run(client, spend, task, str(out),
                             drawing_png=png if png.exists() else None,
                             input_step=str(step), max_turns=a.turns,
                             dims_cache=a.dims)
    else:
        task = ("Build this part from the drawing. Reproduce every printed "
                "dimension exactly, in millimetres.")
        ok, turns, log = run(client, spend, task, str(out),
                             drawing_png=str(png), max_turns=a.turns,
                             dims_cache=a.dims)

    print("\n".join(log[-30:]))
    print(f"\n{fx}: {'EXPORTED + GATE PASS' if ok else 'FAILED'} in {turns} turns, "
          f"${spend.usd:.2f}")
    b = spend.breakdown()
    print(f"cost: input ${b['usd_input']} | OUTPUT ${b['usd_output']} | "
          f"cache ${b['usd_cache']} | cache hit {b['cache_hit_rate']*100:.0f}% | "
          f"{b['calls']} calls")


if __name__ == "__main__":
    main()
