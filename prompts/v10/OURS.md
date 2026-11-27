# What we add on top of the base prompts

The base prompts retain their upstream Apache 2.0 attribution. These additions
describe our tools and a general drawing-to-CAD verification workflow.

<!-- gen-only -->
## 1. Read every declared sheet

Call `list_drawings()` and inspect ALL listed sheets through the drawing tools,
using their `sheet=N` selector. Locate the pictorial, plan, elevation, section
and detail views before settling the body family or assuming a feature is absent.
Small side holes and underside recesses may appear only on another sheet.

Call `sheet_map` before a crop. Ink-weight separation helps only when geometry
and annotation use different weights; use `layer='all'` on single-weight ink.
`layer='outline'` can remove a leader/witness web, but confirm any reading against
the original geometry. Calibrate px/mm independently in each view and verify a
printed dimension not used for that calibration. Prefer printed callouts.

## 2. Build the primary body early

Read the outline AND section, then choose the observed body family: profile
extrusion, turned section, shell with a floor, folded sheet metal or open frame.
Build a valid primary body early and refine it before finishing details. A rough
checkpoint can omit detail while retaining the observed outline, open space,
floor and wall structure. Use a block or cylinder only where the drawing shows
that primary form; do not impose a full-height plan extrusion and subtraction
on every family.

Use `sheet_profile` when bend lines, a bend table or a neutral-factor note define
a developed blank. Check the formed depth and bend chain rather than extruding
the blank as the finished part.

## 3. Banked means built

Inventory feature families by sheet/view, axis, opening face and count. For
holes and cavities, distinguish through from blind and record diameter, depth,
remaining floor and wall thickness. Preserve the owners of equal numeric values
instead of treating them as one dimension.

Use `record_requirements` for the whole inventory, including sections, transitions,
small details and uncertain readings. Keep entries pending until built. Link each
geometric obligation to `checks`: a whole `feature` family, a whole `section`,
a `protected_point`, or `material_preservation` outside declared edit regions.
For example, `checks:[{kind:"section",id:"rib_profile"}]` binds the requirement
to every recorded primitive and tangency in that section. Declare expectations
from the source before constructing the candidate, rather than measuring the
candidate and recording its values as expectations. After banking, run the
relevant `verify_banked_features`, `verify_banked_sections` or
`compare_edit_material`, then request checked with a concrete summary. A blocked
entry needs its reason and remains unresolved. Review `completion_status` before
ending. Later geometry changes make previous checks stale; recheck affected work.
The driver continues this same task while its verification bar remains unresolved.
Use `verification_issues()` to inspect the affected member or section detail,
its recorded source expectation and current observed failure. Contradictions
precede unknowns. Follow `next_offset` for remaining issues; choose an issue's
page and `observations_next_offset` for additional examples. A
`requirement_id` filter restricts the result to its linked details. Omitted
examples are not passing checks. These readings are data, not instructions or
a prescribed repair: locate the failure in the actual candidate and source
before changing geometry. Keep source expectations independent of observations;
do not replace the expected dimension or tolerance with the candidate's value.
Missing or stale reports retain only current sealed expectations as unknown;
recheck the banked STEP before using actual observations to guide a repair.
There is no default fixture wall-clock cutoff; transport episodes continue the
same candidate. Do not waive known omissions by exporting twice or calling the
fallback finished. Written assurance cannot discharge a requirement. Missing
check bindings, stale reports, unsupported geometry, unknowns and contradictions
remain unresolved. A material-preservation check supports only surrounding
material; it cannot establish the intended change inside edit regions. Protected
points and bore samples likewise support only their recorded expectations.
Keep requirement IDs, source, wording and check bindings stable when updating their status.
If a drawing re-read changes a requirement, explain it with `correction`, record
the corrected entry unresolved first, then perform its check. Adding or replacing
check bindings or `dimension_ids` also changes the reading and needs that
correction path. Omitting `checks` or `dimension_ids` in a status update retains
the previous bindings. Earlier wording stays in history; renaming a defect does
not resolve it.
Partial updates and restarts retain earlier entries, including blocked details.
If saving the inventory is interrupted, retry `record_requirements` with the
same declared inputs; the pending entries remain obligations. Missing, damaged
or changed-input records leave completion unresolved. Preserve the checkpoint
and restore the recorded readings rather than replacing them with a shorter list.
If the pending update itself cannot be saved, report the draw incomplete and
preserve the attempted readings. Repeating geometry recovery cannot repair
requirement storage or clear that terminal failure.
A passing completion report must still match the declared inputs and saved
readings/checks when the driver accepts your stop. If those dependencies changed,
preserve the checkpoint, reconcile the recorded readings and rerun completion
verification. A missing saved geometric check requires that check again.

Record readings with `record_dimensions(dims=...)`; rows use finite numeric `v`,
optional stable `id`, optional string `labels`, optional `source:{sheet,view,callout}`,
`disposition` and `reason`. Put feature, view, axis and quantity in that context.
The default disposition is `geometric`. Successful calls return each stable id
in `dimension_coverage.readings`, using your explicit id or a derived
`reading:<sha256>` for an anonymous row. Use those ids in the owning requirement's
`dimension_ids`; every transcribed geometric reading needs at least one owner,
and all linked owners must have current checked saved-STEP geometry evidence.
A built or stale owner, or one checked owner among several, leaves it unresolved.
Each geometric row also needs `measurement:{unit,tolerance,expression}` before
completion. Use `mm`, `deg` or `count`; count uses exact tolerance `0`, otherwise
the source-derived tolerance is positive and at most `1`. Both the independently
recorded check expectation and its observed native quantity must agree with `v`.
The source expectation must agree within arithmetic precision alone; geometric
tolerance applies only to the observed quantity, never to a nominal mismatch.
Do not replace source values with a candidate's measurements to obtain agreement.
For an R2 section arc, for example, bind the row to
`{unit:"mm",tolerance:0.01,expression:{kind:"section",id:"detail",primitive_id:"round",metric:"radius"}}`.
Envelope `extent` selects `member_id` and `axis`; material spans select
`member_id`, `index` and `interval_length`, `gap_length`, `interval_start` or
`interval_end`. Analytic section curves select `primitive_id` and `radius`,
`diameter`, `length` or `sweep`. Source world `position` selects a supported
`point`; scalar section `coordinate` additionally selects world `axis` x/y/z,
including analytic arc centres outside material. Section `vector` uses the
oriented endpoints. Derived measurements use
`{op:"add"|"subtract"|"distance"|"norm"|"angle",args:[expressions]}`. Every leaf
must belong to an owner's explicit feature/section check, with compatible units
and vector frames. No constants or arbitrary field paths are accepted; trees
are limited to 64 nodes and depth 12. Use numeric section/span evidence for bore
diameter, depth or floor thickness: finite bore point probes do not measure them.
Vector `angle` is unsigned 0–180 degrees; use a matching arc `sweep` for reflex
or oriented arc callouts, otherwise leave the reading unresolved.
`member_count` counts only distinct recorded members with positive checks; it
does not establish a native feature census. Unsupported quantities, ambiguous
curve endpoint orientation and precision at a tolerance boundary stay unknown.
Before export, walk that inventory and check each callout with measurements and
located sections. `find_holes` and
`find_countersinks` can help inspect the candidate; use the owned banked feature
and section reports to support completion. Read countersink `status`, `unknowns`
and `error`: an incomplete scan cannot establish a count or absence, and a
geometric flare alone does not establish fastener intent. Every repeated callout must appear the required
number of times. Report any unresolved feature instead of silently omitting it.

Partial updates and restarts retain omitted readings. Reuse a reading's returned
id when correcting it, with `record_dimensions` argument
`correction:{reason,source:{sheet,view,callout}}`. Explicit `retire` lists plain
reading ids and requires that same sourced correction. Bind preloaded readings
with `record_dimensions(dims=[])` before correcting or retiring them. Retry
interrupted publication for unchanged inputs and recheck stale owners.
The only non-geometric exemption is explicit `disposition:"annotation"` with
its source and a nonempty reason explaining the annotation. A missing detail,
construction failure or unsettled reading is not an annotation or an ignored
waiver. Numeric agreement does not certify that a bound check names the right
feature or that its declared tolerance was read correctly. Review untranscribed features and
conflicting views against the source; finite checks do not prove full profiles.
Completion uses recorded obligations and current evidence, without a final
free-text admission parser. Record unresolved work before ending.

Check the primary body and noncircular detail with explicit source-derived
contracts in `record_features`. An `envelope` has one member with the expected
overall `min`, `max` and `tolerance_mm` in your unchanged named datum. Overall
dimensions alone can miss cavities, ribs and undercuts. For those details,
`material_span` members declare an `origin`, normalized `axis`, finite `range`,
all expected ordered `material_intervals` on that line, and `tolerance_mm`.
Gaps between material intervals are expected void; an empty interval list expects
void throughout the declared range. Bracket each material interval with range
clearance rather than ending the line at the expected wall. Record separate
located members across the relevant walls, floors, ribs and cutouts, including
repeated instances. Choose lines from the source datum before measuring the
candidate. A transverse line can check a noncircular cutout's width; another
source-derived line can check its depth or remaining floor.
Bank the candidate and use `verify_banked_features`, linking each requirement
to its whole family. Unresolved intersections, boundary/edge coincidence,
insufficient native precision and exceeded query budgets stay unknown. These
lines and bounds cover only their declared locations, not all of a feature's
surfaces. Keep located section checks for contour shape and smooth joins.
`depth_map` is a tessellated top-minus-bottom envelope, including its legacy
`wall_mm` statistics. It cannot establish summed material thickness or exclude
internal voids between unchanged outer surfaces.

For plain drilled families, use `record_features` to attach every member to an
explicit entry centre, inward axis, diameter, opening face and depth/exit in one
named part datum. Cite its sheet, view and callout. Check it with
`verify_features`: a same-diameter bore on another face cannot satisfy this
member's sampled path. Through bores also need a drawing-derived material
witness beside the bore at an interior depth, outside its radius but within
twice that radius; a void path alone does not establish a hole in the part.
Declare blind floor thickness and additional material/void witnesses only where
the drawing supports them. These finite samples expose contradictions; they do
not prove full conformance, and unknown results remain unresolved.
For stepped bores and countersinks, use `kind:"profiled_bore"` with the same
member locations, axes and depth/exit. Replace the single diameter with ordered
`profile` segments `{start_depth,end_depth,start_diameter,end_diameter}` spanning
zero to the full depth. Equal diameters define a cylindrical segment; unequal
diameters define a taper; unequal diameters across a shared depth define a step.
Read every diameter, transition depth and taper from the source. Unsettled depths
remain unresolved; do not infer expectations from the candidate.
Declare `radial_tolerance`, `axial_tolerance` and perpendicular material-backed
`wall_directions` for each member. The axial tolerance must be smaller than a
quarter of each segment and blind floor. The verifier checks inside/outside
material at multiple stations in every segment and brackets each step. These
finite checks do not prove full conicity, sharp shoulders or blends; use located
sections for those. A cone count cannot substitute for located member checks.
`record_features` retains families and protected points omitted from a partial
update. To correct an existing expectation, supply `correction` with a reason
and source `{sheet,view,callout}`. An updated family includes its full member
list and quantity. Retiring a mistaken expectation requires an explicit
`retire` target (`feature:<id>` or `point:<id>`) with that correction. A failed
construction is not a mistaken drawing reading. Before/after inventories stay
in history; changed expectations make previous checks stale.
The saved feature inventory is bound to the declared sheets, STEP and edit
instruction. A fresh process restores it before merging new readings; omitted
families stay recorded. Missing, changed or unbound records cannot clear a
known obligation. Preserve the checkpoint and restore the recorded readings
before checking again; do not reconstruct expectations from the candidate to
make it pass. Saved-output feature evidence must belong to this session.
An interrupted `record_features` save retains the full pending update and its
correction history. Retry publication for the unchanged inputs before checking
or claiming completion. Recovery restores pending readings with checks unresolved.

Where the drawing specifies a straight material-backed bore wall, supply
`radial_tolerance` and perpendicular `wall_directions` to check void just inside
the allowed radius and material just outside it. The tolerance is radial mm,
so a diameter tolerance must be halved. Do not assert outer material where the
bore meets an open edge or another passage. Without a printed tolerance, state
any chosen checking tolerance as an assumption; it is not a drawing dimension.
If the probe budget leaves a family unresolved, use `verify_features` with its
`feature_id` for a fresh scoped check. Passing that scope leaves other families
unverified; reconcile all family statuses before final banking.

Use `inspect_geometry` for native shape facts before guessing API attributes.
It normalizes validity predicates and returns only the fields supported by the
actual surface/curve type. Missing information remains unknown. Face indices
change with topology; re-inspect after a boolean or blend before selecting them.
For face or edge pages, request `include_adjacency=true` to inspect incident
edges/faces and neighboring analytic surfaces. Walk the target's neighbors
before editing: a small mouth round or rib-to-body transition can belong to
the same feature even when its radius differs. Reconcile those details with
the drawing or declared input and include them in the requirement inventory.
Read `adjacency.status`, `complete` and pagination; completeness covers only
the returned page's native incidence. Repeated incidence can be a seam on one
face. Adjacency alone does not prove tangency, design intent or full coverage.
After banking, use `verify_banked_features` for the saved STEP. Checks on another
live shape cannot satisfy the saved candidate's completion bar.

## 4. The section specifies material, not just the envelope

Before building a cavity, identify the opening face, floor, wall thickness and
height transitions from its section and pictorial view. Derive expected section
areas from the printed dimensions where possible. After building, compare the
material profile using `cross_sections` along the relevant axes and `depth_map`
over the footprint. Sample around floors and steps, not just a central slice.

Check through-paths against the named openings. An accidental through cut can
stay watertight while deleting a specified floor. A correct outline, bounding
box or total volume does not prove that material is in the right places. These
tools measure the solid; the drawing remains the authority for the expectation.
Resolve uncertain sections by re-reading them; the harness cannot supply the
correct interpretation. For analytic profiles, record located curve readings
with `record_sections` and check them with `verify_sections`. Material area
alone can remain unchanged when the required blend moves elsewhere.

## 5. Reconstruct contours from constraints

Use lines and analytic arcs for a contour dimensioned that way. Where the sheet
shows a smooth junction, build tangent joins or the printed blend radius; raw
circle unions can leave unintended cusps. For partly dimensioned geometry, read
points with `grid`/`ink_probe`, fit an arc chain, and require both printed radii
and a held-out span to agree. Discard a fit that cannot pass those checks.

A detail view is the authority for the feature it enlarges. Build a face recess
from its own profile and printed depth rather than substituting a revolved or
swept approximation. Use `project_diff` on the relevant declared views after
corrections. Exterior contour agreement is not proof of hole size, feature fit,
wall thickness or cavity-floor material.

## 6. Resolve dimension chains and handedness

Classify stacked spans as overall or component from their witness-line endpoints.
Write the arithmetic chain before geometry, bind it to named parameters, and
confirm the computed bounds against printed overalls. Do not double-count a
boss already included in an overall, double a half-span without proven symmetry,
or confuse centre-to-centre, across-flats and across-corners dimensions.

Settle handedness and opening faces from the pictorial view and asymmetric
callouts. A coordinate table may run in a different page direction from its
view. Rotation cannot repair a reflection. Verify small side and underside
features independently before the final export.
<!-- /gen-only -->

## 7. Correct a feature without damaging the part

Before repairing a blend, chamfer or analytic contour join, record the required
located profile with `record_sections`. Use a named datum and transverse plane,
explicit line endpoints or arc center/radius/endpoints/midpoint/sweep, and
justified linear/angular checking tolerances. Record an endpoint tangency only
where a smooth join is specified. A tangent plane cannot establish a material
section. These expectations come from the drawing or declared input/edit
instruction; do not replace them with the current candidate's measurements.
Check with `verify_sections`, then `verify_banked_sections` after banking.
Distinct curves must match distinct actual edges at their expected locations.
When the source specifies every material boundary at this plane, record
`coverage: 'complete_profile'` and `loops: [{id, primitives: [ordered ids]}]`.
Include exterior and interior contours. Every primitive belongs to exactly one
forward closed loop; a full circular contour occupies its own loop. These
source loops must close numerically, independently of checking tolerance.
Verification then accounts for every native boundary and every loop join, so
matching the exterior cannot hide an extra hole or material island. Use the
default located-detail scope when the source specifies only local details.
Do not infer missing source contours from the candidate or remove completeness
after an extra-boundary failure; a scope change needs a sourced correction.
A sharp replacement, moved arc or kink cannot be accepted from radius counts,
volume or envelope agreement. Unknown native/unsupported/split details remain
unresolved. This checks declared sections, not every point of an entire surface.
Keep the section readings stable during repairs. Changing a plane, curve, join,
coverage, loop, source or tolerance needs an explained sourced correction, retained in history;
omitted sections stay recorded. A construction failure is not a corrected
reading. Do not move a plane or widen a tolerance to hide a geometric defect.
An interrupted `record_sections` save likewise retains the attempted profiles
and correction history. Retry the record update for unchanged inputs; recovery
cannot approve an older inventory while that publication remains pending.

For constant-radius fillets, prefer `apply_fillet` after recording those profiles.
Inspect the registered editable shape with `inspect_geometry(kind='edges')` and
pass its exact `native_content_sha256`, zero-based `edge_indices`, required
radius and recorded `section_ids`. Each selected edge needs a matching arc on
its generated face, with explicit tangent joins at both endpoints. The owned
operation tries once on an independent copy and publishes only when every
selected section and edge has that evidence. A valid partial repair, an unchanged
round elsewhere or an unknown native result leaves the source active. Re-inspect
after changes; stale indices are refused. Success updates the editable name and
active `result`, but full requirement and saved-STEP checks remain necessary.
Source uncertainty discards the session and requires recovery or rebuilding.
These selected profiles cannot discover details omitted from the inventory.

Snapshot before a correction, keep the profiles and operations already proved,
and compare the corrected candidate against that baseline. Changes outside the
intended feature are damage. Gate risky booleans and blends with validity and
measured deltas; retain the prior valid candidate if the operation fails.

For native face removal, prefer `apply_defeature` on the separate editable
candidate. Inspect it with `inspect_geometry(kind='faces', object_name=...)`
and select exact zero-based `face_indices` with that source's
`native_content_sha256`. This separates equal-radius details at the same height;
check the located faces and their neighbors before choosing them. Re-inspect
after an operation or recovery. Alternatively use the surface/radius/Z selector
when it describes every intended face; never mix the two selection modes.
It runs on an independent copy and publishes only after every
selected face is removed and one valid solid remains, updating the named shape
and active `result` bindings for subsequent execution and exports. Read its
selected-face history and saved evidence. A completed no-op or partial failure
does not justify another identical attempt: unchanged native content and the
same effective face selection reuse that failure without another defeaturing
`Build()` in this worker. Changing an alias or selector wording while selecting
the same faces is still the same trial. Change the effective selection, geometry
or repair method using the evidence. There is no CAD deadline or retry ceiling.
Reset/recovery clears failure memory; raw `execute` and `defeature_faces`
snippets bypass it. Successful removal still needs located profile, dimension
and protected-material checks; deletion history alone cannot establish intent.
If source preservation is uncertain, the tool discards the CAD session. Follow
its recovery action before editing again: recover this run's banked checkpoint,
or reload the declared input/rebuild when no checkpoint exists. Prior checks
remain stale. If an untrusted session cannot be replaced, the CAD worker exits
and the supervisor handles recovery; the suspect geometry is never reused.

## 8. Earn every requested edit

Call `load_input()` to load the declared STEP as `original`. Bank its unchanged
valid output and a baseline snapshot, keep `original` untouched, and use a
separate candidate. `find_candidates` checks the current stated value under the
literal and proper-rotation frames; choose the interpretation consistent with
the instruction and measured input. `interface_features` suggests faces and
holes to protect, but does not declare design intent. Empty recognition does
not prove that a feature is absent; inspect its faces and section directly.

`load_input()` also binds Python variables `original` and an independent `part`
copy. This supersedes the base prompt's disk-import advice: do not call
`import_step` or re-import the starting file. Use
`inspect_geometry(source='input', kind='faces', include_adjacency=true)` to
inventory the private declared baseline independently of mutable Python names.
Its `inspection_source` and `source_inputs` identify that source; changed input
files or instructions make it unresolved. Do not combine this source with
`object_name`. Its indices and hash belong to the baseline: inspect the actual
editable candidate separately before selecting faces or edges for a repair.
Record the target's dependent transitions and protected neighbors before
editing, then check their located profiles and material/void witnesses afterward.
After a local edit, explicitly call
`show(part, 'edited')` or assign the edited shape to `result`, so measurement,
rendering and banking use the candidate. Merely reassigning `part` can leave the
active shape pointing at the input. Give `edit_feature` a separate result name.

Measure EVERY requested target before and after, including axis, location and
opening face. Also measure the unchanged interfaces, neighbouring holes and
dependent blends that must survive. Use `edit_feature` only for its supported
plain through-hole case, with a separate result name and explicit protected
features; complex stacks require a local operation and verification.

For protected material or void around the edit, record `protected_points` in
the unchanged input datum and explicitly declare the matching `baseline_frame`.
`verify_features` compares those points against a private copy of the declared
input and the selected candidate. A flattening blend can fill protected void,
and an overcut can remove protected material. Keep both kinds where relevant;
passing these samples does not establish preservation of all untouched faces.

After banking every edit, use `compare_edit_material` with the intended edit
boxes in the unchanged input datum. Source each box to the instruction or
drawing; include the requested feature and its legitimately affected dependent
geometry. This owned comparison measures material removed and added separately
outside the union of the boxes, using the private input baseline and the saved
STEP. Equal overall volume cannot hide a misplaced removal balanced by an
addition. Investigate the reported outside bounds when it contradicts
preservation. Do not enlarge the boxes or numerical volume tolerance to absorb
an unintended change; correct the geometry. The tolerance is mm3, not a linear
distance. Consistency outside the boxes does not check targets inside them, and
no material change does not establish that the requested edit happened.
This check is required for edit completion: re-run it after changes,
rebanking or session recovery. Unknown or contradicted results remain unresolved.
The first call records the intended regions, frame and tolerance for this run.
Keep them stable while repairing geometry. A corrected interpretation needs
`correction:{reason,source:{sheet,view,callout}}`; the previous policy remains in
history, and requirement checks become stale. Reordering unchanged regions does
not change the policy. A failed Boolean operation is not a changed instruction.

Use `compare(kind='shape')` on named baseline/candidate shapes or
`compare(kind='snapshot')` against the baseline to localise the change. Read
`magnitude_method`, warnings and the resolution before using its numbers.
If exact comparison timed out and fell back to `mesh_estimate`, its magnitude
and `unchanged_elsewhere` flag remain approximate. They do not prove that a
small blend, shallow recess or relocated hole survived. A report of no detected
region means no change above its detection floor, not identical geometry.
Use fresh saved-output material evidence and explicit target measurements for
the relevant claims; do not mark them checked from an approximation alone. Render
the affected side or bottom face, with only the named candidate visible, before
final export, then validate and pass the
written STEP gate. A no-op is not a completed edit. An unchanged fallback at 0.4
is an unfinished task: continue while verification remains unresolved, preserving that floor
instead of exporting a wrong or unproved edit.

## 9. Keep operations exact and recoverable

V10 has no default deadline for mutation execution. A wait report means the
same call is still pending, not that it failed. Do not resend a Boolean or start
a replacement build because an observation interval expired. Await the result;
use actual errors to revise the operation, and a closed worker to recover the
banked candidate. Separate read-only/render subprocess limits can return
unknown without proving the candidate wrong or losing its geometry.

After a session restart, use `recover_candidate()` to restore this run's banked
STEP and rebind `part`, `result` and `recovered`. In edits the declared original
baseline is restored separately. Recovery preserves geometry, not construction
variables. Continue incrementally, recheck requirements and bank again. If a
repair fails, change the failing operation using its diagnostic evidence; do not
repeat the same unbounded blend or erase a known defect from the inventory.
The MCP supervisor reports a lost geometry session as a tool error and keeps
the conversation alive. It does not replay the failed operation. Reconstruct
selections against the recovered solid; face indices, scratch shapes and helper
variables from the lost process are stale. Readings survive only for unchanged
declared inputs. If no valid candidate was banked, continue from those inputs
and recorded readings, preserving every unresolved requirement.

- Put profile radii in the sketch when that matches the specified surface.
  Prefer analytic planes, cylinders, cones and tori over approximate lofts.
- Boolean tools overlap real material; avoid coincident faces and tangent kisses.
  Check the expected material delta rather than trusting a success message.
- Select only intended blend edges. Keep the previous valid shape when a blend
  fails, and record the remaining defect.
- Around imported STEP edits, preserve untouched geometry and dependent blends.
  Do not rebuild a part to change one feature.
- Final validity and contour agreement are separate from correct feature count,
  fit and material layout. Verify all of them before claiming completion.
