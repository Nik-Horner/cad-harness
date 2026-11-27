"""Apply CAD AI's attributed deltas to pinned MCP source at bootstrap.

The upstream library is Apache 2.0; see third_party/build123d-mcp-v10-NOTICE.md.
Execution timing and countersink recognition change; sandbox checks are retained.
"""
import argparse
import hashlib
import os
import stat
import tempfile
from pathlib import Path


SESSION_SHA256 = "34ab9e3dd57c5181692f0df2887b98df35f092d8b7a1b7d8cdb5354edfd6b3c6"
COUNTERSINK_SHA256 = "5cf880124c1ae217eda45962343387aa08cc02b522357c0ab047a0179a9fc691"


def patch_source(source):
    start = source.index("        # Layer 3: SIGALRM timeout")
    end = source.index("        try:\n            with redirect_stdout(buf)", start)
    block = source[start:end]
    guard_at = block.index("        try:\n")
    guard = block[guard_at:]
    # A zero limit must skip the guard, not become max(1, 0 - 2).
    replacement = (block[:guard_at] + "        # CAD AI v10: zero disables the mutation execution deadline.\n"
                   + "        if self.exec_timeout > 0:\n"
                   + "".join("    " + line if line.strip() else line
                             for line in guard.splitlines(keepends=True)))
    source = source[:start] + replacement + source[end:]
    budget = '            started = getattr(session_ref, "_execute_started", None)\n'
    if source.count(budget) != 1 or source.count("class Session:\n") != 1:
        raise ValueError("pinned session anchors changed")
    # Keep isolated read-only analysis bounded independently; zero mutation
    # deadline must not give those subprocesses a negative remaining budget.
    source = source.replace(budget,
        "            # CAD AI v10: isolated analysis retains its independent budget.\n"
        "            if session_ref.exec_timeout == 0:\n"
        "                from build123d_mcp.tools._budget import op_budget\n"
        "                return op_budget(session_ref)\n" + budget)
    return source.replace("class Session:\n", "CADAI_NO_EXEC_DEADLINE = True\n\n\nclass Session:\n", 1)


def patch_recognizer_source(source):
    recognition = "\ndef recognise_countersinks(part) -> list:\n"
    wrapper = '\ndef find_countersinks(session, object_name: str = "") -> str:\n'
    if source.count(recognition) != 1 or source.count(wrapper) != 1:
        raise ValueError("pinned countersink anchors changed")
    start, end = source.index(recognition), source.index(wrapper)
    if end <= start or "CADAI_NATIVE_COUNTERSINKS" in source:
        raise ValueError("pinned countersink source is not an unpatched recognizer")
    header = '''"""CAD AI v10 countersink adapter for build123d-mcp v0.3.90.

This Apache 2.0 source replaces the pinned upstream recognizer by Paul Fremantle
with calls to CAD AI's owned native reader. See LICENSE and NOTICE.md.
The strict compatibility function raises when recognition is incomplete; the
tool reports partial records and unknowns, with an error for legacy verifiers.
"""

import json

'''
    compatibility = '''
# CAD AI v10: all public recognition routes use the owned native reader.
CADAI_NATIVE_COUNTERSINKS = True


def recognise_countersinks(part) -> list:
    """Legacy records only when native recognition is complete; unknown raises."""
    from cadai.v10.countersinks import recognise_countersinks as native_recognise

    return native_recognise(part)

'''
    tool = '''
def find_countersinks(session, object_name: str = "") -> str:
    """Return native candidates and unresolved evidence on a session object."""
    from build123d_mcp.tools.measure import _resolve_shape
    from cadai.v10.countersinks import countersink_report

    try:
        shape = _resolve_shape(session, object_name)
    except ValueError as exc:
        return json.dumps({"error": str(exc)})
    report = countersink_report(shape)
    records = report["records"]
    result = {"count": len(records), "countersinks": records,
              "status": "complete" if report["complete"] is True else "unknown",
              "unknowns": report["unknowns"], "limits": report["limits"]}
    if report["complete"] is not True:
        # verify_spec checks this error field before interpreting the records.
        result["error"] = "Countersink recognition is unknown or incomplete; resolve the reported unknowns."
    return json.dumps(result)
'''
    return header + compatibility + tool


def _source_path(package, relative):
    path = Path(package)
    if any(parent.is_symlink() for parent in (path, *path.parents)):
        raise ValueError("vendored package path must not contain a symlink")
    for part in Path(relative).parts:
        path = path / part
        if path.is_symlink():
            raise ValueError("vendored source path must not contain a symlink: " + relative)
    return path


def _write_source(path, payload):
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=path.stem + "-", suffix=".tmp", delete=False) as fh:
            temporary = Path(fh.name)
            fh.write(payload)
        temporary.chmod(stat.S_IMODE(path.stat().st_mode))
        os.replace(temporary, path)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def apply_patch(package):
    targets = (("session.py", SESSION_SHA256, patch_source),
               ("tools/recognizers/countersink.py", COUNTERSINK_SHA256, patch_recognizer_source))
    prepared = []
    # Verify every original and every transformed program before any mutation.
    for relative, expected, transform in targets:
        path = _source_path(package, relative)
        original = path.read_bytes()
        if hashlib.sha256(original).hexdigest() != expected:
            raise ValueError("expected exact build123d-mcp v0.3.90 " + relative + "; refusing an unreviewed patch")
        patched = transform(original.decode("utf-8")).encode("utf-8")
        compile(patched, str(path), "exec")
        prepared.append((relative, path, original, patched))
    for relative, path, original, _ in prepared:
        if _source_path(package, relative).read_bytes() != original:
            raise ValueError("vendored source changed during patch preflight: " + relative)
    written = []
    try:
        for relative, path, original, patched in prepared:
            _source_path(package, relative)
            _write_source(path, patched)
            written.append((path, original))
    except BaseException:
        for path, original in reversed(written):
            _write_source(path, original)
        raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("package", type=Path)
    apply_patch(parser.parse_args().package)
