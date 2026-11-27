"""Pinned validity dependency and native constructed STEP checks; no model draws."""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
from cadai.v10 import validity_gate
from scripts import run_manifest_v10


def installed_copy(tmp_path):
    import shutil
    (tmp_path / "infra").mkdir()
    shutil.copy2(ROOT / "infra/cadgenbench_validity_v10.json", tmp_path / "infra")
    shutil.copytree(ROOT / "vendor_v10/cadgenbench", tmp_path / "vendor_v10/cadgenbench")
    return tmp_path


def test_validator_identity_requires_every_locked_source(tmp_path):
    root = installed_copy(tmp_path)
    before = validity_gate.identity(root)
    assert before["source_revision"] == "8ae143221935ecece1d3d4b5141f3afa4e915988"
    path = root / "vendor_v10/cadgenbench/common/mesh.py"
    path.write_text(path.read_text() + "\n# changed after preflight\n")
    with pytest.raises(ValueError, match="checksum"):
        validity_gate.identity(root)


def test_missing_or_symlinked_validator_cannot_establish_identity(tmp_path):
    root = installed_copy(tmp_path)
    path = root / "vendor_v10/cadgenbench/common/mesh.py"
    path.unlink()
    with pytest.raises(ValueError, match="missing"):
        validity_gate.identity(root)
    path.symlink_to(ROOT / "vendor_v10/cadgenbench/common/mesh.py")
    with pytest.raises(ValueError, match="missing"):
        validity_gate.identity(root)


@pytest.mark.parametrize("change", ["outside_path", "private_dataset", "mutable_ref"])
def test_source_lock_cannot_expand_to_data_or_unpinned_source(tmp_path, change):
    root = installed_copy(tmp_path)
    path = root / "infra/cadgenbench_validity_v10.json"
    lock = json.loads(path.read_text())
    if change == "outside_path":
        lock["files"]["../outside.py"] = lock["files"].pop("__init__.py")
    elif change == "private_dataset":
        lock["files"]["sanity_check_submission.py"]["url"] = "https://huggingface.co/datasets/HuggingAI4Engineering/cadgenbench-data-gt/resolve/main/ground_truth.step"
    else:
        lock["source_revision"] = "main"
    path.write_text(json.dumps(lock))
    with pytest.raises(ValueError):
        validity_gate.read_lock(root)


def test_validator_environment_cannot_inherit_data_paths_or_weaken_ceilings(monkeypatch):
    monkeypatch.setenv("CADGENBENCH_DATA_GT_REPO", "private-dataset")
    monkeypatch.setenv("CADGENBENCH_MESH_TIMEOUT_S", "1")
    monkeypatch.setenv("CADGENBENCH_MAX_TRIANGLES", "999999999")
    environment = validity_gate.environment(ROOT)
    assert "CADGENBENCH_DATA_GT_REPO" not in environment
    assert environment["CADGENBENCH_MESH_TIMEOUT_S"] == "0"
    assert environment["CADGENBENCH_MAX_TRIANGLES"] == "1000000"
    assert environment["PYTHONPATH"] == str(ROOT / "vendor_v10")


def test_validator_sources_and_license_are_in_frozen_provenance(tmp_path, monkeypatch):
    root = installed_copy(tmp_path)
    monkeypatch.setattr(run_manifest_v10, "git", lambda *args: "")
    names = {p.relative_to(root).as_posix() for p in run_manifest_v10.source_paths(root)}
    assert "vendor_v10/cadgenbench/common/mesh.py" in names
    assert "vendor_v10/cadgenbench/LICENSE" in names
    assert "vendor_v10/cadgenbench/NOTICE.md" in names
    assert not any("__pycache__" in name for name in names)


def test_preflight_checks_runtime_without_data_or_deadline(monkeypatch):
    from types import SimpleNamespace
    seen = []
    def run(command, **kwargs):
        seen.append((command, kwargs))
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(validity_gate.subprocess, "run", run)
    validity_gate.preflight(ROOT)
    command, options = seen[0]
    assert "timeout" not in options
    assert options["env"]["CADGENBENCH_MESH_TIMEOUT_S"] == "0"
    assert "-c" in command and "analyze_step" in command[-1]


def test_native_public_gate_accepts_closed_solid_and_rejects_open_face(tmp_path):
    bd = pytest.importorskip("build123d")
    validity_gate.preflight(ROOT)
    solid = bd.Solid.make_box(20, 10, 8)
    hole = bd.Solid.make_cylinder(2, 12, bd.Plane(origin=(5, 5, -2)))
    good, bad = tmp_path / "constructed-solid.step", tmp_path / "constructed-open-face.step"
    bd.export_step(solid.cut(hole), good)
    bd.export_step(bd.Face.make_rect(20, 10), bad)
    original_bytes = good.read_bytes()
    assert validity_gate.check_step(good, ROOT) == (True, "")
    passed, reason = validity_gate.check_step(bad, ROOT)
    assert passed is False and "watertight=False" in reason
    assert good.read_bytes() == original_bytes


def test_public_validator_is_not_available_to_model_execute():
    from build123d_mcp.worker import InProcessSession
    session = InProcessSession(library_path=None, allow_all_imports=False,
                               extra_allowed_imports=set(), exec_timeout=0, no_sandbox=False)
    response = session.execute("from cadgenbench.common.validity import analyze_step")
    assert "not allowed" in response, response


@pytest.mark.parametrize("driver_name,provider", [("run_v10", None),
    ("run_v10_api", "openai"), ("run_v10_api", "anthropic")])
def test_unavailable_validator_stops_before_any_model_or_mcp_process(tmp_path, monkeypatch, driver_name, provider):
    from scripts import run_v10, run_v10_api
    driver = run_v10 if driver_name == "run_v10" else run_v10_api
    fixture = tmp_path / "inputs" / "constructed"
    fixture.mkdir(parents=True)
    (fixture / "input.step").write_bytes(b"constructed placeholder")
    (fixture / "description.yaml").write_text(
        "task_type: editing\ndescription: Add a bore to a constructed block.\ninput_files: [input.step]\n")
    monkeypatch.setattr(driver, "BENCH", fixture.parent)
    def unavailable(*args, **kwargs):
        raise ValueError("locked validator missing")
    def forbidden(*args, **kwargs):
        raise AssertionError("No process may launch before validity preflight passes")
    monkeypatch.setattr(validity_gate, "preflight", unavailable)
    monkeypatch.setattr(driver.subprocess, "Popen", forbidden)
    argv = [driver_name + ".py", "--fixture", "constructed", "--out", str(tmp_path / "run")]
    if provider:
        argv += ["--provider", provider]
    monkeypatch.setattr(sys, "argv", argv)
    with pytest.raises(SystemExit) as error:
        driver.main()
    assert "validity preflight failed before" in str(error.value)
    assert "locked validator missing" in str(error.value)
