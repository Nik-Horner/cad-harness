"""Drawing operations on declared inputs; native ownership guards run before dispatch."""
from cadai.v11.common import *


class DrawingActionsMixin:
    def _call_drawing(self, name, args):
        png = self.png
        sheet = args.get("sheet", 1)
        if name in DRAWING_TOOLS:
            if isinstance(sheet, bool) or not isinstance(sheet, int) or not 1 <= sheet <= len(self.drawings):
                return {"error": "Choose a declared sheet from list_drawings()."}
            png = self.drawings[sheet - 1]
        if name == "part_recipe":
            return self._part_recipe(args)
        from cadai import see
        if name == "describe_hole":
            tmp = self.work / "_dh.step"
            try:
                self.bd._resolve_session().export_file(str(tmp), "step")
            except Exception as e:
                return {"error": f"no solid in the session yet "
                                 f"({type(e).__name__})"}
            if not tmp.exists():
                return {"error": "session wrote no STEP; load a solid first"}
            from build123d import import_step

            from cadai.build_tools import hole_profile
            return hole_profile(import_step(str(tmp)),
                                float(args["diameter"]),
                                float(args.get("tol", 0.05)))
        if name == "ink_probe":
            r = see.ink_probe(png, args.get("region"),
                                 args.get("mm_wide"), args.get("mm_tall"),
                                 args.get("part_box"), args.get("mode"),
                                 centre=args.get("centre"),
                                 n_rays=args.get("n_rays", 72),
                                 r_window=args.get("r_window"),
                                 scan=args.get("scan"),
                                 at_mm=args.get("at_mm"),
                                 expect=args.get("expect"))
            if isinstance(r, dict) and "error" not in r:
                self._ink_probed = True
                self._ink_probe = r
                if self._binds_plan_miss(args):
                    self._plan_bound = True
            return r
        if name == "project_diff":
            for label in ("region", "part_box"):
                box = args.get(label)
                if (not isinstance(box, (list, tuple)) or len(box) != 4
                        or any(isinstance(v, bool) or not isinstance(v, (int, float))
                               or not math.isfinite(v) or not 0 <= v <= 1 for v in box)
                        or box[0] >= box[2] or box[1] >= box[3]):
                    return {"error": f"{label} must be [x0,y0,x1,y1] fractions from 0 to 1 with positive width and height.",
                            "coordinate_frame": "region is relative to the sheet; part_box is relative to the cropped region.",
                            "action": "Read the view bounds again and provide normalized fractions, not pixel or mm coordinates."}
            # needs the live solid on disk, same round-trip as depth_map
            tmp = self.work / "_pd.step"
            try:
                self.bd._resolve_session().export_file(str(tmp), "step")
            except Exception as e:
                return {"error": f"no solid to project yet "
                                 f"({type(e).__name__})"}
            if not tmp.exists():
                return {"error": "session wrote no STEP; build a solid first"}
            r = see.project_diff(str(tmp), png, args.get("region"),
                                    args.get("axis", "top"),
                                    args.get("mm_wide"),
                                    args.get("mm_tall"),
                                    args.get("part_box"), include_filter_diagnostics=True)
            if isinstance(r, dict) and "error" not in r:
                self._project_diff = {
                    "coverage": r.get("coverage"),
                    "excess": r.get("excess"),
                    "outer_excess": r.get("outer_excess"),
                    "clusters_mm": r.get("clusters_mm"),
                    "annotation_filter": r.get("annotation_filter"),
                    "built_at": getattr(self, "_build_n", 0),
                    "axis": args.get("axis", "top"),
                    "region": args.get("region"),
                    "part_box": args.get("part_box"),
                    "sheet": sheet,
                }
                # A new mismatch on THIS solid invalidates earlier probes
                # (139: section spans banked _ink_probed before the plan
                # clover was ever measured, so INK FIRST never fired).
                if self._overlay_mismatch():
                    self._ink_asked = False
                    self._ink_probed = False
                    self._plan_bound = False
            return r
        if name == "defeature_faces":
            from cadai.v11.defeaturing import defeature_snippet
            try:
                return {"snippet": defeature_snippet(
                            var=args.get("var", "part"),
                            surface_type=args["surface_type"],
                            radius=args.get("radius"),
                            minor_radius=args.get("minor_radius"),
                            zmin=args.get("zmin"), zmax=args.get("zmax")),
                        "note": ("Run one native trial per execute. A no-op or partial "
                                 "removal is rejected without replacing the named shape. "
                                 "Check intended dimensions, material change and "
                                 "protected geometry before banking.")}
            except (KeyError, ValueError) as e:
                return {"error": f"bad selector: {e}"}
        if name == "sheet_profile":
            from cadai import build_tools as bt
            try:
                T = float(args["thickness"])
                W = float(args["width"])
                segs = args["segments"]
                snip = bt.sheet_snippet(T, segs, W,
                                        args.get("plane", "Plane.XZ"))
                nl = bt.neutral_length(T, segs)
                self._sheet_profile_called = True
                return {"snippet": snip,
                        "bend_allowances_mm": bt.bend_allowances(
                            T, segs, float(args.get("k_factor", 0.5))),
                        "neutral_length_mm": round(nl, 4),
                        "predicted_volume_mm3": round(T * W * nl, 2),
                        "note": ("Execute the snippet, then measure(): the "
                                 "volume must equal predicted_volume_mm3. If "
                                 "it does not, a segment is wrong — fix the "
                                 "chain, do not hand-edit the geometry.")}
            except (KeyError, ValueError, TypeError) as e:
                return {"error": f"bad chain: {e}"}
        if name == "worked_example":
            return {"error":
                    "No example corpus. For sheet metal call sheet_profile "
                    "with the printed thickness, k/neutral factor, and bend "
                    "chain from THIS sheet, then execute the snippet."}
        if name == "record_dimensions":
            return self._record_dimensions(args)
        # Only the drawing-reading tools need the PNG. depth_map measures the
        # SESSION, and edit fixtures have no drawing — the guard sat above all
        # three and killed depth_map on every editing fixture.
        if name in ("see_drawing", "grid", "find_circles", "sheet_map",
                    "project_diff", "ink_probe") and not png:
            return {"error": "this fixture has no drawing"}
        if name == "sheet_map":
            # DELIBERATELY OUTSIDE BOTH LOOKING GATES. It returns no image, so
            # it costs a fraction of what a crop costs, and its whole purpose is
            # to stop the sixteen pictures being spent on the wrong rectangles.
            # Counting it against the budget would price the map like the trip.
            return see.sheet_map(png, args.get("region"),
                                 int(args.get("tiles", 4)))
        if name == "see_drawing":
            r = see.crop(png, args.get("region"), args.get("layer", "geometry"))
            if isinstance(r, dict) and r.get("_image") and not r.get("error"):
                self._read_sheets.add(sheet)
            return r
        if name == "grid":
            return see.grid(png, args.get("region"), args.get("mm_wide"),
                            args.get("mm_tall"), args.get("part_box"),
                            args.get("step_mm", 50), args.get("layer", "part"))
        if name == "find_circles":
            return see.find_circles(png, args.get("region"),
                                    args.get("mm_wide"), args.get("mm_tall"),
                                    args.get("part_box"),
                                    args.get("min_dia_mm", 1.0),
                                    args.get("max_dia_mm", 400.0))
        if name == "depth_map":
            # HIS SESSION EXPOSES NO SHAPE ATTRIBUTE, ONLY export_file.
            #
            # Reaching for session.current_shape returned None even with a live
            # solid, so this reported "no solid yet" while execute and validate
            # were both happy — the last seam between the two halves. Round-trip
            # through a temp STEP instead: the session writes it, we read it.
            tmp = self.work / "_dm.step"
            try:
                self.bd._resolve_session().export_file(str(tmp), "step")
            except Exception as e:
                return {"error": f"nothing to measure yet ({type(e).__name__})"}
            if not tmp.exists():
                return {"error": "session wrote no STEP; build a solid first"}
            result = see.depth_map(str(tmp))
            if isinstance(result, dict) and not result.get("error"):
                result = dict(result, measurement_limits="Projected tessellated top-minus-bottom envelope, including legacy wall_mm statistics; not material interval thickness. Internal voids and undercuts can be hidden. Verify source-derived located sections or material spans on the banked STEP.")
            return result
        return {"error": f"unrouted tool {name}"}
