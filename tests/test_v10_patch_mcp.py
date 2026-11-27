"""Patch preflight and route contracts without importing or executing CAD."""
import hashlib
import json
import stat
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import patch_mcp_v10


SESSION = '''class Session:
    def budget(self):
            started = getattr(session_ref, "_execute_started", None)
    def execute(self):
        # Layer 3: SIGALRM timeout
        _alarm_set = False
        try:
            signal.alarm(max(1, self.exec_timeout - 2))
        except ValueError:
            pass

        try:
            with redirect_stdout(buf):
                exec(compiled, self.namespace)
        finally:
            pass
'''
RECOGNIZER = '''"""Obsolete heuristic: clipped cones are missed."""
import json
import math
from build123d import GeomType
_TOL = 0.05

def _parallel(a, b):
    return True

def recognise_countersinks(part) -> list:
    return []

def find_countersinks(session, object_name: str = "") -> str:
    return json.dumps({"count": 0, "countersinks": []})
'''


@pytest.fixture
def package(tmp_path, monkeypatch):
    package = tmp_path / "package"
    package.mkdir()
    (package / "session.py").write_text(SESSION)
    recognizer = package / "tools" / "recognizers" / "countersink.py"
    recognizer.parent.mkdir(parents=True)
    recognizer.write_text(RECOGNIZER)
    monkeypatch.setattr(patch_mcp_v10, "SESSION_SHA256", hashlib.sha256(SESSION.encode()).hexdigest())
    monkeypatch.setattr(patch_mcp_v10, "COUNTERSINK_SHA256", hashlib.sha256(RECOGNIZER.encode()).hexdigest())
    return package


def _sources(package):
    return package / "session.py", package / "tools" / "recognizers" / "countersink.py"


def _must_not_write(*args):
    pytest.fail("preflight rejection must happen before any source write")


def test_exact_pair_is_patched_and_reapply_is_refused(package):
    session, recognizer = _sources(package)
    patch_mcp_v10.apply_patch(package)
    expected = (patch_mcp_v10.patch_source(SESSION), patch_mcp_v10.patch_recognizer_source(RECOGNIZER))
    assert (session.read_text(), recognizer.read_text()) == expected
    with pytest.raises(ValueError, match="exact build123d-mcp"):
        patch_mcp_v10.apply_patch(package)
    assert (session.read_text(), recognizer.read_text()) == expected


@pytest.mark.parametrize("target", ["session", "recognizer"])
def test_drift_in_either_source_prevents_both_writes(package, monkeypatch, target):
    sources = _sources(package)
    sources[0 if target == "session" else 1].write_text("# drift\n")
    before = tuple(path.read_bytes() for path in sources)
    monkeypatch.setattr(patch_mcp_v10, "_write_source", _must_not_write)
    with pytest.raises(ValueError, match="exact build123d-mcp"):
        patch_mcp_v10.apply_patch(package)
    assert tuple(path.read_bytes() for path in sources) == before


def test_missing_second_source_prevents_first_write(package, monkeypatch):
    session, recognizer = _sources(package)
    recognizer.unlink()
    monkeypatch.setattr(patch_mcp_v10, "_write_source", _must_not_write)
    with pytest.raises(FileNotFoundError):
        patch_mcp_v10.apply_patch(package)
    assert session.read_text() == SESSION


@pytest.mark.parametrize("failure", ["anchor", "syntax"])
def test_bad_second_transform_prevents_first_write(package, monkeypatch, failure):
    original_transform = patch_mcp_v10.patch_recognizer_source
    if failure == "anchor":
        def invalid(source):
            return original_transform(source.replace("def recognise_countersinks", "def renamed"))
        exception = ValueError
    else:
        def invalid(source):
            return "def broken(\n"
        exception = SyntaxError
    monkeypatch.setattr(patch_mcp_v10, "patch_recognizer_source", invalid)
    monkeypatch.setattr(patch_mcp_v10, "_write_source", _must_not_write)
    with pytest.raises(exception):
        patch_mcp_v10.apply_patch(package)
    assert tuple(path.read_text() for path in _sources(package)) == (SESSION, RECOGNIZER)


@pytest.mark.parametrize("link_target", ["package", "session", "recognizer", "tools", "recognizers"])
def test_symlink_routes_are_refused_without_foreign_mutation(package, monkeypatch, link_target):
    if link_target == "package":
        link = package.parent / "linked-package"
        link.symlink_to(package, target_is_directory=True)
        patch_target = link
    else:
        relative = {"session": "session.py", "recognizer": "tools/recognizers/countersink.py",
                    "tools": "tools", "recognizers": "tools/recognizers"}[link_target]
        original = package / relative
        foreign = package.parent / "foreign-source"
        original.rename(foreign)
        original.symlink_to(foreign, target_is_directory=foreign.is_dir())
        patch_target = package
    monkeypatch.setattr(patch_mcp_v10, "_write_source", _must_not_write)
    with pytest.raises(ValueError, match="symlink"):
        patch_mcp_v10.apply_patch(patch_target)
    assert tuple(path.read_text() for path in _sources(package)) == (SESSION, RECOGNIZER)


def test_source_changed_during_preflight_is_refused_before_patch_write(package, monkeypatch):
    session, recognizer = _sources(package)
    native_transform = patch_mcp_v10.patch_recognizer_source

    def simulated_concurrent_edit(source):
        session.write_text("# independent concurrent source change\n")
        return native_transform(source)

    monkeypatch.setattr(patch_mcp_v10, "patch_recognizer_source", simulated_concurrent_edit)
    monkeypatch.setattr(patch_mcp_v10, "_write_source", _must_not_write)
    with pytest.raises(ValueError, match="changed during patch preflight"):
        patch_mcp_v10.apply_patch(package)
    assert session.read_text() == "# independent concurrent source change\n"
    assert recognizer.read_text() == RECOGNIZER


def test_symlinked_package_parent_is_refused_without_foreign_mutation(package, monkeypatch):
    linked_parent = package.parent / "linked-parent"
    linked_parent.symlink_to(package.parent, target_is_directory=True)
    monkeypatch.setattr(patch_mcp_v10, "_write_source", _must_not_write)
    with pytest.raises(ValueError, match="symlink"):
        patch_mcp_v10.apply_patch(linked_parent / package.name)
    assert tuple(path.read_text() for path in _sources(package)) == (SESSION, RECOGNIZER)


def test_second_write_failure_restores_first_source_and_modes(package, monkeypatch):
    session, recognizer = _sources(package)
    session.chmod(0o640)
    recognizer.chmod(0o600)
    write = patch_mcp_v10._write_source
    calls = []

    def fail_second(path, payload):
        calls.append(path)
        if len(calls) == 2:
            raise OSError("simulated disk failure")
        write(path, payload)

    monkeypatch.setattr(patch_mcp_v10, "_write_source", fail_second)
    with pytest.raises(OSError, match="simulated disk failure"):
        patch_mcp_v10.apply_patch(package)
    assert calls == [session, recognizer, session]
    assert (session.read_text(), recognizer.read_text()) == (SESSION, RECOGNIZER)
    assert tuple(stat.S_IMODE(path.stat().st_mode) for path in (session, recognizer)) == (0o640, 0o600)
    assert not list(package.rglob("*.tmp"))


def test_failed_atomic_replace_removes_staging_file(package, monkeypatch):
    session, _ = _sources(package)

    def disk_failure(*args):
        raise OSError("replace unavailable")

    monkeypatch.setattr(patch_mcp_v10.os, "replace", disk_failure)
    with pytest.raises(OSError, match="replace unavailable"):
        patch_mcp_v10._write_source(session, b"new source")
    assert session.read_text() == SESSION
    assert not list(package.rglob("*.tmp"))


def test_adapter_replaces_obsolete_heuristic_dependencies_and_claims():
    transformed = patch_mcp_v10.patch_recognizer_source(RECOGNIZER)
    assert "Paul Fremantle" in transformed
    assert "Apache 2.0" in transformed
    assert "CADAI_NATIVE_COUNTERSINKS = True" in transformed
    for obsolete in ("import math", "from build123d import", "_TOL", "def _parallel", "clipped cones are missed"):
        assert obsolete not in transformed
    compile(transformed, "patched-recognizer", "exec")


@pytest.fixture
def adapter(monkeypatch):
    shape = object()
    state = {"report": {"records": [], "unknowns": [], "complete": True, "limits": "control limits"},
             "shape": shape, "calls": [], "strict_error": None, "resolution_error": None}
    reader = types.ModuleType("cadai.v10.countersinks")

    def countersink_report(part):
        state["calls"].append(("report", part))
        return state["report"]

    def recognise_countersinks(part):
        state["calls"].append(("strict", part))
        if state["strict_error"]:
            raise RuntimeError(state["strict_error"])
        return state["report"]["records"]

    reader.countersink_report = countersink_report
    reader.recognise_countersinks = recognise_countersinks
    measure = types.ModuleType("build123d_mcp.tools.measure")

    def resolve(session, name):
        state["calls"].append(("resolve", session, name))
        if state["resolution_error"]:
            raise ValueError(state["resolution_error"])
        return shape

    measure._resolve_shape = resolve
    monkeypatch.setitem(sys.modules, reader.__name__, reader)
    monkeypatch.setitem(sys.modules, measure.__name__, measure)
    namespace = {}
    exec(patch_mcp_v10.patch_recognizer_source(RECOGNIZER), namespace)
    return namespace, state


def test_legacy_recognizer_delegates_strict_native_contract(adapter):
    namespace, state = adapter
    records = [{"location": [0, 0, 1], "major_diameter": 6}]
    state["report"]["records"] = records
    assert namespace["recognise_countersinks"](state["shape"]) is records
    assert state["calls"] == [("strict", state["shape"])]
    state["strict_error"] = "unknown cone 3: incomplete rim"
    with pytest.raises(RuntimeError, match="unknown cone 3"):
        namespace["recognise_countersinks"](state["shape"])


@pytest.mark.parametrize("records", [[], [{"major_diameter": 6}]])
def test_complete_tool_report_retains_legacy_fields_without_error(adapter, records):
    namespace, state = adapter
    state["report"]["records"] = records
    session = object()
    result = json.loads(namespace["find_countersinks"](session, "final"))
    assert result == {"count": len(records), "countersinks": records, "status": "complete",
                      "unknowns": [], "limits": "control limits"}
    assert state["calls"] == [("resolve", session, "final"), ("report", state["shape"])]


@pytest.mark.parametrize("records", [[], [{"major_diameter": 6}]])
def test_unknown_tool_report_retains_partial_inventory_with_verifier_error(adapter, records):
    namespace, state = adapter
    unknowns = [{"cone_face_index": 3, "reason": "incomplete rim"}]
    state["report"].update(records=records, unknowns=unknowns, complete=False)
    result = json.loads(namespace["find_countersinks"](object()))
    assert result["count"] == len(records)
    assert result["countersinks"] == records
    assert result["status"] == "unknown"
    assert result["unknowns"] == unknowns
    assert "unknown" in result["error"]
    assert state["calls"][0][2] == ""


def test_resolution_failure_does_not_run_native_reader(adapter):
    namespace, state = adapter
    state["resolution_error"] = "no built object"
    result = json.loads(namespace["find_countersinks"](object(), "missing"))
    assert result == {"error": "no built object"}
    assert len(state["calls"]) == 1
