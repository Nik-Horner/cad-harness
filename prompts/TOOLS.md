## The instruments on this server, and when to reach for one

Measured across 293 runs: instruments named in a prompt get used in 137-192 of
them; instruments left to be discovered from the schema list get used in 1-2.
`sheet_profile` has been called ONCE, ever. This section exists so that stops
being true. Reach for these when the trigger fires — not otherwise.

**Reading the sheet**
- `Read` the drawing through the harness tools (`see_drawing`, `sheet_map`);
  do not open the PNG with file tools — they are disabled in CLI runs.
- `sheet_map(region)` — costs no picture. Returns which tiles hold geometry vs
  annotation, at what ink weight. Call it BEFORE spending a crop.
- `see_drawing(region, layer)` — zoom one view. `layer='outline'` deletes the
  leader and witness web, which `layer='part'` cannot do when the sheet draws
  geometry and dimension lines at one ink weight. Use it when a crop of the raw
  image is too faint to read.
- `grid(region, mm_wide, mm_tall, part_box)` — labelled mm lines over one view.

**Getting a number you can build on**
- `ink_probe(mode='circles')` — every circle in a region, in mm, AND in polar
  form (radius + angle about the main bore). Drawings print hole patterns as a
  bolt-circle diameter and an angle, never as x/y, so a stacked or angled
  callout is either in this table within 0.5 mm or your reading is wrong.
  Repeated radii at one distance come back as a bolt circle outright.
- `ink_probe(mode='rays')` — fan from a centre; each ray reports the first
  stroke it crosses. A tight sd accepts a number-to-feature binding; a loose
  one rejects it. This is what settles "which circle is the Ø125". On a plan
  view, use it for any non-circle/rect void (clover, kidney, scallop) —
  section heights alone are not the outline.
- `ink_probe(mode='spans')` — ink intervals along one scanline, with
  `expect=[...]` to check predicted feature positions against the sheet.

**Building a family the hard way is the wrong way**
- `sheet_profile(bends=[...])` — FOLDED SHEET METAL. Give it the bend chain;
  it returns a closed-section BuildLine snippet, per-bend allowances and a
  predicted volume. Every face comes out a plane or a cylinder, which is the
  failure mode that otherwise tanks sheet-metal parts on the surface-normal
  check. Use it for any part with a flat pattern, bend lines or formed flanges.
- `describe_hole(diameter)` — before resizing or removing any bore. A mouth
  fillet's torus has Rmaj = wall_R + rmin, so resizing the wall REQUIRES
  rebuilding that torus; one edit shipped the wall resized and the fillet at
  the old radius and left a 2.5 mm ledge.
- `defeature_faces` — remove a blend or boss cleanly instead of rebuilding.

**Checking what you built against what is drawn**
- `project_diff(step, region, axis, ...)` — projects YOUR solid into a declared
  sheet view and diffs it against the ink. Returns coverage, excess, and the
  largest mismatch clusters in mm. This is the only instrument that compares
  the part to the drawing rather than to your own reading of it.
- `depth_map()` — material thickness over the whole footprint, so "slab where
  the drawing shows a shell" is one number instead of an impression.
- `find_circles(region, ...)` — locate circles fast; use `ink_probe` when the
  number matters, because that one reports its own residual.
