# Agent instructions

Read [README.md](README.md), [the V11 harness guide](docs/HARNESS_V11.md), and
[the setup guide](docs/SETUP_V11.md) first.

- Keep older harness versions frozen and preserve shared behaviour between the V11 providers.
- Missing or contradicted geometry evidence must keep verification incomplete.
- Keep self-grading and competitor outputs out of the harness loop. Never train on benchmark inputs.
- Code under `src/cadai/fc/` runs inside FreeCAD's Python. Keep build123d and numpy imports outside it.
- Run `.venv_v10/bin/python -m pytest tests/ -q` before declaring a change complete. Install FreeCAD for its integration tests.
- Keep secrets, downloaded benchmark fixtures, and run outputs out of Git.
