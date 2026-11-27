"""v9 — clean fork of the 0.6581 v3 harness (harness_v7.py) plus bind-then-verify.

nik6-harness-c-v3 on the board IS this code: scripts/harness_v7.py, frozen
from commit 5991812. v7 is the filename; v3 is the submission. This file
starts as a copy of that freeze and adds ONLY the 139 bind-then-verify
loop, as checks not prompts:

  1. FOLD FIRST (gen, ask once) when banked labels are sheet metal
  2. INK FIRST (gen, ask once) before the next boolean once project_diff
     already disagrees — rays/spans, sd ~0.2 mm, TYP is a count.
     Early section probes do NOT count: a new mismatch resets the bind.
  3. PLAN BIND (gen, ask once at export) when project_diff on top misses a
     large ink cluster — require ink_probe rays on that plan cluster before
     the census waive. Section dims are depth; the plan outline is shape.
  4. project_diff on the once-only gen export census (not a lock)

No section_hatch. No SECTION FIRST. No hatch/midplane lock. Edit path is
byte-identical to v7. First write always lands; census blocks once.

Reverted from commit 5991812 ("CADGenBench harness C: rank 2 at 0.6581"),
which is the best score this project has recorded. The working tree had
drifted ~1000 uncommitted lines past it and none of that had ever been
measured against the board; this is the base to iterate from instead.

TWO CHANGES ONLY, both required to execute on this machine at all, neither
of them a behaviour change:

  1. PYTHONPATH export. The spawned MCP server does not inherit vendor/ on
     sys.path here, so build123d fails to import and the server comes up with
     ZERO tools — silently, reporting success. Two A/B runs produced no CAD
     calls at all before this was found.
  2. --strict-mcp-config in the runner. This machine has ambient MCP servers
     the Windows box that produced 0.6581 did not; without the flag the CLI
     loads those INSTEAD of ours and the run has no execute/export.

DELIBERATELY NOT CARRIED OVER: every instrument, gate and doctrine line added
after 5991812. Each goes back one at a time, measured on a small sample, and
stays only if it earns its place. That is the whole point of reverting.

One CAD server: build123d-mcp's 38 tools plus the four things it lacks.

a + b = c. Not two servers negotiating over an allowlist — one process, one
session, one tool namespace.

WHY NOT TWO SERVERS. That was tried and it cost a day. build123d-mcp's worker is
a subprocess and the Claude CLI's sandbox blocks the spawn, so all 38 tools
registered and every one of them failed on first call with "the worker did not
signal ready within 60s". Meanwhile granting a subset of our own tools left the
model looking at mcp__harness__execute in its list and being refused on every
call. A whole A/B cell ran thirteen minutes against a session where neither
toolset worked, and the only reason that was caught is that the model wrote an
essay about it instead of failing silently.

WHAT COMES FROM WHERE.

  from build123d-mcp (Apache 2.0, the #1 submission's server, v0.3.84):
      execute validate export measure render_view cross_sections
      compare locate_gate_defects design_audit repair_advice
      find_holes find_hole_patterns find_bosses find_bored_bosses
      find_countersinks import_cad_file save_snapshot restore_snapshot
      install_skill ... 38 in total

  ours, because he has none of them:
      see_drawing   the sheets are 16% contrast; raw, 25,759 of 251,157 ink
                    pixels survive the API's resize. Splitting the ink per view
                    and binarising before the resize takes that to 195,168. His
                    prompt bans TRACING, correctly — this reads dimensions, and
                    layer="part" drops construction geometry, which on 136 is
                    three circles that enclose the part and are not the part.
      grid          labelled mm lines drawn at known positions over one view.
      depth_map     material thickness over every point of the footprint. His
                    cross_sections gives a profile at chosen planes; this gives
                    the field, so "slab, not shell" is one number. On 136 it
                    read a 55 mm median wall against a printed 5.00 while
                    solid_fraction sat at 0.315 and looked fine.
      record_dimensions   the transcription, banked to dims.json.

His `compare` covers the edit proof, so our compare_edit is not re-exposed.

Environment:
    HARNESS_PNG    the drawing, when the fixture has one
    HARNESS_OUT    where the final STEP must land
    HARNESS_WORK   session directory
"""

import gc
import json
import os
import re
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# REQUIRED HERE, NOT A BEHAVIOUR CHANGE. The server is spawned as a bare
# subprocess and does not inherit vendor/ on sys.path, so build123d fails to
# import and the tool list comes back EMPTY while the process reports success.
import os as _os
_vendor = str(ROOT / "vendor")
_pp = _os.environ.get("PYTHONPATH", "")
if _vendor not in _pp.split(_os.pathsep):
    _os.environ["PYTHONPATH"] = _vendor + (_os.pathsep + _pp if _pp else "")
if _vendor not in sys.path:
    sys.path.insert(0, _vendor)
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))
# vendor/ FIRST so build123d_mcp resolves to our vendored 0.3.84 (Apache 2.0,
# NOTICE.md alongside), not whatever pip has. The harness must be one artifact.
sys.path.insert(0, str(ROOT / "vendor"))

# Must be set BEFORE build123d_mcp.server is imported, or it decides to use a
# worker subprocess at import time and the sandbox kills it.
os.environ.setdefault("BUILD123D_IN_PROCESS", "1")

from cadai.memcap import cap_default, process_commit_bytes

PROTOCOL = "2024-11-05"

CAP_BYTES = None   # set in main(); None = cap absent, watchdog off


def log(msg):
    print(f"[harness_c] {msg}", file=sys.stderr, flush=True)


def die_if_wedged(context):
    # Native OCCT can turn a refused allocation into any exception type, or
    # into none at all: the process survives pinned at the cap and every
    # later byte fails. Commit at the cap after a tool call IS that wedge.
    if not CAP_BYTES:
        return
    used = process_commit_bytes()
    if used > 0.95 * CAP_BYTES:
        log(f"{context}: commit {used >> 20} MB is at the cap "
            f"({CAP_BYTES >> 20} MB) — dying so Windows does not")
        os._exit(70)


OURS = {
    "see_drawing": {
        "description":
            "ZOOM AND CLEAN ONE VIEW OF THE DRAWING. These sheets draw the part "
            "at about 16% contrast while the callouts are near-black, so on the "
            "raw image the geometry is the faintest ink on the page and most of "
            "it does not survive the resize. This splits the ink for the region "
            "you name and binarises before resizing. layer='part' also removes "
            "CONSTRUCTION geometry — on one fixture three large circles enclose "
            "the part and are not part of it, so anything measuring the "
            "outermost ink measures those. Use it to READ dimensions and see "
            "which feature a leader points at, and to see the part's own curve "
            "chain with layer='outline'. layer='outline' deletes the leader and "
            "witness web — the straight runs that end at annotation — which is "
            "what layer='part' CANNOT do when the sheet draws the outline and "
            "its dimension lines at the same ink weight. Use it before "
            "reconstructing a complex outline, and confirm anything you measure "
            "against layer='geometry'.",
        "schema": {"type": "object", "properties": {
            "region": {"type": "array", "items": {"type": "number"},
                       "minItems": 4, "maxItems": 4,
                       "description": "[x0,y0,x1,y1] as 0-1 sheet fractions"},
            "layer": {"type": "string",
                      "enum": ["part", "construction", "geometry", "outline",
                               "dims", "all"]}}}},
    "sheet_map": {
        "description":
            "WHERE TO SPEND YOUR PICTURES, AT WHAT WIDTH, IN WHICH LAYER — and "
            "it costs no picture. CALL IT FIRST, BEFORE ANY see_drawing. It "
            "tiles the sheet (or a region you name) and returns TEXT ONLY: a "
            "small character map plus per-tile numbers, with the tiles ranked. "
            "Four things it measures. (1) SINGLE-WEIGHT: the share of pale ink "
            "that is not just the anti-alias halo of a black stroke. On some "
            "sheets that is ~0, which means layer='part' and "
            "layer='construction' CAN ONLY ERROR and layer='geometry' hands "
            "back the halo — every dimension number drawn as a hollow black "
            "outline in the same weight as a part edge. It names the layer to "
            "use. (2) max_span_px: the widest crop of that material that still "
            "delivers 95% of its strokes through the API's 1568 px cap, "
            "measured by shrinking it and counting. Crop wider and parallel "
            "strokes merge — that is how a 2 mm wall reads as one line and how "
            "three nested outlines read as a plain slot. (3) encloses: near "
            "zero means TEXT WITH NO GEOMETRY UNDER IT, an ordinate stack or a "
            "notes block whose features are in a different tile, so a crop "
            "there returns pure numbers. (4) callout density, to rank. LIMITS: "
            "the callout count is a RANKING, not a census — small corner arcs "
            "inflate it, so never conclude a region is bare because it reads "
            "low — and the title block is the densest text on any sheet, so it "
            "shows up high, marked 'T'. It does not read numbers and does not "
            "bind a callout to its feature. Use it, then crop the tiles it "
            "names, then re-run it ON one tile to go deeper.",
        "schema": {"type": "object", "properties": {
            "region": {"type": "array", "items": {"type": "number"},
                       "minItems": 4, "maxItems": 4,
                       "description": "[x0,y0,x1,y1] as 0-1 sheet fractions; "
                                      "omit for the whole sheet"},
            "tiles": {"type": "number",
                      "description": "grid per side, 1-6 (default 4)"}}}},
    "grid": {
        "description":
            "Labelled millimetre grid over ONE view, so a position is read "
            "rather than guessed. Blue verticals are X, orange horizontals Y, "
            "from the bottom-left of the green box you declare. Nothing is "
            "detected — the lines sit at known positions — so the only thing "
            "that can be wrong is the box, and mm_per_px tells you: if X and Y "
            "disagree by more than about 2%, it is.",
        "schema": {"type": "object",
                   "required": ["region", "mm_wide", "mm_tall", "part_box"],
                   "properties": {
                       "region": {"type": "array", "items": {"type": "number"}},
                       "mm_wide": {"type": "number"},
                       "mm_tall": {"type": "number"},
                       "part_box": {"type": "array",
                                    "items": {"type": "number"}},
                       "step_mm": {"type": "number"},
                       "layer": {"type": "string"}}}},
    "depth_map": {
        "description":
            "The part as a field of heights: top surface, underside, and how "
            "much MATERIAL sits over each point. cross_sections gives a profile "
            "where you slice; this gives the whole field, so a slab pretending "
            "to be a shell shows up as one number. wall_mm.median against the "
            "wall thickness printed on the sheet is the check — on one fixture "
            "it read 55 mm against a printed 5.00 while every other instrument "
            "looked healthy. Call it once the body exists, before export.",
        "schema": {"type": "object", "properties": {}}},
    "describe_hole": {
        "description":
            "EVERY FACE COUPLED TO A HOLE WALL, with the rebuild rule that "
            "couples it. Call this BEFORE resizing, moving or removing any "
            "bore: a mouth fillet's torus has Rmaj = wall_R + rmin, so "
            "resizing the wall REQUIRES rebuilding that torus at the new "
            "radius — one edit shipped the wall resized and the fillet at "
            "the old Rmaj, leaving a 2.5mm ledge that halved the fixture's "
            "score. Give the bore diameter; get the wall faces plus every "
            "adjacent torus/cone/plane with its coupling constraint spelled "
            "out. Operates on the live session solid.",
        "schema": {"type": "object", "required": ["diameter"],
                   "properties": {"diameter": {"type": "number"},
                                  "tol": {"type": "number"}}}},
    "ink_probe": {
        "description":
            "MEASURE THE INK ITSELF, in millimetres — the instrument behind "
            "our best hand-built score on the hardest fixture ('R 62.57, 31 "
            "clean rays, sd 0.05'). Two modes. rays: a fan from centre="
            "[x_mm,y_mm]; each ray reports where it first crosses a stroke "
            "(stroke-centred), plus mean/sd — a tight sd (~0.2mm) ACCEPTS a "
            "number-to-feature binding, a loose one REJECTS it; narrow with "
            "r_window=[rmin,rmax]. spans: ink intervals along one scanline "
            "(scan='h' at height at_mm, or 'v' at x=at_mm), with optional "
            "expect=[predicted crossings] returning each prediction's error "
            "sorted worst-first — run it after building to prove your "
            "features sit where the sheet draws them. Use this whenever a "
            "dimension could bind to two different features: reading the "
            "callouts right and binding them wrong is the single most "
            "common way a correct-looking part loses half its score. Same "
            "part_box contract as grid().",
        "schema": {"type": "object",
                   "required": ["region", "mm_wide", "mm_tall", "part_box",
                                "mode"],
                   "properties": {
                       "region": {"type": "array", "items": {"type": "number"}},
                       "mm_wide": {"type": "number"},
                       "mm_tall": {"type": "number"},
                       "part_box": {"type": "array",
                                    "items": {"type": "number"}},
                       "mode": {"type": "string", "enum": ["rays", "spans"]},
                       "centre": {"type": "array",
                                  "items": {"type": "number"}},
                       "n_rays": {"type": "number"},
                       "r_window": {"type": "array",
                                    "items": {"type": "number"}},
                       "scan": {"type": "string", "enum": ["h", "v"]},
                       "at_mm": {"type": "number"},
                       "expect": {"type": "array",
                                  "items": {"type": "number"}}}}},
    "project_diff": {
        "description":
            "PROJECT YOUR SOLID BACK INTO A SHEET VIEW and diff it against "
            "the drawn ink, in numbers. This catches the failure that "
            "survives correct dimension reading: features bound to the wrong "
            "place (one fixture read all 41 callouts correctly and still "
            "built its ribs where the flange belongs — this diff shows that "
            "as a mismatch cluster in mm, BEFORE export). Declare the view "
            "region, its axis (top/front/right), the view's mm span and a "
            "part_box exactly like grid(). Returns coverage (ink your shape "
            "explains — low means you MISSED features), excess (your edge "
            "with no ink behind it — high means you INVENTED features), the "
            "largest disagreement clusters in mm, and an overlay image. A "
            "printed number is not a feature until this overlay matches: "
            "invented clusters are bosses/tabs/fins the sheet does not "
            "draw; missed clusters are cuts you skipped. On top views the "
            "upper-band outline is included so blind pockets (recessed "
            "clovers, scallops above a shelf) are visible — a full-height "
            "fill hides them. Gen export asks once if you never compared "
            "the current solid; a LARGE missed plan cluster also asks for "
            "ink_probe rays on that cluster before the waive. LIMIT: scale "
            "is the declared mm_wide/mm_tall; check overalls on the chain.",
        "schema": {"type": "object",
                   "required": ["region", "axis", "mm_wide", "mm_tall",
                                "part_box"],
                   "properties": {
                       "region": {"type": "array", "items": {"type": "number"}},
                       "axis": {"type": "string",
                                "enum": ["top", "front", "right"]},
                       "mm_wide": {"type": "number"},
                       "mm_tall": {"type": "number"},
                       "part_box": {"type": "array",
                                    "items": {"type": "number"}}}}},
    "defeature_faces": {
        "description":
            "REMOVE FACES PROPERLY — fillets, chamfers, bosses' blends — via "
            "OCCT defeaturing, which deletes the selected faces and EXTENDS "
            "THE NEIGHBOURS to heal the gap. This is how 'remove the fillet' "
            "edits are done right: patching over a blend with booleans "
            "leaves seam edges and near-tangent slivers on exactly the "
            "surfaces the shape score samples (the leader scores 0.987 on "
            "that fixture class; boolean patching scored 0.400). Returns "
            "ready-to-run code for execute(): select faces by surface_type "
            "(TORUS/CYLINDER/CONE), optional radius or minor_radius, and an "
            "optional z window; 'var' is your solid's variable name. The "
            "code self-verifies (one valid solid) and prints the volume "
            "delta — CHECK ITS SIGN AND SIZE against your analytic "
            "prediction before exporting: removing a convex blend ADDS the "
            "corner ring back, a concave one subtracts.",
        "schema": {"type": "object", "required": ["surface_type"],
                   "properties": {
                       "var": {"type": "string", "description": "solid's variable name, default 'part'"},
                       "surface_type": {"type": "string",
                                        "enum": ["TORUS", "CYLINDER", "CONE",
                                                 "SPHERE", "BSPLINE"]},
                       "radius": {"type": "number"},
                       "minor_radius": {"type": "number"},
                       "zmin": {"type": "number"},
                       "zmax": {"type": "number"}}}},
    "sheet_profile": {
        "description":
            "DEVELOP A SHEET-METAL BEND CHAIN into ready-to-run build123d "
            "code. Give the sheet thickness and the chain as segments — "
            "{'flat': mm} runs and {'bend':'up'|'down','angle_deg':a,"
            "'radius':r} bends, in order along the strip — and this returns "
            "the closed cross-section as one BuildLine snippet plus the "
            "per-bend allowances and a predicted volume for your own check. "
            "Every face of the extruded strip comes out a PLANE or a "
            "CYLINDER, with each printed inside radius on the correct "
            "surface — no lofts, no tapers. Sequential booleans or lofts "
            "are how sheet-metal parts fail the 20-degree normal gate. "
            "Chained printed dims measure to bend lines: subtract HALF the "
            "reported allowance at each adjoining bend to get flat lengths; "
            "if a k_factor makes any flat negative, that k is wrong — use "
            "the printed neutral factor, or solve k so every flat is >= 0.",
        "schema": {"type": "object",
                   "required": ["thickness", "width", "segments"],
                   "properties": {
                       "thickness": {"type": "number"},
                       "width": {"type": "number"},
                       "segments": {"type": "array", "items": {"type": "object"}},
                       "k_factor": {"type": "number"},
                       "plane": {"type": "string"}}}},
    "worked_example": {
        "description":
            "Not used. Sheet-metal construction is sheet_profile plus the "
            "FOLD FIRST bind. There is no example corpus on this harness.",
        "schema": {"type": "object", "required": ["action"], "properties": {
            "action": {"type": "string", "enum": ["list", "fetch"]},
            "id": {"type": "string",
                   "description": "example id from the list, e.g. '108'"}}}},
    "find_circles": {
        "description":
            "MEASURE the circles drawn in one view, in millimetres. Use it "
            "before assigning a diameter to any hole whose callout leader "
            "does not physically touch it. Interface scoring is a cliff — "
            "sub-volume IoU >=0.95 scores 1.0 and <=0.80 scores 0.0 — so a "
            "hole built at 6mm where the sheet draws 8mm scores ZERO, and one "
            "fixture shipped nine of those. Same part_box contract as grid(): "
            "declare a box you know the span of and everything is measured "
            "from its bottom-left; the calibration is checked on both axes "
            "and refuses to answer if they disagree. TWO LIMITS, both "
            "measured on a known fixture: readings run 2-3% LOW, so match one "
            "to the nearest printed callout rather than building from it, and "
            "the COUNT is a floor rather than a census (a centre-mark cross "
            "breaks a small ring's contour; it recovered 10 of 18 holes). "
            "Never conclude a hole is absent because it is missing here. An "
            "overlay comes back with every detection drawn on it — look at it.",
        "schema": {"type": "object",
                   "required": ["region", "mm_wide", "mm_tall", "part_box"],
                   "properties": {
                       "region": {"type": "array", "items": {"type": "number"}},
                       "mm_wide": {"type": "number"},
                       "mm_tall": {"type": "number"},
                       "part_box": {"type": "array",
                                    "items": {"type": "number"}},
                       "min_dia_mm": {"type": "number"},
                       "max_dia_mm": {"type": "number"}}}},
    "record_dimensions": {
        "description":
            "Bank the callouts you have read, as data. Each is {v: number, "
            "labels: what it dimensions}. Written to dims.json so a later run "
            "can reuse the reading instead of paying for it again.",
        "schema": {"type": "object", "required": ["dims"], "properties": {
            "dims": {"type": "array", "items": {"type": "object"}}}}},
    # HOBBY ONLY (HARNESS_FIXTURE=hobby). The maker's deliverable is a
    # FreeCAD part with a real feature tree, not a dead solid, so the final
    # body has to come from a recipe FreeCAD builds — every gate below
    # (validate, project_diff, census) then runs on exactly that solid.
    # Hidden from the board: its tool list must not change.
    "part_recipe": {
        "description":
            "BUILD THE PART AS A FREECAD FEATURE TREE. Pass a recipe (JSON "
            "document: parameters, parts[].features[] of sketch / pad / "
            "pocket / hole / fillet / chamfer / shell / pattern_linear / "
            "pattern_circular / mirror / box / cylinder). FreeCAD builds a "
            "native PartDesign part (constrained sketches, named dimensions, "
            "parameters) and the resulting solid is loaded into this session, "
            "so measure / project_diff / render work on it as usual. Call it "
            "again with a revised recipe to change the part. The solid you "
            "export MUST come from this tool (execute is for scratch "
            "experiments only). Returns per-feature errors and the tree. "
            "Schema: see the task text.",
        "schema": {"type": "object", "required": ["recipe"], "properties": {
            "recipe": {"type": "object"}}}},
}
HOBBY_ONLY = {"part_recipe"}


class Server:
    def __init__(self):
        self.png = os.environ.get("HARNESS_PNG")
        self.out = os.environ.get("HARNESS_OUT")
        self.mode = os.environ.get("HARNESS_MODE", "gen")
        self.work = Path(os.environ.get("HARNESS_WORK")
                         or ROOT / "results" / "c")
        self.work.mkdir(parents=True, exist_ok=True)
        self.dims = []
        pre = os.environ.get("HARNESS_DIMS")
        if pre and Path(pre).exists():
            # Same-run resume only. A dims.json from another fixture or
            # another tag is an answer sheet.
            try:
                src = Path(pre).resolve()
                work = self.work.resolve()
                if src != work / "dims.json" and work not in src.parents:
                    log(f"HARNESS_DIMS refused (outside work dir): {pre}")
                else:
                    self.dims = json.loads(src.read_text(encoding="utf-8"))
                    log(f"preloaded {len(self.dims)} dims from {pre}")
            except Exception as e:
                log(f"HARNESS_DIMS unreadable: {e}")
        self.looks = 0
        self._bd = None
        self.hobby = os.environ.get("HARNESS_FIXTURE") == "hobby"
        self.tools = [t for t in self._build_tools()
                      if self.hobby or t["name"] not in HOBBY_ONLY]
        log(f"{len(self.tools)} tools | png={self.png} | out={self.out} | "
            f"mode={self.mode}")

    def _make_session(self):
        from build123d_mcp.worker import InProcessSession
        # InProcessSession, not WorkerSession: the worker is a subprocess and
        # the sandbox will not let it start.
        return InProcessSession(
            library_path=None, allow_all_imports=False,
            extra_allowed_imports=set(),
            exec_timeout=int(os.environ.get("HARNESS_EXEC_TIMEOUT", "120")),
            no_sandbox=False)

    @property
    def bd(self):
        # Imported lazily: pulling in the CAD kernel at boot took startup to
        # 4.6 s and the CLI opened the session before the server registered,
        # leaving a whole run with no tools and no error.
        if self._bd is None:
            from build123d_mcp import server as S
            # HIS TOOLS NEED A SESSION SINGLETON, AND cli.main() IS THE ONLY
            # THING THAT NORMALLY SETS IT.
            #
            # Calling tool.fn directly skips the CLI, so every one of them died
            # on "NameError: name '_session' is not defined" — registered,
            # listed, and unusable. configure() is the one line cli.main() runs
            # that matters here.
            S.configure(self._make_session())
            S.register_experimental_tools()
            self._bd = S
        return self._bd

    def reset_session(self):
        # FIXTURE BOUNDARY = a fresh `initialize`. One process per fixture is
        # the normal shape, but when a server outlives a run, the old session's
        # namespace still owns every solid, mesh and render the last fixture
        # built — the pile that reached 50+ GB of commit. Replace the session
        # outright; chasing references inside it is not worth trusting.
        if self._bd is None:
            return
        self._bd.configure(self._make_session())
        gc.collect()
        log("new run: session replaced, garbage collected")

    def _bd_tools(self):
        return {t.name: t for t in self.bd.mcp._tool_manager.list_tools()}

    def _build_tools(self):
        # CACHED IN A FIXED PLACE, NOT PER RUN.
        #
        # Building this list imports build123d_mcp, which takes seconds, and the
        # CLI does not wait: the server comes back "status": "pending" with zero
        # tools granted and the session opens without them. A per-work-dir cache
        # is never warm on a fresh fixture, which is every fixture.
        cache = ROOT / "results" / "_c_tools.json"
        cache.parent.mkdir(parents=True, exist_ok=True)
        # KEYED ON OUR TOOL NAMES, OR A NEW TOOL SHIPS INVISIBLE. The cache is
        # written once and read on every fixture after, so adding a tool to OURS
        # registered it nowhere: the model's list came from a file written
        # before the tool existed. That failure is silent at every layer — the
        # server boots, 51 tools list, and the one that was just built is simply
        # absent. The key makes the cache invalidate itself.
        key = sorted(OURS) + ["d22-cleanroom"]
        if cache.exists():
            try:
                d = json.loads(cache.read_text(encoding="utf-8"))
                if isinstance(d, dict) and d.get("ours") == key:
                    return d["tools"]
            except Exception:
                pass
        out = []
        for name, t in self._bd_tools().items():
            out.append({"name": name,
                        "description": (t.description or "")[:4000],
                        "inputSchema": t.parameters or
                                       {"type": "object", "properties": {}}})
        have = {t["name"] for t in out}
        for name, spec in OURS.items():
            if name in have:          # his wins on a name clash
                continue
            out.append({"name": name, "description": spec["description"],
                        "inputSchema": spec["schema"]})
        try:
            cache.write_text(json.dumps({"ours": key, "tools": out}),
                             encoding="utf-8")
        except Exception:
            pass
        return out

    def call(self, name, args):
        # TWO DISCIPLINES THE MERGE DROPPED, both toolloop-measured, both
        # gen-only (edits build from input.step, not the sheet):
        # - execute is blocked until a transcription is banked. Without it the
        #   first merged-gen batch never called record_dimensions at all.
        # - a looking cap. Fixture 101 spent 29 of 56 calls on see_drawing with
        #   nothing recorded — its exact historical pathology (once burned all
        #   30 turns zooming). Warn at 8/11, block at 14, released by banking.
        if self.mode == "gen" and self.png and not self.dims:
            if name == "execute":
                return {"error":
                        "record_dimensions first. Bank every callout you have "
                        "read ({v, labels}), then execute is unlocked. "
                        "Building from unbanked readings is how parts come "
                        "out the wrong size."}
            if name in ("see_drawing", "grid"):
                self.looks += 1
                if self.looks >= 14:
                    return {"error":
                            f"{self.looks} looks and nothing recorded. "
                            "record_dimensions what you have; looking is "
                            "blocked until the transcription is banked."}
                r = self._call_ours(name, args)
                if self.looks >= 8 and isinstance(r, dict):
                    r["warning"] = (f"{self.looks} looks, nothing banked yet. "
                                    "record_dimensions soon; looking blocks "
                                    "at 14.")
                return r
        # LOOKING WITHOUT BUILDING, the version that survives banking.
        #
        # TWO CAPS, TWO DIFFERENT THINGS — ink_probe is bind, not a picture.
        #
        # looks_since_build is BUILD DISCIPLINE: a tenth consecutive inspection
        # without touching the model is a loop whatever it returns.
        #
        # looks_total is a PICTURE BUDGET. ink_probe and project_diff return
        # millimetre numbers (project_diff also has an overlay, but it is the
        # verify step — blocking it priced ATD like a photograph). Measured on
        # 149: ink_probe was refused as "pictures" before the first execute,
        # then after project_diff the run died with no export. sheet_map was
        # already excluded for this reason; bind tools get the same treatment.
        INSPECTS = ("see_drawing", "grid", "depth_map", "find_circles",
                    "ink_probe")
        PICTURES = ("see_drawing", "grid", "depth_map", "find_circles")
        if self.mode == "gen" and name in INSPECTS:
            self.looks_since_build = getattr(self, "looks_since_build", 0) + 1
            if name in PICTURES:
                if getattr(self, "looks_total", 0) >= 16:
                    return {"error": (
                        f"{self.looks_total} pictures requested in this run, "
                        "which is the whole budget for looking. Work from what "
                        "you have already read: build it, measure() the result, "
                        "and correct with cross_section/compare_to_drawing, "
                        "which cost a fraction of a picture.")}
                self.looks_total = getattr(self, "looks_total", 0) + 1
            if not getattr(self, "built_once", False) and \
                    self.looks_since_build >= 6:
                return {"error": (
                    f"{self.looks_since_build} inspections and nothing built "
                    f"yet ({getattr(self, 'looks_total', 0)} of them pictures). "
                    "Build a ROUGH MASSING NOW with execute() — the overall "
                    "block or plate at the dimensions you have already read, "
                    "even if features are missing. Then measure() it, compare "
                    "it to the sheet, and cut detail into it. Runs that keep "
                    "looking before the first build finish with no part at "
                    "all; runs that build early and refine finish with one. "
                    "Pictures unlock again once you have built something."),
                    "dimensions_you_have_banked": self.dims[:40]}
            if self.looks_since_build >= 10:
                return {"error": (
                    f"{self.looks_since_build} looks since you last built "
                    "anything. Build what the sheet already gives you with "
                    "execute() — a part on the table can be measured, "
                    "compared and corrected; another picture cannot. Looking "
                    "unblocks as soon as you execute.")}
            r = self._call_ours(name, args)
            if self.looks_since_build >= 6 and isinstance(r, dict):
                r["warning"] = (
                    f"{self.looks_since_build} looks since the last execute; "
                    "blocks at 10. Build something and measure it.")
            return r
        if name == "execute":
            leak = self._refuse_file_load(args.get("code") or "")
            if leak:
                return leak
            # FOLD FIRST — 103 scored 0.365 three boards because execute
            # extruded the blank as the part. sheet_profile is the bind step
            # for a bend chain. Ask once, same contract as the rest of v3.
            # Edit never sees this. Not a lock.
            if (self.mode == "gen" and self.png
                    and not getattr(self, "_sheet_asked", False)
                    and not getattr(self, "_sheet_profile_called", False)
                    and self._sheet_metal_from_dims()):
                self._sheet_asked = True
                return {"error":
                        "FOLD FIRST — this sheet is sheet metal (neutral "
                        "factor / bend table / up-down R in the notes) and "
                        "you have not called sheet_profile yet.\n\nDo not "
                        "extrude the flat blank as the part. Call "
                        "sheet_profile with thickness, width, and the bend "
                        "chain ({flat: mm} and {bend: up|down, angle_deg, "
                        "radius}), execute THAT snippet, then cut holes. "
                        "One closed section per strip; fuse with a short "
                        "overlap into the plate, never a tangent kiss. "
                        "This asks once; execute again after you have "
                        "folded (or if you deliberately skip)."}
            # ---------------- experiment: V7_SCHEDULE ----------------
            #
            # THE HOLE SCHEDULE, ASKED FOR ONCE, BEFORE THE FIRST BUILD.
            #
            # A fixture's INSTABILITY is driven by how many different hole
            # sizes it has, not by how complex the part is. Correlated against
            # the selection premium (max minus mean across a fixture's draws,
            # which IS its variance), n=28, draw count held constant:
            #
            #     distinct diameters   partial +0.470
            #     face count           partial -0.213
            #
            # Complex parts are consistently mediocre for everyone and vary
            # little; a simple part with many hole sizes is a lottery, because
            # a draw either enumerates the set or misses a family. Fixture 130
            # carries 13 distinct diameters in 72 faces and its draws went
            #
            #     13 diameters found -> 0.9296
            #     10                 -> 0.4572
            #      7                 -> 0.5827
            #
            # same part, same harness, same prompt.
            #
            # And across every pair of draws we have where one transcribed
            # more distinct diameters than the other, the one that enumerated
            # MORE scored higher in 11 of 15.
            #
            # So this asks for the enumeration at the one moment it is still
            # cheap — before anything is built — and it asks rather than
            # asserting, because the harness cannot know how many sizes the
            # sheet actually carries. A hole schedule is a standard drawing
            # artefact; a drafter writes one before cutting metal.
            if (os.environ.get("V7_SCHEDULE") == "1"
                    and not getattr(self, "_schedule_asked", False)
                    and self.dims):
                self._schedule_asked = True
                import re as _re
                dia = _re.compile(r"[ØO]\s*\d|\bDIA\b|\bDIAMETER\b|\bBORE\b"
                                  r"|\bHOLE\b|\bTHRU\b|\bCBORE\b|\bCSK\b")
                notdia = _re.compile(r"\bORDINATE\b|\bPITCH\b|\bSPACING\b"
                                     r"|\bCENTRE\b|\bCENTER\b|\bPOSITION\b"
                                     r"|\bOVERALL\b|\bLENGTH\b|\bWIDTH\b"
                                     r"|\bHEIGHT\b|\bSPAN\b|\bDEPTH\b")
                sizes = sorted({round(float(d["v"]), 2) for d in self.dims
                                if isinstance(d.get("v"), (int, float))
                                and dia.search(str(d.get("labels", "")).upper())
                                and not notdia.search(
                                    str(d.get("labels", "")).upper())})
                return {"error":
                        "HOLE SCHEDULE — before you build, settle the set of "
                        "hole sizes.\n\nFrom what you have banked, this part "
                        f"has {len(sizes)} distinct hole diameters: "
                        + (", ".join(f"Ø{x}" for x in sizes) or "NONE")
                        + ".\n\nGo back over every view — including detail "
                          "and section views, where the small sizes usually "
                          "live — and satisfy yourself that is the complete "
                          "list. Add any you have missed with "
                          "record_dimensions, then execute again; this asks "
                          "once and does not ask again.\n\nWhy it is worth "
                          "the minute: a part's score swings most on exactly "
                          "this. Measured across our runs, when two draws of "
                          "the same fixture differed in how many distinct "
                          "diameters they transcribed, the one that had MORE "
                          "scored higher 11 times out of 15 — and on one "
                          "fixture the draw that found 13 sizes scored 0.93 "
                          "where the draw that found 7 scored 0.58."}
            # INK FIRST — bind the disagreeing outline before the next
            # boolean. Massing (first execute) is free: looking-cap needs
            # an early block. Once project_diff has numbers on THIS solid
            # that do not match the ink, the next cut must measure that
            # outline (139: clover vs square funnel, 149: notch vs tab).
            # Ask once per mismatch, not a lock. Early section probes do
            # not count — stashing a new mismatch clears the bind flags.
            # Edit never sees this.
            mismatch = (self._overlay_mismatch()
                        if (self.mode == "gen" and self.png
                            and not getattr(self, "_ink_asked", False)
                            and not getattr(self, "_ink_probed", False))
                        else None)
            if mismatch:
                self._ink_asked = True
                bits, pd = mismatch
                inv = [c for c in (pd.get("clusters_mm") or [])
                       if isinstance(c, dict) and c.get("kind") == "invented"][:2]
                miss = self._large_miss_clusters(pd)[:2] or [
                    c for c in (pd.get("clusters_mm") or [])
                    if isinstance(c, dict) and c.get("kind") == "missed"][:2]
                where = ""
                if inv:
                    where += " Invented " + ", ".join(
                        str(c.get("size_mm")) + "@" + str(c.get("at_mm"))
                        for c in inv) + "."
                if miss:
                    where += " Missed " + ", ".join(
                        str(c.get("size_mm")) + "@" + str(c.get("at_mm"))
                        for c in miss) + "."
                plan = ""
                if (pd.get("axis") == "top"
                        and self._large_miss_clusters(pd)):
                    plan = (
                        " This is a LARGE miss on the PLAN — section "
                        "heights/angles are not the outline. ink_probe "
                        "mode='rays' on the plan part_box at the missed "
                        "cluster centre; if sd is loose the void is not a "
                        "circle/rect (clover, kidney, scallop) — trace it, "
                        "do not substitute a square/cone funnel.\n")
                return {"error":
                        "INK FIRST — project_diff says this solid does not "
                        "match the ink (" + "; ".join(bits) + ")." + where
                        + plan
                        + " Before the next boolean, measure that outline "
                          "with ink_probe on the same view / part_box:\n"
                          "- rays from the feature centre: accept the "
                          "binding only if sd is ~0.2 mm; a loose sd means "
                          "the outline is not a circle/rect — trace it "
                          "(Polyline / RadiusArc), do not substitute.\n"
                          "- spans with expect=[the printed numbers]: that "
                          "names which ink a callout covers.\n"
                          "TYP is a count, never a position. Then cut, then "
                          "project_diff again. This asks once."}
            self.looks_since_build = 0
            self.built_once = True
            self._build_n = getattr(self, "_build_n", 0) + 1
        if name in OURS:
            return self._call_ours(name, args)
        t = self._bd_tools().get(name)
        if t is None:
            return {"error": f"unknown tool {name}"}
        self._calls = getattr(self, "_calls", 0) + 1
        if name == "export" and self.mode == "gen":
            # THE CENSUS GATE RUNS BEFORE THE WRITE, and blocks AT MOST ONCE
            # per complaint. Three invariants, in order of importance:
            # 1. never leave the fixture with no file — if the floor has not
            #    been banked yet, warn but always write;
            # 2. block once so the model must SEE the complaint;
            # 3. the same complaint on the next export passes (the model owns
            #    the final call; a wrong gate must never zero a fixture).
            # ONE BLOCK, EVERY COMPLAINT. Two blocking returns means the
            # first starves the second: measured on the drifted harness,
            # fixture 117 spent both of its block opportunities on the same
            # doctrine complaint and never received the one naming ten
            # missing holes.
            every = [f"THRU/BLIND census: {c}"
                     for c in (self._census_gate()[0] or [])]
            topo = self._topology_complaint()
            if topo:
                every.append(topo)
            orph = self._orphan_complaint()
            if orph:
                every.append(orph)
            src = self._source_complaint()
            if src:
                every.append(src)
            sil = self._silhouette_complaint()
            if sil:
                every.append(sil)
            plan = self._plan_bind_complaint()
            if plan:
                every.append(plan)
            # ---------------- experiment: V7_PERSIST ----------------
            #
            # A run that declares itself finished with most of its budget
            # unused has not finished, it has stopped. Measured on the v7
            # baseline, one draw each:
            #
            #   130   first export at call 26 of 30 used   2 exports   -0.346
            #   117   first export at call 36 of 56 used   3 exports   -0.093
            #   149   first export at call 30 of 59 used   8 exports   -0.020
            #
            # 130 is our widest win on the board and it stopped after 30 of
            # 120 turns with 14% too much material and eight cylindrical
            # features the reference has and it does not. 149 iterated eight
            # times and landed within 0.02 of the part that scored 0.6581.
            #
            # So: block the FIRST export once when the run is nowhere near
            # its budget, and hand back its own banked callout list. The
            # never-strand-a-fixture invariant survives because it blocks at
            # most once and never late — a run that reaches call 60 before
            # exporting is left alone entirely.
            if os.environ.get("V7_PERSIST") == "1":
                used = getattr(self, "_calls", 0)
                if (used < 60 and not getattr(self, "_persist_fired", False)
                        and self.dims):
                    self._persist_fired = True
                    every.append(
                        f"YOU ARE {used} CALLS INTO A 120-CALL BUDGET and "
                        f"this is your first export. Runs that export once "
                        f"and stop finish 0.35 below runs that keep "
                        f"refining, on the same harness and the same sheet. "
                        f"Before you finish, confirm each banked callout "
                        f"exists in the solid — find_holes, cross_sections, "
                        f"measure — and cut what is missing. You have "
                        f"{120 - used} calls left; another fidelity pass is "
                        f"cheaper than shipping a part you have not checked."
                        + "\n" + "\n".join(f"- {d.get('v')}: "
                                            f"{str(d.get('labels',''))[:70]}"
                                            for d in self.dims[:30]))
            self._pending = None
            if every:
                banked = self.out and Path(self.out).exists()
                plan_msgs = [e for e in every
                             if e.startswith("PLAN OUTLINE UNBOUND")]
                rest = [e for e in every
                        if not e.startswith("PLAN OUTLINE UNBOUND")]
                # Plan bind is its own once-only ask. Do not fold it into the
                # geometry census sig — 139 waived both in one breath after
                # section probes had already "satisfied" ink_probe.
                if (banked and plan_msgs
                        and not getattr(self, "_plan_census_waived", False)):
                    self._plan_census_waived = True
                    return {"error":
                            "EXPORT BLOCKED (once) — PLAN OUTLINE UNBOUND:\n\n- "
                            + "\n\n- ".join(plan_msgs)
                            + "\n\nink_probe mode='rays' on the plan at the "
                              "missed cluster, then cut, then project_diff, "
                              "then export again. Exporting again WITHOUT a "
                              "plan rays probe waives this ask and moves on."}
                if rest:
                    sig = "|".join(sorted(rest))
                    if banked and sig != getattr(self, "_census_waived", None):
                        self._census_waived = sig
                        return {"error":
                                f"EXPORT BLOCKED (once) — {len(rest)} problem(s) "
                                "with this part:\n\n- " + "\n\n- ".join(rest)
                                + "\n\nCheck the section view. Fix what you can "
                                  "and export again; exporting again WITHOUT "
                                  "changes waives this gate and writes the file."}
                    if not banked:
                        self._pending = every
                elif not banked:
                    self._pending = every
                elif plan_msgs and not rest:
                    # Plan already waived, nothing else — write.
                    pass
        r = t.fn(**args)
        if (name == "export" and getattr(self, "hobby", False)
                and getattr(self, "_recipe_n", None) != getattr(self, "_build_n", 0)
                and not getattr(self, "_recipe_asked", False)):
            # HOBBY: the maker edits the FreeCAD tree afterwards. A solid
            # from execute has no tree, so ask once for part_recipe.
            self._recipe_asked = True
            return {"error":
                    "The session solid did not come from part_recipe (or "
                    "execute ran after it). The maker needs an editable "
                    "FreeCAD feature tree: express the part as a recipe, call "
                    "part_recipe, check it, then export. This asks once."}
        if name == "export" and self.mode == "gen" and getattr(self, "_pending", None):
            warn = (f"EXPORTED, BUT {len(self._pending)} PROBLEM(S) REMAIN "
                    "WITH THIS PART:\n\n- " + "\n\n- ".join(self._pending)
                    + "\n\nThe file is written, so the fixture is safe. Fix "
                      "these and export again — that overwrites it.")
            r = (dict(r, must_fix=warn) if isinstance(r, dict)
                 else f"{r}\n\n{warn}")
            self._pending = None
        if name == "export" and self.mode == "gen":
            census = self._face_census()
            if census:
                r = (dict(r, face_types=census) if isinstance(r, dict)
                     else f"{r}\n\n{census}")
        if name == "export" and self.mode == "gen" and self.dims:
            # THE RECONCILIATION ECHO. Three graded failures (101, 104, 105)
            # were features transcribed into record_dimensions and never
            # built. Fires only at export — the per-execute critics of August
            # made things worse and stay off; this is the model's own banked
            # list handed back at the one moment it claims to be finished.
            lst = "\n".join(f"- {d.get('v')}: {d.get('labels', '')}"
                            for d in self.dims)
            note = (f"EXPORTED. Now reconcile: you banked {len(self.dims)} "
                    "callouts. Confirm each exists in this solid (find_holes, "
                    "find_countersinks, cross_sections, measure). Every NX "
                    "callout must appear N times. Fix gaps and export again; "
                    "state a reason for anything deliberately not built.\n"
                    + lst)
            holes = self._hole_reconcile()
            if holes:
                note += "\n\n" + holes
            if isinstance(r, dict):
                r = dict(r)
                r["reconcile"] = note
            else:
                r = f"{r}\n\n{note}"
        return r

    DIA_RE = None
    NOTDIA_RE = None

    def _source_complaint(self):
        """Cylinders at a diameter that traces to NO diameter callout you read.

        ---------------- experiment: V7_SOURCE ----------------

        THE ONE SIGNAL THAT SURVIVED A CORRECTED TEST. Twelve hypotheses were
        scored against `delta = ours - the incumbent`, a number whose variance
        comes more from the incumbent than from us (pearson -0.451 against
        +0.288). Re-scored against our own absolute predicted score with
        fixture difficulty held constant, n=46:

            traces to no DIAMETER callout   raw -0.249   partial -0.231
            traces to no banked VALUE           -0.068           -0.025
            more exports                        -0.312           -0.182
            missing diameters                   -0.236           -0.045
            everything else                            within +/-0.10

        The loose version fails because a run banks about sixty numbers, most
        of them lengths, so almost any diameter finds a numeric match by
        chance. Restricting to callouts whose LABEL reads as a diameter —
        median ten per run — is what makes it work.

        AND IT SAYS REMOVE, NOT ACCOUNT FOR. Missing a feature is survivable;
        inventing one is not:

            zero invented diameters   n=12   mean score 0.6415
            some invented             n=36   mean score 0.4311

        Confirmed by hand on two fixtures before the statistics existed. On
        117 the better draw carried SIX distinct diameters against the worse
        draw's EIGHT and won by 0.25, because the eighth was an invented Ø18.
        That fits the interface cliff: an invented hole scores zero on its own
        region and removes material the reference has, so it is charged twice.
        """
        import re
        if os.environ.get("V7_SOURCE") != "1" or not self.dims:
            return None
        if self.DIA_RE is None:
            type(self).DIA_RE = re.compile(
                r"[ØO]\s*\d|\bDIA\b|\bDIAMETER\b|\bBORE\b|\bHOLE\b|"
                r"\bTHRU\b|\bCBORE\b|\bCSK\b|\bR\d")
            # A label can name a hole and dimension something that is NOT its
            # diameter: "HOLE X ORDINATE" is a position, "COUNTERBORE DEPTH
            # 8.6" is a depth. Both would license any diameter near their value.
            type(self).NOTDIA_RE = re.compile(
                r"\bORDINATE\b|\bPITCH\b|\bSPACING\b|\bCENTRE\b|"
                r"\bCENTER\b|\bPOSITION\b|\bOVERALL\b|\bLENGTH\b|"
                r"\bWIDTH\b|\bHEIGHT\b|\bSPAN\b|\bDEPTH\b")
        sourced = []
        for d in self.dims:
            v, lab = d.get("v"), str(d.get("labels", "") or "").upper()
            if not isinstance(v, (int, float)) or v <= 0:
                continue
            if self.DIA_RE.search(lab) and not self.NOTDIA_RE.search(lab):
                sourced.append(round(float(v), 2))
        if not sourced:
            return None
        tmp = self.work / "_src.step"
        try:
            self.bd._resolve_session().export_file(str(tmp), "step")
            from build123d import import_step
            shape = import_step(str(tmp))
        except Exception:
            return None
        built = {}
        for f in shape.faces():
            try:
                if f.geom_type.name == "CYLINDER":
                    built[round(2 * f.radius, 2)] = built.get(
                        round(2 * f.radius, 2), 0) + 1
            except Exception:
                continue
        loose = [round(float(d["v"]), 2) for d in self.dims
                 if isinstance(d.get("v"), (int, float))]
        bad = [(dia, n) for dia, n in built.items()
               if not any(abs(dia - s) <= max(0.05, 0.02 * dia) for s in sourced)]
        if not bad:
            return None
        bad.sort(key=lambda t: -t[1])
        listing = ", ".join(f"{n}x Ø{d}" for d, n in bad[:8])
        # ASK, DO NOT ORDER. The first wording said "REMOVE THEM" and cost a
        # fixture immediately: on 130 it reported "4x Ø12.0 ... REMOVE THEM",
        # and Ø12 IS IN THE REFERENCE. The run had built it correctly and
        # merely had not transcribed a Ø12 callout. It deleted the holes and
        # b1 went from the baseline's 6 to 3 against a reference of 5 —
        # overshooting past correct into under-built, 0.6029 against a
        # baseline mean of 0.6658.
        #
        # UNSOURCED IS NOT INVENTED. A feature can be correct and
        # untranscribed; this check cannot tell the two apart, because the
        # only thing it knows is what the run wrote down. So it asks the run
        # to go back to the SHEET and decide, which is the one move that is
        # right either way.
        return (f"UNSOURCED DIAMETERS — {listing}. None of these traces to a "
                f"diameter callout in the {len(sourced)} you transcribed, so "
                f"either you read it off the sheet and never banked it, or "
                f"you chose the number yourself.\n"
                f"GO BACK TO THE DRAWING and settle each one: find the "
                f"printed Ø it comes from and bank that callout, or — if the "
                f"sheet does not specify it — correct or remove the feature. "
                f"Do not guess in either direction. A hole at a size the "
                f"drawing never specifies scores ZERO on its own interface "
                f"region and also eats material the part should keep, so it "
                f"is charged twice; but deleting a hole the drawing DOES "
                f"specify costs the same region just as dearly.")

    def _orphan_complaint(self):
        """Cylinders in the solid at a diameter that matches NO banked callout.

        ---------------- experiment: V7_ORPHAN ----------------

        v7 already computes this in _hole_reconcile, but only as an advisory
        echo AFTER the write. Advisory has been measured not to work here
        three separate times; a gate has.

        WHY THIS ONE AND NOT "you banked it and never cut it". The mirror
        check fires ZERO times on the sample, because you cannot fail to build
        what you never wrote down — and under-READING the sheet is the actual
        failure. Fixture 130 banked 63 dimensions of which only four read as
        diameters, then built eight Ø13.8 features that appear nowhere in its
        own transcription while missing eight whole diameter families the
        reference has (Ø2, Ø4, Ø12, Ø16.6, Ø22.2, Ø40.2) and every chamfer.

        An unexplained diameter is the cheapest possible evidence that the
        sheet was not read: the run chose a number instead of measuring one.
        Interface is 40% of a generation score and a CLIFF — 6mm where the
        sheet draws 8mm is IoU 0.5625, a flat zero — so a diameter nobody can
        source is the most expensive thing that can be wrong in a part.

        Measured on the v7 baseline, it fires exactly where the baseline is
        weak and is silent where it is strong:

            130   8 faces match nothing banked    v7 -0.346 against v3
            117   6 faces (Ø16.0, Ø26.0)          v7 -0.093
            149   0 faces, silent                 v7 -0.020
        """
        if os.environ.get("V7_ORPHAN") != "1":
            return None
        if not self.dims:
            return None
        from collections import Counter
        tmp = self.work / "_orphan.step"
        try:
            self.bd._resolve_session().export_file(str(tmp), "step")
            from build123d import import_step
            shape = import_step(str(tmp))
        except Exception:
            return None
        built = Counter()
        for f in shape.faces():
            try:
                if f.geom_type.name == "CYLINDER":
                    built[round(2 * f.radius, 2)] += 1
            except Exception:
                pass
        if not built:
            return None
        banked = [round(float(d["v"]), 2) for d in self.dims
                  if isinstance(d.get("v"), (int, float))]
        orphan = [(d, n) for d, n in built.items()
                  if not any(abs(b - d) <= max(0.05, 0.02 * d) for b in banked)]
        if not orphan:
            return None
        orphan.sort(key=lambda t: -t[1])
        listing = ", ".join(f"{n}x Ø{d}" for d, n in orphan[:8])
        return (f"UNEXPLAINED DIAMETERS — {listing}. Not one of these appears "
                f"in the {len(banked)} values you banked, so each was chosen "
                f"rather than read. Find the circle it belongs to and measure "
                f"it (find_circles, ink_probe), or name the callout it comes "
                f"from. A hole one size off scores ZERO on interface, not "
                f"partial credit. And if you cannot source them, the sheet "
                f"has features you have not transcribed yet — read it again "
                f"before you finish.")

    def _hole_reconcile(self):
        """Every hole diameter in the solid, beside the diameters you banked.

        THE MEASURE-THEN-BUILD-SOMETHING-ELSE GAP. Fixture 117 banked the
        callouts and drilled 9 of 17 holes at 6mm anyway; 137 CALLED
        find_circles twice, got 4.97-5.01, and built 6.0. Telling the model to
        check does not work and giving it an instrument does not work, because
        neither puts the contradiction in front of it at the moment it claims
        to be finished. This does: the built diameters and the banked ones,
        side by side, with the ones that match nothing marked.

        Interface is 40% of generation and a cliff — 6mm where the sheet draws
        8mm is IoU 0.5625, a flat zero — so an unexplained diameter is the
        single most expensive thing that can be wrong in a generated part.
        """
        from collections import Counter
        tmp = self.work / "_holes.step"
        try:
            self.bd._resolve_session().export_file(str(tmp), "step")
            from build123d import import_step
            shape = import_step(str(tmp))
            built = Counter()
            for f in shape.faces():
                try:
                    if f.geom_type.name == "CYLINDER":
                        built[round(2 * f.radius, 2)] += 1
                except Exception:
                    pass
        except Exception:
            return None
        if not built:
            return None
        # KEEP THE LABEL, NOT JUST THE VALUE.
        #
        # ---------------- experiment: V7_QTYECHO ----------------
        #
        # This echo used to print "24 x Ø5.00   matches banked 5.0", which is
        # true and useless: it confirms the DIAMETER was transcribed and is
        # blind to QUANTITY. On fixture 149 the sheet names 8X Ø5 ↧12 plus
        # R2.5 ↧12 relief lobes at four bore slots — sixteen Ø5 cylinders, and
        # the reference part has exactly sixteen. Our run built TWENTY-FOUR,
        # and the harness told it "matches", three separate times.
        #
        # It does NOT assert that a count is wrong, and that is deliberate. A
        # count check fires on 39% of parts that conform to the drawing
        # (fixture 105 scores 0.993 on the board with 24 faces against a 2X Ø2
        # callout) because a callout count does not bound a face count: a
        # counterbore is two coaxial cylinders, a hole through a curved wall
        # splits, a mouth fillet adds another. So this reports what the sheet
        # named beside what was built and asks the run to account for the
        # difference. An accounting prompt cannot be a false positive.
        pairs = [(round(float(d["v"]), 2), str(d.get("labels", "") or ""))
                 for d in self.dims if isinstance(d.get("v"), (int, float))]
        banked = sorted({v for v, _ in pairs})
        rows, orphan = [], []
        qty_echo = os.environ.get("V7_QTYECHO") == "1"
        for dia, n in sorted(built.items(), key=lambda kv: -kv[1]):
            near = [(v, lab) for v, lab in pairs
                    if abs(v - dia) <= max(0.05, 0.02 * dia)]
            if not near:
                rows.append(f"  {n:3d} x Ø{dia:<8.2f} <-- MATCHES NO BANKED VALUE")
                orphan.append(dia)
                continue
            if not qty_echo:
                rows.append(f"  {n:3d} x Ø{dia:<8.2f} matches banked {near[0][0]}")
                continue
            named = max((self.hole_qty(lab, None)[0] for _, lab in near),
                        default=1)
            lab = next((l for _, l in near if l), "")
            note = f"sheet says {named}x ({lab[:44]})" if lab else "banked"
            rows.append(f"  {n:3d} x Ø{dia:<8.2f} {note}"
                        + ("   <-- ACCOUNT FOR THE DIFFERENCE"
                           if n > named else ""))
            if not near:
                orphan.append(dia)
        msg = ("cylinder diameters in the solid you are exporting:\n"
               + "\n".join(rows[:24]))
        if orphan:
            msg += ("\n\nUNEXPLAINED DIAMETERS: "
                    + ", ".join(f"Ø{d}" for d in orphan[:10])
                    + ". Each of these was chosen by you, not read off the "
                      "sheet. Find the circle it belongs to and measure it "
                      "(find_circles), or name the callout it comes from. A "
                      "hole one size off scores ZERO on interface, not "
                      "partial credit — this is the most expensive mistake "
                      "available in a generated part.")
        return msg

    @staticmethod
    def thru_blind_complaints(dims, holes):
        """THRU/BLIND census: banked labels vs what was actually modelled.

        Fixture 149: the sheet says an opening is blind, the run modelled it
        through (or vice versa), and validity cannot see it — the part is
        watertight either way. Topology CAN see it (a through hole changes
        b1), so one wrong through/blind call damages a multiplied axis.
        Winning-combination spec item 4; the leader runs the same class of
        gate. dims = record_dimensions entries; holes = find_holes output.
        """
        import re

        def near(a, b):
            return abs(a - b) <= max(0.05, 0.02 * max(a, b))

        exp_thru, exp_blind = {}, {}
        for d in dims:
            v = d.get("v")
            lab = str(d.get("labels", ""))
            if not isinstance(v, (int, float)):
                continue
            m = re.match(r"\s*(\d+)\s*[xX]", lab)
            n = int(m.group(1)) if m else 1
            if re.search(r"(?i)\bthru\b|\bthrough\b", lab):
                exp_thru[float(v)] = exp_thru.get(float(v), 0) + n
            elif re.search(r"(?i)\bdeep\b|\bblind\b|\bdepth\b", lab) \
                    and re.search(r"(?i)[ø⌀]|\bdia\b|\bd\s", lab):
                exp_blind[float(v)] = exp_blind.get(float(v), 0) + n

        got_thru, got_blind = {}, {}
        for h in holes:
            dia = float(h.get("diameter", 0))
            tgt = got_thru if h.get("bottom") == "through" else got_blind
            tgt[dia] = tgt.get(dia, 0) + 1

        out = []
        for v, n in exp_thru.items():
            have = sum(c for d2, c in got_thru.items() if near(d2, v))
            if have < n:
                blind_here = sum(c for d2, c in got_blind.items()
                                 if near(d2, v))
                out.append(f"banked '{n}x Ø{v} THRU' but only {have} "
                           f"through hole(s) at that diameter"
                           + (f" ({blind_here} modelled BLIND instead)"
                              if blind_here else ""))
        for v, n in exp_blind.items():
            if v in exp_thru:
                continue
            thru_here = sum(c for d2, c in got_thru.items() if near(d2, v))
            blind_here = sum(c for d2, c in got_blind.items() if near(d2, v))
            if thru_here and not blind_here:
                out.append(f"banked Ø{v} as a DEPTH/BLIND feature but it is "
                           f"modelled THROUGH ({thru_here}x) — a through "
                           f"hole changes b1 and topology is a product")
        return out

    # ---------------- experiment: V7_HOLECHART ----------------
    #
    # The drawing names N through features; does the solid have N independent
    # through-paths? Reference-free, ground-truth-free, pixel-free — the
    # reconciliation a drafter does before release, so it works on any drawing
    # rather than only on this benchmark.
    #
    # EVIDENCE, on fixture 117, which we WIN on the board (0.8726 to the
    # leader's 0.8625). A run that never received this complaint built 8
    # through-paths where the reference has 18 and graded 0.4533. With the
    # complaint delivered, the same harness built 18 and graded 0.9541 — over
    # the shipped v3 part's 0.7827.
    #
    # ONE-DIRECTIONAL unless the run signs a total. The banked callout list is
    # a FLOOR, not a census: it misses the multiplier in "5X O4 THRU in each
    # flange" and every hole nobody transcribed. On fixture 115 a run banked 8,
    # built 16, and the truth is 24 — a symmetric check there would have told
    # a part that was already too sparse to cut eight more holes out.
    QTY_TOTAL = QTY_HOLES = QTY_PREFIX = QTY_SUFFIX = None

    @classmethod
    def hole_qty(cls, label, explicit=None):
        """(count, certain) — how many instances one callout stands for."""
        import re
        if cls.QTY_TOTAL is None:
            cls.QTY_TOTAL = re.compile(r"(\d+)\s*TOTAL")
            cls.QTY_HOLES = re.compile(r"(\d+)\s*(?:HOLES|PLACES|PLCS|POSITIONS)")
            cls.QTY_PREFIX = re.compile(r"(\d+)\s*[xX](?![A-Za-z0-9])")
            cls.QTY_SUFFIX = re.compile(r"(?<![A-Za-z0-9])[xX]\s*(\d+)")
        if isinstance(explicit, (int, float)) and explicit >= 1:
            return int(explicit), True
        up = str(label or "").upper()
        for rx in (cls.QTY_TOTAL, cls.QTY_HOLES):
            m = rx.search(up)
            if m:
                return int(m.group(1)), True
        for rx in (cls.QTY_PREFIX, cls.QTY_SUFFIX):
            m = rx.search(up)
            if m:
                vague = bool(re.search(r"\bEACH\b|\bPER\b", up))
                return int(m.group(1)), not vague
        return 1, "EACH" not in up and "PER" not in up

    def _thru_rows(self):
        out = []
        for d in self.dims:
            lab = str(d.get("labels", "") or "")
            up = lab.upper()
            if "THRU" not in up and "THROUGH" not in up:
                continue
            n, certain = self.hole_qty(lab, d.get("qty"))
            out.append({"v": d.get("v"), "label": lab, "qty": n,
                        "certain": certain})
        return out

    def _topology_complaint(self):
        """Fewer through-paths in the solid than the sheet NAMES, or none
        banked at all while the solid is full of them."""
        if os.environ.get("V7_HOLECHART") != "1":
            return None
        rows = self._thru_rows()
        floor = sum(r["qty"] for r in rows)
        tmp = self.work / "_topo.step"
        try:
            self.bd._resolve_session().export_file(str(tmp), "step")
            sys.path.insert(0, str(ROOT / "vendor" / "cadgenbench" / "src"))
            from cadgenbench.eval.topo_match import compute_betti_for_step
            b = compute_betti_for_step(str(tmp))
        except Exception as e:
            log(f"hole chart unavailable: {type(e).__name__}: {e}")
            return None
        tail = (" Topology is a PRODUCT over three Betti numbers, so a wrong "
                "hole count collapses the whole term however good the "
                "geometry is.")
        if not rows:
            if b.b1 <= 0:
                return None
            return (f"NO HOLE CHART: this solid has {b.b1} independent "
                    f"through-paths and you have banked no THRU callout at "
                    f"all. Read the sheet's hole callouts into "
                    f"record_dimensions.{tail}")
        if floor <= 0 or b.b1 >= floor:
            return None
        named = "; ".join(f"{r['qty']}x {r['label'][:40]}" for r in rows)
        msg = (f"THROUGH-HOLE COUNT IS SHORT: your banked callouts name "
               f"{floor} through features and this solid has {b.b1} "
               f"(betti {b.b0},{b.b1},{b.b2}). Banked: {named}. A hole "
               f"modelled BLIND, or never cut, does not count.{tail}")
        if any(not r["certain"] for r in rows):
            msg += (" Some rows say 'in each'/'per' without a total, so "
                    f"{floor} is a FLOOR — the real count is higher than the "
                    f"number you are already short of.")
        return msg

    _SHEET_RE = re.compile(
        r"NEUTRAL\s*[\(\[]?\s*K\s*[\)\]]?\s*FACTOR|"
        r"NEUTRAL\s*FACTOR|\bK[\s\-]*FACTOR\b|BEND\s*TABLE|"
        r"\b(?:UP|DOWN)\b.*\b(?:ANGLE|R\s*\d)|"
        r"\b(?:UP|DOWN)\s*,?\s*R\s*\d|"
        r"\bflat\s*pattern\b|\bbend\s*(?:line|chain|\d)\b",
        re.I)

    def _sheet_metal_from_dims(self):
        """True when banked labels are a bend chain, not a solid extrusion."""
        return any(self._SHEET_RE.search(str(d.get("labels", "") or ""))
                   for d in self.dims)

    def _overlay_mismatch(self):
        """Current-solid project_diff vs ink. None if never compared, stale,
        or agreeing. Else (bit-strings, stashed pd)."""
        pd = getattr(self, "_project_diff", None)
        if not isinstance(pd, dict):
            return None
        if pd.get("built_at") != getattr(self, "_build_n", 0):
            return None
        try:
            exc = float(pd.get("excess") or 0)
            oex = float(pd.get("outer_excess") or 0)
            cov = float(pd.get("coverage") or 0)
        except (TypeError, ValueError):
            return None
        bits = []
        if oex > 0.22 or exc > 0.25:
            bits.append(f"invented edges excess={exc:.3f} "
                        f"outer_excess={oex:.3f}")
        if cov < 0.55:
            bits.append(f"missed ink coverage={cov:.3f}")
        if not bits:
            return None
        return bits, pd

    def _large_miss_clusters(self, pd=None):
        """Missed ink blobs big enough to be a feature outline, not a callout.

        139's square-funnel miss was ~277×262 mm on the plan. Annotation
        islands are small; a clover / scallop / pocket field is not.
        """
        pd = pd if pd is not None else getattr(self, "_project_diff", None)
        if not isinstance(pd, dict):
            return []
        out = []
        for c in (pd.get("clusters_mm") or []):
            if not isinstance(c, dict) or c.get("kind") != "missed":
                continue
            sz = c.get("size_mm") or [0, 0]
            try:
                a, b = float(sz[0]), float(sz[1])
            except (TypeError, ValueError, IndexError):
                continue
            if max(a, b) >= 80.0 or (a * b) >= (80.0 * 80.0):
                out.append(c)
        return out

    def _plan_bind_needed(self):
        """True when top project_diff missed a large cluster and no plan rays."""
        if self.mode != "gen" or not self.png:
            return False
        if getattr(self, "_sheet_profile_called", False):
            return False
        pd = getattr(self, "_project_diff", None)
        if not isinstance(pd, dict):
            return False
        if pd.get("built_at") != getattr(self, "_build_n", 0):
            return False
        if pd.get("axis") != "top":
            return False
        if not self._large_miss_clusters(pd):
            return False
        return not getattr(self, "_plan_bound", False)

    def _plan_bind_complaint(self):
        """Once-only export ask: bind the plan outline before waiving a big miss.

        Section dims give depth; the plan ink is the shape. 139 built a
        square funnel from 100.1/69° and never ray-fit the clover on plan.
        """
        if not self._plan_bind_needed():
            return None
        miss = self._large_miss_clusters()[:2]
        where = ", ".join(
            str(c.get("size_mm")) + "@" + str(c.get("at_mm")) for c in miss)
        return ("PLAN OUTLINE UNBOUND — project_diff on the plan missed a "
                "large ink cluster (" + where + "). A printed section "
                "number is not a shape. Call ink_probe mode='rays' on the "
                "SAME plan region / part_box, centre on the missed cluster; "
                "if sd is loose the void is not a circle/rect — trace the "
                "outline (clover, kidney, scallop), do not invent a "
                "square/cone funnel. Then cut, then project_diff again.")

    def _binds_plan_miss(self, args):
        """ink_probe counts as plan bind only if it measures the miss."""
        if not isinstance(args, dict):
            return False
        if str(args.get("mode") or "") != "rays":
            return False
        pd = getattr(self, "_project_diff", None)
        if not isinstance(pd, dict) or pd.get("axis") != "top":
            return False
        miss = self._large_miss_clusters(pd)
        if not miss:
            return False
        centre = args.get("centre")
        if centre is not None and len(centre) >= 2:
            try:
                cx, cy = float(centre[0]), float(centre[1])
            except (TypeError, ValueError):
                cx = cy = None
            if cx is not None:
                for c in miss:
                    at = c.get("at_mm") or [None, None]
                    try:
                        ax, ay = float(at[0]), float(at[1])
                    except (TypeError, ValueError, IndexError):
                        continue
                    if abs(cx - ax) <= 40.0 and abs(cy - ay) <= 40.0:
                        return True
        # Same crop as the disagreeing plan project_diff also counts —
        # model may ray from the part centre covering the clover.
        preg = pd.get("region")
        areg = args.get("region")
        if preg is not None and areg is not None:
            try:
                if [float(x) for x in preg] == [float(x) for x in areg]:
                    return True
            except (TypeError, ValueError):
                pass
        return False

    def _silhouette_complaint(self):
        """Bind-then-verify at export: project_diff vs the sheet ink.

        Gen only. Once-only census, not a lock. Skip after a real fold —
        v8's overlay of the unfold froze 103. Skip edit entirely.
        """
        if self.mode != "gen" or not self.png:
            return None
        if getattr(self, "_sheet_profile_called", False):
            return None
        pd = getattr(self, "_project_diff", None)
        if not isinstance(pd, dict):
            return ("SHEET NOT COMPARED — you read callouts and built, but "
                    "you have not projected this solid onto the drawing. "
                    "Call project_diff on the plan view (same region / "
                    "part_box as grid). coverage = ink you explained; "
                    "excess = edges you invented (a tab where the sheet "
                    "notches, a fin where none). A printed number is not a "
                    "feature until the ink matches.")
        if pd.get("built_at") != getattr(self, "_build_n", 0):
            return ("SHEET COMPARE IS STALE — last project_diff was before "
                    "the current execute. Call it again on this solid.")
        mm = self._overlay_mismatch()
        if not mm:
            return None
        bits, pd = mm
        inv = [c for c in (pd.get("clusters_mm") or [])
               if isinstance(c, dict) and c.get("kind") == "invented"][:2]
        miss = self._large_miss_clusters(pd)[:2] or [
            c for c in (pd.get("clusters_mm") or [])
            if isinstance(c, dict) and c.get("kind") == "missed"][:2]
        extra = ""
        if inv:
            extra += " Invented " + ", ".join(
                str(c.get("size_mm")) + "@" + str(c.get("at_mm"))
                for c in inv) + "."
        if miss:
            extra += " Missed " + ", ".join(
                str(c.get("size_mm")) + "@" + str(c.get("at_mm"))
                for c in miss) + "."
        probe = getattr(self, "_ink_probe", None)
        fit = (probe or {}).get("fit") if isinstance(probe, dict) else None
        if isinstance(fit, dict) and fit.get("sd_mm") is not None:
            try:
                sd = float(fit["sd_mm"])
            except (TypeError, ValueError):
                sd = None
            if sd is not None and sd > 0.2:
                extra += (f" Last ink_probe rays sd={sd:.2f} mm — that "
                          "outline is not a circle; trace it.")
        elif not getattr(self, "_ink_probed", False):
            extra += (" ink_probe the cluster (rays, accept sd ~0.2 mm; "
                      "spans name which ink a number covers). TYP is a "
                      "count, never a position.")
        return ("SOLID DOES NOT MATCH THE INK — " + "; ".join(bits) + extra
                + " Cut invented clusters (boss where the sheet is a "
                "notch) and add missed ones, then project_diff again.")

    def _census_gate(self):
        """Run the THRU/BLIND census against the live solid. Returns
        (complaints, holes_count) or (None, 0) when it cannot run."""
        if not self.dims:
            return None, 0
        t = self._bd_tools().get("find_holes")
        if t is None:
            return None, 0
        try:
            r = t.fn()
            data = json.loads(r) if isinstance(r, str) else r
            holes = data.get("holes", [])
        except Exception:
            return None, 0
        return self.thru_blind_complaints(self.dims, holes), len(holes)

    def _face_census(self):
        """Face types of the live solid, flagging approximated surfaces.

        Fixture 104 shipped a revolved dome where the sheet dimensions a
        flat-floored recess; the hand-built part holding the best score there
        has zero revolution faces. A count is a fact, not a critique, and it
        costs one pass over the faces at export only.
        """
        from collections import Counter
        tmp = self.work / "_census.step"
        try:
            self.bd._resolve_session().export_file(str(tmp), "step")
            from build123d import import_step
            shape = import_step(str(tmp))
            c = Counter()
            for f in shape.faces():
                try:
                    c[f.geom_type.name] += 1
                except Exception:
                    c["UNKNOWN"] += 1
        except Exception:
            return None
        soft = {k: n for k, n in c.items()
                if k in ("REVOLUTION", "BSPLINE", "BEZIER", "OFFSET",
                         "EXTRUSION", "UNKNOWN")}
        msg = "face types: " + ", ".join(f"{k}={n}"
                                         for k, n in sorted(c.items()))
        if soft:
            msg += ("\nNON-ANALYTIC FACES PRESENT: "
                    + ", ".join(f"{k}={n}" for k, n in sorted(soft.items()))
                    + ". These come from lofts, sweeps, revolves, taper or "
                      "offset. If the drawing shows only lines, arcs, cones "
                      "and rounds, each one is a feature that was "
                      "approximated instead of built — find it and rebuild it "
                      "from the printed geometry.")
        return msg

    @staticmethod
    def _refuse_file_load(code):
        """Execute builds solids. It must not open another fixture's STEP."""
        if not code or not isinstance(code, str):
            return None
        import ast
        try:
            tree = ast.parse(code)
        except SyntaxError:
            return None
        load = {"import_step", "import_brep", "import_stl", "import_svg",
                "load", "read_step"}
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            fn = node.func
            name = fn.id if isinstance(fn, ast.Name) else (
                fn.attr if isinstance(fn, ast.Attribute) else "")
            if name not in load:
                continue
            for a in list(node.args) + [
                    kw.value for kw in (node.keywords or [])]:
                if isinstance(a, ast.Constant) and isinstance(a.value, str):
                    v = a.value.lower()
                    if any(tok in v for tok in (
                            ".step", ".stp", ".stl", ".brep", "/", "\\")):
                        return {"error":
                                "CLEAN ROOM — execute builds from code. "
                                "Loading a STEP/STL from disk is refused."}
        return None

    def _part_recipe(self, args):
        from cadai import freecad as fc
        from cadai.doc.model import DocError, normalize_document
        try:
            recipe = normalize_document(args.get("recipe") or {})
        except DocError as e:
            return {"error": f"recipe: {e}"}
        if not fc.available():
            return {"error": "FreeCAD is not installed on this host"}
        fcstd = self.work / "part.FCStd"
        try:
            r = fc.create(recipe, fcstd, self.work / "_fc_out")
        except fc.FreeCADError as e:
            return {"error": f"FreeCAD: {e}"}
        breps = list(((r.get("exports") or {}).get("brep") or {}).values())
        if not breps:
            return {"error": "FreeCAD built nothing solid",
                    "errors": r.get("errors")}
        (self.work / "recipe.json").write_text(
            json.dumps(recipe, indent=1), encoding="utf-8")
        # Load through his execute directly: this is our own fresh build,
        # not a file the model picked (the clean-room refusal is for that).
        # BREP is OpenCascade's native format — exact, no STEP translation.
        code = ("from build123d import import_brep, Compound\n"
                f"_parts = [import_brep(p) for p in {breps!r}]\n"
                "result = _parts[0] if len(_parts) == 1 else Compound(_parts)\n")
        t = self._bd_tools().get("execute")
        loaded = t.fn(code=code) if t else {"error": "no execute tool"}
        self._build_n = getattr(self, "_build_n", 0) + 1
        self._recipe_n = self._build_n
        self.built_once = True
        self.looks_since_build = 0
        tree = r.get("tree") or {}
        return {"built": True, "fcstd": str(fcstd),
                "feature_errors": r.get("errors") or {},
                "bodies": [{"label": b["label"], "size_mm": b["size_mm"],
                            "steps": [f"{f['label']}: {f['summary']}"
                                      + (f" [{f['status']}: {f['message']}]"
                                         if f["status"] != "ok" else "")
                                      for f in b["features"]]}
                           for b in tree.get("bodies", [])],
                "session": loaded if isinstance(loaded, dict) else str(loaded)[:400]}

    def _call_ours(self, name, args):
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
            r = see.ink_probe(self.png, args.get("region"),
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
            # needs the live solid on disk, same round-trip as depth_map
            tmp = self.work / "_pd.step"
            try:
                self.bd._resolve_session().export_file(str(tmp), "step")
            except Exception as e:
                return {"error": f"no solid to project yet "
                                 f"({type(e).__name__})"}
            if not tmp.exists():
                return {"error": "session wrote no STEP; build a solid first"}
            r = see.project_diff(str(tmp), self.png, args.get("region"),
                                    args.get("axis", "top"),
                                    args.get("mm_wide"),
                                    args.get("mm_tall"),
                                    args.get("part_box"))
            if isinstance(r, dict) and "error" not in r:
                self._project_diff = {
                    "coverage": r.get("coverage"),
                    "excess": r.get("excess"),
                    "outer_excess": r.get("outer_excess"),
                    "clusters_mm": r.get("clusters_mm"),
                    "built_at": getattr(self, "_build_n", 0),
                    "axis": args.get("axis", "top"),
                    "region": args.get("region"),
                    "part_box": args.get("part_box"),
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
            from cadai import build_tools as bt
            try:
                return {"snippet": bt.defeature_snippet(
                            var=args.get("var", "part"),
                            surface_type=args["surface_type"],
                            radius=args.get("radius"),
                            minor_radius=args.get("minor_radius"),
                            zmin=args.get("zmin"), zmax=args.get("zmax")),
                        "note": ("Run this via execute() with your solid in "
                                 "the named variable. It asserts one valid "
                                 "solid and prints the volume delta; verify "
                                 "the delta against your analytic prediction "
                                 "(convex blend removed -> volume RISES by "
                                 "the corner ring; concave -> falls).")}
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
            new = [d for d in args.get("dims", []) if "v" in d]
            have = {round(d["v"], 3) for d in self.dims}
            self.dims += [d for d in new if round(d["v"], 3) not in have]
            (self.work / "dims.json").write_text(
                json.dumps(self.dims, indent=1), encoding="utf-8")
            return {"recorded": len(self.dims)}
        # Only the drawing-reading tools need the PNG. depth_map measures the
        # SESSION, and edit fixtures have no drawing — the guard sat above all
        # three and killed depth_map on every editing fixture.
        if name in ("see_drawing", "grid", "find_circles", "sheet_map",
                    "project_diff", "ink_probe") and not self.png:
            return {"error": "this fixture has no drawing"}
        if name == "sheet_map":
            # DELIBERATELY OUTSIDE BOTH LOOKING GATES. It returns no image, so
            # it costs a fraction of what a crop costs, and its whole purpose is
            # to stop the sixteen pictures being spent on the wrong rectangles.
            # Counting it against the budget would price the map like the trip.
            return see.sheet_map(self.png, args.get("region"),
                                 int(args.get("tiles", 4)))
        if name == "see_drawing":
            return see.crop(self.png, args.get("region"),
                            args.get("layer", "geometry"))
        if name == "grid":
            return see.grid(self.png, args.get("region"), args.get("mm_wide"),
                            args.get("mm_tall"), args.get("part_box"),
                            args.get("step_mm", 50), args.get("layer", "part"))
        if name == "find_circles":
            return see.find_circles(self.png, args.get("region"),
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
            return see.depth_map(str(tmp))
        return {"error": f"unrouted tool {name}"}

    def to_content(self, r):
        if isinstance(r, str):
            return [{"type": "text", "text": r[:16000]}]
        if not isinstance(r, dict):
            return [{"type": "text", "text": str(r)[:16000]}]
        img = r.pop("_image", None)
        blocks = []
        if img:
            blocks.append({"type": "image", "data": img,
                           "mimeType": "image/png"})
        # worked_example payloads must arrive WHOLE. The 16k clamp cut 139's
        # 21,460-char example at 74.9% — losing the window section, the
        # pocket table and the use-this-directly flag — and the run
        # faithfully built only what it was shown (8.2mm mean vs a script
        # that reproduces the reference exactly). Emit `source` as its own
        # unclamped block, flag first so it survives regardless of size.
        src = r.pop("source", None)
        if r:
            blocks.append({"type": "text",
                           "text": json.dumps(r, indent=1, default=str)[:16000]})
        if src is not None:
            blocks.append({"type": "text", "text": str(src)})
        return blocks or [{"type": "text", "text": "(no output)"}]

    def handle(self, msg):
        m = msg.get("method")
        if m == "initialize":
            self.reset_session()   # no-op on the first initialize
            return {"protocolVersion": PROTOCOL,
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "cad-harness-c", "version": "1"}}
        if m == "tools/list":
            return {"tools": self.tools}
        if m == "tools/call":
            p = msg.get("params") or {}
            name = p.get("name")
            try:
                r = self.call(name, p.get("arguments") or {})
            except MemoryError:
                # The job object refused an allocation. Do not serve on: the
                # session is wedged at the cap, and every byte past it fought
                # Windows for commit six bugchecks ago. Die alone, loudly.
                log(f"{name}: MemoryError at the "
                    f"{os.environ.get('HARNESS_MEM_CAP_GB', '12')} GB cap — "
                    "dying so Windows does not")
                os._exit(70)
            except Exception as e:
                log(f"{name} raised: {e}")
                return {"content": [{"type": "text",
                                     "text": f"{type(e).__name__}: {e}\n"
                                             + traceback.format_exc(limit=4)}],
                        "isError": True}
            finally:
                die_if_wedged(name)   # runs on the error path too
            log(f"{name} ok")
            return {"content": self.to_content(r)}
        if m == "ping":
            return {}
        return None if msg.get("id") is None else {}


def main():
    # DIE ALONE, NOT WITH WINDOWS. OCCT runs in this process by design, so a
    # runaway build used to grow until the machine fell over: python.exe at
    # 52-62 GB of commit, then bugcheck 0xEF, six times in nine days. The job
    # object makes the kernel refuse the next allocation instead; the
    # MemoryError path in handle() and the die_if_wedged watchdog turn that
    # refusal into a clean solo death whatever shape it arrives in.
    # Proof: scripts/check_memcap.py. HARNESS_MEM_CAP_GB=0 disables.
    global CAP_BYTES
    CAP_BYTES, capmsg = cap_default()
    log(capmsg)
    srv = Server()
    try:
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except Exception:
                continue
            result = srv.handle(msg)
            if msg.get("id") is None:
                continue
            out = {"jsonrpc": "2.0", "id": msg["id"]}
            if result is None:
                out["error"] = {"code": -32601, "message": f"unknown {msg.get('method')}"}
            else:
                out["result"] = result
            sys.stdout.write(json.dumps(out) + "\n")
            sys.stdout.flush()
    except MemoryError:
        # Outside any tool call — serialising a huge result, reading a huge
        # line. Same cap, same answer.
        log("MemoryError outside a tool call — dying so Windows does not")
        os._exit(70)


if __name__ == "__main__":
    main()
