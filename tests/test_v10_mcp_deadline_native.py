"""Actual session alarm behavior for the future run, with no waits or model calls."""
import json
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "vendor_v10"))
native = pytest.importorskip("build123d_mcp.session")


def alarms(monkeypatch):
    scheduled, handlers = [], []
    monkeypatch.setattr(native.signal, "SIGALRM", 14, raising=False)
    monkeypatch.setattr(native.signal, "alarm", lambda delay: scheduled.append(delay), raising=False)
    monkeypatch.setattr(native.signal, "signal", lambda *args: handlers.append(args), raising=False)
    return scheduled, handlers


def test_zero_limit_runs_once_without_arming_or_replacing_an_alarm(monkeypatch):
    assert getattr(native, "CADAI_NO_EXEC_DEADLINE", False), "Bootstrap the patched v10 runtime first"
    scheduled, handlers = alarms(monkeypatch)
    session = native.Session(exec_timeout=0)
    result = session.execute("checkpoint = 7")
    assert not result.startswith("Error:"), result
    assert session.namespace["checkpoint"] == 7
    assert session.execute_history == ["checkpoint = 7"]
    assert scheduled == handlers == []


def test_positive_opt_in_limit_keeps_alarm_and_cleanup(monkeypatch):
    assert getattr(native, "CADAI_NO_EXEC_DEADLINE", False), "Bootstrap the patched v10 runtime first"
    scheduled, handlers = alarms(monkeypatch)
    session = native.Session(exec_timeout=120)
    result = session.execute("checkpoint = 7")
    assert not result.startswith("Error:"), result
    assert scheduled[0] == 118 and all(delay == 0 for delay in scheduled[1:])
    assert len(handlers) == 2


def test_zero_execution_limit_keeps_read_only_child_budget_positive_after_long_work(monkeypatch):
    assert getattr(native, "CADAI_NO_EXEC_DEADLINE", False), "Bootstrap the patched v10 runtime first"
    from build123d_mcp.tools import _bounded
    budgets = []

    def bounded(session, operation, shapes, params, in_process, *, budget=None):
        budgets.append(budget)
        return json.dumps({"volume": 1, "area": 6, "topology": {"faces": 6}})

    monkeypatch.setattr(_bounded, "run_bounded_shape_op", bounded)
    session = native.Session(exec_timeout=0)
    session._execute_started = time.monotonic() - 10000
    result = session.namespace["measure"](object())
    assert result["volume"] == 1
    assert len(budgets) == 1 and budgets[0] > 0
