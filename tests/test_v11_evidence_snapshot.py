from copy import deepcopy
import os
from types import SimpleNamespace

import pytest

from cadai.v11.evidence_snapshot import ChangedEvidence, SnapshotCache, evidence_key


def session(tmp_path):
    source = tmp_path / "drawing.png"
    source.write_bytes(b"authored source")
    output = tmp_path / "output.step"
    output.write_bytes(b"authored current bank")
    return SimpleNamespace(work=tmp_path, drawings=[str(source)], out=str(output),
        mode="gen", _build_n=1, _banked_revision=1, _banked_sha256="bank",
        _requirement_epoch=1, _verification_session_epoch=1, _read_sheets={1},
        _requirements={}, dims=[], features=None, sections=None)


def test_identical_evidence_reuses_derived_checks_and_returns_isolated_values(tmp_path):
    server = session(tmp_path)
    calls, cache = [], SnapshotCache()

    def derive(key):
        calls.append(key.digest)
        return {"completion": {"passed": True}, "dependencies": key.dependencies}

    first = cache.current(server, derive)
    first["completion"]["passed"] = False
    assert cache.current(server, derive)["completion"]["passed"] is True
    assert len(calls) == cache.builds == cache.hits == 1


@pytest.mark.parametrize("name", ["dimensions.json", "feature-checks.json", "requirements-state.json",
    "bank-receipt.json", "infrastructure-failure.json", "drawing.png", "output.step"])
def test_equal_size_rewrites_with_restored_mtime_invalidate_content_key(tmp_path, name):
    server, cache = session(tmp_path), SnapshotCache()
    path = tmp_path / name
    if not path.exists():
        path.write_bytes(b"old content")
    initial = evidence_key(server)
    cache.current(server, lambda key: {"status": "old"})
    stat = path.stat()
    path.write_bytes(b"x" * stat.st_size)
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    assert evidence_key(server).digest != initial.digest
    assert cache.current(server, lambda key: {"status": "new"}) == {"status": "new"}
    assert cache.builds == 2


@pytest.mark.parametrize("name,value", [("_build_n", 2), ("_banked_revision", 2),
    ("_banked_sha256", "other bank"), ("_requirement_epoch", 2), ("_verification_session_epoch", 2),
    ("_native_generation", 2), ("_native_failed", "native failure"), ("_needs_recovery", True),
    ("_banked_feature_checks", {"status": "unknown"}), ("features", {"features": []}),
    ("_requirements", {"new": {"status": "pending"}}), ("dims", [{"v": 8}])])
def test_session_and_failed_mutation_state_cannot_retain_success(tmp_path, name, value):
    server, cache = session(tmp_path), SnapshotCache()
    initial = evidence_key(server)
    cache.current(server, lambda key: {"passed": True})
    setattr(server, name, deepcopy(value))
    assert evidence_key(server).digest != initial.digest
    assert cache.current(server, lambda key: {"passed": False}) == {"passed": False}
    assert cache.builds == 2


def test_history_file_change_and_missing_source_invalidate_success(tmp_path):
    server, cache = session(tmp_path), SnapshotCache()
    history = tmp_path / "dimension-history"
    history.mkdir()
    entry = history / "authored-reading.json"
    entry.write_bytes(b"old")
    cache.current(server, lambda key: {"passed": True})
    entry.write_bytes(b"new")
    assert cache.current(server, lambda key: {"passed": False}) == {"passed": False}
    (tmp_path / "drawing.png").unlink()
    with pytest.raises((OSError, ValueError)):
        cache.current(server, lambda key: {"passed": True})
    assert cache._key is None


@pytest.mark.parametrize("name", ["output.step", "dimensions.json", "dimension-history", "infrastructure-failure.json"])
def test_symlink_substitution_rejects_a_cached_positive_snapshot(tmp_path, name):
    server, cache = session(tmp_path), SnapshotCache()
    cache.current(server, lambda key: {"passed": True})
    path = tmp_path / name
    path.unlink(missing_ok=True)
    path.symlink_to(tmp_path / "drawing.png")
    with pytest.raises(ValueError):
        cache.current(server, lambda key: {"passed": True})
    assert cache._key is None


def test_dependency_changes_during_evaluation_are_never_cached(tmp_path):
    server, cache = session(tmp_path), SnapshotCache()

    def derive(key):
        server._build_n += 1
        return {"passed": True}

    with pytest.raises(ChangedEvidence):
        cache.current(server, derive)
    assert cache._key is None and cache.builds == 0


def test_read_only_native_log_entries_reuse_checks_but_terminal_exit_invalidates(tmp_path):
    server, cache = session(tmp_path), SnapshotCache()
    path = tmp_path / "kernel-events.jsonl"
    path.write_text('{"kind":"request","tool":"inspect_geometry","time_ns":1}\n')
    first = evidence_key(server)
    cache.current(server, lambda key: {"passed": True})
    with path.open("a") as stream:
        stream.write('{"kind":"response","tool":"inspect_geometry","time_ns":2}\n')
    assert evidence_key(server).digest == first.digest
    assert cache.current(server, lambda key: {"passed": False}) == {"passed": True}
    assert cache.hits == cache.builds == 1
    with path.open("a") as stream:
        stream.write('{"kind":"worker_exited","exit_code":72,"terminal":true}\n')
    assert evidence_key(server).digest != first.digest
    assert cache.current(server, lambda key: {"passed": False}) == {"passed": False}
    assert cache.builds == 2


def test_unreadable_or_substituted_native_exit_journal_invalidates_key(tmp_path):
    server = session(tmp_path)
    first = evidence_key(server)
    path = tmp_path / "kernel-events.jsonl"
    path.write_text('worker_exited bad json\n')
    assert evidence_key(server).digest != first.digest
    path.unlink()
    path.symlink_to(tmp_path / "drawing.png")
    assert evidence_key(server).digest != first.digest
