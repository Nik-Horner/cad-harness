"""v11 — clean-room drawing-to-STEP and declared-STEP editing harness.

One in-process build123d-mcp session supplies geometry tools. Our tools add
multi-sheet source publication and independent saved-STEP measurements.
One evidence-driven workflow plans, builds, banks, repairs and reconciles
the current candidate without legacy construction coaching or survey limits.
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

ROOT = Path(__file__).resolve().parents[3]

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
from cadai.v11.source_imports import pin_scripts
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
    print(f"[harness_v11] {msg}", file=sys.stderr, flush=True)


def tool_cache_path():
    return Path(os.environ.get("HARNESS_TOOL_CACHE") or ROOT / "results" / "_v11_tools.json").absolute()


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



from cadai.v11.schemas import OURS, HOBBY_ONLY, DRAWING_TOOLS
