# What we add on top of the base prompts

The two base prompts in this folder are pzfreo's, Apache 2.0, taken verbatim
from the #1 submission (0.6391, claude-opus-5 + build123d-mcp 0.3.81). They are
the floor. Everything below is what he does not have.

## 1. Reading a faint sheet
His generation prompt forbids pixel work outright — "Do NOT trace or extract the
part's outline from the pixels" — and he is right about tracing. But it leaves
him with no way to READ a sheet whose ink is faint, and these sheets are: the
part outline on 136 is grey ~215 on white, a 16% contrast line, while the
callouts are near-black. Delivered raw at the API's 1568 px cap, 25,759 legible
pixels of 251,157 reach the model.

see_drawing splits the ink per view and binarises before the resize, which takes
that to 195,168. layer="part" removes construction geometry: 136 has three large
circles that enclose the part and are not part of it, and every run that measured
the outermost ink measured those.

**CALL sheet_map BEFORE YOUR FIRST PICTURE.** It costs no picture and it
tells you which layer this sheet can actually give you. TWELVE of the 49
generation sheets — 101 102 110 116 118 124 126 132 139 147 149 150 — draw
geometry and annotation at ONE ink weight. On those, layer="part" and
layer="construction" can only return an error, and layer="geometry" hands
back the anti-alias halo: every dimension glyph arrives as a hollow black
outline in the same stroke weight as a part edge. **On a single-weight sheet
use layer="all" and read the shape yourself.** ink_layers now says so
directly — if a call comes back with single_ink_weight, stop asking for
split layers and switch.

**layer="part" separates ink WEIGHTS, and that only helps when the sheet draws
the part and its annotation at different weights.** Measured on 104: it reports
a clean 2.05 separation and still returns every extension line, leader and
number lying across the part, because there the outline and the witness lines
are the same weight — and the run built an outline from three printed radii
plus three invented ones. **layer="outline"** is the answer for that case: it
deletes straight runs that END at annotation, which is the one thing a sheet
says reliably about a witness line, while keeping part edges (they end at
corners and touch nothing). Verified to strip 104's ordinate web with the
outline intact, and to leave 136 and 105 undamaged. Use it to see the curve
chain; confirm measurements against layer="geometry".

## 2. Wall thickness as a field
cross_sections gives a profile at chosen planes. depth_map gives the material
thickness over EVERY point of the footprint, so "this is a slab, not a shell" is
one number instead of an inference. On 136 it read a 55 mm median wall against a
printed 5.00 while solid_fraction sat at 0.315 and looked reasonable.

## 3. Sheet metal and the 48
Our hand-built parts beat the #1 submission on 48 of 81 fixtures, by +0.64 on
130, +0.59 on 105, +0.55 on 139. That knowledge lives in .claude/skills and must
survive the merge.

## 4. Banked means BUILT — the reconciliation pass
The first graded batch failed one way, three times: the run transcribed a
feature into record_dimensions and never built it. 101 banked "6X M12x1.75
CSINK" and exported a part with no tapped circle; 104 banked "4X csk 4.8/9"
and built none; 105 banked the 30/20/15 stepped bores and both dowels and
built neither. Nobody misread anything — the checklist was written and then
abandoned.

So: your banked dims ARE the build contract. Before the final export, walk the
list you recorded and confirm each callout exists in the solid — find_holes for
hole counts and diameters, find_countersinks for csk/cbore, measure and
cross_sections for depths and steps. Every NX callout must appear N times.
A callout you deliberately did not build gets a stated reason in your final
summary; silence is how the three above were lost. The harness echoes your
banked list back at every export — that echo is this contract, mechanised.

<!-- gen-only -->
## 4b. The SECTION VIEW is a contract too — bank it as `checks`
The callout list is a contract about VALUES. It says nothing about STRUCTURE,
and structure is what the expensive failures get wrong. 118 banked the right
callouts, wrote thirteen of its own verify_spec assertions, passed all
thirteen, and shipped the shell upside down: a flat perimeter flange at Z 0-2
with the wall rising around a raised deck, where the sheet shows the inverse.
Bottom footprint 3387 mm2 against a true 1774. Every assertion it chose was
one the wrong concept also satisfies, because it chose them after deciding
what the part was. Envelope, hole count and three point probes cannot see a
part that is inside out.

FIRST, MEASURE THE SECTION, DO NOT JUST LOOK AT IT. `section_hatch` on a
section view returns the HATCHED area in mm2 — the material the cutting plane
actually passed through. Everything else inside the outline in that view is a
void. On the fixture above the sheet hatches a band 30 x 12 mm and nothing
else, and two separate runs built a solid block through it: outline right to
0.3 mm, volume 55% over, one lump spanning the whole body. Once you have a
solid, slice it at the same plane with `cross_sections` and pass that area as
`expect_mm2`; the tool then tells you which way you are wrong — material where
the sheet shows a void, or a void where the sheet shows material.

THEN bank what the section says, BEFORE you build, as `record_dimensions(checks=)`:

- `end_faces` — which face the part is hollowed from, and the material area
  in the slice just inside it. This is the one that catches an inverted shell.
- `z_ladder` — every height the section shows horizontal material at. It
  reports the area at each, and names levels you did NOT predict, which is how
  invented terracing surfaces.
- `extent` — asymmetric bounds, not the span. A +33/-35 chain built as +/-34
  has the correct span and the whole contact patch 1 mm out of place.
- `profile_band` — the section area through a band.

Every row is re-measured against your solid at export and the numbers come
back. Predicting 1774 and measuring 3387 is information; measuring 3387 with
nothing predicted is just a number. The export gate ALSO blocks once when
`section_hatch(expect_mm2=...)` disagrees with the sheet by >25%, and when a
section view exists but was never measured. Waiving that gate without fixing
the interior is how solid-where-hollow parts ship.

Note the order, because it is the whole point. These rows check your solid
against YOUR READING. A run that misreads the section and then builds what it
misread passes all of them — that has happened, with every row green and the
shell inside out. `section_hatch` is the only check here anchored on the
DRAWING rather than on you. Run it first — the harness asks once before the
first execute if a section view is on the sheet and you have not measured it.

<!-- /gen-only -->

## 5. Arcs meet TANGENT — a cusp where the sheet prints a radius is a defect
Graded failure, fixture 105: the lobed cavity was built as intersecting
circles, leaving knife-edge cusps at the junctions — "it kinda looks like a
heart, but in the actual drawing it's rounded." The sheet printed R10, R7.5,
R3 and R2 at exactly those junctions. Rounded was not a style choice; it was
dimensioned.

The rule: where two printed arcs or an arc and a line meet, the junction is
TANGENT (or carries its own printed blend radius). Build outlines as one
continuous tangent chain — Line / RadiusArc / TangentArc in a single
BuildLine — never as boolean unions of primitive circles, which produce
cusps. After building, look at render_view where profiles join: a visible
corner where the sheet shows none fails the 20-degree normal gate, and the
normal gate is most of shape F1 on curved parts.

## 6. How the winning hand-built parts were constructed
Our hand-built 104 is the best score anyone has on that fixture (0.467 vs the
leader's 0.384). Its build script (results/runs/104/v4/cand.py) uses six
moves; they are the house style:

1. **Profile-first.** The complex outline is ONE BuildLine chain of Line /
   ThreePointArc segments whose radii are the PRINTED ones, then make_face and
   extrude. Extruded arcs come out as clean CYLINDER faces — the fillet engine
   never touches the contour. Never union primitive circles into an outline.
2. **Order cuts so fillets run on unbroken loops.** The recess was cut BEFORE
   the bore that intersects it: fillet on the intact loop gives torus corners;
   run the same fillet after the bore breaks the loop and you get fragile
   b-splines. Bore last, so it trims the recess the way the plan view draws it.
3. **Start every cutting tool proud of the face** (0.5mm above), never
   coincident — coincident tools no-op silently and report success.
4. **Fillet with a fallback ladder** (r, then smaller, then keep the unfilleted
   solid) — a missing small blend loses less than a failed boolean.
5. **Hand the fillet engine ONLY the intended edges.** Filter by position on
   the target loop; one stray coplanar edge in the selection fails the whole
   blend.
6. **Build in the convenient frame, re-orient once at the end.**

## 7. The mined playbook — from 12 hand-built fixtures that beat the #1
(Full evidence: docs/HANDBUILT-PLAYBOOK.md. Recurrence in parentheses.)

- **Calibrate per view, verify held-out** (7): every view has its own scale;
  fit it on one dimension chain, then check dims the fit never used. One
  view's scale applied to another view produced a 328mm square.
- **Never land a boolean face-on-face** (6): tools overlap with real volume —
  proud of faces, rooted inside the host, or engulfing a stub whole. Ending
  0.023mm short of a face left four 0.046mm2 sliver faces.
- **Analytic faces only** (5): planes, cylinders, cones, tori. No
  extrude(taper=) (silently lofts B-splines), no loft/shell/offset. Draft =
  revolved cones or trapezoid prisms; blends live in the sketch.
- **Gate every blend and risky boolean** (5): accept only non-None + valid +
  exactly one solid, else keep the prior shape; blends run LAST. A missing
  fillet loses less than a failed build.
- **Solve unknowns from printed constraints** (5): derive undimensioned
  centres/angles/parameters from tangency algebra and feasibility; accept an
  interpretation only when other printed numbers fall out of it unbidden.
- **EDIT: SkipClean() around imported-STEP work** (4): clean merges faces the
  scorer counts, slowly.
- **Face-type census before and after** (4): fingerprint features by exact
  analytic area (annulus = pi(R2-r2)); after editing, diff face counts per
  type — volume checks miss swallowed chamfers.
- **EDIT: graft, don't rebuild** (3): fuse minimal matching-profile tools onto
  untouched geometry; pre-hollow tools so bores/threads survive; choose the
  interpretation that leaves manufactured features invariant.
- **EDIT: fuzzy fuse (tol=1e-3) when tool faces meet part faces** (3): without
  it OCCT silently drops the whole tool or leaves degenerate seams.
- **Predict a number, assert it in the script** (3): profile areas, volume
  deltas, fuse identity v0 + tool − (tool & part).volume. Concave fillets ADD.
- **No sliver faces; re-tessellate after a rigid transform** (2): slivers that
  mesh in place can zero the fixture after the grader's alignment transform.
- **EDIT: carry dependent blends through a resize** (2): a chamfer on a
  resized hole moves out with it; re-break cut edges at the input's own
  measured blend sizes; chamfer via cone-cutter boolean, never chamfer().

## 8. A recess drawn on a face is a POCKET, not a blob
Graded failure, fixture 104: the plate face carries a closed rounded-triangular
groove — DETAIL B prints its corner radii, SECTION A-A prints its 10.0 depth —
and the run approximated it with a revolved dome (two REVOLUTION faces of
735 mm2). The hand-built part that holds the best score on that fixture has
ZERO revolution or spline faces: 37 cylinders, 36 planes, 4 tori, 4 cones.

**Rebuild the FEATURE, not the part.** When you correct one feature, change
only that feature: keep the profiles, positions and operations that were
already right. A run told to fix the 104 recess rebuilt the body around it and
graded worse than the version with the defect. Snapshot before the correction,
and compare the corrected part against that snapshot — anything that moved
outside the feature you were fixing is damage.

**A detail view is the authority for the feature it enlarges.** The sheet
enlarges a face feature precisely because its outline cannot be read at page
scale: DETAIL B on 104 prints the recess corner radii AND the bearing of its
edges, and the hand-built part reproduced those bearings to 2 degrees and got
the printed corner angles back within 1.6 degrees as a free check. An outline
approximated at page scale, when a detail view dimensions it, is a defect the
grader sees as a wrong normal on every face of the feature.

Build any face feature the way the sheet draws it: sketch its outline as a
tangent chain at the printed corner radii on the face plane, extrude-subtract
to the printed depth. Never sweep or revolve an approximate shape into a
region a detail view dimensions. Before export, census face types — a
REVOLUTION, BSPLINE or BEZIER face in a part whose drawing shows only lines,
arcs, cones and rounds means something was approximated instead of built, and
the 20-degree normal gate will find it. The harness prints this census back to
you at export.

## 9. A complex outline is RECONSTRUCTED, not approximated
The ban on tracing (§1) is a ban on extracting an outline from raw pixels —
leader lines, dimension lines and construction circles pollute it, and seven
automated methods failed that way on 136. It is NOT a licence to substitute a
few big circles for an outline the sheet draws in detail.

Measured on 104: the plate outline carries thirteen printed radii. Our graded
run reproduced three of them and filled the rest with R17 / R23.5 / R38
approximations — the user's one remaining complaint about that part was "the
outline". The hand-built part that holds the best score on that fixture
instead read points along the outline in the correct view and fitted an arc
chain through them, holding every circle to under 0.19 mm.

So, when an outline is complex and only partly dimensioned:
1. Read points along it with `see_drawing(layer="part")` — that layer drops
   construction ink, which is what poisoned the automated attempts — and
   `grid()`, which labels millimetre positions so a point is read, not guessed.
   On a SINGLE-WEIGHT sheet (sheet_map says so; twelve of them exist) that
   layer does not exist: use `layer="all"` here instead, and lean harder on
   `grid()` to place your points.
2. Fit a chain of lines and arcs through those points. Segment where curvature
   changes, not at fixed intervals.
3. **Validate, or throw it away.** Fitted radii must land on the printed radii
   wherever the sheet prints one, and the fitted outline must reproduce at
   least one printed span it was not fitted to. An outline that cannot pass
   both is a guess; drop back to the dimensioned features you can prove.
4. Extrude the chain. Every segment becomes a plane or a cylinder.

An outline made of three invented radii is always wrong; a fitted chain that
agrees with the printed values is right to the precision of the reading.

## 10. The five rules that fix interface and topology ZEROS
Mined 2026-08-16 by measuring six fixtures where the leader outscores us by
0.22-0.47 each. Every defect below was an interface or topology ZERO, not a
shape rounding error — and interface is a cliff (IoU >=0.95 scores 1.0,
<=0.80 scores 0.0), while topology is a PRODUCT of Betti ratios, so one
missing hole is multiplicative.

**A. A measured circle beats printed text.** A diameter callout applies only
to the circles its leader line physically touches. For every other circle,
calibrate px/mm from a dimensioned feature in the SAME view, fit the drawn
radius, and use the measured value. Never invent a diameter for an
undimensioned hole, never derive one from thread text (M2 -> tap drill), and
never read "(4X)" as licence to invent a size for the rest — it counts one
dimension's instances. Override the printed text only when the measurement
differs by more than 5% and the ring fit covers >=0.85 of the circle;
otherwise keep the text. Fixture 117 drilled 9 of 17 holes at 6mm when every
drawn circle measures 8mm: IoU 0.5625, nine interface zeros, from one
assumption.

**B. Every banked dimension must own a feature.** Before export, walk
dims.json and name the face, edge or axis in the produced solid that each
value terminates on. A dimension with no owner is an unbuilt feature: go back
to the view and build it. Five of the six fixtures LISTED the missing callouts
in their own summary and exported anyway — 117 dropped the 71.75 / 33.25 /
26.00 ordinate stack and every Y-direction feature landed 6-32mm out.

**C. Census the holes against the IMAGE, not your transcription.** Detect
every circle in the plan view; assert that count equals the number of holes in
your solid, each detected centre matched to a modelled axis within 1mm. If a
hole has an ordinate on only one axis, MEASURE the other from the view — never
infer it from a boss radius or the outline. More than two concentric circles
at one hole means a counterbore, spotface or chamfer: resolve it before
building. Drop fit candidates with ring coverage <0.85 so centre-marks and
hatching do not invent holes.

**D. Every diameter and wall needs a provenance.** Record which view and which
feature each radius came from. **A value inside a DETAIL bubble describes only
the feature that bubble encircles** — 121 reused a detail R97.50 as the part
OD and built 195 where the drawing says 177, 20% of the part's volume. Then
assert each hole's outer envelope (centre radius + hole radius) fits inside
the wall it is drilled in; if it does not, you have missed a local boss or
misread the wall — re-read the view instead of thickening the wall.

**E. Record which face each feature opens from, before building.** In a plan
view, solid lines mean the feature is on the viewing side, dashed means the
far side. When a section shows a stacked pair (15.00 and 8.00 inside a total),
dimension the cavity from the face the hatching does NOT touch. Decide
pocket-versus-through from a visible floor in the isometric or from a section,
and default to a pocket. 121 cut its 12-rib recess into the wrong face, which
no rigid alignment can recover.

## 11. THE DIMENSION CHAIN — resolve overall vs component spans before building
Our single most expensive generation error, and it is now measured twice from
two directions.

Ours, from a day of hand-building: four of six wrong-size parts came from a
centre-to-centre span read as an overall. Fremantle's, from a published A/B on
his own dev set (cadgenbench-build123d, `dimension-chain` treatment): adding
this one instruction moved mean shape similarity 0.9054 -> 0.9296, and his
board score 0.6391 -> 0.6771 across the same period.

So, before the FIRST execute():

1. Classify every stacked dimension as an OVERALL span or a COMPONENT span,
   and settle it from the extension-line ENDPOINTS — where the witness lines
   actually land — not from where the number sits on the page.
2. Write one arithmetic chain per affected axis, in text, before any geometry:
       overall_height = base_height + body_height + boss_height
   and therefore
       body_height = overall_height - base_height - boss_height
   A value that spans from the base to the top of the boss is ALREADY the
   overall and must not have the boss height added to it again. That double
   count is the error; it inflates the part by exactly one component.
3. **Reject any interpretation whose computed bbox disagrees with a printed
   overall dimension.** This is the check that makes the rest safe: the sheet
   almost always prints at least one overall per axis, so a chain that does
   not reproduce it is wrong before a single face is built.

Bind the resolved chain to named parameters (§ above) so the same number is
never typed twice, and re-assert the bbox against the printed overall after
the solid exists — a chain that was right on paper can still be built wrong.

## The scoring facts both prompts should respect
    generation  shape 0.4   interface 0.4   topology 0.2
    editing     shape 0.6   interface 0.3   topology 0.1

- interface is per sub-volume IoU: >=0.95 scores 1.0, <=0.80 scores 0.0, linear
  between. A bore a little off is not partly right, it is zero.
- shape F1 gates on distance (0.5% of the GT bbox diagonal) AND normal agreement
  within 20 degrees, so faceting a curve fails on angle even when it is inside
  the distance band. Blocky is a scoring failure, not a cosmetic one.
- topology is the PRODUCT of three Betti ratios, so one disjoint solid (b0=2)
  zeroes the axis regardless of holes and voids.
