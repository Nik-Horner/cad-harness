"""Owned recognizer exposure and startup checks without native CAD execution."""
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import harness_v10
from cadai.v10 import ocp_compat


@pytest.fixture
def startup(monkeypatch):
    calls, receipts = [], []
    packages = {}
    for name in ("build123d_mcp", "build123d_mcp.tools",
                 "build123d_mcp.tools.recognizers"):
        package = ModuleType(name)
        package.__path__ = []
        packages[name] = package
        monkeypatch.setitem(sys.modules, name, package)
    session = SimpleNamespace(CADAI_NO_EXEC_DEADLINE=True)
    recognizer = SimpleNamespace(CADAI_NATIVE_COUNTERSINKS=True)

    def factory(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(kind="synthetic owned session")

    worker = SimpleNamespace(InProcessSession=factory)
    for name, module in (("build123d_mcp.session", session),
                         ("build123d_mcp.worker", worker),
                         ("build123d_mcp.tools.recognizers.countersink", recognizer)):
        monkeypatch.setitem(sys.modules, name, module)
    packages["build123d_mcp"].session = session
    packages["build123d_mcp"].worker = worker
    packages["build123d_mcp"].tools = packages["build123d_mcp.tools"]
    packages["build123d_mcp.tools"].recognizers = packages["build123d_mcp.tools.recognizers"]
    packages["build123d_mcp.tools.recognizers"].countersink = recognizer
    monkeypatch.setattr(ocp_compat, "install_shape_list_alias", lambda: None)
    monkeypatch.delenv("HARNESS_EXEC_TIMEOUT", raising=False)
    server = harness_v10.Server.__new__(harness_v10.Server)
    server._native_check = lambda phase: receipts.append(phase)
    return server, session, recognizer, calls, receipts


@pytest.mark.parametrize("timeout", [0, 60])
@pytest.mark.parametrize("marker", [None, False, 1, "True"])
def test_missing_owned_recognizer_is_refused_before_session_creation(startup, monkeypatch,
                                                                   timeout, marker):
    server, _, recognizer, calls, receipts = startup
    monkeypatch.setenv("HARNESS_EXEC_TIMEOUT", str(timeout))
    recognizer.CADAI_NATIVE_COUNTERSINKS = marker
    with pytest.raises(RuntimeError, match="owned countersink MCP patch"):
        server._make_session()
    assert calls == receipts == []
    assert not getattr(server, "_native_active", False)


@pytest.mark.parametrize("timeout", [0, 60])
def test_owned_runtime_is_used_with_the_requested_deadline(startup, monkeypatch, timeout):
    server, _, _, calls, receipts = startup
    monkeypatch.setenv("HARNESS_EXEC_TIMEOUT", str(timeout))
    assert server._make_session().kind == "synthetic owned session"
    assert len(calls) == 1 and calls[0]["exec_timeout"] == timeout
    assert calls[0]["no_sandbox"] is False
    assert receipts == ["session"] and server._native_active is True


def test_no_deadline_contract_is_still_required_independently(startup):
    server, session, _, calls, receipts = startup
    session.CADAI_NO_EXEC_DEADLINE = False
    with pytest.raises(RuntimeError, match="no-deadline MCP patch"):
        server._make_session()
    assert calls == receipts == []


def test_cached_finder_exposes_owned_limits_and_preserves_upstream_arguments(tmp_path, monkeypatch):
    monkeypatch.setattr(harness_v10, "ROOT", tmp_path)
    package = tmp_path / "vendor_v10" / "build123d_mcp"
    package.mkdir(parents=True)
    (package / "server.py").write_text("independent synthetic upstream registration")
    monkeypatch.setenv("HARNESS_TOOL_CACHE", str(tmp_path / "tools.json"))
    monkeypatch.delenv("HARNESS_TOOL_CACHE_SHA256", raising=False)
    server = harness_v10.Server.__new__(harness_v10.Server)
    schema = {"type": "object", "properties": {"object_name": {"type": "string"}}}
    server._bd_tools = lambda: {"find_countersinks": SimpleNamespace(
        description="old promise of complete feature recognition", parameters=schema)}
    tools = server._build_tools()
    tool = next(row for row in tools if row["name"] == "find_countersinks")
    assert tool["inputSchema"] == schema
    assert "old promise" not in tool["description"]
    for clause in ("V10-owned", "status, unknowns and error", "shared minor-rim",
                   "absence/count claim", "fastener intent", "completion bar"):
        assert clause in tool["description"]
    server._bd_tools = lambda: pytest.fail("a prepared cache must not import native CAD")
    assert server._build_tools() == tools
    assert server._cache_ready is True
