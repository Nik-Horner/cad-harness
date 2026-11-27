"""Code that runs INSIDE FreeCAD (freecadcmd, FreeCAD's own Python).

Nothing here may import build123d, numpy or anything from the project venv.
The host side talks to it through `cadai.freecad.run()` — one JSON request
in, one JSON response out — see `worker.py`.

  builder   recipe JSON → PartDesign Bodies, Sketcher sketches, features, Params sheet
  select    semantic face/edge selectors → FreeCAD sub-element names (build time only)
  inspect   .FCStd → the feature tree as JSON (what the sidebar shows)
  edit      patch ops applied to the .FCStd in place, then recompute
"""
