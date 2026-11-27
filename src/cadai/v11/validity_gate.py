"""Pinned public CAD-validity self-check, separate from generation and scoring."""
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

FILES = frozenset({"__init__.py", "common/__init__.py", "common/validity.py",
    "common/measurements.py", "common/mesh.py", "common/profiling.py",
    "eval/__init__.py", "eval/sampling.py", "LICENSE", "sanity_check_submission.py"})


def read_lock(root):
    lock = json.loads((Path(root) / "infra/cadgenbench_validity_v10.json").read_text())
    if (lock.get("schema") != "cadai.v10.public-validity-source.v1"
            or set(lock.get("files", {})) != FILES
            or not re.fullmatch(r"[0-9a-f]{40}", lock.get("source_revision", ""))
            or not re.fullmatch(r"[0-9a-f]{40}", lock.get("script_revision", ""))):
        raise ValueError("invalid public validity source lock")
    for name, item in lock["files"].items():
        if name == "sanity_check_submission.py":
            expected = ("https://huggingface.co/datasets/HuggingAI4Engineering/cadgenbench-data/resolve/"
                        + lock["script_revision"] + "/" + name)
        else:
            suffix = "LICENSE" if name == "LICENSE" else "src/cadgenbench/" + name
            expected = ("https://raw.githubusercontent.com/huggingface/cadgenbench/"
                        + lock["source_revision"] + "/" + suffix)
        if (item.get("url") != expected
                or not re.fullmatch(r"[0-9a-f]{64}", item.get("sha256", ""))):
            raise ValueError(f"invalid locked validator source: {name}")
    return lock


def identity(root):
    root = Path(root)
    lock = read_lock(root)
    package = root / "vendor_v10/cadgenbench"
    if (root / "vendor_v10").is_symlink() or package.is_symlink():
        raise ValueError("validator package must not be a symlink")
    for name, item in lock["files"].items():
        path = package / name
        if any(parent.is_symlink() for parent in path.parents if parent != root):
            raise ValueError(f"validator source directory must not be a symlink: {name}")
        if not path.is_file() or path.is_symlink():
            raise ValueError("public validity engine missing; run scripts/install_validity_v11.py")
        if hashlib.sha256(path.read_bytes()).hexdigest() != item["sha256"]:
            raise ValueError(f"public validity source checksum mismatch: {name}")
    return {"source_revision": lock["source_revision"], "script_revision": lock["script_revision"],
            "source_lock_sha256": hashlib.sha256(json.dumps(lock, sort_keys=True).encode()).hexdigest(),
            "mesh_timeout_seconds": 0, "max_triangles": 1000000, "max_step_file_bytes": 50000000,
            "scope": "CAD validity only; no ground truth, similarity, interface or topology score"}


def environment(root):
    env = {key: value for key, value in os.environ.items() if not key.startswith("CADGENBENCH_")}
    env.update(PYTHONPATH=str(Path(root).resolve() / "vendor_v10"),
               CADGENBENCH_MESH_TIMEOUT_S="0", CADGENBENCH_MAX_TRIANGLES="1000000",
               CADGENBENCH_MAX_STEP_FILE_BYTES="50000000", CADGENBENCH_EVAL_PROFILE="0")
    return env


def preflight(root, executable=None):
    metadata = identity(root)
    check = ("from cadgenbench.common.validity import analyze_step, MESH_TIMEOUT_S, MAX_TRIANGLES, MAX_STEP_FILE_BYTES; "
             "from cadgenbench.common.mesh import deflection_for_bbox; "
             "from cadgenbench.eval.sampling import solids_only; "
             "assert MESH_TIMEOUT_S == 0 and MAX_TRIANGLES == 1000000 and MAX_STEP_FILE_BYTES == 50000000")
    result = subprocess.run([executable or sys.executable, "-P", "-c", check],
                            env=environment(root), capture_output=True, text=True)
    if result.returncode:
        raise ValueError("public validity runtime unavailable: " + (result.stdout + result.stderr)[-1000:])
    return metadata


def check_step(path, root, executable=None):
    identity(root)
    result = subprocess.run([executable or sys.executable, "-P", "-m",
        "cadgenbench.sanity_check_submission", str(Path(path).resolve()), "--quiet"],
        env=environment(root), capture_output=True, text=True)
    return result.returncode == 0, "" if result.returncode == 0 else (result.stdout + result.stderr).strip()[-1000:]
