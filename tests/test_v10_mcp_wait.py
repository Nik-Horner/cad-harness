"""Request identity across observation intervals, with no processes or sleeps."""
import io
import json
import os
import queue
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))
from scripts.run_v10_api import MCPConnectionLost, MCPRequestUnresolved, StdioMCP


class Messages:
    def __init__(self, events):
        self.events = iter(events)
        self.waits = []

    def get(self, timeout=None):
        self.waits.append(timeout)
        event = next(self.events)
        if isinstance(event, Exception):
            raise event
        return event


def client(events):
    transport = StdioMCP.__new__(StdioMCP)
    transport._id, transport._inflight, transport._closed = 0, None, False
    transport._q = Messages(events)
    transport.p = SimpleNamespace(stdin=io.StringIO(), poll=lambda: None)
    return transport


def test_slow_call_waits_on_the_same_id_without_dispatching_again():
    transport = client([queue.Empty(), queue.Empty(),
                        {"id": 1, "result": {"banked": True}}])
    waits = []
    result = transport.request("tools/call", {"name": "execute", "arguments": {"code": "blend(part)"}},
                               wait_interval=10, on_wait=waits.append)
    assert result == {"banked": True}
    requests = [json.loads(line) for line in transport.p.stdin.getvalue().splitlines()]
    assert len(requests) == 1 and requests[0]["id"] == 1
    assert len(waits) == 2 and all(event["request_id"] == 1 and not event["replayed"] for event in waits)
    assert transport._inflight is None


def test_no_default_deadline_and_unrelated_response_cannot_satisfy_a_later_call():
    transport = client([{"id": 2, "result": "unrelated"}, {"id": 1, "result": "first"},
                        {"id": 2, "result": "second"}])
    assert transport.request("tools/call", {"name": "execute"}) == "first"
    assert transport.request("tools/call", {"name": "measure"}) == "second"
    assert transport._q.waits == [None, None, None]


def test_startup_observation_failure_cannot_dispatch_a_second_request():
    transport = client([queue.Empty()])
    with pytest.raises(MCPRequestUnresolved):
        transport.request("initialize", timeout=1)
    with pytest.raises(MCPRequestUnresolved, match="no new request"):
        transport.request("tools/call", {"name": "execute"})
    assert len(transport.p.stdin.getvalue().splitlines()) == 1


def test_eof_is_terminal_but_elapsed_observations_are_not():
    transport = client([queue.Empty(), None])
    waits = []
    with pytest.raises(MCPConnectionLost, match="harness exited"):
        transport.request("tools/call", wait_interval=5, on_wait=waits.append)
    assert len(waits) == 1 and transport._closed
    with pytest.raises(MCPConnectionLost):
        transport.request("tools/call")
    assert len(transport.p.stdin.getvalue().splitlines()) == 1


def test_cad_deadline_is_refused_before_dispatch():
    transport = client([])
    with pytest.raises(ValueError, match="do not accept"):
        transport.request("tools/call", timeout=120)
    assert transport.p.stdin.getvalue() == ""


def test_json_rpc_error_resolves_its_own_call_and_does_not_poison_the_next():
    transport = client([{"id": 1, "error": {"message": "unknown tool"}}, {"id": 2, "result": "ok"}])
    with pytest.raises(RuntimeError, match="unknown tool"):
        transport.request("tools/call", {"name": "wrong"})
    assert transport._inflight is None
    assert transport.request("tools/call", {"name": "measure"}) == "ok"


def test_wait_record_failure_keeps_operation_unresolved_without_replay():
    transport = client([queue.Empty()])

    def record(event):
        raise OSError("disk full")

    with pytest.raises(MCPRequestUnresolved, match="no replay"):
        transport.request("tools/call", wait_interval=1, on_wait=record)
    with pytest.raises(MCPRequestUnresolved):
        transport.request("tools/call")
    assert len(transport.p.stdin.getvalue().splitlines()) == 1


@pytest.mark.skipif(os.name == "nt", reason="POSIX process-group cleanup")
def test_cleanup_targets_the_known_group_even_after_its_leader_exits(monkeypatch):
    import scripts.run_v10_api as driver
    transport = client([])
    transport.p.pid, transport.p.poll, transport.p.kill = 12345, lambda: 0, lambda: None
    killed = []
    monkeypatch.setattr(driver.os, "killpg", lambda pid, sig: killed.append(pid))
    transport.close()
    assert killed == [12345]
    assert transport._closed
