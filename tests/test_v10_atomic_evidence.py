"""Evidence publication must not report failure after replacing its record."""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from cadai.v10 import mcp_supervisor


def test_successful_replace_has_no_fallible_cleanup_after_commit(tmp_path, monkeypatch):
    path = tmp_path / "evidence.json"
    path.write_text('{"committed": false}')
    monkeypatch.setattr(Path, "unlink", lambda *args, **kwargs: (_ for _ in ()).throw(OSError("cleanup denied")))
    mcp_supervisor.atomic_json(path, {"committed": True})
    assert json.loads(path.read_text()) == {"committed": True}
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.parametrize("failure", ["encode", "replace"])
def test_failed_publication_preserves_prior_record_and_removes_temporary(tmp_path, monkeypatch, failure):
    path = tmp_path / "evidence.json"
    prior = b'{"committed": false}'
    path.write_bytes(prior)
    value = {"committed": True}
    if failure == "encode":
        value["bad"] = object()
        expected = TypeError
    else:
        monkeypatch.setattr(mcp_supervisor.os, "replace", lambda *args: (_ for _ in ()).throw(OSError("replace denied")))
        expected = OSError
    with pytest.raises(expected):
        mcp_supervisor.atomic_json(path, value)
    assert path.read_bytes() == prior
    assert list(tmp_path.iterdir()) == [path]


def test_cleanup_error_does_not_mask_publication_failure(tmp_path, monkeypatch):
    path = tmp_path / "evidence.json"
    path.write_text('{"committed": false}')
    monkeypatch.setattr(mcp_supervisor.os, "replace", lambda *args: (_ for _ in ()).throw(OSError("replace denied")))
    monkeypatch.setattr(Path, "unlink", lambda *args, **kwargs: (_ for _ in ()).throw(OSError("cleanup denied")))
    with pytest.raises(OSError, match="replace denied"):
        mcp_supervisor.atomic_json(path, {"committed": True})
    assert json.loads(path.read_text()) == {"committed": False}
