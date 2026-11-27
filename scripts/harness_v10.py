"""v10 — clean-room drawing-to-STEP and declared-STEP editing harness.

One in-process build123d-mcp session supplies geometry tools. Our tools add
multi-sheet drawing inspection, dimension records, outline binding and
depth checks. Generation banks a valid floor early, then reports missing
feature families and section/outline disagreement before the final write.
Editing loads only the declared starting STEP and preserves its baseline.

Environment:
    HARNESS_PNG         primary drawing (legacy single-sheet fallback)
    HARNESS_DRAWINGS    JSON list of every declared drawing, in sheet order
    HARNESS_INPUT_STEP  declared starting STEP for editing
    HARNESS_INSTRUCTION_SHA256  identity of the exact declared edit instruction
    HARNESS_OUT         final STEP path
    HARNESS_WORK        current-run artifacts and complete tool transcript
"""

import gc
from copy import deepcopy
import base64
import hashlib
import json
import math
import os
import re
import sys
import tempfile
import traceback
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# REQUIRED HERE, NOT A BEHAVIOUR CHANGE. The server is spawned as a bare
# subprocess and does not inherit vendor_v10/ on sys.path, so build123d fails to
# import and the tool list comes back EMPTY while the process reports success.
import os as _os
_vendor = str(ROOT / "vendor_v10")
_pp = _os.environ.get("PYTHONPATH", "")
if _vendor not in _pp.split(_os.pathsep):
    _os.environ["PYTHONPATH"] = _vendor + (_os.pathsep + _pp if _pp else "")
if _vendor not in sys.path:
    sys.path.insert(0, _vendor)
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))
# vendor_v10/ FIRST so build123d_mcp resolves to our vendored 0.3.90 (Apache 2.0,
# NOTICE.md alongside), not whatever pip has. The harness must be one artifact.
sys.path.insert(0, str(ROOT / "vendor_v10"))
from cadai.v10.source_imports import pin_scripts
pin_scripts(ROOT)

# Must be set BEFORE build123d_mcp.server is imported, or it decides to use a
# worker subprocess at import time and the sandbox kills it.
os.environ.setdefault("BUILD123D_IN_PROCESS", "1")

from cadai.memcap import cap_default, process_commit_bytes

PROTOCOL = "2024-11-05"

CAP_BYTES = None   # set in main(); None = cap absent, watchdog off


class PendingRequirementPublication(ValueError):
    def __init__(self, state):
        super().__init__("Requirement publication is incomplete; retry the update without dropping recorded obligations")
        self.state = state


def log(msg):
    print(f"[harness_v10] {msg}", file=sys.stderr, flush=True)


def tool_cache_path():
    return Path(os.environ.get("HARNESS_TOOL_CACHE") or ROOT / "results" / "_v10_tools.json").absolute()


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
    "publish_verification": {
        "description": "Publish one source-derived verification plan without a separate model turn per ledger. Supply exactly one of plan or plan_variable (an existing JSON-safe source-data dict prepared with analyze). Optional keys features, sections, dimensions, requirements and edit_preservation contain the same arguments as record_features, record_sections, record_dimensions, record_requirements and compare_edit_material. Optional reconcile is an explicit list of existing requirement IDs to reconcile after current checks. Source expectations are never inferred from CAD or automatically waived. Each stage uses the normal strict validators and banked checks; earlier published obligations persist if a later stage fails. Returns completed stages, saved evidence and the next workflow action. A failed plan is partial publication, not verified completion. Call completion_status after successful reconciliation.",
        "schema": {"type": "object", "properties": {
            "plan_variable": {"type": "string", "pattern": "^[A-Za-z][A-Za-z0-9_]*$"},
            "plan": {"type": "object", "additionalProperties": False, "properties": {
                **{key: {"type": "object"} for key in ("features", "sections", "dimensions", "requirements", "edit_preservation")},
                "reconcile": {"type": "array", "minItems": 1, "items": {"type": "string"}}}}}}},
    "analyze": {
        "description": "Calculate source-data variables before construction, or inspect existing CAD without constructing or changing shapes. Runs Python on the same live worker and proves exact native state identity, including a known empty session, before/after. Unchanged analysis retains the revision. Creating a named Shape, replacing geometry, changing registry/annotations, an execution error or unproved identity fails and invalidates the revision. Use execute for construction/repairs, inspect_geometry for typed geometry facts and record_*_variable for source-data publication. Analysis is not verification or permission to waive a source detail.",
        "schema": {"type": "object", "required": ["code"], "properties": {"code": {"type": "string"}}}},
    "reconcile_requirements": {
        "description": "After reviewing the source and running fresh banked checks, explicitly reconcile existing requirement IDs without retyping their source text or bindings. All linked native checks and owned numerical readings must be current and consistent; otherwise no requirement is updated. This does not alter expectations, repair geometry, waive uncertainty or assert full drawing coverage. Reconcile jointly owned readings together. Use record_requirements for new or corrected interpretations.",
        "schema": {"type": "object", "required": ["ids"], "properties": {
            "ids": {"type": "array", "minItems": 1, "maxItems": 2048,
                    "items": {"type": "string"}}}}},
    "read_tool_evidence": {
        "description": "Read exact paginated JSON from a large tool reply's full_report receipt. Supply its evidence_id and sha256. pointer is an RFC 6901 JSON pointer, such as /sections/0/primitives; empty reads the root. offset/limit page the selected JSON text by characters; follow next_offset until null. No arbitrary file path. This is historical evidence, not current verification or completion approval. verification_issues provides current bank-bound repair evidence.",
        "schema": {"type": "object", "required": ["evidence_id", "sha256"], "properties": {
            "evidence_id": {"type": "string"}, "sha256": {"type": "string"},
            "pointer": {"type": "string"}, "offset": {"type": "integer", "minimum": 0},
            "limit": {"type": "integer", "minimum": 1, "maximum": 16000}}}},
    "inspect_geometry": {
        "description": "Our typed, read-only geometry inspection. source='live' resolves a named Python variable first, then the registry, or the current shape. source='input' inspects the private declared edit baseline independently of a mutable original variable; do not combine it with object_name. Summary gives validity, counts, volume, area and box. Paginate faces/edges with optional geometry_type filtering and include_adjacency=true for bounded native incident edges/faces and neighbor analytic facts; read complete/status before assuming all neighbors were returned. Seams may repeat one face, rather than joining two faces. Returns zero-based indices and native_content_sha256 for exact apply_defeature/apply_fillet selection; re-inspect after changes or recovery. Indices belong to this reported source. Unknowns stay explicit. Adjacency does not establish tangency, design intent or full feature coverage; cylindrical faces are not automatically holes.",
        "schema": {"type": "object", "properties": {
            "object_name": {"type": "string"},
            "source": {"type": "string", "enum": ["live", "input"]},
            "include_adjacency": {"type": "boolean"},
            "kind": {"type": "string", "enum": ["summary", "faces", "edges"]},
            "geometry_type": {"type": "string"},
            "offset": {"type": "integer", "minimum": 0},
            "limit": {"type": "integer", "minimum": 1, "maximum": 128}}}},
    "record_requirements": {
        "description": "Supply exactly one of entries or entries_variable. The variable names source-derived JSON data built by execute, copied without printing/retyping. "
             "Maintain this run's drawing/edit requirement inventory, including uncertain families. Entries merge by stable id and never silently disappear. Keep each id's source, requirement text, checks and dimension_ids stable during status updates. Changing their meaning requires a correction explanation and an unresolved status first; prior readings are retained in history. dimension_ids owns the stable ids returned by record_dimensions; every recorded geometric reading needs checked owners. checks links whole feature families, whole sections, protected points or outside-region material preservation to harness-owned reports on the banked STEP. A checked declaration needs a summary, but prose alone cannot resolve it: every linked check must be current and consistent. Omitted checks and dimension_ids retain previous bindings. Missing/unsupported evidence remains unresolved. Ownership does not establish correct numerical or semantic association; complete drawing coverage and interpretation remain caller assertions.",
        "schema": {"type": "object", "properties": {
            "entries_variable": {"type": "string", "pattern": "^[A-Za-z][A-Za-z0-9_]*$"},
            "entries": {"type": "array", "items": {"type": "object", "required": ["id", "source", "requirement", "status"], "properties": {
                "id": {"type": "string"},
                "source": {"type": "object", "required": ["sheet", "view"], "properties": {
                    "sheet": {"oneOf": [{"type": "integer", "minimum": 1}, {"type": "string", "enum": ["edit_instruction"]}]},
                    "view": {"type": "string"}}},
                "requirement": {"type": "string"},
                "status": {"type": "string", "enum": ["pending", "built", "checked", "blocked"]},
                "evidence": {"type": "string"},
                "dimension_ids": {"type": "array", "maxItems": 2048, "items": {"type": "string"},
                                  "description": "Own the stable ids returned by record_dimensions. Every recorded geometric reading needs current checked owners."},
                "checks": {"type": "array", "maxItems": 64, "items": {"oneOf": [
                    {"type": "object", "required": ["kind", "id"], "additionalProperties": False,
                     "properties": {"kind": {"type": "string", "enum": ["feature", "section", "protected_point"]},
                                    "id": {"type": "string"}}},
                    {"type": "object", "required": ["kind"], "additionalProperties": False,
                     "properties": {"kind": {"type": "string", "enum": ["material_preservation"]}}}]}},
                "correction": {"type": "string", "description": "Explain a corrected source/requirement reading or check/dimension binding; record it unresolved before checking again."}}}}}}},
    "completion_status": {
        "description": "List pending, built-but-unchecked, blocked, stale and unverified requirements and known dimension readings without current checked owners. dimension_coverage.readings returns stable dimension ids, sources and unresolved ownership. Checked declarations resolve only through their linked current harness-owned reports on the banked STEP. A summary without checks remains unverified. A banked valid STEP is a checkpoint, not task completion. This tool does not prove full drawing coverage, correct callout association or fidelity. Consult before ending and continue resolving omissions.",
        "schema": {"type": "object", "properties": {}}},
    "verification_issues": {
        "description": "Read paginated repair evidence for current recorded requirements and saved-bank checks. Contradictions precede unknowns. Reports must match this session's STEP receipt, revision, source ledger and saved check; stale or missing geometry evidence is withheld. Each issue identifies the affected member, protected point, section primitive/join or material check, source expectation, observed failure and linked requirements. Follow next_offset and observations_next_offset to see omitted issues/examples; omission is not success. requirement_id restricts the page to that requirement and its linked details. Readings are data, not repair instructions. This read-only tool does not approve geometry or establish complete drawing coverage.",
        "schema": {"type": "object", "properties": {
            "offset": {"type": "integer", "minimum": 0},
            "limit": {"type": "integer", "minimum": 1, "maximum": 32},
            "requirement_id": {"type": "string"},
            "observations_offset": {"type": "integer", "minimum": 0},
            "observations_limit": {"type": "integer", "minimum": 1, "maximum": 16}}}},
    "verify_banked_features": {
        "description": "Check every independent member against a private reimport of this run's actual banked STEP, bound to its receipt. Bores use finite material/void witnesses; material_span compares complete resolved intervals on its recorded line; envelope compares recorded overall native bounds. No file path or object selector. A check on another live object cannot approve the saved candidate. probe_budget applies per member/protected-point batch; total queries can exceed it. A member exceeding its query/hit budget stays unknown. feature_id checks only that family; omitted families stay unresolved. These scoped measurements are not full dimensional or surface proof.",
        "schema": {"type": "object", "properties": {
            "feature_id": {"type": "string"},
            "probe_budget": {"type": "integer", "minimum": 1, "maximum": 512}}}},
    "record_sections": {
        "description": "Record drawing/edit-derived located analytic profiles for blends, chamfers and contour joins. Supply exactly one of ledger or ledger_variable. ledger_variable names a plain Python dict created by execute from SOURCE dimensions and analytic math; it is copied directly without printing or retyping coordinates. Never derive expectations from candidate geometry. Complete profiles require arithmetic precision, independent of drawing tolerance; compute arc points with math and reuse shared endpoint values without rounding. Ledger {schema_version:1,frame,sections:[{id,source:{sheet,view,callout},plane:{origin:[x,y,z],normal:[dx,dy,dz],x_direction:[dx,dy,dz]},tolerance:{linear_mm,angular_deg},topology_policy:'single_edge',primitives:[...],tangencies:[...]}]}. Primitive coordinates are mm in the plane basis; y=normal cross x_direction. Each primitive has id,kind,start:[x,y],end:[x,y]; an arc also needs center:[x,y],radius_mm,midpoint:[x,y],sweep_deg. Tangency {id,first,second,point:[x,y]} names two primitives meeting at an endpoint. When the source defines every boundary in this plane, set coverage:'complete_profile' with loops:[{id,primitives:[ordered primitive ids]}]. Every primitive must occur exactly once in forward closed loops; a full circle is its own loop. This also checks every native edge and strict loop closure; extra resolved boundaries contradict the reading. Omitted coverage or located_details checks only recorded details. Use declared geometry/datum and justified tolerances, not measured candidate values. Partial updates retain omitted sections. Changes to a section's curves, plane, coverage, loops, source or tolerance require correction {reason,source:{sheet,view,callout}}. retire lists explicitly corrected-away section ids with that correction. Readings and section choice remain caller assertions; this does not prove full drawing coverage.",
        "schema": {"type": "object", "properties": {
            "ledger_variable": {"type": "string", "pattern": "^[A-Za-z][A-Za-z0-9_]*$"},
            "ledger": {"type": "object", "required": ["schema_version", "frame", "sections"],
                       "properties": {
                "schema_version": {"type": "integer", "enum": [1]},
                "frame": {"type": "string"},
                "sections": {"type": "array", "maxItems": 32, "items": {
                    "type": "object", "required": ["id", "source", "plane", "tolerance", "topology_policy", "primitives"],
                    "properties": {
                        "id": {"type": "string"},
                        "source": {"type": "object", "required": ["sheet", "view", "callout"], "properties": {
                            "sheet": {"oneOf": [{"type": "integer", "minimum": 1}, {"type": "string", "enum": ["edit_instruction"]}]},
                            "view": {"type": "string"}, "callout": {"type": "string"}}},
                        "plane": {"type": "object", "required": ["origin", "normal", "x_direction"],
                                  "properties": {key: {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3}
                                                 for key in ("origin", "normal", "x_direction")}},
                        "tolerance": {"type": "object", "required": ["linear_mm", "angular_deg"], "properties": {
                            "linear_mm": {"type": "number", "minimum": 0.000000001, "maximum": 1},
                            "angular_deg": {"type": "number", "exclusiveMinimum": 0, "maximum": 5}}},
                        "topology_policy": {"type": "string", "enum": ["single_edge"]},
                        "coverage": {"type": "string", "enum": ["located_details", "complete_profile"]},
                        "loops": {"type": "array", "minItems": 1, "maxItems": 256, "items": {
                            "type": "object", "required": ["id", "primitives"], "properties": {
                                "id": {"type": "string"},
                                "primitives": {"type": "array", "minItems": 1, "maxItems": 256,
                                               "items": {"type": "string"}}}}},
                        "primitives": {"type": "array", "minItems": 1, "maxItems": 256, "items": {
                            "type": "object", "required": ["id", "kind", "start", "end"], "properties": {
                                "id": {"type": "string"}, "kind": {"type": "string", "enum": ["line", "arc"]},
                                **{key: {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2}
                                   for key in ("start", "end", "center", "midpoint")},
                                "radius_mm": {"type": "number", "exclusiveMinimum": 0},
                                "sweep_deg": {"type": "number", "exclusiveMinimum": 0, "maximum": 360}}}},
                        "tangencies": {"type": "array", "maxItems": 256, "items": {
                            "type": "object", "required": ["id", "first", "second", "point"], "properties": {
                                "id": {"type": "string"}, "first": {"type": "string"}, "second": {"type": "string"},
                                "point": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2}}}}}}}}},
            "correction": {"type": "object", "required": ["reason", "source"], "properties": {
                "reason": {"type": "string"},
                "source": {"type": "object", "required": ["sheet", "view", "callout"], "properties": {
                    "sheet": {"oneOf": [{"type": "integer", "minimum": 1}, {"type": "string", "enum": ["edit_instruction"]}]},
                    "view": {"type": "string"}, "callout": {"type": "string"}}}}},
            "retire": {"type": "array", "items": {"type": "string"}}}}},
    "verify_sections": {
        "description": "Check every recorded located analytic line/arc and declared endpoint tangency on the current or named solid. Distinct expectations need distinct actual section edges; reversed orientation is accepted. complete_profile also requires every native boundary to match one declared primitive and every closed loop join to resolve. Extra resolved boundaries contradict the source; unsupported, split, truncated or under-resolved data stays unknown. Full-circle seam phase is arbitrary in complete profiles. Wrong radius/location/span or sharp replacement contradicts the reading. Native failure and coincident/tangent planes stay unknown. No curve fitting or automatic alignment. This proves only the recorded section planes and details; live checks cannot approve the saved STEP.",
        "schema": {"type": "object", "properties": {"object_name": {"type": "string"}}}},
    "verify_banked_sections": {
        "description": "Check every recorded section detail and declared complete profile against a private reimport of this run's receipt-verified saved STEP. No file path or object selector. Completion requires a fresh complete consistent report once section expectations are recorded, including complete-profile boundary counts, correspondence and loop joins; unknown or contradicted details remain unresolved. Tolerances and section planes are source readings, not full surface proof.",
        "schema": {"type": "object", "properties": {}}},
    "compare_edit_material": {
        "description": "Editing only: our read-only material comparison between the private declared-input baseline and a receipt-verified reimport of this run's banked STEP. Declare 1-16 intended edit boxes in the unchanged input datum, each {id,min:[x,y,z],max:[x,y,z],source:{sheet,view,callout}}. The first request records the policy; later changes to regions, frame or tolerance require a sourced correction, retain the old policy and stale requirement checks. Reports are bound to that policy and saved STEP. Reports added and removed material separately, including their volumes and bounds outside the union of those boxes. Equal total volume cannot hide a removal balanced by an addition. No-op material changes are reported separately. status consistent means only outside material change is within the numerical volume_tolerance in mm3; it does not validate changes inside boxes or prove edit intent. Boolean failure/warnings stay unknown. Do not enlarge boxes or numerical tolerance to absorb an unintended change.",
        "schema": {"type": "object", "required": ["regions", "frame"], "properties": {
            "frame": {"type": "string", "description": "Explicit unchanged input datum; no automatic alignment."},
            "volume_tolerance": {"type": "number", "exclusiveMinimum": 0,
                                 "description": "Numerical material-volume tolerance in mm3, default 0.000001; not a linear tolerance."},
            "correction": {"type": "object", "required": ["reason", "source"], "properties": {
                "reason": {"type": "string"},
                "source": {"type": "object", "required": ["sheet", "view", "callout"], "properties": {
                    "sheet": {"oneOf": [{"type": "integer", "minimum": 1}, {"type": "string", "enum": ["edit_instruction"]}]},
                    "view": {"type": "string"}, "callout": {"type": "string"}}}},
                "description": "Required when changing previously recorded regions, frame or tolerance; explain the corrected instruction/drawing reading."},
            "regions": {"type": "array", "minItems": 1, "maxItems": 16, "items": {
                "type": "object", "required": ["id", "min", "max", "source"], "properties": {
                    "id": {"type": "string"},
                    "min": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
                    "max": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
                    "source": {"type": "object", "required": ["sheet", "view", "callout"], "properties": {
                        "sheet": {"oneOf": [{"type": "integer", "minimum": 1}, {"type": "string", "enum": ["edit_instruction"]}]},
                        "view": {"type": "string"}, "callout": {"type": "string"}}}}}}}}},
    "list_drawings": {
        "description": "List every declared drawing sheet. Read each with see_drawing(sheet=N) before building; details on later sheets are part of the task.",
        "schema": {"type": "object", "properties": {}}},
    "load_input": {
        "description": "Editing only: load this fixture's declared starting STEP as original, once. It becomes the current solid. Validate and bank it before editing; keep original for compare(). No path argument and no other file is loaded.",
        "schema": {"type": "object", "properties": {}}},
    "recover_candidate": {
        "description": "After a session restart or crash, recover only this run's last banked output STEP, verified against its banking receipt. No path argument. Rebinds part/result and the recovered object for incremental execute calls, and restores the declared input baseline for edits. Prior checks become stale; recheck and bank again. STEP recovery preserves geometry, not Python construction variables or a feature tree.",
        "schema": {"type": "object", "properties": {}}},
    "see_drawing": {
        "description":
            "ZOOM AND CLEAN ONE VIEW OF THE DRAWING. These sheets draw the part "
            "at about 16% contrast while the callouts are near-black, so on the "
            "raw image the geometry is the faintest ink on the page and most of "
            "it does not survive the resize. This splits the ink for the region "
            "you name and binarises before resizing. layer='part' also removes "
            "CONSTRUCTION geometry, which can enclose the part without being "
            "part of it. Use it to READ dimensions and see "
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
            "A tessellated projected height envelope: top surface, underside "
            "and their separation. The legacy wall_mm label means top-minus-bottom, "
            "not summed material thickness. Internal cavities, undercuts and "
            "disconnected layers can share the same envelope. Use this as a "
            "visual diagnostic; verify located walls, floors and voids with "
            "source-derived sections or material_span checks on the banked STEP.",
        "schema": {"type": "object", "properties": {}}},
    "describe_hole": {
        "description":
            "EVERY FACE COUPLED TO A HOLE WALL, with the rebuild rule that "
            "couples it. Call this BEFORE resizing, moving or removing any "
            "bore: a mouth fillet's torus has Rmaj = wall_R + rmin, so "
            "resizing the wall REQUIRES rebuilding that torus at the new "
            "radius; keeping its old radius can leave an unintended ledge. "
            "Give the bore diameter; get the wall faces plus every "
            "adjacent torus/cone/plane with its coupling constraint spelled "
            "out. Operates on the live session solid.",
        "schema": {"type": "object", "required": ["diameter"],
                   "properties": {"diameter": {"type": "number"},
                                  "tol": {"type": "number"}}}},
    "ink_probe": {
        "description":
            "MEASURE THE INK ITSELF, in millimetres. Three modes. "
            "circles: measured candidate centres/radii and repeated patterns; "
            "confirm each against its printed callout. rays: a fan from centre="
            "[x_mm,y_mm]; each ray reports where it first crosses a stroke "
            "(stroke-centred), plus mean/sd — a tight sd (~0.2mm) ACCEPTS a "
            "number-to-feature binding, a loose one REJECTS it; narrow with "
            "r_window=[rmin,rmax]. spans: ink intervals along one scanline "
            "(scan='h' at height at_mm, or 'v' at x=at_mm), with optional "
            "expect=[predicted crossings] returning each prediction's error "
            "sorted worst-first — run it after building to check whether your "
            "features sit where the sheet draws them. Use this whenever a "
            "dimension could bind to two different features: reading the "
            "callouts correctly still leaves their feature ownership to verify. Same "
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
                       "mode": {"type": "string", "enum": ["rays", "spans", "circles"]},
                       "centre": {"type": "array",
                                  "items": {"type": "number"}},
                       "n_rays": {"type": "number"},
                       "r_window": {"type": "array",
                                    "items": {"type": "number"},
                                    "description": "[min,max] radius in rays mode, diameter in circles mode."},
                       "scan": {"type": "string", "enum": ["h", "v"]},
                       "at_mm": {"type": "number"},
                       "expect": {"type": "array",
                                  "items": {"type": "number"}}}}},
    "project_diff": {
        "description":
            "PROJECT YOUR SOLID BACK INTO A SHEET VIEW and diff it against "
            "the drawn ink, in numbers. This catches the failure that "
            "survives correct dimension reading: features bound to the wrong "
            "place. Disagreement appears as mismatch clusters in mm before "
            "export. Declare the view "
            "region, its axis (top/front/right), the view's mm span and a "
            "part_box. Both boxes are [x0,y0,x1,y1] fractions from 0 to 1: "
            "region is relative to the whole sheet; part_box is relative "
            "to that cropped region. Do not pass pixel or mm coordinates. "
            "Returns coverage (ink your shape "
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
                       "region": {"type": "array", "minItems": 4, "maxItems": 4,
                                  "items": {"type": "number", "minimum": 0, "maximum": 1}},
                       "axis": {"type": "string",
                                "enum": ["top", "front", "right"]},
                       "mm_wide": {"type": "number"},
                       "mm_tall": {"type": "number"},
                       "part_box": {"type": "array", "minItems": 4, "maxItems": 4,
                                    "items": {"type": "number", "minimum": 0, "maximum": 1}}}}},
    "defeature_faces": {
        "description":
            "Returns guarded code for native OCCT face removal. OCCT extends "
            "neighbouring surfaces to heal the gap, but IsDone can be true "
            "when requested faces remain. The recipe requires deletion "
            "history for every selected face and one valid solid before "
            "replacing your variable or registered shape. Returns "
            "ready-to-run code for execute(): select faces by surface_type "
            "(TORUS/CYLINDER/CONE), optional radius or minor_radius, and an "
            "optional z window; 'var' is your solid's variable name. The "
            "code prints removal history and the volume delta. These "
            "postconditions do not prove edit intent or protected geometry. "
            "Prefer apply_defeature for owned copied trials and completed "
            "failure reuse; this snippet does not reuse failures. Run one "
            "native trial per execute; check dimensions and material "
            "preservation before banking.",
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
    "apply_defeature": {
        "description":
            "Run one owned native face-removal trial on an independent copy "
            "of your editable shape variable (default part). Select either "
            "exact zero-based face_indices plus native_content_sha256 from "
            "inspect_geometry, or the surface/radius/z selectors used by "
            "defeature_faces; surface selection requires surface_type. "
            "Exact selection requires both face_indices and native_content_sha256; "
            "never mix these modes. Exact selection can "
            "separate equal-radius details at the same height. Re-inspect "
            "after changes or recovery; stale exact indices are refused. Publishes only "
            "when every selected face is deleted and one valid solid remains. "
            "Success updates the named shape and the active result variable "
            "and registry used by execution and exports. "
            "A completed no-op or partial failure leaves the source untouched. "
            "An equivalent failed trial on unchanged native content returns "
            "its prior evidence without another defeaturing Build in this "
            "CAD worker; change the effective selection, geometry or method. "
            "Raw execute and snippets bypass this failure memory. There is no CAD deadline or retry "
            "ceiling. Check dimensions and protected geometry before banking.",
        "schema": {"type": "object",
                   "additionalProperties": False,
                   "properties": {
                       "var": {"type": "string", "description": "editable shape variable or registered name, default part"},
                       "surface_type": {"type": "string", "enum": ["TORUS", "CYLINDER", "CONE", "SPHERE", "BSPLINE"]},
                       "radius": {"type": "number"}, "minor_radius": {"type": "number"},
                       "zmin": {"type": "number"}, "zmax": {"type": "number"},
                       "face_indices": {"type": "array", "minItems": 1, "maxItems": 128,
                                        "uniqueItems": True, "items": {"type": "integer", "minimum": 0}},
                       "native_content_sha256": {"type": "string", "pattern": "^[0-9a-f]{64}$"}}}},
    "apply_fillet": {
        "description":
            "Run one owned constant-radius fillet trial on an independent copy "
            "of an editable shape (default part). Select exact zero-based edge "
            "indices from inspect_geometry and pass its native_content_sha256. "
            "Record drawing/edit-derived located sections first; section_ids "
            "select the required profiles. Each selected edge needs a matching "
            "radius arc on its generated fillet face with explicit tangent joins "
            "at both endpoints. Publish only one valid solid with every selected "
            "profile and join consistent; partial, wrong-corner and unknown "
            "results leave the source active. Success updates the named shape "
            "and result bindings. Recheck all requirements and the banked STEP "
            "afterward. Selected sections do not prove full drawing coverage "
            "or preservation of other geometry. No CAD deadline or retry ceiling.",
        "schema": {"type": "object", "additionalProperties": False,
                   "required": ["radius", "edge_indices", "native_content_sha256", "section_ids"],
                   "properties": {
                       "var": {"type": "string", "description": "editable variable or registered shape, default part"},
                       "radius": {"type": "number", "exclusiveMinimum": 0},
                       "edge_indices": {"type": "array", "minItems": 1, "maxItems": 128,
                                        "uniqueItems": True, "items": {"type": "integer", "minimum": 0}},
                       "native_content_sha256": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
                       "section_ids": {"type": "array", "minItems": 1, "uniqueItems": True,
                                       "items": {"type": "string"}}}}},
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
            "can distort the specified formed section. "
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
            "does not physically touch it. Same part_box contract as grid(): "
            "declare a box you know the span of and everything is measured "
            "from its bottom-left; the calibration is checked on both axes "
            "and refuses to answer if they disagree. TWO LIMITS: detected ink "
            "radii can be biased, so match one "
            "to the nearest printed callout rather than building from it, and "
            "the COUNT is a floor rather than a census (a centre-mark cross "
            "breaks a small ring's contour). "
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
        "description": "Supply exactly one of dims or dims_variable. Record the callouts already read, then use analyze to prepare source-derived Python data without constructing geometry. Construction requires pending source requirements, planned check IDs and typed measurement bindings for recorded geometric readings. Use dims_variable for that existing source-data variable, copied without printing/retyping. "

            "Retain the callouts you have read, as data. Each has v and optional "
            "id, labels, source:{sheet,view,callout}, feature, axis and quantity. "
            "Equal numbers on different features stay separate; omitted rows and "
            "metadata on an existing id persist. dimension_coverage.readings "
            "returns stable ids, including derived ids for anonymous readings. "
            "Bind geometric ids through record_requirements.dimension_ids; they "
            "remain unresolved until every owner has current saved-STEP checks and "
            "measurement:{unit,tolerance,expression} agrees with v. Both the "
            "source expectation and observed native value must agree separately. "
            "Source nominal agreement uses arithmetic precision only; geometric "
            "tolerance applies only to the observation. "
            "Use mm, deg or count (exact count tolerance 0; otherwise positive <=1). "
            "Expression is a typed feature/section reference {kind,id,metric,...} "
            "or {op:add|subtract|distance|norm|angle,args:[expressions]}; maximum "
            "64 nodes and depth 12, with no constants or arbitrary field paths. "
            "Every leaf must belong to a linked owner's explicit checks. Use "
            "envelope bounds, material-span intervals or analytic section curves. "
            "Bore point samples do not measure exact diameter, depth or floor. "
            "Corrections or retirements require correction:{reason,source}. "
            "Correct an anonymous reading by naming its returned id. Only an "
            "explicit disposition:'annotation' with source and reason exempts "
            "a non-geometric reading. Publication and history bind these readings "
            "to the declared inputs; dims.json is a transcription mirror. "
            "Numeric binding does not prove correct callout interpretation or full coverage.",
        "schema": {"type": "object", "properties": {
            "dims_variable": {"type": "string", "pattern": "^[A-Za-z][A-Za-z0-9_]*$"},
            "dims": {"type": "array", "maxItems": 2048, "items": {"type": "object", "required": ["v"], "properties": {
                "id": {"type": "string"}, "v": {"type": "number"}, "labels": {"type": "string"},
                "source": {"type": "object", "required": ["sheet", "view", "callout"], "properties": {
                    "sheet": {"oneOf": [{"type": "integer", "minimum": 1}, {"type": "string", "enum": ["edit_instruction"]}]},
                    "view": {"type": "string"}, "callout": {"type": "string"}}},
                "disposition": {"type": "string", "enum": ["geometric", "annotation"]}, "reason": {"type": "string"},
                "measurement": {"type": "object", "required": ["unit", "tolerance", "expression"],
                    "additionalProperties": False, "properties": {
                        "unit": {"type": "string", "enum": ["mm", "deg", "count"]},
                        "tolerance": {"type": "number", "minimum": 0, "maximum": 1},
                        "expression": {"type": "object", "additionalProperties": False,
                            "description": "Typed leaf or bounded operator tree. Feature envelope extent/minimum/maximum need member_id+axis; position needs member_id+point=min|max. Material-span interval_length/gap_length/interval_start/interval_end need member_id+index; position also point=start|end. Section radius/diameter/length/sweep/vector need primitive_id; position also point=start|end|center; coordinate also point=start|end|center and world axis=x|y|z, including arc centres outside material. member_count selects a feature family without member_id. norm has one arg; other operators two; nested args use this same contract.",
                            "properties": {
                                "kind": {"type": "string", "enum": ["feature", "section"]},
                                "id": {"type": "string"}, "member_id": {"type": "string"},
                                "primitive_id": {"type": "string"},
                                "metric": {"type": "string", "enum": ["extent", "minimum", "maximum", "position",
                                    "interval_length", "gap_length", "interval_start", "interval_end", "radius",
                                    "diameter", "length", "sweep", "vector", "coordinate", "member_count"]},
                                "axis": {"type": "string", "enum": ["x", "y", "z"]},
                                "index": {"type": "integer", "minimum": 0, "maximum": 255},
                                "point": {"type": "string", "enum": ["start", "end", "center", "min", "max"]},
                                "op": {"type": "string", "enum": ["add", "subtract", "distance", "norm", "angle"]},
                                "args": {"type": "array", "minItems": 1, "maxItems": 2,
                                         "items": {"type": "object"}}}}}}}}},
            "correction": {"type": "object", "required": ["reason", "source"], "properties": {
                "reason": {"type": "string"}, "source": {"type": "object", "required": ["sheet", "view", "callout"], "properties": {
                    "sheet": {"oneOf": [{"type": "integer", "minimum": 1}, {"type": "string", "enum": ["edit_instruction"]}]},
                    "view": {"type": "string"}, "callout": {"type": "string"}}}}},
            "retire": {"type": "array", "maxItems": 2048, "items": {"type": "string"}}}}},
    "record_features": {
        "description": "Supply exactly one of ledger or ledger_variable. The variable names source-derived JSON data built by execute, copied without printing/retyping. "

            "Record drawing-derived bore families, located material spans or overall envelopes with distinct members. "
            "Bores declare centres, inward axes and depth/exit; quantity alone cannot satisfy "
            "a family. All coordinates use one named datum frame in mm. "
            "Source each family to sheet/view/callout, or edit_instruction. "
            "Blind bores require remaining floor thickness. Add material/void "
            "witness points only where the drawing specifies them. "
            "Through bores need a material witness beside the bore at an "
            "interior depth, outside its radius but within twice its radius; "
            "a remote solid cannot establish a bore. Optional radial_tolerance "
            "and perpendicular wall_directions assert material-backed straight "
            "walls and sample just inside/outside their expected radius. The "
            "tolerance is radial mm (half a diameter tolerance). "
            "Profiled bores cover stepped holes and conical countersinks using "
            "ordered segments {start_depth,end_depth,start_diameter,end_diameter} "
            "spanning 0..depth. Replace member diameter with profile; declare "
            "radial_tolerance, axial_tolerance and material-backed wall_directions. "
            "Equal endpoint diameters describe a cylinder; unequal ones a taper; "
            "diameter jumps at shared depths describe steps. Samples bracket "
            "every segment and step, not just the mouth. They do not prove full "
            "conicity, edge sharpness or blend continuity; use sections for those. "
            "material_span members are {id,origin:[x,y,z],axis:[dx,dy,dz],range:[start,end],"
            "material_intervals:[[start,end],...],tolerance_mm}. Declare every material "
            "interval on that finite line; intervening space is expected void. The "
            "line bounds must bracket all declared interval endpoints with more than "
            "four tolerances of clearance. Empty intervals means expected void throughout. "
            "Native unresolved intersections stay unknown; a line does not prove full surfaces. "
            "envelope has quantity 1 and member {id,min:[x,y,z],max:[x,y,z],tolerance_mm} "
            "for overall bounds in the unchanged named datum. It detects wrong extrema, "
            "not internal omissions. Source expectations precede candidate measurements. "
            "Protected "
            "points check unchanged edit regions against original; explicitly "
            "declare baseline_frame equal to the ledger frame. Partial updates "
            "retain omitted families and protected points. Interrupted saves "
            "keep the full pending update and "
            "correction history; retry publication for unchanged inputs before checks. "
            "Changes to existing "
            "expectations need correction {reason,source:{sheet,view,callout}}. "
            "Explicit retire targets use feature:<id> or point:<id> and the same "
            "correction record. Corrections are audited drawing readings, not "
            "geometric proof. Changed expectations invalidate prior checks.",
        "schema": {"type": "object", "properties": {
            "ledger_variable": {"type": "string", "pattern": "^[A-Za-z][A-Za-z0-9_]*$"},
            "baseline_frame": {"type": "string"},
            "correction": {"type": "object", "required": ["reason", "source"], "properties": {
                "reason": {"type": "string"},
                "source": {"type": "object", "required": ["sheet", "view", "callout"], "properties": {
                    "sheet": {"oneOf": [{"type": "integer", "minimum": 1},
                                          {"type": "string", "enum": ["edit_instruction"]}]},
                    "view": {"type": "string"}, "callout": {"type": "string"}}}}},
            "retire": {"type": "array", "items": {"type": "string"},
                       "description": "Explicitly corrected-away feature:<id> or point:<id> targets; requires correction."},
            "ledger": {"type": "object", "required": ["schema_version", "frame", "features"],
                       "properties": {
                "schema_version": {"type": "integer", "enum": [1]},
                "frame": {"type": "string", "description": "Named part datum; no automatic frame alignment."},
                "features": {"type": "array", "items": {
                    "type": "object", "required": ["id", "source", "datum", "kind", "quantity", "members"],
                    "properties": {
                        "id": {"type": "string"}, "datum": {"type": "string"},
                        "source": {"type": "object", "required": ["sheet", "view", "callout"],
                                   "properties": {
                            "sheet": {"oneOf": [{"type": "integer", "minimum": 1},
                                                  {"type": "string", "enum": ["edit_instruction"]}]},
                            "view": {"type": "string"}, "callout": {"type": "string"}}},
                        "kind": {"type": "string", "description": "plain_bore, profiled_bore, material_span and envelope are supported; other kinds return unknown."},
                        "quantity": {"type": "integer", "minimum": 1},
                        "members": {"type": "array", "items": {"type": "object", "properties": {
                            "id": {"type": "string"},
                            **{key: {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3}
                               for key in ("entry", "axis", "exit", "origin", "min", "max")},
                            "range": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                            "material_intervals": {"type": "array", "maxItems": 16, "items": {
                                "type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2}},
                            "tolerance_mm": {"type": "number", "exclusiveMinimum": 0},
                            "opening": {"type": "string", "enum": ["through", "blind"]},
                            **{key: {"type": "number", "exclusiveMinimum": 0}
                               for key in ("diameter", "depth", "floor_thickness", "radial_tolerance", "axial_tolerance")},
                            "wall_directions": {"type": "array", "minItems": 1, "maxItems": 8, "items": {
                                "type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3}},
                            "profile": {"type": "array", "minItems": 1, "maxItems": 16, "items": {
                                "type": "object", "required": ["start_depth", "end_depth", "start_diameter", "end_diameter"],
                                "additionalProperties": False, "properties": {
                                    "start_depth": {"type": "number", "minimum": 0},
                                    **{key: {"type": "number", "exclusiveMinimum": 0}
                                       for key in ("end_depth", "start_diameter", "end_diameter")}}}},
                            "witnesses": {"type": "array", "items": {"type": "object", "properties": {
                                "point": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
                                "expected": {"type": "string", "enum": ["material", "void"]}}}}}},
                                    "description":
                            "Distinct members: {id,entry:[x,y,z],axis:[dx,dy,dz],diameter,"
                            "opening:'through'|'blind',depth OR exit:[x,y,z],"
                            "floor_thickness (required for blind),"
                            "radial_tolerance and wall_directions:[[dx,dy,dz]] (optional pair),"
                            "witnesses:[{point:[x,y,z],expected:'material'|'void'}]}. "
                            "Axis points inward. Depth and diameter are positive mm. "
                            "profiled_bore instead requires profile segments, axial_tolerance, "
                            "radial_tolerance and wall_directions, with no separate diameter. "
                            "Axial tolerance must be less than a quarter of each segment and blind floor. "
                            "material_span instead uses id,origin,axis,range,material_intervals,tolerance_mm. "
                            "envelope instead uses id,min,max,tolerance_mm and quantity 1. "
                            "Member count must equal quantity."}}}},
                "protected_points": {"type": "array", "items": {
                    "type": "object", "required": ["id", "datum", "point", "expected"], "properties": {
                        "id": {"type": "string"}, "datum": {"type": "string"},
                        "point": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
                        "expected": {"type": "string", "enum": ["material", "void"]}}}}}}}}},
    "verify_features": {
        "description":
            "Sample this run's feature ledger against the current solid or a "
            "named show() object. Checks actual material/void along each "
            "declared bore, blind floors and explicit witnesses; material_span "
            "compares native intervals on its recorded finite line, and envelope "
            "compares overall native bounds. Protected "
            "points also compare original in the declared baseline frame. "
            "Returns sampled_consistent, contradicted or unknown with point or "
            "dimensional evidence. Boundary contact, unsupported geometry and exhausted "
            "budget are unknown. Samples are not full dimensional proof. "
            "Re-run after changes; final banking echoes fresh evidence.",
        "schema": {"type": "object", "properties": {
            "object_name": {"type": "string", "description": "Named show() object; omit for current shape."},
            "feature_id": {"type": "string", "description": "Check only this recorded family with a fresh probe budget; other families remain outside this check's scope."},
            "probe_budget": {"type": "integer", "minimum": 1, "maximum": 512}}}},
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
DRAWING_TOOLS = {"see_drawing", "grid", "find_circles", "sheet_map",
                 "project_diff", "ink_probe"}
for _name in DRAWING_TOOLS:
    OURS[_name]["schema"]["properties"]["sheet"] = {
        "type": "integer", "minimum": 1,
        "description": "1-based sheet number from list_drawings (default 1)"}


class Server:
    def __init__(self, recover_session=False):
        self.png = os.environ.get("HARNESS_PNG")
        declared_drawings = os.environ.get("HARNESS_DRAWINGS")
        self.drawings = json.loads(declared_drawings) if declared_drawings is not None else []
        if not isinstance(self.drawings, list) or any(
                not isinstance(p, str) for p in self.drawings):
            raise ValueError("HARNESS_DRAWINGS must be a JSON list of paths")
        if declared_drawings is None and self.png:
            self.drawings = [self.png]
        if declared_drawings is not None:
            self.png = self.drawings[0] if self.drawings else None
        self._read_sheets = set()
        self.input_step = os.environ.get("HARNESS_INPUT_STEP") or None
        self.out = os.environ.get("HARNESS_OUT")
        self.mode = os.environ.get("HARNESS_MODE", "gen")
        self.work = Path(os.environ.get("HARNESS_WORK")
                         or ROOT / "results" / "v10").resolve()
        self.work.mkdir(parents=True, exist_ok=True)
        self.dims = []
        self.features = None
        self._baseline_frame = None
        self._feature_checks = None
        self._banked_feature_checks = None
        self.sections = None
        self._section_checks = None
        self._banked_section_checks = None
        self._banked_edit_checks = None
        self._banked_sha256 = None
        self._original_baseline = None
        self._baseline_inputs = None
        self._requirement_epoch = time.time_ns()
        self._verification_session_epoch = self._requirement_epoch
        self._needs_recovery = recover_session and (self.work / "bank-receipt.json").exists()
        self._progress_inputs = None
        self._dimension_inputs = None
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
        if recover_session:
            from cadai.v10.session_state import input_fingerprints, restore_progress
            self._progress_inputs = input_fingerprints(self.drawings, self.input_step)
            self.dims, self._read_sheets = restore_progress(self.work, self._progress_inputs)
            restored = self._restore_feature_inventory()
            if restored.get("error"):
                raise ValueError(restored["error"])
            restored = self._restore_section_inventory()
            if restored.get("error"):
                raise ValueError(restored["error"])
        restored = self._restore_dimension_inventory()
        if restored.get("error"):
            raise ValueError(restored["error"])
        self.looks = 0
        self._bd = None
        self.hobby = os.environ.get("HARNESS_FIXTURE") == "hobby"
        self.tools = [t for t in self._build_tools()
                      if (self.hobby or t["name"] not in HOBBY_ONLY)
                      and (self.mode != "edit" or t["name"] != "execute_file")]
        log(f"{len(self.tools)} tools | png={self.png} | out={self.out} | "
            f"mode={self.mode}")

    def _native_failure(self, error):
        from cadai.v10 import infrastructure_failure
        from cadai.v10.native_runtime import NativeRuntimeError
        detail = f"{type(error).__name__}: {error}"
        self._native_failed = detail
        try:
            infrastructure_failure.record(self.work, "native_runtime", detail)
            self._save_verification_bar({"passed": False, "reasons": [
                "Native runtime provenance failed. Preserve the checkpoint and report this draw incomplete."]})
        except MemoryError:
            raise
        except Exception as audit_error:
            log(f"Cannot persist native runtime failure: {audit_error}")
            # The supervisor treats this code as terminal even if disk failed.
            raise SystemExit(72) from audit_error
        raise NativeRuntimeError(detail) from error

    def _native_prepare(self):
        if getattr(self, "_native_expected", None) is not None:
            return
        from cadai.v10.native_runtime import validate_expected
        from cadai.v10.runtime_evidence import prepare_expected
        try:
            declaration = os.environ.get("HARNESS_NATIVE_EXPECTED")
            path = self.work / "native-runtime-expected.json"
            if declaration:
                if Path(declaration) != path or path.is_symlink():
                    raise ValueError("native runtime declaration must be this run's expected artifact")
                expected = json.loads(path.read_text(encoding="utf-8"))
                validate_expected(expected)
            else:
                expected = prepare_expected(self.work)
            generation = int(os.environ.get("V10_KERNEL_GENERATION", "1"))
            if generation < 1:
                raise ValueError("native runtime worker generation must be positive")
            self._native_expected = expected
            self._native_generation = generation
        except MemoryError:
            raise
        except Exception as error:
            self._native_failure(error)

    def _native_check(self, phase, output_sha256=None):
        if getattr(self, "_native_expected", None) is None:
            return None
        from cadai.v10.native_runtime import capture
        try:
            if getattr(self, "_native_failed", None):
                raise ValueError(self._native_failed)
            receipt = capture(self._native_expected, self._native_generation)
            context = getattr(self, "_native_context", {})
            receipt.update(phase=phase, time_ns=time.time_ns(),
                           request_id=context.get("request_id"), tool=context.get("tool"))
            if output_sha256 is not None:
                receipt["output_sha256"] = output_sha256
            path = self.work / "native-runtime.jsonl"
            if path.is_symlink():
                raise ValueError("native runtime evidence must not be a symlink")
            with path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(receipt, sort_keys=True) + "\n")
            return receipt
        except MemoryError:
            raise
        except Exception as error:
            self._native_failure(error)

    def _make_session(self):
        from cadai.v10.ocp_compat import install_shape_list_alias
        install_shape_list_alias()
        from build123d_mcp.worker import InProcessSession
        from build123d_mcp import session as native_session
        from build123d_mcp.tools.recognizers import countersink as native_countersink
        timeout = int(os.environ.get("HARNESS_EXEC_TIMEOUT", "0"))
        if timeout < 0:
            raise ValueError("HARNESS_EXEC_TIMEOUT must be nonnegative; zero disables the execution deadline")
        if timeout == 0 and not getattr(native_session, "CADAI_NO_EXEC_DEADLINE", False):
            raise RuntimeError("V10 requires the attributed no-deadline MCP patch; run infra/bootstrap_v10.sh")
        if getattr(native_countersink, "CADAI_NATIVE_COUNTERSINKS", None) is not True:
            raise RuntimeError("V10 requires the owned countersink MCP patch; run infra/bootstrap_v10.sh")
        # InProcessSession, not WorkerSession: the worker is a subprocess and
        # the sandbox will not let it start.
        session = InProcessSession(
            library_path=None, allow_all_imports=False,
            extra_allowed_imports=set(),
            exec_timeout=timeout,
            no_sandbox=False)
        self._native_active = True
        self._native_check("session")
        return session

    @property
    def bd(self):
        # Imported lazily: pulling in the CAD kernel at boot took startup to
        # 4.6 s and the CLI opened the session before the server registered,
        # leaving a whole run with no tools and no error.
        if self._bd is None:
            self._native_prepare()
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
        self._defeature_failures = {}
        self._input_loaded = False
        self._original_baseline = None
        self._baseline_inputs = None
        self._feature_checks = None
        self._banked_feature_checks = None
        self._section_checks = None
        self._banked_section_checks = None
        self._banked_edit_checks = None
        self._banked_sha256 = None
        self._banked_revision = None
        self._requirement_epoch = time.time_ns()
        self._verification_session_epoch = self._requirement_epoch
        self._needs_recovery = (self.work / "bank-receipt.json").exists()
        self._build_n = getattr(self, "_build_n", 0) + 1
        self.looks_since_build = 0
        self.built_once = False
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
        cache = tool_cache_path()
        expected_cache = os.environ.get("HARNESS_TOOL_CACHE_SHA256")
        self._cache_ready = False
        cache.parent.mkdir(parents=True, exist_ok=True)
        # KEYED ON OUR TOOL NAMES, OR A NEW TOOL SHIPS INVISIBLE. The cache is
        # written once and read on every fixture after, so adding a tool to OURS
        # registered it nowhere: the model's list came from a file written
        # before the tool existed. That failure is silent at every layer — the
        # server boots, 51 tools list, and the one that was just built is simply
        # absent. The key makes the cache invalidate itself.
        # A dependency upgrade must refresh names, schemas AND descriptions.
        # Hash source without importing the CAD kernel on a warm-cache boot.
        from importlib import metadata
        package = ROOT / "vendor_v10" / "build123d_mcp"
        digest = hashlib.sha256()
        if package.is_dir():
            for path in sorted(package.rglob("*.py")):
                digest.update(str(path.relative_to(package)).encode())
                digest.update(path.read_bytes())
        else:
            dist = metadata.distribution("build123d-mcp")
            digest.update(dist.version.encode())
            for path in sorted(dist.files or [], key=str):
                if str(path).startswith("build123d_mcp/") and str(path).endswith(".py"):
                    digest.update(str(path).encode())
                    digest.update(dist.locate_file(path).read_bytes())
        digest.update(json.dumps(OURS, sort_keys=True).encode())
        # Wrapper descriptions and schema policy also live outside OURS.
        digest.update(Path(__file__).read_bytes())
        key = sorted(OURS) + ["d22-cleanroom", digest.hexdigest()]
        if expected_cache and (cache.is_symlink() or not cache.is_file()):
            raise ValueError("declared board tool cache is missing or a symlink")
        if cache.exists():
            payload = cache.read_bytes()
            if expected_cache and hashlib.sha256(payload).hexdigest() != expected_cache:
                raise ValueError("declared board tool cache changed")
            try:
                d = json.loads(payload)
                if isinstance(d, dict) and d.get("ours") == key:
                    self._cache_ready = True
                    return d["tools"]
            except Exception:
                pass
        if expected_cache:
            raise ValueError("declared board tool cache does not match the archived harness")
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
        from cadai.v10.tool_reports import TOOLS as report_tools
        for tool in out:
            if tool["name"] in report_tools:
                tool["description"] += (" Large replies retain statuses/counts but page verbose details through "
                    "full_report and read_tool_evidence. Omitted details are not successful checks; "
                    "read them when resolving an issue. Full replies remain in the native audit log.")
            if tool["name"] in ("execute", "execute_file"):
                tool["description"] = ("V10 defaults to no mutation execution deadline. "
                    "Use analyze(code=...) for algebra and read-only diagnostics; execute retains construction/mutation preconditions, including drawing gates. "
                    "Wait reports do not mean an operation failed; do not resend it. "
                    "Upstream timeout notes below apply only to a positive opt-in limit. "
                    "Successful diagnostic execute calls retain the geometry revision only when exact native content, named shapes and drawing metadata remain unchanged. Failures and unproved identity invalidate checks. "
                    + tool["description"])
            if tool["name"] == "bank_candidate":
                tool["description"] = ("Banking the declared output automatically checks all recorded features and sections on its private saved-STEP reimport. Read those current results before repeating live/saved checks. A checkpoint does not approve unresolved requirements, dimensions or edit preservation. " + tool["description"])
            if tool["name"] in ("record_features", "record_sections"):
                tool["description"] = ("Changed readings automatically verify a current banked STEP and return banked_verification. If it says pending_bank, bank the current candidate; use the saved checks before live diagnostics. Recording does not mark requirements checked or approve unknown evidence. " + tool["description"])
            if tool["name"] == "compare":
                tool["description"] = ("Read magnitude_method, warnings and detection resolution. "
                    "A mesh-estimate fallback or unchanged_elsewhere flag is not proof of protected "
                    "surface preservation. No detected region means no change above the detection floor. "
                    "Use compare_edit_material on the banked STEP and explicit target measurements "
                    "for the corresponding edit claims. " + tool["description"])
            if tool["name"] == "find_countersinks":
                tool["description"] = ("V10-owned, read-only recognition of supported internal "
                    "cone-to-cylinder flares. Uses native analytic parameters, complete circular "
                    "rims, actual shared minor-rim incidence on one valid solid and internal "
                    "material-side evidence, with unresolved contact from other selected "
                    "material solids kept unknown. Preserves location, inward axis, major/drill "
                    "diameters, included angle and depth. Read status, unknowns and error: "
                    "partial or unreadable geometry leaves recognition incomplete, including "
                    "any absence/count claim. Shallow lead-ins can have the same geometry; "
                    "fastener intent and drawing coverage require source readings. This finder "
                    "does not replace owned saved-STEP feature/section checks or the completion bar.")
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=cache.parent,
                                             prefix="_v10_tools-", suffix=".tmp", delete=False) as fh:
                temporary = Path(fh.name)
                json.dump({"ours": key, "tools": out}, fh)
            os.replace(temporary, cache)
            self._cache_ready = True
        except Exception as e:
            log(f"tool cache was not prepared: {e}")
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
        return out

    def call(self, name, args):
        if getattr(self, "_needs_recovery", False) and name in (
                "execute", "execute_file", "edit_feature", "restore_snapshot",
                "import_cad_file", "part_recipe", "bank_candidate", "export",
                "apply_defeature", "apply_fillet", "reset", "close_session"):
            return {"error": "Geometry session was lost. Call recover_candidate() before "
                    "editing or banking again; construction variables and prior checks are stale."}
        if name == "execute_file" and self.mode == "edit":
            return {"error": "Use execute for incremental editing. execute_file "
                    "replaces the session and would discard the original baseline."}
        write_paths = {"prepare_drawing": ("output_dir", "drawing_regions"),
                       "crop_drawing": ("output_path", "drawing_crop.png"),
                       "render_drawing": ("save_to", ""),
                       "render_view": ("save_to", ""),
                       "script": ("save_to", ""),
                       "save_drawing_annotations": ("svg_path", ""),
                       "export": ("filename", ""),
                       "bank_candidate": ("filename", "")}
        if name in write_paths:
            key, default = write_paths[name]
            value = args.get(key) or default
            if value:
                path = Path(value)
                path = (path if path.is_absolute() else self.work / path).resolve()
                if self.work.resolve() not in path.parents:
                    return {"error": "Write artifacts only in this run directory."}
                if self.out and path == Path(self.out).resolve() \
                        and name not in ("export", "bank_candidate"):
                    return {"error": "The scored output is reserved for bank_candidate. "
                            "Write this artifact to a separate path."}
                args = {**args, key: str(path)}
        read_paths = {"execute_file": "path", "verify_spec": "spec_path",
                      "inspect_drawing": "svg_path", "lint_drawing": "svg_path",
                      "render_drawing": "svg_path", "prepare_drawing": "image_path",
                      "crop_drawing": "image_path"}
        key = read_paths.get(name)
        if key and args.get(key):
            path = Path(args[key])
            path = (path if path.is_absolute() else self.work / path).resolve()
            declared = {Path(p).resolve() for p in self.drawings}
            if self.input_step:
                declared.add(Path(self.input_step).resolve())
            if path not in declared and self.work.resolve() not in path.parents:
                return {"error": "CLEAN ROOM — read only declared inputs or "
                        "artifacts created in this run directory."}
            args = {**args, key: str(path)}
        if name == "edit_feature" and self.mode == "edit":
            if args.get("result_name") == "original":
                return {"error": "Preserve original. Use a separate result_name."}
            if not args.get("result_name"):
                objects = self.bd._resolve_session()._session.objects
                index = getattr(self, "_build_n", 0) + 1
                while f"candidate_{index}" in objects:
                    index += 1
                args = {**args, "result_name": f"candidate_{index}"}
        effective_step = None
        if name in ("export", "bank_candidate") and args.get("filename"):
            formats = [fmt.strip().lower() for fmt in str(args.get("format", "step")).split(",")]
            if name == "bank_candidate" or "step" in formats:
                effective_step = args["filename"]
                if not effective_step.lower().endswith((".step", ".stp")):
                    effective_step += ".step"
                if name == "bank_candidate":
                    args = {**args, "filename": effective_step}
        writes_output = bool(self.out and effective_step
                             and Path(effective_step).resolve() == Path(self.out).resolve())
        if name == "export" and not getattr(self, "hobby", False) and writes_output:
            if str(args.get("format", "step")).strip().lower() != "step":
                return {"error": "Bank the scored STEP with bank_candidate. "
                        "Export other formats to separate diagnostic paths."}
            # A failing diagnostic export must never overwrite a valid floor.
            name = "bank_candidate"
            args = {"filename": effective_step,
                    "object_name": args.get("object_name", "")}
        is_export = (name in ("export", "bank_candidate")
                     and (getattr(self, "hobby", False) or writes_output))
        is_execute = name in ("execute", "execute_file")
        sheet = args.get("sheet", 1)
        first_sheet_read = (name == "see_drawing" and isinstance(sheet, int)
                            and not isinstance(sheet, bool)
                            and 1 <= sheet <= len(self.drawings)
                            and sheet not in self._read_sheets)
        if is_execute and self.mode == "gen" and len(self.drawings) > 1:
            missing = sorted(set(range(1, len(self.drawings) + 1)) - self._read_sheets)
            if missing:
                return {"error": "Read every declared sheet before building. "
                        "Call see_drawing(sheet=N) for the unread sheets.",
                        "unread_sheets": missing}
        if name == "import_cad_file":
            path = Path(args.get("path") or "").resolve()
            own_output = Path(self.out).resolve() if self.out else None
            if self.mode != "edit" or not self.input_step or \
                    path != Path(self.input_step).resolve():
                if path != own_output or not path.is_file():
                    return {"error": "CLEAN ROOM — import only the declared "
                            "edit input through load_input(), or this run's output."}
        if name == "execute_file":
            source = Path(args.get("path") or "").resolve()
            if self.work.resolve() not in source.parents:
                return {"error": "CLEAN ROOM — execute_file must use a source "
                        "created in this run directory."}
            leak = self._refuse_file_load(source.read_text(encoding="utf-8"))
            if leak:
                return leak
        # TWO DISCIPLINES THE MERGE DROPPED, both toolloop-measured, both
        # gen-only (edits build from input.step, not the sheet):
        # - execute is blocked until a transcription is banked. Without it the
        #   first merged-gen batch never called record_dimensions at all.
        # - a looking cap. Fixture 101 spent 29 of 56 calls on see_drawing with
        #   nothing recorded — its exact historical pathology (once burned all
        #   30 turns zooming). Warn at 8/11, block at 14, released by banking.
        if self.mode == "gen" and self.png and not self.dims:
            if is_execute:
                return {"error":
                        "record_dimensions first. Bank every callout you have "
                        "read ({v, labels}), then execute is unlocked. "
                        "Building from unbanked readings is how parts come "
                        "out the wrong size."}
            if name in ("see_drawing", "grid") and not first_sheet_read:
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
        if self.mode == "gen" and name in INSPECTS and not first_sheet_read:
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
                    "Build the primary body NOW with execute() from the "
                    "outline AND section you have read. Preserve shell walls "
                    "and cavity floors; a bounding block is not a housing. "
                    "Then measure() it, compare it to the sheet, and add "
                    "detail. Runs that keep "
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
        if is_execute:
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
                          "once and does not ask again. Keep feature locations, "
                          "axes and quantities attached to those readings; "
                          "a diameter inventory alone does not verify the holes."}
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
                          "project_diff again. This asks once. "
                          "For algebra or read-only diagnostics use analyze(code=...) instead of execute; "
                          "it checks exact native state identity without this mutation precondition."}
            execution_before = None
            execution_revision = getattr(self, "_build_n", 0)
            if name == "execute":
                execution_before = self._execution_identity()
            self.looks_since_build = 0
            self.built_once = True
            self._build_n = execution_revision + 1
        if name in OURS:
            return self._call_ours(name, args)
        t = self._bd_tools().get(name)
        if t is None:
            return {"error": f"unknown tool {name}"}
        self._calls = getattr(self, "_calls", 0) + 1
        if is_export and self.mode == "gen":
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
                        f"this is your first export. "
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
                    sig = str(getattr(self, "_build_n", 0)) + "|" + "|".join(sorted(re.sub(r"Last ink_probe rays sd=[^\s]+",
                                                "Last ink_probe rays sd=<diagnostic>", complaint)
                                             for complaint in rest))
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
        source_key = "path" if name == "import_cad_file" else read_paths.get(name)
        source = args.get(source_key) if source_key else None
        declared = set()
        if source:
            declared.update(Path(path).resolve() for path in self.drawings)
            if self.input_step:
                declared.add(Path(self.input_step).resolve())
        if source and Path(source).resolve() in declared:
            # The upstream path guard may read this one declared file outside
            # the writable workspace; never grant its entire fixture directory.
            from build123d_mcp.tools._paths import _root_var
            token = _root_var.set(str(Path(source).resolve()))
            try:
                r = t.fn(**args)
            finally:
                _root_var.reset(token)
        else:
            r = t.fn(**args)
        if name == "execute" and execution_before is not None and not self._tool_error(r, name):
            if self._execution_identity() == execution_before:
                self._build_n = execution_revision
                self._execute_unchanged = True
        if name in ("prepare_drawing", "crop_drawing"):
            r = self._drawing_image(name, args, r)
        if name in ("edit_feature", "restore_snapshot", "import_cad_file", "reset", "close_session"):
            # Conservative invalidation also covers a partial failed edit.
            self._build_n = getattr(self, "_build_n", 0) + 1
            self.looks_since_build = 0
            self.built_once = True
        if name in ("reset", "close_session"):
            self._defeature_failures = {}
            self._input_loaded = False
            self._original_baseline = None
            self._baseline_inputs = None
            self._feature_checks = None
            self._banked_feature_checks = None
            self._section_checks = None
            self._banked_section_checks = None
            self._banked_edit_checks = None
            self._banked_revision = None
            self._banked_sha256 = None
            self._requirement_epoch = time.time_ns()
            self._verification_session_epoch = self._requirement_epoch
            self._needs_recovery = (self.work / "bank-receipt.json").exists()
        if name == "bank_candidate":
            payload = r if isinstance(r, dict) else json.loads(r)
            if not payload.get("banked"):
                return r
            if writes_output:
                self._banked_revision = getattr(self, "_build_n", 0)
                receipt = {"output_path": str(Path(self.out).resolve()),
                           "sha256": hashlib.sha256(Path(self.out).read_bytes()).hexdigest()}
                native = self._native_check("bank", receipt["sha256"])
                if native is not None:
                    from cadai.v10.native_runtime import fingerprint
                    receipt["native_runtime"] = {
                        "generation": native["generation"], "pid": native["pid"],
                        "expected_sha256": native["expected_sha256"],
                        "receipt_sha256": fingerprint(native)}
                self._banked_sha256 = receipt["sha256"]
                self._banked_feature_checks = None
                self._banked_section_checks = None
                self._banked_edit_checks = None
                from cadai.v10.mcp_supervisor import atomic_json
                atomic_json(self.work / "bank-receipt.json", receipt)
                self._native_banked_this_call = native is not None
        if is_export and getattr(self, "features", None):
            # The structural gate has already preserved a valid floor. These
            # drawing-derived samples report fidelity without stranding it.
            evidence = self._verify_features(args.get("object_name", ""), probe_budget=512,
                                             banked=writes_output)
            if isinstance(r, str):
                try:
                    parsed = json.loads(r)
                    r = parsed if isinstance(parsed, dict) else {"export_report": r}
                except ValueError:
                    r = {"export_report": r}
            r = dict(r, feature_witnesses=evidence)
        if is_export and getattr(self, "sections", None) and self.sections["sections"]:
            evidence = self._verify_sections(args.get("object_name", ""), banked=writes_output)
            if isinstance(r, str):
                try:
                    parsed = json.loads(r)
                    r = parsed if isinstance(parsed, dict) else {"export_report": r}
                except ValueError:
                    r = {"export_report": r}
            r = dict(r, section_witnesses=evidence)
        if (is_export and getattr(self, "hobby", False)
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
        if is_export and self.mode == "gen" and getattr(self, "_pending", None):
            warn = (f"EXPORTED, BUT {len(self._pending)} PROBLEM(S) REMAIN "
                    "WITH THIS PART:\n\n- " + "\n\n- ".join(self._pending)
                    + "\n\nThe file is written, so the fixture is safe. Fix "
                      "these and export again — that overwrites it.")
            r = (dict(r, must_fix=warn) if isinstance(r, dict)
                 else f"{r}\n\n{warn}")
            self._pending = None
        if is_export and self.mode == "gen":
            census = self._face_census()
            if census:
                r = (dict(r, face_types=census) if isinstance(r, dict)
                     else f"{r}\n\n{census}")
        if is_export and self.mode == "gen" and self.dims:
            # THE RECONCILIATION ECHO. Three graded failures (101, 104, 105)
            # were features transcribed into record_dimensions and never
            # built. Fires only at export — the per-execute critics of August
            # made things worse and stay off; this is the model's own banked
            # list handed back at the one moment it claims to be finished.
            lst = "\n".join(f"- {d.get('v')}: {d.get('labels', '')}"
                            for d in self.dims)
            note = (f"EXPORTED checkpoint. You banked {len(self.dims)} "
                    "source callouts. Publish record_requirements and located numerical "
                    "bindings through record_features / record_sections. Those tools "
                    "automatically check a current saved bank. Missing inventory or "
                    "bindings require publication; they do not by themselves prove "
                    "geometry needs rebuilding. Inspect only identified uncertain readings, "
                    "repair contradicted saved measurements, then reconcile explicit "
                    "requirement IDs and call completion_status. Use analyze for algebra. "
                    "Every NX callout must appear N times; no known omission or unknown "
                    "measurement may be declared optional to finish.\n"
                    + lst)
            holes = self._hole_reconcile()
            if holes:
                note += "\n\n" + holes
            if isinstance(r, dict):
                r = dict(r)
                r["reconcile"] = note
            else:
                r = f"{r}\n\n{note}"
        if is_export:
            if isinstance(r, str):
                try:
                    parsed = json.loads(r)
                    r = parsed if isinstance(parsed, dict) else {"export_report": r}
                except ValueError:
                    r = {"export_report": r}
            r = dict(r, requirements=self._completion_status())
        return r

    def _write_verification_bar(self):
        from cadai.v10.completion_evidence import capture
        evidence, evidence_issue = None, None
        try:
            evidence = capture(self.work, self.drawings, getattr(self, "input_step", None))
        except (OSError, ValueError) as exc:
            evidence_issue = str(exc)
        completion = self._completion_status()
        reasons = []
        if evidence_issue:
            reasons.append("Completion dependencies are unreadable: " + evidence_issue)
        revision = getattr(self, "_build_n", 0)
        if getattr(self, "_banked_revision", None) != revision:
            reasons.append("Bank the current candidate through the written STEP gate.")
        if completion["status"] != "reported_checked":
            if completion.get("issue"):
                reasons.append("Restore the recorded requirement inventory for unchanged declared inputs: " + completion["issue"])
            else:
                reasons.append("Reconcile the requirement inventory: " +
                               (", ".join(completion["unresolved"]) or "inventory missing"))
        dimensions = completion.get("dimension_coverage", {})
        if dimensions.get("status") != "consistent":
            reasons.append("Reconcile known dimension readings: " +
                           (dimensions.get("issue") or ", ".join(dimensions.get("unresolved", []))
                            or "dimension ownership is unknown"))
        unread = [i for i in range(1, len(self.drawings) + 1) if i not in self._read_sheets]
        if unread:
            reasons.append(f"Read declared sheets {unread}.")
        checks = getattr(self, "_banked_feature_checks", None)
        features = getattr(self, "features", None)
        feature_path, feature_history = self.work / "features.json", self.work / "feature-history"
        feature_state = self.work / "features-state.json"
        feature_inventory_ok = False
        if features is not None or any(path.exists() or path.is_symlink()
                                       for path in (feature_path, feature_history, feature_state)):
            try:
                saved = self._read_feature_inventory()
                if (saved is None or saved["ledger"] != features
                        or saved["baseline_frame"] != getattr(self, "_baseline_frame", None)):
                    raise ValueError("Feature readings differ from this session")
                feature_inventory_ok = True
            except (OSError, ValueError):
                reasons.append("Restore the recorded feature inventory for unchanged declared inputs.")
        if feature_inventory_ok and (features["features"] or features["protected_points"]):
            from cadai.v10.feature_witness import report_covers_inventory
            scope = checks.get("scope") if isinstance(checks, dict) else None
            if (not isinstance(checks, dict) or type(checks.get("schema_version")) is not int
                    or checks.get("schema_version") != 1
                    or checks.get("geometry_revision") != revision
                    or not self._witness_epoch_current(checks, "feature")
                    or checks.get("output_sha256") != getattr(self, "_banked_sha256", None)
                    or checks.get("ledger_sha256") != self._feature_ledger_hash()
                    or not self._saved_check_matches(self.work / "feature-checks.json", checks)
                    or not isinstance(scope, dict) or scope.get("all_features") is not True):
                reasons.append("Run verify_banked_features for fresh full checks on the saved candidate.")
            elif not report_covers_inventory(self.features, checks):
                reasons.append("Saved feature report does not cover every recorded member and protected point; run verify_banked_features.")
            elif (checks.get("status") != "sampled_consistent"
                    or any(feature.get("status") != "sampled_consistent"
                           or any(member.get("status") != "sampled_consistent"
                                  for member in feature["members"])
                           for feature in checks["features"])
                    or any(point.get("status") != "sampled_consistent"
                           for point in checks["protected_points"])):
                reasons.append("Resolve contradicted or unknown feature witnesses.")
        sections = getattr(self, "sections", None)
        section_paths = [self.work / name for name in ("sections.json", "sections-state.json", "section-history")]
        section_inventory_ok = False
        if sections is not None or any(path.exists() or path.is_symlink() for path in section_paths):
            try:
                from cadai.v10.section_witness import report_covers_inventory
                saved = self._read_section_inventory()
                if saved is None or saved["ledger"] != sections:
                    raise ValueError("Section readings differ from this session or declared inputs")
                section_inventory_ok = True
            except (OSError, ValueError):
                reasons.append("Restore the recorded section inventory for unchanged declared inputs.")
            if section_inventory_ok and sections["sections"]:
                section_checks = getattr(self, "_banked_section_checks", None)
                scope = section_checks.get("scope") if isinstance(section_checks, dict) else None
                if (not isinstance(section_checks, dict) or section_checks.get("schema_version") != 1
                        or section_checks.get("geometry_revision") != revision
                        or not self._witness_epoch_current(section_checks, "section")
                        or section_checks.get("output_sha256") != getattr(self, "_banked_sha256", None)
                        or section_checks.get("ledger_sha256") != self._section_ledger_hash()
                        or not self._saved_check_matches(self.work / "section-checks.json", section_checks)
                        or not isinstance(scope, dict) or scope.get("all_sections") is not True):
                    reasons.append("Run verify_banked_sections for fresh full checks on the saved candidate.")
                elif not report_covers_inventory(sections, section_checks):
                    reasons.append("Saved section report does not cover every recorded primitive and tangency; run verify_banked_sections.")
                elif (section_checks.get("status") != "consistent"
                        or any(section.get("status") != "consistent"
                               or section.get("section_status") != "resolved"
                               or any(item.get("status") != "consistent"
                                      for item in section["primitives"] + section["tangencies"])
                               for section in section_checks["sections"])):
                    reasons.append("Resolve contradicted or unknown located section details.")
        edit_path, policy_path = self.work / "edit-checks.json", self.work / "edit-policy.json"
        if getattr(self, "mode", None) == "edit":
            edit_evidence_recorded = any(path.exists() or path.is_symlink()
                                         for path in (edit_path, policy_path))
            try:
                from cadai.v10.edit_preservation import normalize_policy, policy_hash
                if edit_path.is_symlink() or policy_path.is_symlink():
                    raise ValueError("Edit check and policy must not be symlinks")
                policy = json.loads(policy_path.read_text(encoding="utf-8"))
                if not isinstance(policy, dict) or policy.get("schema_version") != 1:
                    raise ValueError("Invalid saved edit policy")
                policy = normalize_policy(policy.get("frame"), policy.get("regions"),
                                          policy.get("volume_tolerance_mm3"))
                edit_check = json.loads(edit_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                edit_check = None
            if (not isinstance(edit_check, dict) or edit_check != getattr(self, "_banked_edit_checks", None)
                    or edit_check.get("geometry_revision") != revision
                    or edit_check.get("output_sha256") != getattr(self, "_banked_sha256", None)
                    or edit_check.get("policy_sha256") != policy_hash(policy)
                    or not self._witness_epoch_current(edit_check, "edit")):
                reasons.append("Run compare_edit_material again for fresh saved-output preservation evidence."
                               if edit_evidence_recorded else
                               "Run compare_edit_material on the saved candidate with source-derived intended edit regions; "
                               "surrounding material preservation has not been checked.")
            elif edit_check.get("status") != "consistent":
                reasons.append("Resolve contradicted or unknown material changes outside the intended edit regions.")
        output = Path(self.out) if self.out else None
        if output is None or not output.is_file() or output.is_symlink():
            reasons.append("No banked output STEP is available.")
        actual_hash = hashlib.sha256(output.read_bytes()).hexdigest() \
            if output and output.is_file() and not output.is_symlink() else None
        if not getattr(self, "_banked_sha256", None) or actual_hash != self._banked_sha256:
            reasons.append("The saved STEP does not match this session's banking receipt.")
        diagnostics = self._repair_diagnostic_page(completion, self._requirement_check_reports(), {})
        context_current = evidence is not None
        if evidence is not None:
            try:
                if capture(self.work, self.drawings, getattr(self, "input_step", None)) != evidence:
                    reasons.append("Declared inputs or completion records changed during verification; recheck them.")
                    context_current = False
            except (OSError, ValueError) as exc:
                reasons.append("Completion dependencies became unreadable: " + str(exc))
                context_current = False
        try:
            if self._diagnostic_output_hash() != actual_hash:
                reasons.append("The saved STEP changed during verification; recheck the banked candidate.")
                context_current = False
        except (OSError, ValueError) as exc:
            reasons.append("The saved STEP became unreadable: " + str(exc))
            context_current = False
        report = {"schema_version": 1, "passed": not reasons, "reasons": reasons,
                  "geometry_revision": revision, "requirements": completion,
                  "output_sha256": getattr(self, "_banked_sha256", None),
                  "completion_evidence": evidence,
                  "limits": "Requirement coverage and interpretation remain caller-reported. Checked entries require linked harness-owned evidence on this saved STEP. Bore witnesses are finite samples; analytic section checks cover only the recorded planes and details. This bar is not a benchmark score or full conformance proof."}
        if context_current:
            report["repair_diagnostics"] = diagnostics
        self._save_verification_bar(report)
        return report

    @staticmethod
    def _saved_check_matches(path, report):
        if path.is_symlink() or not path.is_file():
            return False
        try:
            return json.loads(path.read_text(encoding="utf-8")) == report
        except (OSError, ValueError):
            return False

    def _save_verification_bar(self, report):
        from cadai.v10.mcp_supervisor import atomic_json
        atomic_json(self.work / "verification-bar.json", report)

    def _drawing_image(self, name, args, result):
        """Expose only the generated image promised by this upstream call."""
        try:
            payload = json.loads(result) if isinstance(result, str) else dict(result)
        except (TypeError, ValueError):
            return result
        if self._tool_error(payload, name):
            return result
        key = "overview" if name == "prepare_drawing" else "crop"
        if not isinstance(payload.get(key), str):
            return result
        path = Path(payload[key]).resolve()
        expected = ((Path(args["output_dir"]) / "overview.png")
                    if name == "prepare_drawing" else Path(args["output_path"]))
        if path != expected.resolve() or self.work not in path.parents:
            return {"error": "Drawing helper returned an image outside its declared output.",
                    "metadata": payload}
        if path.suffix.lower() != ".png" or not path.is_file():
            return dict(payload, preview_warning="Use a PNG output to receive image content.")
        if path.stat().st_size > 5 * 1024 * 1024:
            return dict(payload, preview_warning="Image exceeds 5 MiB; crop a smaller region.")
        return dict(payload, _image=base64.b64encode(path.read_bytes()).decode("ascii"))

    def _validate_requirement_entries(self, inventory):
        from cadai.v10.requirement_checks import normalize_checks
        from cadai.v10.dimension_coverage import normalize_dimension_ids
        if not isinstance(inventory, dict) or not inventory:
            raise ValueError("Recorded requirements must be a nonempty entry map")
        for identity, entry in inventory.items():
            if (not isinstance(identity, str) or not identity.strip() or identity != identity.strip()
                    or not isinstance(entry, dict) or entry.get("id") != identity
                    or not isinstance(entry.get("requirement"), str) or not entry["requirement"].strip()):
                raise ValueError("Invalid recorded requirement identity or meaning")
            readings = [entry]
            history = entry.get("history")
            if not isinstance(history, list):
                raise ValueError("Invalid recorded requirement history")
            for previous in history:
                if (not isinstance(previous, dict) or not isinstance(previous.get("correction"), str)
                        or not previous["correction"].strip()
                        or not isinstance(previous.get("requirement"), str) or not previous["requirement"].strip()):
                    raise ValueError("Invalid recorded requirement correction")
                readings.append(previous)
            for reading in readings:
                if "checks" in reading and normalize_checks(reading["checks"]) != reading["checks"]:
                    raise ValueError("Invalid or noncanonical recorded requirement check bindings")
                if "dimension_ids" in reading and normalize_dimension_ids(reading["dimension_ids"]) != reading["dimension_ids"]:
                    raise ValueError("Invalid or noncanonical recorded dimension ownership")
                source = reading.get("source")
                if (not isinstance(source, dict) or not isinstance(source.get("view"), str)
                        or not source["view"].strip()):
                    raise ValueError("Recorded requirements need a source sheet and view")
                sheet = source.get("sheet")
                if not (sheet == "edit_instruction" and self.mode == "edit"
                        or type(sheet) is int and 1 <= sheet <= len(self.drawings)):
                    raise ValueError("Requirement source must be a declared sheet or this edit instruction")
                if sheet == "edit_instruction" and not re.fullmatch(
                        r"[0-9a-f]{64}", os.environ.get("HARNESS_INSTRUCTION_SHA256", "")):
                    raise ValueError("Edit-instruction requirements need the driver's instruction identity")
                status, evidence = reading.get("status"), reading.get("evidence")
                if (status not in ("pending", "built", "checked", "blocked")
                        or not isinstance(evidence, str)
                        or status in ("checked", "blocked") and not evidence.strip()):
                    raise ValueError("Invalid recorded requirement status or evidence")
            if any(type(entry.get(key)) is not int or entry[key] < 0
                   for key in ("geometry_revision", "session_epoch")):
                raise ValueError("Invalid recorded requirement revision or session")
        return inventory

    def _read_requirement_state(self):
        from cadai.v10.session_state import input_fingerprints
        from cadai.v10.infrastructure_failure import reason
        failure = getattr(self, "_requirement_publication_failed", None) or reason(self.work)
        if failure:
            raise ValueError("Terminal infrastructure failure; requirement completion cannot be established: " + failure)
        path = self.work / "requirements-state.json"
        if path.is_symlink():
            raise ValueError("Requirement publication state must not be a symlink")
        if not path.exists():
            return None
        state = json.loads(path.read_text(encoding="utf-8"))
        if (not isinstance(state, dict) or type(state.get("schema_version")) is not int
                or state.get("schema_version") != 1 or type(state.get("committed")) is not bool):
            raise ValueError("Invalid or unbound requirement publication state")
        inputs = input_fingerprints(self.drawings, getattr(self, "input_step", None))
        if state.get("inputs") != inputs or (getattr(self, "_progress_inputs", None) is not None
                                            and self._progress_inputs != inputs):
            raise ValueError("Declared inputs changed; cannot reuse prior requirement readings")
        return {"schema_version": 1, "inputs": inputs,
                "entries": self._validate_requirement_entries(state.get("entries")),
                "committed": state["committed"]}

    def _read_requirement_inventory(self):
        from cadai.v10.session_state import input_fingerprints
        path = self.work / "requirements.json"
        state_path = self.work / "requirements-state.json"
        if path.is_symlink():
            raise ValueError("Requirement inventory must not be a symlink")
        state = self._read_requirement_state()
        if state is not None and not state["committed"]:
            raise PendingRequirementPublication(state)
        if not path.exists():
            history = self.work / "requirements-history"
            if (getattr(self, "_requirements", None) or history.exists() or history.is_symlink()
                    or state_path.exists() or state_path.is_symlink()):
                raise ValueError("Recorded requirement inventory is missing")
            return None
        saved = json.loads(path.read_text(encoding="utf-8"))
        if (not isinstance(saved, dict) or type(saved.get("schema_version")) is not int
                or saved.get("schema_version") != 1):
            raise ValueError("Invalid or unbound saved requirement inventory")
        inputs = input_fingerprints(self.drawings, getattr(self, "input_step", None))
        if saved.get("inputs") != inputs or (getattr(self, "_progress_inputs", None) is not None
                                            and self._progress_inputs != inputs):
            raise ValueError("Declared inputs changed; cannot reuse prior requirement readings")
        inventory = self._validate_requirement_entries(saved.get("entries"))
        if state is None:
            raise ValueError("Recorded requirement publication state is missing")
        if state["entries"] != inventory or state["inputs"] != inputs:
            raise ValueError("Recorded requirement inventory differs from its publication state")
        return {"schema_version": 1, "inputs": inputs, "entries": inventory}

    def _requirement_inventory(self):
        saved = self._read_requirement_inventory()
        inventory = saved["entries"] if saved is not None else {}
        if hasattr(self, "_requirements") and self._requirements != inventory:
            raise ValueError("Recorded requirement readings differ from this session")
        self._requirements = inventory
        if saved is not None:
            self._progress_inputs = saved["inputs"]
        if not hasattr(self, "_requirement_epoch"):
            self._requirement_epoch = time.time_ns()
        return inventory

    def _read_dimension_inventory(self):
        from cadai.v10.dimension_inventory import read
        from cadai.v10.infrastructure_failure import reason
        from cadai.v10.session_state import input_fingerprints, recorded_dimensions
        failure = reason(self.work)
        if failure and failure.startswith("dimension_inventory:"):
            raise ValueError("Terminal infrastructure failure; dimension completion cannot be established: " + failure)
        paths = [self.work / name for name in ("dimensions.json", "dimensions-state.json", "dimension-history")]
        progress = self.work / "session-progress.json"
        owned = any(path.exists() or path.is_symlink() for path in paths)
        if (getattr(self, "_dimension_inputs", None) is None
                and not owned and not progress.exists() and not progress.is_symlink()):
            return None
        inputs = input_fingerprints(self.drawings, getattr(self, "input_step", None))
        if getattr(self, "_dimension_inputs", None) is not None and self._dimension_inputs != inputs:
            raise ValueError("Declared inputs changed; dimension readings cannot be reused")
        recorded = recorded_dimensions(self.work, inputs) or getattr(self, "_dimension_inputs", None) is not None
        if not owned and not recorded:
            return None
        return read(self.work, inputs, recorded=recorded)

    def _restore_dimension_inventory(self):
        from cadai.v10.reading_publication import PendingReadingPublication
        from cadai.v10.session_state import input_fingerprints, restore_progress
        try:
            try:
                saved = self._read_dimension_inventory()
            except PendingReadingPublication as exc:
                saved = exc.state
            if saved is not None:
                self.dims = saved["ledger"]["dimensions"]
                self._dimension_inputs = saved["inputs"]
            elif (self.work / "session-progress.json").exists() or (self.work / "session-progress.json").is_symlink():
                inputs = input_fingerprints(self.drawings, getattr(self, "input_step", None))
                dimensions, sheets = restore_progress(self.work, inputs)
                self.dims = dimensions
                self._read_sheets.update(sheets)
                self._progress_inputs = inputs
            return {"status": "restored" if self.dims else "not_recorded"}
        except (OSError, ValueError) as exc:
            return {"error": str(exc)}

    def _check_dimension_sources(self, rows, correction=None):
        sources = [row["source"] for row in rows if "source" in row]
        if correction is not None:
            sources.append(correction["source"])
        for source in sources:
            sheet = source["sheet"]
            if (sheet == "edit_instruction" and self.mode != "edit"
                    or type(sheet) is int and not 1 <= sheet <= len(self.drawings)):
                raise ValueError("Dimension source must cite a declared drawing sheet or edit instruction")
            if sheet == "edit_instruction" and not re.fullmatch(
                    r"[0-9a-f]{64}", os.environ.get("HARNESS_INSTRUCTION_SHA256", "")):
                raise ValueError("Edit-instruction dimension readings need the driver's instruction identity")

    def _dimension_completion(self, entries, reports=None):
        from cadai.v10.dimension_coverage import coverage, normalize_readings, verified_coverage
        from cadai.v10.infrastructure_failure import reason
        report = coverage(self.dims, entries)
        try:
            failure = reason(self.work)
            if failure:
                raise ValueError("Terminal infrastructure failure; dimension completion cannot be established: " + failure)
            saved = self._read_dimension_inventory()
            mirror = self.work / "dims.json"
            if saved is None:
                if self.dims or mirror.exists() or mirror.is_symlink():
                    raise ValueError("Publish the known dimension readings through record_dimensions before completion")
            else:
                rows = saved["ledger"]["dimensions"]
                if rows != normalize_readings(self.dims):
                    raise ValueError("Dimension readings differ from this session")
                if mirror.is_symlink() or not mirror.is_file() or normalize_readings(
                        json.loads(mirror.read_text(encoding="utf-8"))) != rows:
                    raise ValueError("The dimension transcription mirror is missing or changed; restore its recorded readings")
        except (OSError, ValueError) as exc:
            report["status"], report["issue"] = "unknown", str(exc)
            for row in report["readings"]:
                row.update(status="unknown", reason=str(exc))
            report["unresolved"] = [row["id"] for row in report["readings"]]
            report["counts"].update(consistent=0, unknown=len(report["readings"]))
            return report
        reports = reports or {}
        return verified_coverage(self.dims, entries,
            feature_ledger=getattr(self, "features", None), section_ledger=getattr(self, "sections", None),
            feature_report=reports.get("feature_report"), section_report=reports.get("section_report"))

    def _record_dimensions(self, args):
        from cadai.v10.dimension_coverage import normalize_readings
        from cadai.v10.dimension_inventory import publish, reconcile
        from cadai.v10.feature_inventory import validate_correction
        from cadai.v10.mcp_supervisor import atomic_json
        from cadai.v10.reading_publication import PendingReadingPublication
        from cadai.v10.session_state import input_fingerprints, save_progress
        pending = None
        try:
            incoming = normalize_readings(self._reading_data(args, "dims", list))
            correction = validate_correction(args.get("correction"))
            self._check_dimension_sources(incoming, correction)
            try:
                saved = self._read_dimension_inventory()
            except PendingReadingPublication as exc:
                pending, saved = exc.state, exc.state
            previous = saved["ledger"]["dimensions"] if saved is not None else (normalize_readings(self.dims) or None)
            if saved is not None and previous != normalize_readings(self.dims):
                raise ValueError("Restore the recorded dimension readings before updating them")
            rows, changes = reconcile(previous, incoming, correction=correction, retire=args.get("retire", []))
            if saved is None:
                if changes["updated"] or changes["retired"]:
                    raise ValueError("Bind preloaded readings with record_dimensions(dims=[]) before correcting or retiring them")
                rows, changes = reconcile(None, rows)
                previous = None
            inputs = input_fingerprints(self.drawings, getattr(self, "input_step", None))
            if getattr(self, "_progress_inputs", None) is not None and self._progress_inputs != inputs:
                raise ValueError("Declared inputs changed; dimension readings cannot be reused")
            self._check_dimension_sources(rows, correction)
            mirror = self.work / "dims.json"
            if mirror.is_symlink():
                raise ValueError("Dimension transcription must not be a symlink")
            try:
                mirror_current = mirror.is_file() and json.loads(mirror.read_text(encoding="utf-8")) == rows
            except ValueError:
                mirror_current = False
        except (OSError, ValueError) as exc:
            return {"error": str(exc)}
        changed = changes["changed"] or pending is not None or not mirror_current
        if changed:
            self.dims, self._dimension_inputs = rows, inputs
            self._requirement_epoch = time.time_ns()
            try:
                save_progress(self.work, inputs, rows, self._read_sheets, dimension_inventory_recorded=True)
            except (OSError, ValueError) as exc:
                from cadai.v10 import infrastructure_failure
                detail = f"Cannot preserve attempted dimension progress: {type(exc).__name__}: {exc}"
                try:
                    infrastructure_failure.record(self.work, "dimension_inventory", detail,
                        details={"dimensions": {"schema_version": 1, "inputs": inputs, "ledger": {"dimensions": rows}}})
                except MemoryError:
                    raise
                except Exception as failure:
                    raise SystemExit(73) from failure
                return {"error": detail, "terminal_infrastructure_failure": True,
                        "note": "Preserve the checkpoint and attempted readings. Repair dimension storage before continuing this draw."}
        try:
            if changes["changed"] or pending is not None:
                history = None if not changes["changed"] else {
                    "inputs": inputs, "previous": None if previous is None else {"dimensions": previous},
                    "current": {"dimensions": rows}, "changes": changes, "correction": correction}
                result = publish(self.work, inputs, rows, history, pending=pending)
                if result.get("error"):
                    return result
            else:
                result = {}
            atomic_json(mirror, rows)
            if changed:
                self._save_verification_bar({"passed": False,
                    "reasons": ["Recorded readings changed; recheck the requirement inventory against the current candidate."]})
        except (OSError, ValueError) as exc:
            return {"error": str(exc), "note": "Keep the pending readings; retry publication for unchanged declared inputs."}
        self.dims, self._dimension_inputs = rows, inputs
        self._progress_inputs = inputs
        completion = self._completion_status()
        return {"recorded": len(rows), "changes": changes, **result,
                "dimension_coverage": completion["dimension_coverage"],
                "note": "Use the returned stable ids in record_requirements dimension_ids and bind each geometric reading to a typed measurement. Its recorded value must agree with the source expectation and current saved-STEP measurement."}

    def _completion_status(self):
        revision = getattr(self, "_build_n", 0)
        try:
            inventory = self._requirement_inventory()
        except (OSError, ValueError) as exc:
            known = getattr(self, "_requirements", {})
            if isinstance(exc, PendingRequirementPublication):
                known = exc.state["entries"]
            return {"status": "inventory_unresolved", "geometry_revision": revision,
                    "unresolved": list(known) if isinstance(known, dict) else [],
                    "entries": [], "issue": str(exc), "dimension_coverage": self._dimension_completion([]),
                    "note": "Preserve the checkpoint and restore the recorded requirements for unchanged declared inputs. Missing or changed readings cannot clear a known obligation."}
        from cadai.v10.requirement_checks import status_for_checks
        reports = self._requirement_check_reports() if any(
            entry["status"] == "checked" and entry.get("checks") for entry in inventory.values()) else {}
        entries = []
        for entry in inventory.values():
            entry = dict(entry)
            if entry["status"] == "checked" and (
                    entry.get("geometry_revision") != revision
                    or entry.get("session_epoch") != self._requirement_epoch):
                entry["status"] = "stale"
            elif entry["status"] == "checked":
                entry["verification"] = status_for_checks(entry.get("checks", []), **reports)
                if entry["verification"]["status"] != "consistent":
                    entry["status"] = "unverified"
            entries.append(entry)
        unresolved = [entry["id"] for entry in entries if entry["status"] != "checked"]
        dimensions = self._dimension_completion(entries, reports)
        unresolved.extend("dimension:" + identity for identity in dimensions["unresolved"])
        return {"status": "inventory_missing" if not entries else
                ("unresolved" if unresolved or dimensions["status"] != "consistent" else "reported_checked"),
                "geometry_revision": revision, "unresolved": unresolved, "entries": entries,
                "dimension_coverage": dimensions,
                "next_actions": (["record_requirements: publish source-derived obligations before declaring any checked"] if not entries else [])
                    + (["record_features / record_sections: bind unresolved source readings to located numerical quantities; a current bank is checked automatically",
                        "analyze: calculate source-derived bindings or inspect the candidate without a geometry mutation",
                        "reconcile_requirements: submit explicit requirement IDs only after their current saved checks are consistent",
                        "completion_status: inspect remaining unknowns or contradictions; repair only the identified failure"] if unresolved else []),
                "note": "Checked declarations require linked current saved-output evidence. Source interpretation and complete drawing coverage remain caller assertions; finite witnesses and recorded sections do not prove full geometric fidelity."}

    def _requirement_check_reports(self):
        reports = {}
        revision = getattr(self, "_build_n", 0)
        digest = getattr(self, "_banked_sha256", None)
        output = Path(self.out) if self.out else None
        receipt_path = self.work / "bank-receipt.json"
        try:
            if (not digest or getattr(self, "_banked_revision", None) != revision
                    or output is None or output.is_symlink() or not output.is_file()
                    or receipt_path.is_symlink() or not receipt_path.is_file()):
                return reports
            receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
            if (not isinstance(receipt, dict) or receipt.get("output_path") != str(output.resolve())
                    or receipt.get("sha256") != digest
                    or hashlib.sha256(output.read_bytes()).hexdigest() != digest):
                return reports
        except (OSError, ValueError):
            return reports

        def current(report, path, kind):
            return (isinstance(report, dict) and type(report.get("schema_version")) is int
                    and report["schema_version"] == 1
                    and type(report.get("geometry_revision")) is int
                    and report["geometry_revision"] == revision
                    and type(report.get("session_epoch")) is int
                    and self._witness_epoch_current(report, kind)
                    and report.get("output_sha256") == digest
                    and self._saved_check_matches(path, report))

        try:
            from cadai.v10.feature_witness import report_covers_inventory
            ledger = getattr(self, "features", None)
            saved = self._read_feature_inventory()
            report = getattr(self, "_banked_feature_checks", None)
            if (saved is not None and saved["ledger"] == ledger
                    and saved["baseline_frame"] == getattr(self, "_baseline_frame", None)
                    and current(report, self.work / "feature-checks.json", "feature")
                    and report.get("ledger_sha256") == self._feature_ledger_hash()
                    and isinstance(report.get("scope"), dict) and report["scope"].get("all_features") is True
                    and report_covers_inventory(ledger, report)):
                reports["feature_report"] = report
        except (OSError, ValueError, TypeError):
            pass
        try:
            from cadai.v10.section_witness import report_covers_inventory
            ledger = getattr(self, "sections", None)
            saved = self._read_section_inventory()
            report = getattr(self, "_banked_section_checks", None)
            if (saved is not None and saved["ledger"] == ledger
                    and current(report, self.work / "section-checks.json", "section")
                    and report.get("ledger_sha256") == self._section_ledger_hash()
                    and isinstance(report.get("scope"), dict) and report["scope"].get("all_sections") is True
                    and report_covers_inventory(ledger, report)):
                reports["section_report"] = report
        except (OSError, ValueError, TypeError):
            pass
        try:
            from cadai.v10.edit_preservation import normalize_policy, policy_hash
            path = self.work / "edit-policy.json"
            report = getattr(self, "_banked_edit_checks", None)
            if self.mode == "edit" and not path.is_symlink() and current(report, self.work / "edit-checks.json", "edit"):
                saved = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(saved, dict) or type(saved.get("schema_version")) is not int or saved["schema_version"] != 1:
                    raise ValueError("Invalid saved edit policy")
                policy = normalize_policy(saved.get("frame"), saved.get("regions"), saved.get("volume_tolerance_mm3"))
                if report.get("policy_sha256") == policy_hash(policy):
                    reports["material_report"] = report
        except (OSError, ValueError, TypeError):
            pass
        return reports

    def _repair_diagnostic_page(self, completion, reports, args):
        from cadai.v10.repair_diagnostics import diagnostic_page
        readings = {}
        for kind in ("feature", "section"):
            ledger = getattr(self, "features" if kind == "feature" else "sections", None)
            try:
                saved = self._read_feature_inventory() if kind == "feature" else self._read_section_inventory()
                if (saved is not None and saved["ledger"] == ledger
                        and (kind != "feature" or saved["baseline_frame"] == getattr(self, "_baseline_frame", None))):
                    readings[kind + "_ledger"] = ledger
            except (OSError, ValueError, TypeError):
                pass
        return diagnostic_page(completion, **reports,
            **readings,
            offset=args.get("offset", 0), limit=args.get("limit", 8),
            requirement_id=args.get("requirement_id"),
            observations_offset=args.get("observations_offset", 0),
            observations_limit=args.get("observations_limit", 4))

    def _diagnostic_output_hash(self):
        output = Path(self.out) if self.out else None
        if output is None or not output.exists() and not output.is_symlink():
            return None
        if output.is_symlink() or not output.is_file():
            raise ValueError("Diagnostic output must be a regular STEP file")
        return hashlib.sha256(output.read_bytes()).hexdigest()

    def _verification_issues(self, args):
        from cadai.v10.completion_evidence import capture
        try:
            evidence = capture(self.work, self.drawings, getattr(self, "input_step", None))
            digest = self._diagnostic_output_hash()
            completion = self._completion_status()
            reports = self._requirement_check_reports()
            page = self._repair_diagnostic_page(completion, reports, args)
            if (capture(self.work, self.drawings, getattr(self, "input_step", None)) != evidence
                    or self._diagnostic_output_hash() != digest):
                raise ValueError("Diagnostic inputs, records or saved STEP changed during inspection")
        except (OSError, ValueError) as exc:
            return {"error": str(exc), "diagnostics_context_current": False,
                    "issues": [], "note": "Reconcile the recorded inputs and readings, then recheck the current banked geometry. Stale repair examples are withheld."}
        return dict(page, diagnostics_context_current=True,
                    geometry_revision=getattr(self, "_build_n", 0),
                    session_epoch=self._requirement_epoch, output_sha256=digest,
                    current_saved_reports=sorted(reports))

    def _analyze(self, code):
        if not isinstance(code, str) or not code.strip():
            return {"error": "Supply nonempty analysis code."}
        tools = self._bd_tools()
        before = self._execution_identity(allow_empty=True)
        if before is None:
            return {"error": "Analysis requires provable native state identity; preserve the checkpoint and resolve the unsupported session state."}
        revision = getattr(self, "_build_n", 0)
        self._build_n = revision + 1
        result = tools["execute"].fn(code=code)
        if self._tool_error(result, "execute") or self._execution_identity(allow_empty=True) != before:
            return {"error": "Analysis failed or changed native state. Revision invalidated; saved checks are stale. Preserve the checkpoint and inspect/recover before continuing.",
                    "execution_result": result}
        self._build_n = revision
        self._execute_unchanged = True
        return result

    def _reconcile_requirements(self, ids):
        from cadai.v10.requirement_checks import status_for_checks
        if (not isinstance(ids, list) or not ids or len(ids) > 2048
                or any(not isinstance(identity, str) or not identity.strip() for identity in ids)
                or len(set(ids)) != len(ids)):
            return {"error": "Supply distinct existing requirement ids."}
        try:
            inventory = self._requirement_inventory()
            if any(identity not in inventory for identity in ids):
                raise ValueError("Unknown requirement id; record its source interpretation first")
            reports = self._requirement_check_reports()
            entries = {entry["id"]: entry for entry in self._completion_status()["entries"]}
            selected = []
            for identity in ids:
                entry = dict(inventory[identity])
                check = status_for_checks(entry.get("checks", []), **reports)
                if check["status"] != "consistent":
                    raise ValueError(identity + ": current saved native checks are " + check["status"])
                entry.update(status="checked", geometry_revision=getattr(self, "_build_n", 0),
                             session_epoch=self._requirement_epoch, verification=check,
                             evidence="Explicit source reconciliation against current saved native checks.")
                entries[identity] = entry
                selected.append(entry)
            dimensions = self._dimension_completion(list(entries.values()), reports)
            owned = {reading for entry in selected for reading in entry.get("dimension_ids", [])}
            readings = {reading["id"]: reading for reading in dimensions["readings"]}
            if any(reading not in readings or readings[reading]["status"] != "consistent" for reading in owned):
                raise ValueError("Owned numerical readings remain missing, unknown or contradicted; repair them before reconciliation")
            return self._record_requirements(selected)
        except (OSError, ValueError) as exc:
            return {"error": str(exc), "updated": [], "note": "Expectations and statuses preserved; use verification_issues for current failures."}

    def _record_requirements(self, entries):
        from cadai.v10.session_state import input_fingerprints
        from cadai.v10.mcp_supervisor import atomic_json
        from cadai.v10.requirement_checks import normalize_checks
        from cadai.v10.dimension_coverage import normalize_dimension_ids
        if not isinstance(entries, list) or not entries:
            return {"error": "Supply a nonempty requirement entry list."}
        retry_publication = False
        try:
            previous_inventory = self._requirement_inventory()
        except PendingRequirementPublication as exc:
            previous_inventory = exc.state["entries"]
            self._progress_inputs = exc.state["inputs"]
            retry_publication = True
            if not hasattr(self, "_requirement_epoch"):
                self._requirement_epoch = time.time_ns()
        except (OSError, ValueError) as exc:
            return {"error": str(exc)}
        inventory = dict(previous_inventory)
        seen = set()
        for entry in entries:
            if not isinstance(entry, dict):
                return {"error": "Each requirement must be an object."}
            for field in ("id", "requirement"):
                if not isinstance(entry.get(field), str) or not entry[field].strip():
                    return {"error": f"Requirement {field} must be a nonempty string."}
            if entry["id"] != entry["id"].strip():
                return {"error": "Requirement id must not have surrounding whitespace."}
            if entry["id"] in seen:
                return {"error": "Do not repeat an id in one update."}
            seen.add(entry["id"])
            source = entry.get("source")
            if not isinstance(source, dict) or not isinstance(source.get("view"), str) or not source["view"].strip():
                return {"error": "Each requirement needs a source sheet and view."}
            sheet = source.get("sheet")
            if sheet == "edit_instruction":
                valid_source = self.mode == "edit"
            else:
                valid_source = (type(sheet) is int and 1 <= sheet <= len(self.drawings))
            if not valid_source:
                return {"error": "Requirement source must be a declared sheet or this edit instruction."}
            status = entry.get("status")
            if status not in ("pending", "built", "checked", "blocked"):
                return {"error": "Choose pending, built, checked or blocked."}
            evidence = entry.get("evidence", "")
            if not isinstance(evidence, str) or (status in ("checked", "blocked") and not evidence.strip()):
                return {"error": "checked needs a concrete check summary; blocked needs its reason."}
            previous = inventory.get(entry["id"])
            try:
                checks = normalize_checks(entry.get("checks", previous.get("checks", []) if previous else []))
                dimension_ids = normalize_dimension_ids(entry.get("dimension_ids", previous.get("dimension_ids", []) if previous else []))
            except ValueError as exc:
                return {"error": str(exc)}
            history = list(previous.get("history", [])) if previous else []
            if previous and (source != previous["source"] or entry["requirement"] != previous["requirement"]
                             or checks != previous.get("checks", []) or dimension_ids != previous.get("dimension_ids", [])):
                correction = entry.get("correction")
                if not isinstance(correction, str) or not correction.strip():
                    return {"error": "Changing a requirement's source, meaning or check bindings requires a correction explanation. "
                            "Keep its source, text and checks stable for ordinary status updates."}
                if status == "checked":
                    return {"error": "Record the corrected requirement unresolved first, then check it again."}
                history.append({"source": previous["source"], "requirement": previous["requirement"],
                                "status": previous["status"], "evidence": previous["evidence"],
                                "checks": previous.get("checks", []), "correction": correction})
                if previous.get("dimension_ids"):
                    history[-1]["dimension_ids"] = previous["dimension_ids"]
            inventory[entry["id"]] = {"id": entry["id"], "source": dict(source),
                "requirement": entry["requirement"], "status": status, "evidence": evidence, "checks": checks,
                "geometry_revision": getattr(self, "_build_n", 0),
                "session_epoch": self._requirement_epoch, "history": history}
            if dimension_ids:
                inventory[entry["id"]]["dimension_ids"] = dimension_ids
        try:
            self._validate_requirement_entries(inventory)
            inputs = input_fingerprints(self.drawings, getattr(self, "input_step", None))
            if getattr(self, "_progress_inputs", None) is not None and inputs != self._progress_inputs:
                raise ValueError("Declared inputs changed; requirement readings cannot be reused")
        except (OSError, ValueError) as exc:
            return {"error": str(exc)}
        history = self.work / "requirements-history"
        if history.is_symlink():
            return {"error": "Requirement history must not be a symlink"}
        if inventory != previous_inventory or retry_publication:
            saved = {"schema_version": 1, "inputs": inputs, "entries": inventory}
            try:
                atomic_json(self.work / "requirements-state.json", dict(saved, committed=False))
            except (OSError, ValueError) as exc:
                from cadai.v10 import infrastructure_failure
                detail = "Cannot preserve the pending requirement update: " + f"{type(exc).__name__}: {exc}"
                self._requirements = inventory
                self._requirement_publication_failed = detail
                try:
                    infrastructure_failure.record(self.work, "requirement_inventory", detail,
                                                  details={"requirements": saved})
                except MemoryError:
                    raise
                except Exception as failure:
                    log(f"Cannot persist requirement publication failure: {failure}")
                    raise SystemExit(73) from failure
                return {"error": detail, "terminal_infrastructure_failure": True,
                        "note": "Preserve the checkpoint and attempted readings. Repair requirement persistence before continuing this draw."}
            history.mkdir(exist_ok=True)
            atomic_json(history / f"{time.time_ns()}.json", {
                "schema_version": 1, "inputs": inputs,
                "previous": previous_inventory, "current": inventory})
            atomic_json(self.work / "requirements.json", saved)
            atomic_json(self.work / "requirements-state.json", dict(saved, committed=True))
        self._requirements = inventory
        self._progress_inputs = inputs
        return self._completion_status()

    def _feature_ledger_hash(self):
        return hashlib.sha256(json.dumps(self.features, sort_keys=True,
                                         separators=(",", ":")).encode()).hexdigest()

    def _witness_context(self, kind, reading_epoch=None):
        from cadai.v10.session_state import input_fingerprints
        epoch = getattr(self, "_verification_session_epoch", None)
        if type(epoch) is not int:
            return None
        context = {"session_epoch": epoch,
                   "reading_epoch": self._requirement_epoch if reading_epoch is None else reading_epoch,
                   "inputs": input_fingerprints(self.drawings, getattr(self, "input_step", None))}
        if kind == "feature":
            context.update(ledger_sha256=self._feature_ledger_hash(),
                           baseline_frame=getattr(self, "_baseline_frame", None))
        elif kind == "section":
            context["ledger_sha256"] = self._section_ledger_hash()
        elif kind == "edit":
            from cadai.v10.edit_preservation import normalize_policy, policy_hash
            path = self.work / "edit-policy.json"
            if path.is_symlink():
                raise ValueError("Edit policy must not be a symlink")
            policy = json.loads(path.read_text(encoding="utf-8"))
            policy = normalize_policy(policy.get("frame"), policy.get("regions"),
                                      policy.get("volume_tolerance_mm3"))
            context["policy_sha256"] = policy_hash(policy)
        else:
            raise ValueError("Unknown witness kind")
        return context

    def _witness_epoch_current(self, report, kind):
        # Reading updates stale declarations, not unchanged native measurements.
        if type(report.get("session_epoch")) is not int:
            return False
        if report.get("verification_context") is None:
            return report["session_epoch"] == self._requirement_epoch
        try:
            context = self._witness_context(kind, report["session_epoch"])
            return context is not None and report["verification_context"] == context
        except (OSError, ValueError, TypeError, AttributeError):
            return False

    def _check_feature_sources(self, ledger, correction=None):
        sources = [feature["source"] for feature in ledger["features"]]
        if correction is not None:
            sources.append(correction["source"])
        for source in sources:
            sheet = source["sheet"]
            if (sheet == "edit_instruction" and self.mode != "edit"
                    or type(sheet) is int and sheet > len(self.drawings)):
                raise ValueError("Feature source must cite a declared drawing sheet or edit instruction.")
            if sheet == "edit_instruction" and not re.fullmatch(
                    r"[0-9a-f]{64}", os.environ.get("HARNESS_INSTRUCTION_SHA256", "")):
                raise ValueError("Edit-instruction feature readings require the driver's instruction identity.")

    def _section_ledger_hash(self):
        return hashlib.sha256(json.dumps(self.sections, sort_keys=True,
                                         separators=(",", ":")).encode()).hexdigest()

    def _check_section_sources(self, ledger, correction=None):
        sources = [section["source"] for section in ledger["sections"]]
        if correction is not None:
            sources.append(correction["source"])
        for source in sources:
            sheet = source["sheet"]
            if (sheet == "edit_instruction" and self.mode != "edit"
                    or type(sheet) is int and sheet > len(self.drawings)):
                raise ValueError("Section source must cite a declared drawing sheet or edit instruction.")
            if sheet == "edit_instruction" and not re.fullmatch(
                    r"[0-9a-f]{64}", os.environ.get("HARNESS_INSTRUCTION_SHA256", "")):
                raise ValueError("Edit-instruction section readings require the driver's instruction identity.")

    def _execution_identity(self, *, allow_empty=False):
        from cadai.v10.execution_identity import capture
        if self._bd is None or getattr(self, "hobby", False):
            # Hobby execution also owns a hidden editable recipe/tree; a native
            # solid identity alone cannot retain that construction provenance.
            return None
        try:
            return capture(self._bd._resolve_session()._session, allow_empty=allow_empty)
        except MemoryError:
            raise
        except Exception:
            return None

    def _reading_data(self, args, key, expected):
        variable_key = key + "_variable"
        if (key in args) == (variable_key in args):
            raise ValueError(f"Supply exactly one of {key} or {variable_key}")
        if key in args:
            return args[key]
        variable = args[variable_key]
        if not isinstance(variable, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", variable):
            raise ValueError(f"{variable_key} must be a plain variable name")
        namespace = self.bd._resolve_session()._session.namespace
        if variable not in namespace or type(namespace[variable]) is not expected:
            raise ValueError(f"{variable_key} must name an existing source-reading {expected.__name__}")
        return json.loads(json.dumps(namespace[variable], allow_nan=False))

    def _check_recorded_bank(self, kind):
        # Source publication can follow banking. Measure the saved artifact
        # immediately instead of sending the caller through live diagnostics.
        if (not getattr(self, "_banked_sha256", None)
                or getattr(self, "_banked_revision", None) != getattr(self, "_build_n", 0)):
            return {"status": "pending_bank", "reason": "Bank the current candidate to check these readings on the saved STEP."}
        try:
            if self._diagnostic_output_hash() != self._banked_sha256:
                return {"status": "unknown", "reason": "The saved STEP differs from this session's banking receipt."}
            return (self._verify_sections(banked=True) if kind == "section"
                    else self._verify_features(banked=True))
        except MemoryError:
            raise
        except Exception as exc:
            setattr(self, "_banked_" + kind + "_checks", None)
            return {"status": "unknown", "reason": f"Saved STEP verification failed: {type(exc).__name__}: {exc}"}

    def _record_sections(self, args):
        from cadai.v10.section_inventory import reconcile
        from cadai.v10.feature_inventory import validate_correction
        from cadai.v10.section_witness import validate_ledger
        from cadai.v10.session_state import input_fingerprints
        from cadai.v10.reading_publication import PendingReadingPublication, publish
        data = self._reading_data(args, "ledger", dict)
        incoming = validate_ledger(data)
        correction = validate_correction(args.get("correction"))
        self._check_section_sources(incoming, correction)
        pending = None
        previous = getattr(self, "sections", None)
        try:
            saved = self._read_section_inventory()
        except PendingReadingPublication as exc:
            pending = exc.state
            saved = {key: value for key, value in pending.items() if key not in ("committed", "events")}
            self._progress_inputs = saved["inputs"]
        if pending is not None or previous is None:
            previous = saved["ledger"] if saved is not None else None
        elif saved is None or saved["ledger"] != previous:
            raise ValueError("Section readings differ from this session; preserve the recorded inventory")
        if previous is not None:
            self._check_section_sources(previous)
        ledger, delta = reconcile(previous, incoming, correction=correction,
                                  retire=args.get("retire", []))
        inputs = input_fingerprints(self.drawings, self.input_step)
        if getattr(self, "_progress_inputs", None) is not None and inputs != self._progress_inputs:
            raise ValueError("Declared inputs changed; section readings cannot be reused.")
        history_path = None
        if delta["changed"] or pending is not None:
            record = {"previous": previous, "current": ledger, "changes": delta,
                      "correction": correction, "inputs": inputs} if delta["changed"] else None
            publication = publish(self.work, "section", {"schema_version": 1,
                                  "inputs": inputs, "ledger": ledger}, record, pending=pending)
            if publication.get("error"):
                self.sections = ledger
                return publication
            history_path = publication["history_file"]
            self._section_checks = None
            self._banked_section_checks = None
            self._requirement_epoch = time.time_ns()
        self.sections = ledger
        self._progress_inputs = inputs
        result = {"recorded": len(ledger["sections"]),
                "primitives": sum(len(section["primitives"]) for section in ledger["sections"]),
                "tangencies": sum(len(section["tangencies"]) for section in ledger["sections"]),
                "changes": delta, "history_file": history_path,
                "note": "Located section expectations are sourced readings. Check the geometry independently; the readings and section choices can still be wrong."}
        if delta["changed"] or pending is not None:
            result["banked_verification"] = self._check_recorded_bank("section")
        return result

    def _normalize_section_inventory(self, saved):
        from cadai.v10.section_witness import validate_ledger
        from cadai.v10.session_state import input_fingerprints
        if (not isinstance(saved, dict) or type(saved.get("schema_version")) is not int
                or saved["schema_version"] != 1):
            raise ValueError("Invalid saved section inventory")
        inputs = input_fingerprints(self.drawings, getattr(self, "input_step", None))
        if saved.get("inputs") != inputs or (getattr(self, "_progress_inputs", None) is not None
                                            and self._progress_inputs != inputs):
            raise ValueError("Declared inputs changed; cannot reuse prior section readings")
        ledger = validate_ledger(saved.get("ledger"))
        self._check_section_sources(ledger)
        return {"schema_version": 1, "inputs": inputs, "ledger": ledger}

    def _validate_section_history(self, record, inputs):
        from cadai.v10.feature_inventory import validate_correction
        from cadai.v10.section_inventory import reconcile
        if (not isinstance(record, dict) or set(record) != {"previous", "current", "changes", "correction", "inputs"}
                or record.get("inputs") != inputs):
            raise ValueError("Invalid section reading history")
        current = self._normalize_section_inventory({"schema_version": 1, "inputs": inputs,
                                                     "ledger": record.get("current")})["ledger"]
        previous = record.get("previous")
        if previous is not None:
            previous = self._normalize_section_inventory({"schema_version": 1, "inputs": inputs,
                                                          "ledger": previous})["ledger"]
        correction = validate_correction(record.get("correction"))
        self._check_section_sources(current, correction)
        changes = record.get("changes")
        if not isinstance(changes, dict):
            raise ValueError("Invalid section reading changes")
        merged, _ = reconcile(previous, current, correction=correction, retire=changes.get("retired", []))
        if merged != current:
            raise ValueError("Section history drops a recorded reading")

    def _read_section_inventory(self):
        from cadai.v10.reading_publication import read
        return read(self.work, "section", self._normalize_section_inventory,
                    self._validate_section_history, recorded=getattr(self, "sections", None) is not None)

    def _restore_section_inventory(self):
        from cadai.v10.reading_publication import PendingReadingPublication
        try:
            saved = self._read_section_inventory()
            if saved is None:
                return {"restored": False}
            previous = getattr(self, "sections", None)
            if previous is not None and saved["ledger"] != previous:
                raise ValueError("Section readings differ from this session; preserve the recorded inventory")
        except PendingReadingPublication as exc:
            self.sections = exc.state["ledger"]
            self._progress_inputs = exc.state["inputs"]
            self._section_checks = self._banked_section_checks = None
            return {"restored": True, "publication_pending": True,
                    "recorded": len(self.sections["sections"]),
                    "note": str(exc)}
        except (OSError, ValueError) as exc:
            return {"error": str(exc)}
        self.sections = saved["ledger"]
        self._progress_inputs = saved["inputs"]
        self._section_checks = None
        self._banked_section_checks = None
        return {"restored": True, "recorded": len(self.sections["sections"])}

    def _verify_sections(self, object_name="", banked=False):
        from cadai.v10.section_witness import evaluate
        from cadai.v10.mcp_supervisor import atomic_json
        ledger = getattr(self, "sections", None)
        self._section_checks = None
        if banked:
            self._banked_section_checks = None
        try:
            saved = self._read_section_inventory()
            if saved is not None and saved["ledger"] != ledger:
                raise ValueError("Restore the recorded section inventory before checking")
        except (OSError, ValueError) as exc:
            return {"status": "unknown", "reason": str(exc)}
        if ledger is None or not ledger["sections"]:
            return {"status": "unknown", "reason": "Record drawing-derived section expectations first."}
        output_hash = None
        if banked:
            self._banked_section_checks = None
            try:
                shape, output_hash = self._read_banked_shape()
            except MemoryError:
                raise
            except Exception as exc:
                return {"status": "unknown", "reason": f"Cannot check the banked STEP: {type(exc).__name__}: {exc}"}
        else:
            session = self.bd._resolve_session()._session
            if object_name and object_name not in session.objects:
                return {"status": "unknown", "reason": f"Unknown registered object: {object_name}"}
            shape = session.objects[object_name] if object_name else session.current_shape
        report = evaluate(shape, ledger)
        report.update(geometry_revision=getattr(self, "_build_n", 0),
                      session_epoch=self._requirement_epoch, ledger_sha256=self._section_ledger_hash(),
                      verification_context=self._witness_context("section"),
                      object_name="<banked STEP>" if banked else object_name or "<current shape>",
                      scope={"all_sections": True, "recorded_sections": len(ledger["sections"])})
        if banked:
            report["output_sha256"] = output_hash
        evidence_dir = self.work / "section-checks"
        if evidence_dir.is_symlink():
            raise ValueError("Section evidence directory must not be a symlink")
        evidence_dir.mkdir(exist_ok=True)
        evidence_path = evidence_dir / f"{time.time_ns()}.json"
        with evidence_path.open("x", encoding="utf-8") as fh:
            json.dump(report, fh, indent=2)
        atomic_json(self.work / ("section-checks.json" if banked else "section-live-checks.json"), report)
        self._section_checks = report
        if banked:
            self._banked_section_checks = report
        response = dict(report)
        response["evidence_file"] = str(evidence_path)
        response["repair_details"] = "Use verification_issues() for source expectations, observed saved-bank section curves/joins and paginated repair examples. Live checks cannot approve the saved STEP."
        return response

    def _read_banked_shape(self):
        output = Path(self.out) if self.out else None
        receipt_path = self.work / "bank-receipt.json"
        if (output is None or not output.is_file() or output.is_symlink()
                or not receipt_path.is_file() or receipt_path.is_symlink()):
            raise ValueError("No banked output and receipt in this run")
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        data = output.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        if (receipt.get("output_path") != str(output.resolve())
                or receipt.get("sha256") != digest):
            raise ValueError("The saved STEP differs from the banking receipt")
        # Recovery and saved-output checks can be the first native request.
        # Declare and attest this worker before import_step does native work.
        self.bd
        # Reimport exactly the hashed bytes, even if the public output changes.
        with tempfile.NamedTemporaryFile(dir=self.work, prefix="banked-check-",
                                         suffix=".step", delete=False) as fh:
            temporary = Path(fh.name)
            fh.write(data)
        try:
            from build123d import import_step
            shape = import_step(str(temporary))
        finally:
            temporary.unlink(missing_ok=True)
        return shape, digest

    def _normalize_feature_inventory(self, saved):
        from cadai.v10.feature_witness import validate_ledger
        from cadai.v10.session_state import input_fingerprints
        if (not isinstance(saved, dict) or type(saved.get("schema_version")) is not int
                or saved.get("schema_version") != 1):
            raise ValueError("Invalid saved feature inventory")
        inputs = input_fingerprints(self.drawings, getattr(self, "input_step", None))
        if saved.get("inputs") != inputs or (getattr(self, "_progress_inputs", None) is not None
                                            and self._progress_inputs != inputs):
            raise ValueError("Declared inputs changed; cannot reuse prior feature readings")
        ledger = validate_ledger(saved.get("ledger"))
        self._check_feature_sources(ledger)
        baseline_frame = saved.get("baseline_frame")
        if baseline_frame is not None and baseline_frame != ledger["frame"]:
            raise ValueError("Protected baseline frame differs from the recorded feature frame")
        return {"schema_version": 1, "inputs": inputs, "ledger": ledger,
                "baseline_frame": baseline_frame}

    def _validate_feature_history(self, record, inputs):
        from cadai.v10.feature_inventory import reconcile, validate_correction
        if (not isinstance(record, dict) or set(record) != {"previous", "current", "changes", "correction", "inputs",
                                                          "baseline_frame_before", "baseline_frame_after"}
                or record.get("inputs") != inputs):
            raise ValueError("Invalid feature reading history")
        current = self._normalize_feature_inventory({"schema_version": 1, "inputs": inputs,
            "ledger": record.get("current"), "baseline_frame": record.get("baseline_frame_after")})
        previous = record.get("previous")
        if previous is not None:
            previous = self._normalize_feature_inventory({"schema_version": 1, "inputs": inputs,
                "ledger": previous, "baseline_frame": record.get("baseline_frame_before")})["ledger"]
        correction = validate_correction(record.get("correction"))
        self._check_feature_sources(current["ledger"], correction)
        if record.get("baseline_frame_before") is not None \
                and record.get("baseline_frame_before") != current["baseline_frame"] and correction is None:
            raise ValueError("Changing the protected baseline frame requires a drawing-sourced correction")
        changes = record.get("changes")
        if not isinstance(changes, dict):
            raise ValueError("Invalid feature reading changes")
        merged, _ = reconcile(previous, current["ledger"], correction=correction,
                              retire=changes.get("retired", []))
        if merged != current["ledger"]:
            raise ValueError("Feature history drops a recorded reading")

    def _read_feature_inventory(self):
        from cadai.v10.reading_publication import read
        return read(self.work, "feature", self._normalize_feature_inventory,
                    self._validate_feature_history, recorded=getattr(self, "features", None) is not None)

    def _restore_feature_inventory(self):
        from cadai.v10.reading_publication import PendingReadingPublication
        try:
            saved = self._read_feature_inventory()
            if saved is None:
                return {"restored": False}
            previous = getattr(self, "features", None)
            if previous is not None and (saved["ledger"] != previous
                    or saved["baseline_frame"] != getattr(self, "_baseline_frame", None)):
                raise ValueError("Feature readings differ from this session; preserve the recorded inventory")
        except PendingReadingPublication as exc:
            self.features = exc.state["ledger"]
            self._baseline_frame = exc.state["baseline_frame"]
            self._progress_inputs = exc.state["inputs"]
            self._feature_checks = self._banked_feature_checks = None
            return {"restored": True, "publication_pending": True,
                    "recorded": len(self.features["features"]), "note": str(exc)}
        except (OSError, ValueError) as exc:
            return {"error": str(exc)}
        self.features = saved["ledger"]
        self._baseline_frame = saved["baseline_frame"]
        self._progress_inputs = saved["inputs"]
        self._feature_checks = None
        self._banked_feature_checks = None
        return {"restored": True, "recorded": len(self.features["features"])}

    def _verify_features(self, object_name="", probe_budget=256, feature_id=None, banked=False):
        from cadai.v10.feature_witness import evaluate, evaluate_inventory
        self._feature_checks = None
        if banked:
            self._banked_feature_checks = None
        ledger = getattr(self, "features", None)
        try:
            saved = self._read_feature_inventory()
            if (saved is not None and (saved["ledger"] != ledger
                    or saved["baseline_frame"] != getattr(self, "_baseline_frame", None))):
                raise ValueError("Restore the recorded feature inventory before checking")
        except (OSError, ValueError) as exc:
            return {"status": "unknown", "reason": str(exc)}
        if ledger is None:
            return {"status": "unknown", "reason": "Record a drawing-derived feature ledger first."}
        scoped_ledger = ledger
        if feature_id is not None:
            selected = [feature for feature in ledger["features"] if feature["id"] == feature_id]
            if not selected:
                return {"error": "No recorded feature has this id.", "feature_id": feature_id}
            scoped_ledger = {**ledger, "features": selected}
        output_hash = None
        if banked:
            try:
                shape, output_hash = self._read_banked_shape()
            except MemoryError:
                raise
            except Exception as exc:
                self._banked_feature_checks = None
                return {"status": "unknown", "reason": f"Cannot check the banked STEP: {type(exc).__name__}: {exc}"}
        else:
            session = self.bd._resolve_session()._session
            if object_name:
                if object_name not in session.objects:
                    return {"status": "unknown", "reason": f"Unknown registered object: {object_name}"}
                shape = session.objects[object_name]
            else:
                shape = session.current_shape
        evaluator = evaluate_inventory if banked else evaluate
        report = evaluator(shape, scoped_ledger, baseline=getattr(self, "_original_baseline", None),
                          baseline_frame=getattr(self, "_baseline_frame", None),
                          probe_budget=probe_budget)
        report["schema_version"] = 1
        report["geometry_revision"] = getattr(self, "_build_n", 0)
        report["session_epoch"] = self._requirement_epoch
        report["verification_context"] = self._witness_context("feature")
        report["ledger_sha256"] = self._feature_ledger_hash()
        report["object_name"] = "<banked STEP>" if banked else object_name or "<current shape>"
        if banked:
            report["output_sha256"] = output_hash
        report["scope"] = {"recorded_features": len(ledger["features"]),
                           "checked_features": [feature["id"] for feature in scoped_ledger["features"]],
                           "protected_points_included": True,
                           "all_features": feature_id is None}
        evidence_dir = self.work / "feature-checks"
        if evidence_dir.is_symlink():
            raise ValueError("Feature evidence directory must not be a symlink")
        evidence_dir.mkdir(exist_ok=True)
        evidence_path = evidence_dir / f"{time.time_ns()}.json"
        encoded = json.dumps(report, indent=2)
        with evidence_path.open("x", encoding="utf-8") as fh:
            fh.write(encoded)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.work,
                                         prefix="feature-checks-", suffix=".tmp", delete=False) as fh:
            latest = Path(fh.name)
            fh.write(encoded)
        try:
            os.replace(latest, self.work / ("feature-checks.json" if banked else "feature-live-checks.json"))
        finally:
            latest.unlink(missing_ok=True)
        response = dict(report)
        response["evidence_file"] = str(evidence_path)
        issues, issue_count = [], 0

        def include_issue(issue):
            nonlocal issue_count
            issue_count += 1
            if len(issues) < 24:
                issues.append(issue)
            elif issue["status"] == "contradicted":
                for index in range(len(issues) - 1, -1, -1):
                    if issues[index]["status"] != "contradicted":
                        del issues[index]
                        issues.append(issue)
                        break

        for feature in report["features"]:
            for member in feature["members"]:
                for check in member["checks"]:
                    if check["status"] != "sampled_consistent":
                        include_issue({"feature": feature["id"], "member": member["id"], **check})
        for point in report["protected_points"]:
            for check in point["checks"]:
                if check["status"] != "sampled_consistent":
                    include_issue({"protected_point": point["id"], **check})
        issues.sort(key=lambda issue: issue["status"] != "contradicted")
        response["point_issues"] = issues
        response["point_issues_total"] = issue_count
        response["point_issues_omitted"] = issue_count - len(issues)
        response["repair_details"] = "Contradictions precede unknown observations. Use verification_issues() for current saved-bank source expectations, member details and paginated examples; omitted observations are not successful checks. Live/partial checks cannot approve the saved STEP."
        if feature_id is not None:
            response["requested_feature"] = feature_id
        self._feature_checks = report
        if banked:
            self._banked_feature_checks = report
        return response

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
                f"Do not guess in either direction. An invented hole removes "
                f"specified material; deleting an untranscribed but specified "
                f"hole loses the intended opening. Resolve its source first.")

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
                f"from. If you cannot source them, the sheet "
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
                      "(find_circles), or name the callout it comes from. "
                      "Missing transcription is not proof of an invented feature.")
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
            n, _ = Server.hole_qty(lab, d.get("qty", d.get("quantity")))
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
            n, certain = self.hole_qty(lab, d.get("qty", d.get("quantity")))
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
                f"SAME sheet={self._project_diff.get('sheet', 1)} and plan "
                "region / part_box, centre on the missed cluster; "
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
        if args.get("sheet", 1) != pd.get("sheet", 1):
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
        filtering = pd.get("annotation_filter") or {}
        if filtering.get("edge_pixels_matching_removed_ink", 0) > 0:
            return ("SHEET OVERLAY NEEDS SOURCE REVIEW — " + "; ".join(bits)
                    + ". Annotation filtering removed ink that matches projected edges. "
                    "Inspect the grey removed ink against the original drawing before changing geometry. "
                    "Raw ink can include annotations; preserve source-derived dimensions, sections and "
                    "feature checks. This diagnostic does not waive an unresolved mismatch.")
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
            name = node.id if isinstance(node, ast.Name) else (
                node.attr if isinstance(node, ast.Attribute) else "")
            imported = (any(alias.name in load for alias in node.names)
                        if isinstance(node, ast.ImportFrom) else False)
            if name in load or imported:
                return {"error":
                        "CLEAN ROOM — execute builds from code. Use "
                        "load_input() for the declared editing STEP; disk "
                        "geometry loaders, including aliases, are refused."}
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

    def _apply_defeature(self, args):
        from cadai.v10.defeature_trial import normalize_trial_selector, prepare, run

        self._build_n = getattr(self, "_build_n", 0) + 1
        self.looks_since_build, self.built_once = 0, True
        self._feature_checks = self._banked_feature_checks = None
        self._section_checks = self._banked_section_checks = None
        self._banked_revision = None
        self._save_verification_bar({"passed": False, "reasons": [
            "A native face-removal trial was attempted; recheck and bank the current candidate."]})
        try:
            if "surface_type" not in args and not {"face_indices", "native_content_sha256"} <= set(args):
                raise ValueError("Select surface_type or exact face_indices with native_content_sha256")
            selector = normalize_trial_selector(args)
            session = self.bd._resolve_session()._session
            name = selector["var"]
            if name in session.namespace:
                shape = session.namespace[name]
            elif name in session.objects:
                shape = session.objects[name]
            else:
                raise ValueError(f"Unknown editable shape: {name}")
            prepared = prepare(shape, selector)
        except (TypeError, ValueError, AttributeError) as exc:
            return {"error": str(exc), "committed": False, "native_call_executed": False}
        failures = getattr(self, "_defeature_failures", None)
        if failures is None:
            failures = self._defeature_failures = {}
        evidence_dir = self.work / "defeature-trials"
        if evidence_dir.is_symlink():
            raise ValueError("Native trial evidence directory must not be a symlink")
        evidence_dir.mkdir(exist_ok=True)
        if prepared.key in failures:
            prior = failures[prepared.key]
            path = Path(prior["evidence_file"])
            if path.is_symlink() or not path.is_file() \
                    or hashlib.sha256(path.read_bytes()).hexdigest() != prior["evidence_sha256"]:
                return {"error": "Prior native trial evidence changed or is missing; failure reuse is unresolved.",
                        "committed": False, "native_call_executed": False}
            return dict(prior, cached_failure=True, native_call_executed=False,
                        previous_selector=prior["selector"], selector=selector,
                        geometry_revision=self._build_n)
        candidate, report, reusable = run(prepared)
        report["geometry_revision"] = self._build_n
        if not report["input_preserved"]:
            # Native mutation cannot be undone by restoring Python bindings.
            # Discard every alias before any further edit or export can use it.
            candidate, reusable, session, failures = None, False, None, None
            self._needs_recovery = True
            try:
                self.reset_session()
            except MemoryError:
                raise
            except Exception as exc:
                log(f"untrusted native source could not be discarded: {exc}")
                os._exit(71)
            report.update(session_replaced=True, session_revision=self._build_n,
                          recovery_required=self._needs_recovery,
                          next_action="recover_candidate" if self._needs_recovery else (
                              "load_input" if self.mode == "edit" else "execute"))
        path = evidence_dir / f"{time.time_ns()}.json"
        data = json.dumps(report, sort_keys=True, indent=2, allow_nan=False).encode()
        with path.open("xb") as fh:
            fh.write(data)
        report.update(evidence_file=str(path), evidence_sha256=hashlib.sha256(data).hexdigest())
        if reusable:
            # Bounded evidence memory is not a retry limit; evicted failures
            # receive a new trial. Never retain native shapes in this cache.
            if len(failures) >= 128:
                failures.pop(next(iter(failures)))
            failures[prepared.key] = dict(report)
        if candidate is not None:
            self._publish_native_candidate(session, name, candidate, report, path)
        return report

    @staticmethod
    def _publish_native_candidate(session, name, candidate, report, path):
        from cadai.v10.mcp_supervisor import atomic_json
        objects_before, groups_before = dict(session.objects), dict(session.object_groups)
        namespace_before = dict(session.namespace)
        current_before, explicit_before = session.current_shape, session._shape_explicitly_set
        provenance_before = session.source_provenance
        try:
            # Mirror trusted show registration without invoking a mutable
            # namespace function. Execution and exports use both bindings.
            for binding in dict.fromkeys((name, "result")):
                session.release_object_name(binding)
                session.objects[binding] = candidate
                session.namespace[binding] = candidate
            session.current_shape, session._shape_explicitly_set = candidate, True
            session.source_provenance = None
            report["committed"] = True
            final = {key: value for key, value in report.items()
                     if key not in ("evidence_file", "evidence_sha256")}
            # Match atomic_json's encoding before its final write; no later
            # file read can roll geometry back after commitment.
            final_data = json.dumps(final, allow_nan=False).encode()
            report["evidence_sha256"] = hashlib.sha256(final_data).hexdigest()
            atomic_json(path, final)
        except Exception:
            session.namespace.clear()
            session.namespace.update(namespace_before)
            session.objects.clear()
            session.objects.update(objects_before)
            session.object_groups.clear()
            session.object_groups.update(groups_before)
            session.current_shape, session._shape_explicitly_set = current_before, explicit_before
            session.source_provenance = provenance_before
            raise

    def _apply_fillet(self, args):
        from cadai.v10.fillet_trial import prepare, run
        from cadai.v10.defeaturing import normalize_selector
        from cadai.v10.section_witness import validate_ledger
        from cadai.v10.mcp_supervisor import atomic_json

        self._build_n = getattr(self, "_build_n", 0) + 1
        self.looks_since_build, self.built_once = 0, True
        self._feature_checks = self._banked_feature_checks = None
        self._section_checks = self._banked_section_checks = None
        self._banked_revision = None
        self._save_verification_bar({"passed": False, "reasons": [
            "A native fillet trial was attempted; recheck and bank the current candidate."]})
        try:
            if set(args) - {"var", "radius", "edge_indices", "native_content_sha256", "section_ids"}:
                raise ValueError("Unsupported fillet argument")
            name = normalize_selector(var=args.get("var", "part"))["var"]
            ids = args.get("section_ids")
            if (not isinstance(ids, list) or not ids
                    or any(not isinstance(item, str) or not item.strip() for item in ids)
                    or len(set(ids)) != len(ids)):
                raise ValueError("section_ids must name distinct recorded sections")
            ledger = validate_ledger(getattr(self, "sections", None))
            self._check_section_sources(ledger)
            saved = self._read_section_inventory()
            if saved is None or saved["ledger"] != ledger:
                raise ValueError("Recorded section inventory differs from this session or declared inputs")
            selected = {section["id"]: section for section in ledger["sections"]}
            if any(identity not in selected for identity in ids):
                raise ValueError("section_ids must refer to recorded drawing/edit expectations")
            ledger = dict(ledger, sections=[selected[identity] for identity in ids])
            session = self.bd._resolve_session()._session
            if name in session.namespace:
                shape = session.namespace[name]
            elif name in session.objects:
                shape = session.objects[name]
            else:
                raise ValueError(f"Unknown editable shape: {name}")
            prepared = prepare(shape, args.get("radius"), args.get("edge_indices"),
                               args.get("native_content_sha256"))
        except (OSError, TypeError, ValueError, AttributeError) as exc:
            return {"error": str(exc), "committed": False, "native_call_executed": False}
        evidence_dir = self.work / "fillet-trials"
        if evidence_dir.is_symlink():
            raise ValueError("Native trial evidence directory must not be a symlink")
        evidence_dir.mkdir(exist_ok=True)
        candidate, report = run(prepared, ledger)
        report.update(geometry_revision=self._build_n, section_ids=ids,
                      section_ledger_sha256=self._section_ledger_hash())
        if report.get("source_preserved") is not True:
            candidate, session = None, None
            report.update(status="unknown", error="Native source preservation is unresolved; this session must not be reused.")
            self._needs_recovery = True
            try:
                self.reset_session()
            except MemoryError:
                raise
            except Exception as exc:
                log(f"untrusted native source could not be discarded: {exc}")
                os._exit(71)
            report.update(session_replaced=True, session_revision=self._build_n,
                          recovery_required=self._needs_recovery,
                          next_action="recover_candidate" if self._needs_recovery else (
                              "load_input" if self.mode == "edit" else "execute"))
        if report.get("status") != "consistent":
            candidate = None
        path = evidence_dir / f"{time.time_ns()}.json"
        atomic_json(path, report)
        data = json.dumps(report, allow_nan=False).encode()
        report.update(evidence_file=str(path), evidence_sha256=hashlib.sha256(data).hexdigest())
        if candidate is not None:
            self._publish_native_candidate(session, name, candidate, report, path)
        return report

    def _call_ours(self, name, args):
        if name == "publish_verification":
            plan = self._reading_data(args, "plan", dict)
            stages = {"features": "record_features", "sections": "record_sections",
                      "dimensions": "record_dimensions", "requirements": "record_requirements",
                      "edit_preservation": "compare_edit_material"}
            if (not isinstance(plan, dict) or not plan or set(plan) - (set(stages) | {"reconcile"})
                    or any(not isinstance(plan[key], dict) for key in stages if key in plan)):
                return {"error": "Supply a nonempty source plan with only the documented stage arguments."}
            if "reconcile" in plan and (not isinstance(plan["reconcile"], list) or not plan["reconcile"]
                    or any(not isinstance(identity, str) or not identity.strip() for identity in plan["reconcile"])
                    or len(set(plan["reconcile"])) != len(plan["reconcile"])):
                return {"error": "reconcile must explicitly list distinct existing requirement IDs."}
            completed, evidence = [], {}
            for key, tool in stages.items():
                if key not in plan:
                    continue
                try:
                    result = self._call_ours(tool, plan[key])
                except (OSError, ValueError, TypeError) as exc:
                    result = {"error": str(exc)}
                evidence[key] = result
                if self._tool_error(result, tool):
                    return {"error": "Verification plan stage failed: " + key, "failed_stage": key,
                            "completed_stages": completed, "stage_evidence": evidence,
                            "note": "Earlier source publications persist; repair only the failed stage. No geometry was repaired or requirement waived."}
                completed.append(key)
            if "reconcile" in plan:
                result = self._reconcile_requirements(plan["reconcile"])
                evidence["reconcile"] = result
                if result.get("error"):
                    return {"error": "Source publication retained; reconciliation is unresolved.",
                            "failed_stage": "reconcile", "completed_stages": completed, "stage_evidence": evidence}
                completed.append("reconcile")
            return {"completed_stages": completed, "stage_evidence": evidence,
                    "note": "Publication and explicit reconciliation use the existing strict checks. Call completion_status; this response does not approve completion."}
        if name == "analyze":
            return self._analyze(args.get("code"))
        if name == "apply_defeature":
            return self._apply_defeature(args)
        if name == "apply_fillet":
            return self._apply_fillet(args)
        if name == "compare_edit_material":
            from cadai.v10.edit_preservation import compare, normalize_policy, policy_hash, revise_policy
            from cadai.v10.mcp_supervisor import atomic_json
            self._banked_edit_checks = None
            if self.mode != "edit" or not getattr(self, "_original_baseline", None):
                return {"error": "Load the declared edit input first; its private baseline is required."}
            policy = normalize_policy(args.get("frame"), args.get("regions"), args.get("volume_tolerance", 1e-6))
            policy_path = self.work / "edit-policy.json"
            if policy_path.is_symlink():
                return {"error": "Edit policy must not be a symlink."}
            previous = json.loads(policy_path.read_text(encoding="utf-8")) if policy_path.exists() else None
            change = revise_policy(previous, policy, args.get("correction"))
            sources = [region["source"] for region in policy["regions"]]
            if change["correction"]:
                sources.append(change["correction"]["source"])
            if any(source["sheet"] != "edit_instruction" and source["sheet"] > len(self.drawings)
                   for source in sources):
                return {"error": "Region sources must refer to declared drawing sheets or edit_instruction."}
            self._requirement_inventory()
            evidence_dir = self.work / "edit-checks"
            if evidence_dir.is_symlink():
                raise ValueError("Edit evidence directory must not be a symlink")
            evidence_dir.mkdir(exist_ok=True)
            history_path = None
            if change["changed"]:
                history_path = evidence_dir / f"policy-{time.time_ns()}.json"
                with history_path.open("x", encoding="utf-8") as fh:
                    json.dump(change, fh, indent=2)
                atomic_json(policy_path, policy)
                if previous is not None:
                    self._requirement_epoch = time.time_ns()
                    self._save_verification_bar({"passed": False, "reasons": [
                        "Intended edit regions, frame or tolerance changed; recheck requirements and saved-output preservation."]})
            candidate, digest = self._read_banked_shape()
            report = compare(self._original_baseline, candidate, policy["regions"],
                             frame=policy["frame"], volume_tolerance=policy["volume_tolerance_mm3"])
            report.update(output_sha256=digest, geometry_revision=getattr(self, "_build_n", 0),
                          session_epoch=self._requirement_epoch, policy_sha256=policy_hash(policy),
                          verification_context=self._witness_context("edit"),
                          baseline="<private declared input>", object_name="<banked STEP>")
            evidence_path = evidence_dir / f"{time.time_ns()}.json"
            with evidence_path.open("x", encoding="utf-8") as fh:
                json.dump(report, fh, indent=2)
            atomic_json(self.work / "edit-checks.json", report)
            self._banked_edit_checks = report
            return dict(report, evidence_file=str(evidence_path),
                        policy_history_file=str(history_path) if history_path else None)
        if name == "inspect_geometry":
            from cadai.v10.geometry_inspection import inspect
            session = self.bd._resolve_session()._session
            object_name = args.get("object_name", "")
            source = args.get("source", "live")
            source_inputs = None
            if source not in ("live", "input"):
                return {"error": "source must be live or input"}
            if source == "input":
                from cadai.v10.session_state import input_fingerprints
                baseline_inputs = getattr(self, "_baseline_inputs", None)
                if object_name:
                    return {"error": "Do not combine private input inspection with object_name"}
                if (self.mode != "edit" or getattr(self, "_original_baseline", None) is None
                        or not getattr(self, "_input_loaded", False) or baseline_inputs is None):
                    return {"error": "Load the declared edit input before inspecting its private baseline"}
                if input_fingerprints(self.drawings, self.input_step) != baseline_inputs:
                    return {"error": "Declared inputs changed; private baseline inspection is unresolved"}
                shape, source_inputs = self._original_baseline, baseline_inputs
            elif object_name:
                if object_name in session.namespace:
                    shape = session.namespace[object_name]
                elif object_name in session.objects:
                    shape = session.objects[object_name]
                else:
                    return {"error": f"Unknown editable shape: {object_name}"}
            else:
                shape = session.current_shape
            report = inspect(shape, kind=args.get("kind", "summary"), offset=args.get("offset", 0),
                             limit=args.get("limit", 32), geometry_type=args.get("geometry_type"),
                             include_adjacency=args.get("include_adjacency", False))
            if shape is not None:
                from cadai.v10.defeature_trial import content_sha256
                try:
                    report["native_content_sha256"] = content_sha256(shape)
                except MemoryError:
                    raise
                except Exception as exc:
                    report.update(native_content_sha256=None,
                                  native_identity_issue=f"{type(exc).__name__}: {exc}")
            return dict(report, object_name="<private declared input>" if source == "input"
                        else object_name or "<current shape>", inspection_source=source, source_inputs=source_inputs,
                        geometry_revision=getattr(self, "_build_n", 0))
        if name == "recover_candidate":
            try:
                candidate, digest = self._read_banked_shape()
            except (OSError, ValueError) as e:
                return {"error": str(e)}
            valid = getattr(candidate, "is_valid", False)
            valid = valid() if callable(valid) else valid
            if (not valid or len(candidate.solids()) != 1
                    or not math.isfinite(candidate.volume) or candidate.volume <= 0):
                return {"error": "Recovered candidate is not one valid positive-volume solid."}
            restored = self._restore_feature_inventory()
            if restored.get("error"):
                return restored
            restored = self._restore_section_inventory()
            if restored.get("error"):
                return restored
            if self.mode == "edit" and not getattr(self, "_input_loaded", False):
                loaded = self._call_ours("load_input", {})
                if isinstance(loaded, dict) and loaded.get("error"):
                    return loaded
            session = self.bd._resolve_session()._session
            for binding in ("part", "result", "recovered"):
                session.release_object_name(binding)
                session.objects[binding] = candidate
                session.namespace[binding] = candidate
            session.current_shape = candidate
            session._shape_explicitly_set = True
            session.source_provenance = None
            self._defeature_failures = {}
            self._build_n = getattr(self, "_build_n", 0) + 1
            self._feature_checks = None
            self._banked_feature_checks = None
            self._section_checks = None
            self._banked_section_checks = None
            self.built_once = True
            self.looks_since_build = 0
            self._needs_recovery = False
            return {"recovered": "recovered", "namespace": ["part", "result", "recovered"],
                    "output_sha256": digest,
                    "note": "Geometry recovered. Construction variables are absent; recheck requirements and bank the current candidate."}
        if name == "record_requirements":
            return self._record_requirements(self._reading_data(args, "entries", list))
        if name == "reconcile_requirements":
            return self._reconcile_requirements(args.get("ids"))
        if name == "completion_status":
            return self._completion_status()
        if name == "verification_issues":
            return self._verification_issues(args)
        if name == "read_tool_evidence":
            from cadai.v10.tool_reports import read
            return read(self.work, args)
        if name == "verify_banked_features":
            return self._verify_features(probe_budget=args.get("probe_budget", 256),
                                         feature_id=args.get("feature_id"), banked=True)
        if name == "record_sections":
            return self._record_sections(args)
        if name == "verify_sections":
            return self._verify_sections(args.get("object_name", ""))
        if name == "verify_banked_sections":
            return self._verify_sections(banked=True)
        if name == "record_features":
            from cadai.v10.feature_inventory import reconcile, validate_correction
            from cadai.v10.feature_witness import validate_ledger
            from cadai.v10.reading_publication import PendingReadingPublication, publish
            from cadai.v10.session_state import input_fingerprints
            incoming = validate_ledger(self._reading_data(args, "ledger", dict))
            correction = validate_correction(args.get("correction"))
            pending = None
            try:
                self._check_feature_sources(incoming, correction)
                saved = self._read_feature_inventory()
            except PendingReadingPublication as exc:
                pending = exc.state
                saved = {key: value for key, value in pending.items() if key not in ("committed", "events")}
                self._progress_inputs = saved["inputs"]
            except (OSError, ValueError) as exc:
                return {"error": str(exc)}
            previous = getattr(self, "features", None)
            if pending is not None or previous is None:
                previous = saved["ledger"] if saved is not None else None
            elif previous is not None:
                if (saved is None or saved["ledger"] != previous
                        or saved["baseline_frame"] != getattr(self, "_baseline_frame", None)):
                    return {"error": "Feature readings differ from this session; preserve the recorded inventory."}
                self._check_feature_sources(previous)
            ledger, delta = reconcile(previous, incoming,
                                      correction=correction, retire=args.get("retire", []))
            old_frame = saved["baseline_frame"] if saved is not None else getattr(self, "_baseline_frame", None)
            baseline_frame = args.get("baseline_frame", old_frame)
            if baseline_frame is not None and baseline_frame != ledger["frame"]:
                return {"error": "Protected points require baseline_frame equal to the ledger frame."}
            if previous is not None and old_frame is not None \
                    and baseline_frame != old_frame and correction is None:
                return {"error": "Changing the protected baseline frame requires a drawing-sourced correction."}
            changed = delta["changed"] or baseline_frame != old_frame
            inputs = input_fingerprints(self.drawings, getattr(self, "input_step", None))
            if getattr(self, "_progress_inputs", None) is not None and inputs != self._progress_inputs:
                return {"error": "Declared inputs changed; feature readings cannot be reused."}
            saved = {"schema_version": 1, "inputs": inputs,
                     "ledger": ledger, "baseline_frame": baseline_frame}
            history_path = None
            if changed or pending is not None:
                record = {"previous": previous, "current": ledger, "changes": delta,
                          "correction": correction, "inputs": inputs, "baseline_frame_before": old_frame,
                          "baseline_frame_after": baseline_frame} if changed else None
                publication = publish(self.work, "feature", saved, record, pending=pending)
                if publication.get("error"):
                    self.features, self._baseline_frame = ledger, baseline_frame
                    return publication
                history_path = publication["history_file"]
            self.features = ledger
            self._baseline_frame = baseline_frame
            self._progress_inputs = inputs
            if changed or pending is not None:
                self._feature_checks = None
                self._banked_feature_checks = None
                self._requirement_epoch = time.time_ns()
            result = {"recorded": len(ledger["features"]),
                    "members": sum(len(feature["members"]) for feature in ledger["features"]),
                    "protected_points": len(ledger["protected_points"]),
                    "changes": delta, "history_file": str(history_path) if history_path else None,
                    "note": "Expectations are drawing readings. verify_features checks samples in this frame; it cannot repair an incorrect reading."}
            if changed or pending is not None:
                result["banked_verification"] = self._check_recorded_bank("feature")
            return result
        if name == "verify_features":
            return self._verify_features(args.get("object_name", ""), args.get("probe_budget", 256),
                                         args.get("feature_id"))
        if name == "list_drawings":
            return {"sheets": [{"sheet": i, "name": Path(path).name,
                                "path": str(Path(path).resolve()),
                                "read": i in self._read_sheets}
                               for i, path in enumerate(self.drawings, 1)]}
        if name == "load_input":
            if self.mode != "edit" or not self.input_step:
                return {"error": "This is not an editing task with a declared STEP."}
            if getattr(self, "_input_loaded", False):
                return {"loaded": "original", "note": "Already loaded. Use the "
                        "existing original object for comparison; do not discard edits."}
            from cadai.v10 import infrastructure_failure
            from cadai.v10.session_state import input_fingerprints
            try:
                baseline_inputs = input_fingerprints(self.drawings, self.input_step)
                r = self.bd.import_cad_file(str(Path(self.input_step).resolve()), name="original")
                session = self.bd._resolve_session()._session
                original = session.objects.get("original")
                if original is None:
                    raise ValueError(f"The declared STEP did not load: {r}")
                part = deepcopy(original)
                baseline = deepcopy(original)
                if input_fingerprints(self.drawings, self.input_step) != baseline_inputs:
                    raise ValueError("Declared inputs changed while loading the private baseline")
                infrastructure_failure.clear(self.work)
            except MemoryError:
                raise
            except Exception as e:
                reason = f"{type(e).__name__}: {e}"
                if not infrastructure_failure.reason(self.work):
                    infrastructure_failure.record(self.work, "load_input", reason)
                return {"error": reason, "terminal_infrastructure_failure": True,
                        "note": "Mandatory baseline initialization failed. Preserve the checkpoint and report incomplete; repair the loader before continuing."}
            session.namespace["original"] = original
            session.namespace["part"] = part
            self._original_baseline = baseline
            self._baseline_inputs = baseline_inputs
            self._input_loaded = True
            self._build_n = getattr(self, "_build_n", 0) + 1
            return r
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
            from cadai.v10.defeaturing import defeature_snippet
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

    def to_content(self, r):
        # Upstream renders return MCP content blocks, not our {_image: ...}
        # envelope. Stringifying their list turns the PNG into base64 text.
        if hasattr(r, "model_dump"):
            r = r.model_dump(mode="json", by_alias=True, exclude_none=True)
        if isinstance(r, list):
            return [block for item in r for block in self.to_content(item)] \
                or [{"type": "text", "text": "(no output)"}]
        if isinstance(r, dict) and r.get("type") in (
                "image", "audio", "resource", "resource_link"):
            return [r]
        if isinstance(r, dict) and r.get("type") == "text":
            return [{**r, "text": str(r.get("text", ""))}]
        if isinstance(r, str):
            return [{"type": "text", "text": r}]
        if not isinstance(r, dict):
            return [{"type": "text", "text": str(r)}]
        r = dict(r)
        img = r.pop("_image", None)
        blocks = []
        if img:
            blocks.append({"type": "image", "data": img,
                           "mimeType": "image/png"})
        # Source returned by a current-run tool needs to arrive whole.
        src = r.pop("source", None)
        if r:
            blocks.append({"type": "text",
                           "text": json.dumps(r, indent=1, default=str)})
        if src is not None:
            blocks.append({"type": "text", "text": str(src)})
        return blocks or [{"type": "text", "text": "(no output)"}]

    @staticmethod
    def _tool_error(result, name=None):
        if hasattr(result, "model_dump"):
            result = result.model_dump(mode="json", by_alias=True, exclude_none=True)
        if isinstance(result, list):
            return any(Server._tool_error(block, name) for block in result)
        if isinstance(result, str):
            value = result.lstrip()
            try:
                result, _ = json.JSONDecoder().raw_decode(value)
            except (ValueError, TypeError):
                return (value.startswith(("Error:", "Constraint failed"))
                        or name == "render_drawing" and value.startswith("render_drawing error:")
                        or name == "export" and bool(re.search(
                            r"^(?:⚠\s*)?VALIDITY GATE FAIL\b", value, re.M)))
        if not isinstance(result, dict):
            return False
        if result.get("type") == "text":
            return Server._tool_error(result.get("text", ""), name)
        if name == "export" and "export_report" in result \
                and Server._tool_error(result["export_report"], name):
            return True
        return bool(result.get("error") or result.get("isError")) or any(
            result.get(key) is False for key in ("ok", "committed", "banked", "passes_gate"))

    def _tool_state(self):
        state = {"geometry_revision": getattr(self, "_build_n", 0),
                 "banked_revision": getattr(self, "_banked_revision", None),
                 "reading_epoch": getattr(self, "_requirement_epoch", None),
                 "verification_session_epoch": getattr(self, "_verification_session_epoch", None)}
        for field in ("features", "sections", "dims", "_requirements"):
            value = getattr(self, field, None)
            state[field + "_sha256"] = hashlib.sha256(json.dumps(
                value, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()
        try:
            path = self.work / "verification-bar.json"
            if path.is_symlink():
                raise ValueError("Verification bar must not be a symlink")
            bar = json.loads(path.read_text(encoding="utf-8"))
            state["completion"] = {key: bar.get(key) for key in ("passed", "reasons", "output_sha256")}
        except (OSError, ValueError, TypeError) as exc:
            state["completion_log_error"] = str(exc)
        return state

    def _workflow_status(self):
        from cadai.v10.verification_workflow import schedule
        from cadai.v10.requirement_checks import status_for_checks
        checkpoint = bool(getattr(self, "_banked_sha256", None) or (self.work / "bank-receipt.json").exists())
        if not checkpoint:
            try:
                return schedule(checkpoint=False, bank_current=False, requirements=self._requirement_inventory(),
                                dimensions=getattr(self, "dims", []), reports={}, numerical={})
            except (OSError, ValueError, TypeError) as exc:
                return {"phase": "plan", "next_action": "Restore the source requirements and reading bindings before construction.", "issue": str(exc)}
        try:
            current = (getattr(self, "_banked_sha256", None) is not None
                       and getattr(self, "_banked_revision", None) == getattr(self, "_build_n", 0)
                       and self._diagnostic_output_hash() == self._banked_sha256)
        except (OSError, ValueError) as exc:
            return {"phase": "bank_repair", "next_action": "The bank identity is unreadable. Preserve the checkpoint and resolve its storage or identity before checking the current candidate.", "issue": str(exc)}
        if not checkpoint or not current or getattr(self, "_needs_recovery", False):
            return schedule(checkpoint=checkpoint, bank_current=current, requirements={}, dimensions=[],
                            reports={}, numerical={}, needs_recovery=getattr(self, "_needs_recovery", False))
        try:
            requirements = self._requirement_inventory()
            reports = self._requirement_check_reports()
            # Scheduling may evaluate pending owners, but never changes them.
            # Actual checked publication still goes through reconciliation and
            # the independently current completion bar.
            evaluated = [dict(entry, status="checked", verification=status_for_checks(entry.get("checks", []), **reports))
                         for entry in requirements.values()]
            numerical = self._dimension_completion(evaluated, reports)
            inventory_checks = []
            for ledger, key, kind in ((getattr(self, "features", None), "features", "feature"),
                                     (getattr(self, "features", None), "protected_points", "protected_point"),
                                     (getattr(self, "sections", None), "sections", "section")):
                if isinstance(ledger, dict):
                    inventory_checks.extend({"kind": kind, "id": row["id"]} for row in ledger.get(key, []))
            if getattr(self, "mode", None) == "edit":
                inventory_checks.append({"kind": "material_preservation"})
            unread = [sheet for sheet in range(1, len(getattr(self, "drawings", [])) + 1)
                      if sheet not in getattr(self, "_read_sheets", set())]
            workflow = schedule(checkpoint=True, bank_current=True, requirements=requirements,
                                dimensions=getattr(self, "dims", []), reports=reports, numerical=numerical,
                                inventory_checks=inventory_checks, unread_sheets=unread)
            blocked = [identity for identity, entry in requirements.items()
                       if entry.get("status") == "blocked" and entry.get("evidence", "").strip()]
            if blocked:
                workflow["source_ambiguities"] = blocked
            return workflow
        except (OSError, ValueError, TypeError) as exc:
            return {"phase": "publish", "next_action": "Restore the recorded source inventories for unchanged inputs; publication cannot be replaced by a geometry rebuild.",
                    "issue": str(exc)}

    def _workflow_decision(self, name):
        from cadai.v10.verification_workflow import decision, DIAGNOSTICS, REPAIRS
        workflow = self._workflow_status()
        allowed = decision(workflow, name)
        if workflow.get("source_ambiguities") and name in DIAGNOSTICS:
            allowed = True
        if workflow["phase"] == "bank_repair":
            if name in ("validate", "project_diff", "ink_probe", "last_error", "inspect_geometry", "render_view"):
                allowed = True
            if getattr(self, "_workflow_bank_failure", None) and name in REPAIRS:
                allowed = True
                workflow["bank_failure"] = self._workflow_bank_failure
        return workflow, allowed

    def _record_tool(self, name, args, started, response, before=None, delivered=None):
        stamp = str(time.time_ns())
        content = []
        for i, block in enumerate(response.get("content", [])):
            saved = dict(block)
            if saved.get("type") in ("image", "audio") and saved.get("data"):
                raw = base64.b64decode(saved.pop("data"), validate=True)
                suffix = {"image/png": ".png", "image/jpeg": ".jpg",
                          "audio/wav": ".wav"}.get(saved.get("mimeType"), ".bin")
                path = self.work / "tool-images" / f"{stamp}-{i}{suffix}"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(raw)
                saved["artifact"] = str(path.relative_to(self.work))
                saved["sha256"] = hashlib.sha256(raw).hexdigest()
            content.append(saved)
        record = {"time_ns": stamp, "name": name, "arguments": args,
                  "elapsed_s": round(time.monotonic() - started, 4),
                  "response": {**response, "content": content}}
        after = self._tool_state()
        record.update(state_before=before, state_after=after,
                      state_changed=[key for key in after if before is None or before.get(key) != after[key]])
        if delivered is not None:
            record["delivery"] = {"native_bytes": len(json.dumps(response, ensure_ascii=False).encode()),
                                  "model_bytes": len(json.dumps(delivered, ensure_ascii=False).encode()),
                                  "compacted": delivered != response}
        if getattr(self, "_native_generation", None) is not None:
            record.update(generation=self._native_generation, pid=os.getpid(),
                          request_id=getattr(self, "_native_context", {}).get("request_id"))
        with (self.work / "tools.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")

    def handle(self, msg):
        m = msg.get("method")
        self._native_context = {"request_id": msg.get("id"),
                                "tool": (msg.get("params") or {}).get("name")}
        if m == "initialize":
            self.reset_session()   # no-op on the first initialize
            self._save_verification_bar({"passed": False, "reasons": ["Verify and bank this session's current candidate."]})
            return {"protocolVersion": PROTOCOL,
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "cad-harness-v10", "version": "1"}}
        if m == "tools/list":
            (self.work / "tool-definitions.json").write_text(
                json.dumps(self.tools, indent=2), encoding="utf-8")
            if not getattr(self, "hobby", False):
                from cadai.v10.mcp_supervisor import atomic_json
                from cadai.v10.verification_workflow import offered_tools
                workflow = self._workflow_status()
                event = {"schema_version": 1, "time_ns": time.time_ns(), "request_id": msg.get("id"),
                         "tool": "tools/list", "allowed": True, "dispatched": False,
                         "before": workflow, "after": workflow, "state": self._tool_state(),
                         "offered_tools": offered_tools(workflow, [tool["name"] for tool in self.tools])}
                atomic_json(self.work / "verification-workflow.json", event)
            return {"tools": self.tools}
        if m == "tools/call":
            p = msg.get("params") or {}
            name = p.get("name")
            args = p.get("arguments") or {}
            started = time.monotonic()
            before = self._tool_state()
            self._native_banked_this_call = False
            self._execute_unchanged = False
            workflow, allowed = (None, True) if getattr(self, "hobby", False) else self._workflow_decision(name)
            if allowed and name in ("execute", "execute_file", "edit_feature", "restore_snapshot",
                        "import_cad_file", "load_input", "recover_candidate", "part_recipe", "record_features", "record_sections",
                        "compare_edit_material", "apply_defeature", "apply_fillet", "reset", "close_session",
                        "verify_features", "verify_banked_features", "verify_sections", "verify_banked_sections",
                        "record_requirements", "reconcile_requirements", "publish_verification", "analyze", "completion_status"):
                self._save_verification_bar({"passed": False, "reasons": ["Geometry changed or a check/operation was attempted; recheck and bank the candidate."]})
            dispatched = False
            try:
                if getattr(self, "_native_active", False):
                    self._native_check("before")
                dispatched = allowed
                r = self.call(name, args) if allowed else {
                    "error": "Verification workflow requires " + workflow["phase"] + " before " + str(name),
                    "workflow_blocked": True, "workflow": workflow,
                    "note": "No native operation was dispatched. Follow the current evidence queue; source publication does not require another drawing survey or rebuild."}
                if allowed and name in ("record_dimensions", "see_drawing", "load_input", "record_sections") \
                        and not self._tool_error(r, name):
                    from cadai.v10.session_state import input_fingerprints, save_progress
                    if getattr(self, "_progress_inputs", None) is None:
                        self._progress_inputs = input_fingerprints(self.drawings, self.input_step)
                    save_progress(self.work, self._progress_inputs, self.dims, self._read_sheets)
                if allowed and (self._execute_unchanged
                        or name in ("record_features", "record_dimensions") and not self._tool_error(r, name)
                        or name in ("bank_candidate", "export", "completion_status", "record_requirements", "reconcile_requirements",
                            "verify_features", "verify_banked_features", "verify_sections", "verify_banked_sections",
                            "record_sections", "compare_edit_material", "publish_verification")):
                    self._write_verification_bar()
                response = {"content": self.to_content(r)}
                if self._tool_error(r, name):
                    response["isError"] = True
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
                response = {"content": [{"type": "text",
                                         "text": f"{type(e).__name__}: {e}\n"
                                                 + traceback.format_exc(limit=4)}],
                            "isError": True}
            finally:
                die_if_wedged(name)   # runs on the error path too
            if getattr(self, "_native_active", False) and not getattr(self, "_native_failed", None):
                try:
                    self._native_check("after")
                except MemoryError:
                    log(f"{name}: MemoryError during native runtime audit — dying alone")
                    os._exit(70)
                except Exception as e:
                    response = {"content": [{"type": "text", "text": str(e)}], "isError": True}
            if response.get("isError") and self._native_banked_this_call:
                self._banked_revision = None
                self._save_verification_bar({"passed": False, "reasons": [
                    "The banking request failed after writing a checkpoint. Recheck and bank successfully before completion."]})
            if workflow is not None:
                from cadai.v10.mcp_supervisor import atomic_json
                from cadai.v10.verification_workflow import REPAIRS
                if allowed and name in ("bank_candidate", "export"):
                    self._workflow_bank_failure = ("Native banking failed; inspect the complete tool error before repairing."
                                                   if response.get("isError") else None)
                elif allowed and name in REPAIRS:
                    self._workflow_bank_failure = None
                after_workflow = self._workflow_status()
                if after_workflow["phase"] == "bank_repair" and getattr(self, "_workflow_bank_failure", None):
                    after_workflow["bank_failure"] = self._workflow_bank_failure
                from cadai.v10.verification_workflow import offered_tools
                event = {"schema_version": 1, "time_ns": time.time_ns(), "request_id": msg.get("id"),
                         "tool": name, "allowed": allowed, "dispatched": dispatched, "before": workflow, "after": after_workflow,
                         "tool_error": bool(response.get("isError")), "state": self._tool_state()}
                event["offered_tools"] = offered_tools(after_workflow, [tool["name"] for tool in getattr(self, "tools", [])])
                with (self.work / "verification-workflow.jsonl").open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(event, ensure_ascii=False) + "\n")
                atomic_json(self.work / "verification-workflow.json", event)
            from cadai.v10.tool_reports import compact
            delivered = compact(self.work, name, response)
            if workflow is not None and (not allowed or workflow != after_workflow or name in ("completion_status", "publish_verification")):
                # Keep the full queue in the native log. A small routing hint is
                # delivered with this tool result, before the next model turn.
                hint = {key: after_workflow[key] for key in ("phase", "next_action")}
                hint["counts"] = {key: len(after_workflow.get(key, []))
                                  for key in ("missing", "contradicted", "unknown", "source_ambiguities")}
                delivered = {**delivered, "content": [*delivered["content"],
                    {"type": "text", "text": "VERIFICATION WORKFLOW " + json.dumps(hint, ensure_ascii=False)}]}
            self._record_tool(name, args, started, response, before, delivered)
            log(f"{name} {'error' if response.get('isError') else 'ok'}")
            return delivered
        if m == "ping":
            return {}
        return None if msg.get("id") is None else {}


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--warm-tools", action="store_true",
                    help="prepare the schema cache and import the runtime before model launch")
    ap.add_argument("--kernel-worker", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--recover-session", action="store_true", help=argparse.SUPPRESS)
    args = ap.parse_args()
    if args.recover_session and not args.kernel_worker:
        ap.error("--recover-session is an internal CAD worker flag")
    if not args.kernel_worker and not args.warm_tools:
        from cadai.v10.mcp_supervisor import serve
        work = Path(os.environ.get("HARNESS_WORK") or ROOT / "results" / "v10").resolve()
        return serve([sys.executable, str(Path(__file__).resolve()), "--kernel-worker"], work, work)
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
    if args.warm_tools:
        with tempfile.TemporaryDirectory(prefix="cadai-tools-") as work:
            os.environ.update(HARNESS_WORK=work, HARNESS_DRAWINGS="[]", HARNESS_MODE="gen",
                              HARNESS_PNG="", HARNESS_INPUT_STEP="", HARNESS_OUT="",
                              HARNESS_FIXTURE="_warm")
            os.environ.pop("HARNESS_DIMS", None)
            srv = Server()
            registered = set(srv._bd_tools())
            required = {"execute", "bank_candidate", "find_candidates", "interface_features"}
            if not required.issubset(registered) or not srv._cache_ready:
                raise RuntimeError("MCP runtime or warm tool cache is incomplete")
            print(json.dumps({"ready": True, "tools": len(srv.tools),
                              "cache": str(tool_cache_path())}))
        return
    srv = Server(recover_session=args.recover_session)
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
