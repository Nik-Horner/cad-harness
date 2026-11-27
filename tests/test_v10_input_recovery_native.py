"""Real shape loading and checkpoint recovery using constructed STEP files."""
import hashlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
bd = pytest.importorskip("build123d")
import harness_v10


@pytest.fixture
def server(monkeypatch, tmp_path):
    source = tmp_path / "input.step"
    output = tmp_path / "output.step"
    block = bd.Solid.make_box(20, 10, 8)
    drill = bd.Solid.make_cylinder(2, 12, bd.Plane(origin=(5, 5, -2)))
    bd.export_step(block, source)
    bd.export_step(block.cut(drill), output)
    (tmp_path / "bank-receipt.json").write_text(json.dumps({
        "output_path": str(output),
        "sha256": hashlib.sha256(output.read_bytes()).hexdigest()}))
    for key, value in {
        "HARNESS_WORK": str(tmp_path), "HARNESS_OUT": str(output),
        "HARNESS_MODE": "edit", "HARNESS_INPUT_STEP": str(source),
        "HARNESS_DRAWINGS": "[]", "HARNESS_EXEC_TIMEOUT": "0",
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("HARNESS_DIMS", raising=False)
    return harness_v10.Server()


def test_native_loader_clones_geometry_and_preserves_edits_on_repeated_load(server):
    result = server._call_ours("load_input", {})
    assert "error" not in result, result
    session = server.bd._resolve_session()._session
    original, part = session.namespace["original"], session.namespace["part"]
    baseline = server._original_baseline
    assert original.is_valid and part.is_valid and baseline.is_valid
    assert original.volume == pytest.approx(1600)
    assert not part.wrapped.IsSame(original.wrapped)
    assert not baseline.wrapped.IsSame(original.wrapped)
    assert not baseline.wrapped.IsSame(part.wrapped)
    part.location = bd.Location((100, 0, 0))
    assert part.bounding_box().min.X == pytest.approx(100)
    assert original.bounding_box().min.X == pytest.approx(0)
    assert baseline.bounding_box().min.X == pytest.approx(0)
    assert server._call_ours("load_input", {})["loaded"] == "original"
    assert session.namespace["part"] is part
    assert server._original_baseline is baseline


def test_native_edit_recovery_initializes_private_baseline_and_restores_checkpoint(server):
    server._needs_recovery = True
    result = server._call_ours("recover_candidate", {})
    assert "error" not in result, result
    session = server.bd._resolve_session()._session
    candidate = session.namespace["part"]
    assert session.current_shape is candidate
    assert candidate.is_valid and len(candidate.solids()) == 1
    assert candidate.volume < server._original_baseline.volume
    assert server._original_baseline.volume == pytest.approx(1600)
    assert server._input_loaded and not server._needs_recovery
    assert not server._original_baseline.wrapped.IsSame(candidate.wrapped)
    server.reset_session()
    assert server._original_baseline is None and server._needs_recovery
    result = server._call_ours("recover_candidate", {})
    assert "error" not in result, result
    assert server._original_baseline.volume == pytest.approx(1600)
    assert server.bd._resolve_session()._session.current_shape.volume == pytest.approx(candidate.volume)


def test_recovery_replaces_registered_active_aliases_and_discards_failure_memory(server):
    from build123d_mcp.tools.export import _resolve_shape
    first = server._call_ours("recover_candidate", {})
    assert "error" not in first, first
    session = server.bd._resolve_session()._session
    wrong = bd.Solid.make_box(2, 2, 2)
    session.objects.update(part=wrong, result=wrong, old_child=wrong)
    session.namespace.update(part=wrong, result=wrong)
    session.object_groups["result"] = ("old_child",)
    session.current_shape, session.source_provenance = wrong, {"sha256": "old-script"}
    server._defeature_failures = {"old-trial": {"status": "requested_faces_survived"}}
    second = server._call_ours("recover_candidate", {})
    assert "error" not in second, second
    candidate = session.current_shape
    for name in ("part", "result", "recovered"):
        assert session.objects[name] is session.namespace[name] is candidate
        assert _resolve_shape(session, name).volume == pytest.approx(candidate.volume)
    assert candidate.volume > 8 and session.source_provenance is None
    assert "old_child" not in session.objects and "result" not in session.object_groups
    assert not server._defeature_failures
    assert session.namespace["original"].volume == pytest.approx(1600)


def test_loader_api_failure_is_terminal_and_successful_initialization_clears_it(server, monkeypatch):
    from cadai.v10.infrastructure_failure import reason
    checkpoint = Path(server.out).read_bytes()
    with monkeypatch.context() as context:
        def failed_clone(shape):
            raise AttributeError("shape cloning API unavailable")
        context.setattr(harness_v10, "deepcopy", failed_clone)
        result = server._call_ours("load_input", {})
        assert result["terminal_infrastructure_failure"] is True
        assert "AttributeError" in reason(server.work)
        assert server._original_baseline is None
        assert not getattr(server, "_input_loaded", False)
        assert Path(server.out).read_bytes() == checkpoint
    assert "error" not in server._call_ours("load_input", {})
    assert reason(server.work) is None


def test_private_input_inspection_ignores_rebound_original_and_active_candidate(server):
    assert "error" not in server._call_ours("load_input", {})
    before = server._call_ours("inspect_geometry", {"source": "input"})
    assert before["summary"]["volume_mm3"] == pytest.approx(1600)
    session = server.bd._resolve_session()._session
    replacement = bd.Box(2, 2, 2)
    session.namespace.update(original=replacement, part=replacement)
    session.objects["original"] = replacement
    session.current_shape = replacement
    after = server._call_ours("inspect_geometry", {"source": "input", "kind": "faces",
                                                    "include_adjacency": True})
    assert after["summary"]["volume_mm3"] == pytest.approx(1600)
    assert after["native_content_sha256"] == before["native_content_sha256"]
    assert after["inspection_source"] == "input" and after["object_name"] == "<private declared input>"
    assert after["source_inputs"] == server._baseline_inputs
    assert after["adjacency"]["complete"] is True
    live = server._call_ours("inspect_geometry", {"object_name": "original"})
    assert live["summary"]["volume_mm3"] == pytest.approx(8)


@pytest.mark.parametrize("failure", ["not_loaded", "mixed_source", "changed_step", "changed_instruction", "reset"])
def test_private_input_inspection_refuses_missing_or_changed_authority(server, monkeypatch, failure):
    monkeypatch.setenv("HARNESS_INSTRUCTION_SHA256", "a" * 64)
    args = {"source": "input"}
    if failure != "not_loaded":
        assert "error" not in server._call_ours("load_input", {})
    if failure == "mixed_source":
        args["object_name"] = "original"
    elif failure == "changed_step":
        with Path(server.input_step).open("ab") as stream:
            stream.write(b"\n")
    elif failure == "changed_instruction":
        monkeypatch.setenv("HARNESS_INSTRUCTION_SHA256", "b" * 64)
    elif failure == "reset":
        server.reset_session()
        assert server._baseline_inputs is None
    assert "error" in server._call_ours("inspect_geometry", args)


def test_declared_input_mutation_during_loading_is_terminal(server, monkeypatch):
    from cadai.v10.infrastructure_failure import reason
    native = server.bd.import_cad_file
    checkpoint = Path(server.out).read_bytes()

    def changed(*args, **kwargs):
        result = native(*args, **kwargs)
        with Path(server.input_step).open("ab") as stream:
            stream.write(b"\n")
        return result

    monkeypatch.setattr(server.bd, "import_cad_file", changed)
    result = server._call_ours("load_input", {})
    assert result["terminal_infrastructure_failure"] is True
    assert "changed while loading" in reason(server.work)
    assert server._original_baseline is server._baseline_inputs is None
    assert not getattr(server, "_input_loaded", False)
    assert Path(server.out).read_bytes() == checkpoint


def test_native_loader_allocation_failure_propagates_to_worker_containment(server, monkeypatch):
    def exhausted(shape):
        raise MemoryError("native allocation refused")

    checkpoint = Path(server.out).read_bytes()
    monkeypatch.setattr(harness_v10, "deepcopy", exhausted)
    with pytest.raises(MemoryError):
        server._call_ours("load_input", {})
    assert server._original_baseline is server._baseline_inputs is None
    assert Path(server.out).read_bytes() == checkpoint
