# Parts, feature trees and print files

**The maker only handles a 3MF.** Behind it, every part is a native
**FreeCAD `.FCStd`** with a genuine PartDesign feature tree: Body →
constrained Sketcher sketches → Pad / Pocket / Hole / Fillet / Chamfer /
Thickness / patterns, driven by a `Params` spreadsheet. Proto and the
studio sidebar read and edit that file through headless FreeCAD; the file
also opens in the FreeCAD GUI with the same tree.

```
brief / mock-up ──► recipe (JSON build instructions)
                        │  src/cadai/fc/builder.py   (inside freecadcmd)
                        ▼
                  part.FCStd  ◄── edits: src/cadai/fc/edit.py (set a size, retype a
                        │          sketch dimension, change a parameter, turn a step
                        │          off, insert a step, stop the tree at a step…)
                        │  FreeCAD tessellates each body itself (0.02 mm) and
                        │  writes the 3MF directly — no STEP anywhere
                        ▼
   part.3mf  — one named, coloured object per part, placed as an assembly,
               per-part steps as metadata, and part.FCStd + tree.json inside
   part.stl · print_report.json (both read from the 3MF's own meshes)
```

## What's inside the 3MF

| 3MF element | Carries |
|---|---|
| `<object name="Plate" partnumber=… pid pindex>` | one per part (FreeCAD body), its own colour via `<basematerials>` |
| object `<metadatagroup>` | `proto:part`, `proto:steps` (the part's features in plain words) |
| `<build><item transform=…>` | placement of each part / assembly component |
| model `<metadata>` | Title, Designer, Application, `proto:parameters` |
| `Metadata/cadai/part.FCStd` | the full FreeCAD part (editable feature tree) |
| `Metadata/cadai/tree.json`, `project.json` | the tree as the sidebar shows it; project/version |

Slicers see separate, individually colourable parts (multi-colour or
multi-material printing); they ignore `Metadata/cadai/`. Attaching the
3MF in the studio reopens every step.

Measured (tests/test_freecad_parts.py): the 3MF mesh volume is within
0.05 % of FreeCAD's exact B-rep volume, sizes exact to 0.01 mm.

## Why FreeCAD, and why hidden

- A slicer cannot open `.FCStd` — so the maker never sees it. The 3MF is
  the deliverable, and because it carries the source inside, dropping it
  back into the studio (sidebar → "Open a 3MF made here…") reopens the
  full tree.
- The tree is real: parameters, named sketch dimensions, expressions,
  suppress, tip/rollback, FreeCAD's topological-naming tracking. We do not
  simulate a feature tree; we drive the one FreeCAD already has.
- Anyone who outgrows the studio can open the same part in FreeCAD.

Costs: FreeCAD 1.x must be installed on the host (`CADAI_FREECAD` points at
`freecadcmd` if it is not in a standard place); each build or edit is one
`freecadcmd` run (~2–4 s including start-up).

## Recipe (how a part is first created)

`src/cadai/doc/model.py` validates it (`normalize_document`); `python
scripts/project_cli.py schema` prints the compact schema the planner and
the harness are given. Units mm, Z up, part on the bed at Z=0.

```json
{"name": "Pi case",
 "parameters": {"wall": 2, "pi_w": 85, "pi_d": 56},
 "parts": [{"id": "base", "name": "Base", "features": [
   {"id": "outline", "kind": "sketch", "name": "Outline", "inputs": {"plane": "XY"},
    "params": {"entities": [{"type": "rect", "width": "pi_w + 2*wall + 2", "height": "pi_d + 2*wall + 2", "corner_radius": 4}]}},
   {"id": "floor", "kind": "pad", "name": "Shell body", "inputs": {"sketch": "outline"}, "params": {"distance": 25}},
   {"id": "hollow", "kind": "shell", "name": "Hollow",
    "inputs": {"openings": {"type": "faces", "of": "floor", "where": ["top"]}}, "params": {"thickness": "wall"}},
   {"id": "screws", "kind": "hole", "name": "Pi screws",
    "inputs": {"face": {"type": "faces", "where": ["horizontal", ["nearest", [0, 0, 2]]]}},
    "params": {"diameter": 2.7, "points": [[-29, -24.5], [29, -24.5], [-29, 24.5], [29, 24.5]]}}
 ]}]}
```

| recipe kind | FreeCAD object | notes |
|---|---|---|
| `sketch` | `Sketcher::SketchObject` | rect / rounded rect / circle / slot / polygon / n-gon; every size a **named** constraint (`width`, `height`, `diameter`, `hole1_x`…) |
| `pad` / `pocket` | `PartDesign::Pad` / `Pocket` | `depth: 0` = through all |
| `hole` | positions sketch + `PartDesign::Hole` | through or blind, optional counterbore |
| `fillet` / `chamfer` | `PartDesign::Fillet` / `Chamfer` | edges from a selector |
| `shell` | `PartDesign::Thickness` | needs an open face |
| `pattern_linear` / `pattern_circular` / `mirror` | `LinearPattern` / `PolarPattern` / `Mirrored` | origin axes/planes |
| `revolve` / `groove` | `PartDesign::Revolution` / `Groove` | round things (knobs, caps, vases) from a profile |
| `box` / `cylinder` | `Additive*` / `Subtractive*` primitives | |

Sketch entities also include `spline` (smooth closed curve through points)
for organic outlines — wings, leaves, silhouettes.

**Parts and colours.** A recipe can have several parts, each with a
`"color"` (name or `#RRGGBB`); each becomes its own FreeCAD body and its
own coloured object in the 3MF — e.g. a yellow switch plate plus black
stripes sitting on it. `set_color` changes it later; the sidebar swatch
does the same.

**Selectors** (`{"type": "faces"|"edges", "of": <node>, "where": [...]}`)
pick geometry by meaning — "top face of what `floor` made", "vertical
outer edges", "nearest to (0,0,2)". They are resolved **once**, at build
time, into FreeCAD sub-element names; after that FreeCAD owns the
reference exactly as if a person had clicked it.

**Expressions** in the recipe become FreeCAD expressions on the `Params`
sheet (`Params.pi_w + 2 * Params.wall + 2`), so the file stays parametric.

## Edits (how a part changes)

`fc.edit(path, ops)` → FreeCAD opens a copy, applies ops, recomputes,
saves. The studio's inspector and Proto both produce these:

| op | example |
|---|---|
| `set_param` | `{"op":"set_param","name":"wall","value":3}` |
| `set_prop` | `{"op":"set_prop","feature":"Pi screws","prop":"Diameter","value":3.2}` — if the size is tied to one parameter, the **parameter** changes (every step sharing it follows) |
| `set_constraint` | `{"op":"set_constraint","sketch":"Outline","constraint":"corner_radius","value":6}` |
| `suppress` | `{"op":"suppress","feature":"Soften top","on":true}` |
| `rename` / `delete` | |
| `set_tip` | stop the tree at a step (rollback) |
| `add` | `{"op":"add","after":"Pi screws","node":<recipe node>}` — inserts mid-tree |

Features are addressed by FreeCAD name, label, or the recipe id that made
them. A failing op is reported and skipped; a step that breaks after an
edit is shown red with a plain-English reason (e.g. "the edges it used
changed after an earlier edit"), exactly like the GUI's red mark.

## Projects and versions

`src/cadai/project.py`, folders under `results/projects/<id>/v<n>/`
(`CADAI_PROJECTS` overrides). Every edit writes a new version whose parent
is the one edited — edit an older version and you get a branch. The 3MF,
STL, report and tree are regenerated per version. No STEP is written.

CLI (used by the web app, handy by hand):

```bash
python scripts/project_cli.py create --name "Pi case" --recipe recipe.json
python scripts/project_cli.py edit <project> --ops '[{"op":"set_param","name":"wall","value":3}]' --label "thicker"
python scripts/project_cli.py get <project> [--version v2]
python scripts/project_cli.py import part.3mf
python scripts/print_export.py part.FCStd out/        # FCStd → 3MF (source inside) + STL + report
python scripts/print_export.py part.3mf               # printability of an existing 3MF
```

## Print report

`src/cadai/print_export.py` on the meshes inside the 3MF: size, fits bed
(`PROTO_BED_MM`, default 220×220×250) or fits if turned, watertight, loose
pieces *within* a part (separate parts are fine), overhang share → needs
supports, best of six orientations, volume and grams of PLA, plain-English
warnings.

## Where recipes come from

1. **Brief** — `web/lib/recipe-planner.ts` (LLM with the schema + printing
   rules, validated and repaired once; offline starter without a key).
2. **Mock-up** — the v9 harness in hobby mode gets a `part_recipe` tool
   (hidden from the board): FreeCAD builds the recipe and the exact solid
   is loaded into the harness session as BREP (OpenCascade's native
   format), so every gate runs on it; export asks once if the solid did
   not come from a recipe. `scripts/mockup_build.py` turns the final
   recipe into a project. **No-regression fallback:** if the model still
   finishes free-form, its solid becomes the part's base feature ("Imported
   shape") — the printed shape is exactly what the harness made, and you
   can still add steps on top. (That hand-off reads the harness's own board
   export, which is STEP; the maker never sees it.)
3. **Proto edits** — `web/lib/edit-agent.ts` turns "make the holes 4 mm"
   (plus the selected step) into ops; `redesign` rebuilds from a new recipe
   as a new version.

## How Proto knows what to ask — for any idea

`web/lib/requirements.ts`: every turn, the model reads the conversation
and writes a checklist for *this* idea — "bumblebee light-switch cover" →
which switch-plate standard (and what it knows about it: 70 × 115 mm,
screws 60.3 mm apart), size, how the bee should appear (raised, multi-colour
inlay, full 3D), plus a breakdown into functional and decorative pieces
and whether to build directly or show mock-ups first. 2–5 items, each with
a reason and a default; answers are never re-opened. Proto asks the first
open one; the card under the orb shows what's settled and has a "You pick"
button. It offers to make the part once at most two items are open.
Printing rules (walls, clearances, screw holes, overhangs) come from
`src/cadai/doc/rules.py` and are never asked. Without an API key the fixed
part types in `web/lib/questions.ts` stand in.

## Limits (today)

- Multi-part documents build one Body per part and an `App::Part` of
  `App::Link`s at the component positions the recipe gives. Mates are
  validated but not solved or turned into FreeCAD Assembly joints yet.
- Sketch entities must not overlap (FreeCAD pads closed, non-intersecting
  wires); inner loops become holes.
- Edits that FreeCAD's topological naming cannot follow (e.g. inserting a
  step that changes the edges a later fillet used) mark that step red; the
  maker re-picks or removes it.
