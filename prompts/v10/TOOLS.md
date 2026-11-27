## The instruments on this server, and when to reach for one

Use an instrument when its trigger applies, and reconcile its measurements
with the drawing or edit instruction before choosing geometry.

**Reading every declared sheet**
- `list_drawings()` — list the task's declared sheets and their `sheet` indices.
  Read all of them; a second sheet or detail can define features absent from the
  main plan. Select the listed `sheet=N` in drawing-tool calls.
- `sheet_map(region, sheet=N)` — locate geometry versus annotation and usable
  ink layers before spending a crop. On single-weight ink use `layer='all'`.
- `see_drawing(region, layer, sheet=N)` — zoom one view. `layer='outline'`
  removes leader and witness lines when ink-weight separation is insufficient.
  Confirm the result against the original view before measuring.
- `grid(region, mm_wide, mm_tall, part_box, sheet=N)` — labelled mm coordinates
  over one view. Calibrate each view separately and verify a held-out span.

**Getting a number you can build on**
- `record_requirements(entries)` — merge the full drawing/edit inventory by
  stable id with source sheet/view, requirement, status, evidence, `dimension_ids`
  and `checks`. Include uncertain families before their dimensions are settled. Entries remain visible;
  checked requires a concrete summary and current harness-owned evidence on the
  banked STEP. `checks` is a list of `{kind:"feature",id:...}` for a whole family,
  `{kind:"section",id:...}` for every primitive and join in a section,
  `{kind:"protected_point",id:...}`, or `{kind:"material_preservation"}` for
  material outside intended edit regions only. Prose without bindings cannot
  resolve an entry. Use `dimension_ids:[...]` to own the stable reading ids returned
  by `record_dimensions`. Every transcribed geometric reading needs at least one
  owner, and every linked owner must be checked with consistent current saved-STEP
  evidence. Each geometric reading also needs a typed measurement whose source
  expectation and observed native value separately agree with its recorded `v`.
  Correct semantic association remains your responsibility. Missing or unsupported evidence stays unverified. Changing
  `checks` or `dimension_ids` requires a correction explanation and an unresolved
  update first; omitted bindings retain previous readings. Later geometry/readings
  changes make checks stale.
  Restarts and partial updates retain blocked entries. Retry interrupted saves
  with unchanged declared inputs; pending entries remain in that retry. Missing
  or damaged committed readings require restoration and keep completion unresolved.
  Failure to save the initial pending update stops the draw; preserve its attempted
  readings and checkpoint and report incomplete rather than repeating CAD recovery.
- `completion_status()` — list pending, unchecked, blocked, stale and unverified work.
  Also returns `dimension_coverage` for known callouts: unassigned geometric
  readings, readings with unresolved owners and missing or failed numeric
  bindings keep completion unresolved. `quantity_verification` gives separate
  expected/observed values, errors, resolutions and the declared tolerance.
  The driver returns unresolved verification issues to the same task after an
  attempted stop. Checked declarations resolve only through their linked current
  saved-output reports; interpretation and complete coverage remain your responsibility.
  A terminal baseline-loading infrastructure failure is incomplete; repeating
  recovery cannot repair the harness. Preserve the checkpoint and report it.
  Passing reports bind the declared inputs and saved readings/checks. A changed
  or lost dependency requires reconciliation and fresh completion verification.
- `verification_issues(offset, limit, requirement_id, observations_offset,
  observations_limit)` — read repair evidence for the current recorded readings.
  Contradictions precede unknowns and each issue identifies the affected member,
  protected point, section primitive/join, material check or known callout,
  source expectation and actual failure. Defaults show 8 issues with 4 observations each. Follow
  `next_offset` for every remaining issue, then an issue's
  `observations_next_offset` for additional examples; use a one-issue page when
  paging one detail's observations. `requirement_id` filters to that requirement
  and its linked checks/readings. Unassigned callouts remain available without
  that filter and contain no invented geometric observations. Missing or stale
  reports expose only independently validated current source expectations as
  unknown, without old observations.
  These are readings, not repair instructions or full drawing coverage. A
  read-only diagnostic request cannot approve the candidate or clear the bar.
- `record_dimensions(dims=..., correction=..., retire=[...])` — keep every value
  attached to its feature, sheet/view and axis. Include count, opening face, blind/through status, depth,
  floor and wall thickness in the labels or supported fields. Equal numeric
  values can describe different features. A row has finite numeric `v`, optional
  stable `id`, optional string `labels`, optional `source:{sheet,view,callout}`,
  `disposition` and `reason`. Source cites a declared sheet or the bound
  `edit_instruction`. The default disposition is `geometric`; successful calls
  return each stable id in `dimension_coverage.readings`. An anonymous row gets
  a derived `reading:<sha256>` id in that response without adding an id to its
  stored transcription. Link these ids through requirement `dimension_ids`.
  Add `measurement:{unit,tolerance,expression}` to each geometric reading before
  completion: unit is `mm`, `deg` or `count` (count tolerance `0`; otherwise
  source-derived positive tolerance at most `1`).
  Source expectations must agree within arithmetic precision; the declared
  geometric tolerance applies only to the observed quantity. A leaf is
  `{kind:"feature",id,member_id,metric,...}` or
  `{kind:"section",id,primitive_id,metric,...}` and must belong to its owner's
  explicit checks. Envelope `extent`, `minimum`, `maximum` need `axis`;
  envelope `position` uses `point:"min"|"max"`. Material-span `interval_length`,
  `gap_length`, `interval_start`, `interval_end` need `index`; position additionally
  uses `point:"start"|"end"`. Sections support `radius`, `diameter`, `length`,
  `sweep`, world `position` (`start`, `end` or arc `center`) and `vector`.
  Feature `member_count` has no member selector and counts checked recorded
  members only, without proving a native census. For source-derived relations,
  use `{op:"add"|"subtract"|"distance"|"norm"|"angle",args:[expressions]}`;
  compatible units/vector frames are required. No free constants or arbitrary
  paths; maximum 64 nodes/depth 12. Native numeric evidence must be resolved and
  sufficiently precise. Categorical bore probes are unsupported as exact
  diameter, depth or floor measurements; use section curves or material spans.
  Vector `angle` is unsigned 0–180 degrees; reflex/oriented arc callouts need a
  matching analytic `sweep` or stay unresolved.
  Omitted readings remain through partial updates and restarts. To change a row,
  name its returned id and supply `correction:{reason,source:{sheet,view,callout}}`.
  `retire` lists plain reading ids and requires that same sourced correction.
  Publish preloaded readings with `dims=[]` before correcting or retiring them.
  Retry interrupted publication for unchanged inputs; prior checks remain stale.
  Only a non-geometric annotation may use explicit `disposition:"annotation"`
  with a source and nonempty reason. Do not use it to waive missing geometry or
  an uncertain callout; there is no generic ignored disposition. Numeric
  agreement does not certify semantic association or source tolerance, discover
  untranscribed features or prove full profiles.
  Completion uses recorded inventories and current evidence, not a final
  free-text admission parser. Record unresolved work before ending.
- `record_features(ledger, baseline_frame)` — keep plain bore families as
  explicit members in a named datum: entry, inward axis, diameter and depth/exit,
  plus blind floor thickness. Quantity must match distinct member centres.
  Also supports `material_span` with member
  `{id,origin,axis,range,material_intervals,tolerance_mm}` and `envelope` with
  one member `{id,min,max,tolerance_mm}`. A span records every material interval
  along the declared finite line; gaps and an empty interval list expect void.
  Source the located lines and tolerances before inspecting the candidate.
  Span boundaries need more than four source tolerances of range clearance;
  the range must not clip the expected material. An envelope checks only global
  extrema. A span checks only its line; neither proves full surface fidelity.
  Source each family to sheet/view/callout. Through members need local material
  support beside the bore at an interior depth, outside its radius and within
  twice that radius. Use only drawing-derived material/void witness points.
  Optional paired `radial_tolerance` (radial mm) and perpendicular
  `wall_directions` bracket the expected radius where straight surrounding
  material is specified; avoid open edges, intersections and stepped walls.
- `ink_probe(mode='circles', sheet=N)` — measured circle centres and radii,
  including polar relationships. Match each circle to its callout and owner;
  concentric rings can be a bore stack rather than several independent holes.
- `ink_probe(mode='rays', sheet=N)` — measure a non-circular boundary or settle
  which outline a callout names. A loose residual rejects a circular fit.
- `ink_probe(mode='spans', sheet=N)` — intervals on a scanline, with
  `expect=[...]` to compare predicted positions against the selected view.
- `find_circles(region, ..., sheet=N)` — quick circle candidates; use ink_probe
  when a precise size or binding needs residual evidence.

**Building and correcting geometry**
- `sheet_profile(thickness, width, segments=[...])` — folded sheet metal from printed thickness,
  neutral factor and bend chain. Returns a snippet; run it with `execute` and
  check the formed depth before adding holes.
- `describe_hole(diameter)` — inspect dependent bore steps and mouth blends
  before resizing or removing a bore; those features may need to move with it.
- `apply_fillet(var, radius, edge_indices, native_content_sha256, section_ids)` —
  constant-radius fillet on an independent copy of the editable shape. Use
  zero-based edges and the exact hash from `inspect_geometry`, plus previously
  recorded located profiles. Every selected edge needs a matching radius arc
  on its native generated face and explicit tangent joins at both endpoints.
  All selected section constraints must pass before publication; valid partial
  or wrong-corner repairs leave the prior candidate active. Success updates the
  chosen name and active `result`. Recheck the full inventory and saved STEP.
  Uncertain source preservation discards the session. No CAD deadline or retry
  ceiling; selected sections do not prove full drawing coverage or preservation
  elsewhere. Raw fillet code bypasses this transaction.
- `apply_defeature` — prefer this typed operation for local blend or boss face
  removal. Select exact zero-based `face_indices` and `native_content_sha256`
  from inspection of the editable shape, or use the surface/radius/Z selector;
  never mix modes. Exact selection distinguishes equal-radius details at the
  same height. Re-inspect after changes or recovery; stale selections are refused.
  It tries once on an independent copy of the named variable (default
  `part`), falling back to a registered name. Every selected face must be deleted
  and one valid solid must remain before it replaces that name and the active
  `result` variable/registered object. Completed no-op and partial failures
  preserve the source and save native history. Equivalent failed selections on
  unchanged native content reuse that evidence without another defeaturing
  `Build()` in this worker. Changing only an alias or selector bounds that hit
  the same faces cannot fix the failure; change the effective selection,
  geometry or repair method. Reset/recovery clears this bounded memory. There
  is no reuse after uncertain source preservation: the session is discarded,
  then a banked checkpoint must be recovered or the declared input reloaded.
  There is no CAD deadline or retry ceiling. Removal history does not prove
  intended selection, dimensions or protected geometry; recheck those before banking.
- `defeature_faces` — return code to remove selected local blend or boss faces
  when an explicit recipe is needed. This snippet and raw `execute` calls bypass
  typed failure reuse.
  Run one native trial per `execute`. The recipe requires deletion history for
  all selected faces and one valid solid before publishing; `IsDone` alone can
  describe a no-op or partial removal. Then check dimensions, volume change and
  protected geometry. Rejected trials retain the previous named shape.
- `save_snapshot(name)` / `restore_snapshot(name)` — keep a valid checkpoint
  before a risky operation. Re-measure the restored geometry before continuing.
- `recover_candidate()` — restore only this run's banked STEP after a restart,
  checked against its banking receipt. Rebinds executable geometry variables and
  restores the declared edit baseline. Recheck before banking again.

**Checking exterior AND interior material**
- `record_sections(ledger, correction, retire)` — source located analytic
  profiles to a declared sheet/view/callout or edit instruction. Each section
  declares a part datum, plane origin/normal/x direction, checking tolerances
  in mm/degrees and explicit `single_edge` topology. Local y is normal cross x.
  An arc needs center, radius, start/midpoint/end and sweep; a line or chamfer
  needs its endpoints. Explicit joins name two primitives and their endpoint.
  If the source defines all boundaries at this plane, set `coverage` to
  `complete_profile` with `loops: [{id, primitives: [ordered ids]}]` for every
  exterior/interior contour. Each primitive occurs exactly once in forward
  closed loops; full circles have standalone loops. Source closure uses a
  numerical guard, independently of the declared checking tolerance. Omitted
  coverage or `located_details` retains local scope and does not accept loops.
  Read expected geometry from the source before repairing the candidate.
  Partial updates retain omitted sections. Changed coverage, loops, planes, curves, joins or
  tolerances require a sourced correction; explicit section-id retirements do
  too. A failed construction does not justify changing an expectation.
- `verify_sections(object_name)` — check every recorded located curve on the
  selected live solid, with distinct expected curves mapped to distinct native
  edges. Checks declared smooth endpoint joins as well as curve dimensions.
  Complete profiles additionally account for every native boundary and strict
  loop join. Extra resolved contours contradict the source. Unsupported,
  truncated, split, ambiguous or under-resolved inventories remain unknown.
  Full circular contours match center/radius/sweep independently of seam phase.
  An R2 arc elsewhere cannot replace the required one. Split curves, native
  failures, ambiguous or tangent sections and unsupported substitutions remain
  unknown; no spline fitting or count-only substitution is accepted. Full
  observed curves are saved as evidence. This covers only the declared planes
  and details, not a whole surface or drawing transcription.
- `verify_banked_sections()` — perform those full checks on a private reimport
  of the receipt-verified saved STEP. Banking runs this automatically when a
  section ledger is present. Completion requires fresh complete consistent
  evidence, bound to geometry revision, source readings and saved bytes.
  Live checks cannot approve a different saved candidate. Session recovery
  retains input-bound readings and invalidates all prior section checks.
- `record_features(ledger, baseline_frame, correction, retire)` — partial
  updates retain omitted families and protected points. Changes to an existing
  expectation need a sourced correction; a changed family includes all members.
  Retire mistaken readings explicitly using `feature:<id>` or `point:<id>`.
  Corrections preserve history and invalidate earlier checks.
  Persisted readings are bound to the declared inputs and restored before a
  fresh-process update. Missing, corrupt or changed records leave completion
  unresolved; preserve and restore the inventory rather than omitting a defect.
- `inspect_geometry(object_name, source, kind, geometry_type, offset, limit,
  include_adjacency)` — our
  typed read-only geometry API. Summary reports validity, counts and envelope
  metrics. Faces/edges are paginated with their zero-based indices and applicable
  normals, axes and radii; missing fields remain explicit unknowns. Use this
  before guessing whether a CAD attribute is a method, a property or supported
  for this surface. `native_content_sha256` binds face/edge indices to exact
  current native content for `apply_defeature`/`apply_fillet`; re-inspect after
  a change or recovery. `include_adjacency=true` on face/edge pages returns
  bounded native incidence, seam identities and neighboring analytic facts.
  Read `adjacency.status`, `complete` and pagination; completeness covers the
  returned page, not the entire part or its feature inventory. Use neighbors
  to investigate small dependent transitions; topology alone does not prove
  smoothness or intent. `source='input'` reads the private declared edit baseline
  after `load_input`, with unchanged input/instruction identities; omit
  `object_name`. `inspection_source` identifies live/input and `source_inputs`
  binds the private source. Baseline indices cannot select an editable candidate.
  A cylindrical face is not automatically a drilled hole; keep its context.
- `verify_banked_features(feature_id, probe_budget)` — sample an exact reimport
  of this run's saved STEP, bound to its banking receipt. Live checks on another
  object cannot approve the saved output. Full fresh checks are required for
  completion when a feature ledger is present; a scoped check leaves the other
  families unresolved. Banking runs this check automatically.
  Its query budget applies independently to each member and protected-point
  batch, so large families do not lose their final members to one global quota.
  Total queries can exceed that budget; a single over-budget member remains
  unknown and must be resolved.
- `verify_features(object_name, feature_id, probe_budget)` — sample those
  declared bore paths, floors and witnesses against the selected own solid.
  `material_span` checks native material intervals on its source-declared line;
  `envelope` checks its recorded overall bounds. Native precision that straddles
  a source tolerance leaves the dimensional comparison unknown.
  `profiled_bore` families represent ordered cylindrical and tapered segments
  with `profile:[{start_depth,end_depth,start_diameter,end_diameter},...]` instead
  of one diameter. Members require radial/axial tolerances and material-backed
  wall directions, in addition to entry, axis, opening and full depth/exit.
  Each segment and step is sampled; missing or unresolved transition depths
  cannot be waived by counting faces. Use section checks for shoulder/blend
  continuity and exact located axial outlines. Finite profile samples do not
  prove the entire surface or complete conicity.
  In edits, protected points also compare a private input baseline in the
  explicitly matching datum. Read contradicted and unknown members separately;
  boundary contact, missing support and exhausted budgets remain unknown.
  Returns compact point issues and saves the complete evidence in the run.
  Re-run after geometry changes. Use verify_banked_features for saved-output
  evidence; live inspection does not replace that evidence.
  `feature_id` evaluates one family with a fresh budget and explicitly records
  the partial scope. Each check saves its own complete report, so subsequent
  checks preserve earlier before/after evidence.
- `project_diff(region, axis, ..., sheet=N)` — compare the current solid to a
  declared drawing view. Coverage, excess and mismatch clusters locate missing
  or invented contours. Re-run after changes; contour agreement does not prove
  hole size, pocket depth, a cavity floor or feature fit.
- `cross_sections(axis, num_slices)` — material area across an axis. Sample around
  floor and height transitions and compare the section structure to the drawing.
- `depth_map()` — tessellated top-minus-bottom height envelope across the footprint.
  Its legacy `wall_mm` label does not sum material intervals; internal voids,
  undercuts and disconnected layers can be hidden between the same outer surfaces.
  Verify source-derived spans or sections for material thickness. Check that cavity
  floors and walls remain where the drawing specifies them.
- `prepare_drawing` / `crop_drawing` — return one generated overview or crop as
  image content along with the upstream pixel bounds and coordinate mapping.
  Use the original source bounding box when requesting a labelled region crop.
- `find_holes`, `find_countersinks`, `measure` — reconcile every feature family,
  including small side and underside features, against count, axis, dimensions
  and blind/through status. Validity alone does not establish those properties.
- `find_countersinks(object_name)` — owned native recognition of internal
  cone-to-cylinder flares with full circular rims and an actually connected bore.
  Read `status`, `unknowns`, `error` and `limits`; clipped or unreadable geometry
  is incomplete, including an empty count. The inline `execute` helper raises
  on unknown geometry, and `verify_spec` keeps that feature unverified. Shallow
  lead-ins can share countersink geometry. Use source readings and owned
  saved-STEP section/feature checks for intent, dimensions and completion.
- `inspect_part(expected=...)` — verify a compact feature inventory derived
  from the drawing. Include axis, depth/bottom and counts for each hole family;
  read the mismatches before banking the final candidate. This checks supplied
  expectations, so an incomplete transcription still needs the drawing review.
- `render_view(direction='side' or 'bottom')` — expose the affected face and
  openings before final export; an isometric can hide them. In editing, pass
  `objects='candidate_name'` to render only the candidate, since the baseline
  overlaps it.

**Editing the declared input**
- `load_input()` — load only the task's declared STEP as `original`. Bank its
  unchanged valid export and baseline snapshot before editing. Keep `original`
  untouched and work on a separate candidate. Inspect the private input with
  `source='input'` to inventory target neighbors before altering the candidate.
  Re-inspect the editable shape for its own indices/hash before native repairs.
- `find_candidates(kind, qualifiers, stated_value)` — bind a requested target to
  its measured current value and literal or proper-rotation frame. Empty or
  partial recognition does not prove that an instructed feature is absent.
- `interface_features()` — candidate hole-bearing mounting faces; select the
  protected features explicitly rather than treating a suggestion as intent.
- `edit_feature(handle, diameter, result_name, protected_refs)` — checked resize
  for a recognised plain through-hole. Preserve a separate candidate name;
  complex stacks need a local operation with their own before/after proof.
- `compare(kind='shape', a, b)` / `compare(kind='snapshot', a)` — localize changes
  between baseline and candidate. Read `magnitude_method`, warnings and detection
  resolution. An exact-comparison timeout can produce a successful mesh-estimate
  report; its `unchanged_elsewhere` flag does not prove untouched geometry is
  identical. No detected region means no change above the detection floor.
  Measure EVERY target before and after and use saved-output material evidence
  for preservation claims; then validate and pass the written STEP gate.
  An unchanged fallback is safe output, but leaves the edit unfinished.
- `compare_edit_material(regions, frame, volume_tolerance)` — owned comparison
  of the private declared-input baseline with an exact reimport of the banked
  STEP. Each intended box has `{id,min:[x,y,z],max:[x,y,z],source:{sheet,view,callout}}`;
  cite `edit_instruction` or a declared sheet and retain the unchanged input
  datum. Reports additions and removals separately, including their volumes and
  bounds outside the boxes. It detects material changes that cancel in total
  volume. `consistent` covers outside material only, within a numerical mm3
  tolerance; it does not prove the intended change inside the boxes or surface
  identity. Boolean failures and warnings are unknown. A no-op is reported
  separately. Every edit requires a fresh consistent report for the bar;
  re-run after rebanking or recovery. Do not broaden boxes or tolerance to hide
  unintended changes. Full reports stay in `edit-checks/`.
  The intended policy persists in `edit-policy.json`. Changing regions, frame or
  tolerance requires a sourced `correction` and stales requirement checks; a
  failed operation does not justify relaxing intent. The completion report is
  bound to that policy hash as well as the banked STEP, so an older report cannot
  approve a revised interpretation.

Use `bank_candidate(filename, object_name, snapshot_name)` for the scored floor
and final STEP. It promotes the written STEP only after its gate passes and
preserves the previous file on failure. Confirm `banked=true` before treating
the candidate as output. Plain `export` can write a diagnostic failing artifact.
