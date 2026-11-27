"""Source blockers cannot be cleared by a positive geometry check alone.

These command controls use real source publication/history and a constructed
current-report fixture. They do not assert native geometry or benchmark quality.
"""
from copy import deepcopy
import hashlib
import json

import pytest

from cadai.v11.server import Server


def authored_server(tmp_path, monkeypatch):
    server = Server.__new__(Server)
    server.work = tmp_path
    drawing = tmp_path / "authored-source.png"
    drawing.write_bytes(b"own unit source")
    server.drawings, server.png = [str(drawing)], str(drawing)
    server.input_step, server.mode, server.hobby = None, "gen", False
    server.out = str(tmp_path / "output.step")
    output = tmp_path / "output.step"
    output.write_bytes(b"preserved own unit checkpoint")
    server._build_n = server._banked_revision = 1
    server._banked_sha256 = hashlib.sha256(output.read_bytes()).hexdigest()
    (tmp_path / "bank-receipt.json").write_text(json.dumps({
        "output_path": server.out, "sha256": server._banked_sha256}))
    server._requirement_epoch = server._verification_session_epoch = 1
    server._read_sheets, server._needs_recovery = {1}, False
    server._progress_inputs = server._dimension_inputs = None
    server.features = server.sections = server._baseline_frame = None
    server.dims = []
    report = {"status": "sampled_consistent", "features": [{
        "id": "edge", "quantity": 1, "status": "sampled_consistent",
        "members": [{"id": "first", "status": "sampled_consistent"}]}]}
    monkeypatch.setattr(server, "_requirement_check_reports", lambda: {"feature_report": deepcopy(report)})
    blocked = {"id": "edge-source", "source": {"sheet": 1, "view": "front"},
        "requirement": "Interpret which edge the source callout identifies", "status": "blocked",
        "evidence": "The callout edge is ambiguous in the front view", "checks": [{"kind": "feature", "id": "edge"}]}
    assert server._record_requirements([blocked])["status"] == "unresolved"
    assert server._workflow_status()["phase"] == "diagnose"
    return server, blocked


def reconcile(server, route):
    if route == "standalone":
        return server.call("reconcile_requirements", {"ids": ["edge-source"]})
    return server.call("publish_verification", {"plan": {"reconcile": ["edge-source"]}})


@pytest.mark.parametrize("route", ["standalone", "batch"])
def test_consistent_geometry_cannot_reconcile_a_blocked_source_reading(tmp_path, monkeypatch, route):
    server, _ = authored_server(tmp_path, monkeypatch)
    before = {path.name: path.read_bytes() for path in tmp_path.iterdir() if path.is_file()}
    inventory = deepcopy(server._requirement_inventory())
    assert server._verification_snapshot()["checks_by_requirement"]["edge-source"]["status"] == "consistent"
    result = reconcile(server, route)
    assert result["error"]
    detail = result if route == "standalone" else result["stage_evidence"]["reconcile"]
    assert "Blocked source readings" in detail["error"] and detail["updated"] == []
    assert server._requirement_inventory() == inventory
    assert server._completion_status()["status"] == "unresolved"
    assert {path.name: path.read_bytes() for path in tmp_path.iterdir() if path.is_file()} == before


@pytest.mark.parametrize("route", ["standalone", "batch"])
def test_explicit_source_correction_is_published_unresolved_then_reconciled(tmp_path, monkeypatch, route):
    server, original = authored_server(tmp_path, monkeypatch)
    source_before = (tmp_path / "authored-source.png").read_bytes()
    output_before = (tmp_path / "output.step").read_bytes()
    resolution = {**original, "source": {"sheet": 1, "view": "front section"},
        "requirement": "The source callout identifies the straight edge in the front section",
        "status": "pending", "evidence": "Front section locates the previously ambiguous edge",
        "correction": "Resolve the identified front-view ambiguity using its front section; preserve the located edge check"}
    if route == "standalone":
        published = server.call("record_requirements", {"entries": [resolution]})
        assert published["status"] == "unresolved"
        assert server._requirement_inventory()["edge-source"]["status"] == "pending"
        assert server._workflow_status()["phase"] == "reconcile"
        result = reconcile(server, route)
        assert result["status"] == "reported_checked"
    else:
        result = server.call("publish_verification", {"plan": {
            "requirements": {"entries": [resolution]}, "reconcile": ["edge-source"]}})
        assert result["completed_stages"] == ["requirements", "reconcile"]
        assert result["stage_evidence"]["requirements"]["status"] == "unresolved"
        assert result["stage_evidence"]["reconcile"]["status"] == "reported_checked"
    recorded = server._requirement_inventory()["edge-source"]
    assert recorded["status"] == "checked" and recorded["source"] == resolution["source"]
    assert recorded["checks"] == original["checks"]
    assert recorded["history"][-1]["status"] == "blocked"
    assert recorded["history"][-1]["source"] == original["source"]
    assert recorded["history"][-1]["correction"] == resolution["correction"]
    assert (tmp_path / "authored-source.png").read_bytes() == source_before
    assert (tmp_path / "output.step").read_bytes() == output_before


def test_corrected_source_cannot_skip_unresolved_publication_and_mark_itself_checked(tmp_path, monkeypatch):
    server, original = authored_server(tmp_path, monkeypatch)
    before = deepcopy(server._requirement_inventory())
    result = server.call("record_requirements", {"entries": [{**original,
        "source": {"sheet": 1, "view": "front section"}, "status": "checked",
        "correction": "Locate the callout in the front section"}]})
    assert "unresolved first" in result["error"]
    assert server._requirement_inventory() == before


def publish_requirement(server, entry, route):
    if route == "standalone":
        return server.call("record_requirements", {"entries": [entry]})
    return server.call("publish_verification", {"plan": {"requirements": {"entries": [entry]}}})


@pytest.mark.parametrize("route", ["standalone", "batch"])
def test_same_source_blocker_cannot_publish_itself_directly_checked(tmp_path, monkeypatch, route):
    server, original = authored_server(tmp_path, monkeypatch)
    inventory = deepcopy(server._requirement_inventory())
    files = {path.name: path.read_bytes() for path in tmp_path.iterdir() if path.is_file()}
    result = publish_requirement(server, {**original, "status": "checked",
        "correction": "The authored source resolves the edge identity",
        "evidence": "The source edge is now located and the constructed current report is positive"}, route)
    detail = result if route == "standalone" else result["stage_evidence"]["requirements"]
    assert "blocked source resolution unresolved first" in detail["error"]
    assert server._requirement_inventory() == inventory
    assert {path.name: path.read_bytes() for path in tmp_path.iterdir() if path.is_file()} == files


@pytest.mark.parametrize("route", ["standalone", "batch"])
@pytest.mark.parametrize("status", ["pending", "built"])
@pytest.mark.parametrize("missing", ["correction", "evidence"])
def test_same_source_blocker_cannot_be_cleared_without_a_resolution_explanation_and_evidence(
        tmp_path, monkeypatch, route, status, missing):
    server, original = authored_server(tmp_path, monkeypatch)
    inventory = deepcopy(server._requirement_inventory())
    resolution = {**original, "status": status, "correction": "The source identifies the located straight edge",
                  "evidence": "The named source ambiguity was resolved from its front view"}
    resolution[missing] = " "
    result = publish_requirement(server, resolution, route)
    detail = result if route == "standalone" else result["stage_evidence"]["requirements"]
    assert "explicit sourced resolution explanation" in detail["error"]
    assert server._requirement_inventory() == inventory
    assert server._workflow_status()["phase"] == "diagnose"


@pytest.mark.parametrize("route", ["standalone", "batch"])
@pytest.mark.parametrize("status", ["pending", "built"])
def test_same_source_resolution_preserves_blocked_history_and_requires_explicit_reconciliation(
        tmp_path, monkeypatch, route, status):
    server, original = authored_server(tmp_path, monkeypatch)
    resolution = {**original, "status": status,
        "correction": "The authored front-view leader identifies the stable located edge check",
        "evidence": "Front-view leader interpretation resolves the previously named source ambiguity"}
    result = publish_requirement(server, resolution, route)
    detail = result if route == "standalone" else result["stage_evidence"]["requirements"]
    assert detail["status"] == "unresolved"
    unresolved = server._requirement_inventory()["edge-source"]
    assert unresolved["status"] == status
    assert unresolved["source"] == original["source"]
    assert unresolved["requirement"] == original["requirement"]
    assert unresolved["checks"] == original["checks"]
    history = unresolved["history"][-1]
    assert history["status"] == "blocked" and history["evidence"] == original["evidence"]
    assert history["source"] == original["source"] and history["checks"] == original["checks"]
    assert history["correction"] == resolution["correction"]
    assert server._workflow_status()["phase"] == "reconcile"
    reconciled = reconcile(server, route)
    detail = reconciled if route == "standalone" else reconciled["stage_evidence"]["reconcile"]
    assert detail["status"] == "reported_checked"
    checked = server._requirement_inventory()["edge-source"]
    assert checked["status"] == "checked" and checked["history"] == unresolved["history"]
