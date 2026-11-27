"""Bootstrap patch contract without importing or executing the CAD library."""
import hashlib
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import patch_mcp_v10


SOURCE = '''class Session:
    def _inject_builtins(self):
        def _exec_budget_left():
            started = getattr(session_ref, "_execute_started", None)
            return session_ref.exec_timeout
    def execute(self, code):
        # Layer 3: SIGALRM timeout
        _alarm_set = False
        _old_handler: Any = None
        try:
            signal.alarm(max(1, self.exec_timeout - 2))
            _alarm_set = True
        except (OSError, ValueError, AttributeError):
            pass

        try:
            with redirect_stdout(buf):
                exec(compiled, self.namespace)
        finally:
            if _alarm_set:
                signal.alarm(0)
'''


def test_patch_changes_deadline_guard_and_keeps_execution_and_cleanup():
    patched = patch_mcp_v10.patch_source(SOURCE)
    assert "CADAI_NO_EXEC_DEADLINE = True" in patched
    assert "        if self.exec_timeout > 0:\n            try:" in patched
    assert "                signal.alarm(max(1, self.exec_timeout - 2))" in patched
    assert "if session_ref.exec_timeout == 0:" in patched
    assert "return op_budget(session_ref)" in patched
    assert "exec(compiled, self.namespace)" in patched
    assert "if _alarm_set:\n                signal.alarm(0)" in patched


def test_unreviewed_dependency_source_is_refused_without_modification(tmp_path):
    source = tmp_path / "session.py"
    source.write_text(SOURCE)
    with pytest.raises(ValueError, match="exact build123d-mcp"):
        patch_mcp_v10.apply_patch(tmp_path)
    assert source.read_text() == SOURCE


def test_verified_source_is_patched_once_without_running_it(monkeypatch, tmp_path):
    source = tmp_path / "session.py"
    source.write_text(SOURCE)
    monkeypatch.setattr(patch_mcp_v10, "SESSION_SHA256", hashlib.sha256(source.read_bytes()).hexdigest())
    recognizer = tmp_path / "tools" / "recognizers" / "countersink.py"
    recognizer.parent.mkdir(parents=True)
    recognizer.write_text('\ndef recognise_countersinks(part) -> list:\n    return []\n'
                          '\ndef find_countersinks(session, object_name: str = "") -> str:\n    return "{}"\n')
    monkeypatch.setattr(patch_mcp_v10, "COUNTERSINK_SHA256", hashlib.sha256(recognizer.read_bytes()).hexdigest())
    patch_mcp_v10.apply_patch(tmp_path)
    assert source.read_text() == patch_mcp_v10.patch_source(SOURCE)
    with pytest.raises(ValueError):
        patch_mcp_v10.apply_patch(tmp_path)


def test_patch_does_not_follow_a_foreign_source_link(tmp_path):
    source = tmp_path / "foreign.py"
    source.write_text(SOURCE)
    package = tmp_path / "package"
    package.mkdir()
    (package / "session.py").symlink_to(source)
    with pytest.raises(ValueError, match="symlink"):
        patch_mcp_v10.apply_patch(package)
    assert source.read_text() == SOURCE
