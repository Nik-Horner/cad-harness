"""Compact static V11 prompt assembly, shared by native provider drivers.

The CAD session belongs to the native server; this module does not implement a
second legacy model loop or an alternative completion policy.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROMPTS = ROOT / "prompts" / "v11"
SYSTEM = (PROMPTS / "gen_base.txt").read_text(encoding="utf-8")
EDITING = (PROMPTS / "edit_base.txt").read_text(encoding="utf-8")


def load_prompt(kind, variant="ours", output=None, *, root=None):
    """Static policy stays identical across draws; the task owns output paths."""
    if kind not in ("gen", "edit") or variant not in ("ours", "merged"):
        raise ValueError("V11 needs a generation/edit mode and current prompt variant")
    prompts = Path(root) / "prompts" / "v11" if root is not None else PROMPTS
    mode = (prompts / ("gen_base.txt" if kind == "gen" else "edit_base.txt")).read_text(encoding="utf-8")
    parts = [mode, (prompts / "TOOLS.md").read_text(encoding="utf-8"),
             (prompts / "OURS.md").read_text(encoding="utf-8"),
             (prompts / "OPERATIONS.md").read_text(encoding="utf-8")]
    return "\n\n".join(part.strip() for part in parts)
