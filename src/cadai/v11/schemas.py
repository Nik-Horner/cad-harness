"""Static native tool declarations, shared unchanged by both provider adapters."""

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
