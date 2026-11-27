"""Official-input binding controls using authored bytes and a pure installer seam."""
import hashlib
import json
import runpy
import sys
from pathlib import Path

import pytest

from native_runtime_evidence import synthetic_expected
from scripts import fixture_inputs_v10 as reader, run_manifest_v10 as manifest, run_v10, run_v10_api
from test_v10_driver_paths import LaunchBoundary, argv, main, setup


ROOT = Path(__file__).resolve().parents[1]
INSTALLER = '''import hashlib
import json
from pathlib import Path

class InputLock:
    def __init__(self, raw):
        self.raw = raw
        self.sha256 = hashlib.sha256(raw).hexdigest()
        self.manifest = json.loads(raw)

def read_lock(root):
    return InputLock((Path(root) / "infra/cadgenbench_inputs_v10.json").read_bytes())

def identity(destination, lock=None, fixtures=None, root=None):
    lock = lock or read_lock(root)
    data = lock.manifest
    selected = data["fixtures"] if fixtures is None else fixtures
    if not set(selected) <= set(data["fixtures"]):
        raise ValueError("outside authored lock")
    files = {}
    for name, expected in data["files"].items():
        if name.split("/", 1)[0] in selected:
            actual = hashlib.sha256((Path(destination) / name).read_bytes()).hexdigest()
            if actual != expected:
                raise ValueError("official input bytes changed")
            files[name] = actual
    return {"schema_version": 1, "repository": data["repository"], "revision": data["revision"],
            "lock_sha256": lock.sha256, "fixtures": [fx for fx in data["fixtures"] if fx in selected],
            "files": files}
'''


def install_seam(source, bench, fixtures):
    installer = source / "scripts/install_inputs_v10.py"
    installer.parent.mkdir(parents=True, exist_ok=True)
    installer.write_text(INSTALLER)
    lock = source / "infra/cadgenbench_inputs_v10.json"
    lock.parent.mkdir(parents=True, exist_ok=True)
    data = {"repository": "constructed-input-source", "revision": "1" * 40,
            "fixtures": fixtures,
            "files": {path.relative_to(bench).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
                      for fx in fixtures for path in sorted((bench / fx).iterdir()) if path.is_file()}}
    lock.write_text(json.dumps(data))
    return runpy.run_path(str(installer))["identity"](bench, root=source)


def test_unbound_authored_fixture_never_loads_an_official_lock(monkeypatch, tmp_path):
    monkeypatch.setattr(runpy, "run_path", lambda *args: pytest.fail("unbound fixture loaded a lock"))
    assert reader.check_official_inputs(tmp_path, "own-authored-fixture", tmp_path, None) is None


@pytest.mark.parametrize("expected", ["", "ABC" * 22, "A" * 64, "a" * 63, " a" * 32, 12])
def test_malformed_explicit_binding_is_refused_before_loading_any_source(tmp_path, expected, monkeypatch):
    monkeypatch.setattr(runpy, "run_path", lambda *args: pytest.fail("malformed binding loaded source"))
    with pytest.raises(ValueError, match="lowercase SHA-256"):
        reader.check_official_inputs(tmp_path, "101", tmp_path, expected)


def test_receipt_subset_preserves_canonical_order_and_separates_fixture_bytes():
    receipt = {"schema_version": 1, "repository": "own", "revision": "1" * 40,
               "lock_sha256": "a" * 64, "fixtures": ["101", "102"],
               "files": {"101/description.yaml": "b" * 64, "101/drawing.png": "c" * 64,
                         "102/description.yaml": "d" * 64, "102/input.step": "e" * 64}}
    first = manifest.official_input_subset(receipt, ["101"])
    assert first["fixtures"] == ["101"]
    assert set(first["files"]) == {"101/description.yaml", "101/drawing.png"}
    assert manifest.official_input_subset(receipt, ["102", "101"]) == receipt
    assert manifest.fingerprint(first) != manifest.fingerprint(manifest.official_input_subset(receipt, ["102"]))
    for invalid in ([], ["103"], ["101", "101"]):
        with pytest.raises(ValueError):
            manifest.official_input_subset(receipt, invalid)


@pytest.mark.parametrize("field,value", [("schema_version", True), ("lock_sha256", None),
                                         ("lock_sha256", "A" * 64), ("revision", "not-a-pin"),
                                         ("fixtures", ["101", "101"]), ("files", {"101/input.png": None})])
def test_malformed_saved_receipt_cannot_become_a_driver_binding(field, value):
    receipt = {"schema_version": 1, "repository": "own", "revision": "1" * 40,
               "lock_sha256": "a" * 64, "fixtures": ["101"], "files": {}}
    receipt[field] = value
    with pytest.raises(ValueError, match="official input receipt"):
        manifest.official_input_subset(receipt, ["101"])


@pytest.mark.parametrize("driver", ["cli", "openai", "anthropic"])
def test_changed_official_input_stops_before_any_driver_or_model_launch(setup, tmp_path, monkeypatch, driver):
    source, default, _, _, _, preflight, launches = setup
    receipt = install_seam(source, default, ["constructed"])
    monkeypatch.setenv("V10_OFFICIAL_INPUT_IDENTITY", manifest.fingerprint(receipt))
    (default / "constructed/input.step").write_bytes(b"foreign replacement bytes")
    work = tmp_path / "run"
    monkeypatch.setattr(sys, "argv", argv(driver, work))
    with pytest.raises(SystemExit, match="official input bytes changed"):
        main(driver)
    assert launches == preflight == []
    assert not work.exists()


@pytest.mark.parametrize("driver", ["cli", "openai", "anthropic"])
def test_matching_board_binding_is_recorded_without_changing_declared_paths(setup, tmp_path, monkeypatch, driver):
    source, default, _, _, _, _, launches = setup
    receipt = install_seam(source, default, ["constructed"])
    expected = manifest.fingerprint(receipt)
    monkeypatch.setenv("V10_OFFICIAL_INPUT_IDENTITY", expected)
    work = tmp_path / "run"
    monkeypatch.setattr(sys, "argv", argv(driver, work))
    with pytest.raises(LaunchBoundary):
        main(driver)
    assert len(launches) == 1
    flags = json.loads((work / "mcp.json").read_text())["mcpServers"]["cad"]["env"]
    assert flags["V10_OFFICIAL_INPUT_IDENTITY"] == expected
    assert flags["HARNESS_INPUT_STEP"] == str(default / "constructed/input.step")


def test_cli_rechecks_drift_during_preparation_before_starting_model(setup, tmp_path, monkeypatch):
    source, default, _, _, _, _, launches = setup
    receipt = install_seam(source, default, ["constructed"])
    monkeypatch.setenv("V10_OFFICIAL_INPUT_IDENTITY", manifest.fingerprint(receipt))
    monkeypatch.setattr("cadai.v10.validity_gate.preflight", lambda *args:
                        (default / "constructed/input.step").write_bytes(b"changed during preparation"))
    monkeypatch.setattr(sys, "argv", argv("cli", tmp_path / "run"))
    with pytest.raises(SystemExit, match="official input identity failed before CLI launch"):
        run_v10.main()
    assert launches == []


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
def test_api_rechecks_drift_after_mcp_setup_before_model_request(tmp_path, monkeypatch, provider):
    from test_v10_api_protocol import driver_run, response

    run = driver_run(tmp_path, monkeypatch, provider, [response(provider)], passed=True)
    inputs = tmp_path / "inputs"
    source = tmp_path / "own-lock-source"
    receipt = install_seam(source, inputs, ["constructed"])
    original_runpy = runpy.run_path
    installer = original_runpy(str(source / "scripts/install_inputs_v10.py"))
    identity = installer["identity"]
    installer["identity"] = lambda destination, **kwargs: identity(
        destination, **{**kwargs, "root": source})
    monkeypatch.setattr(runpy, "run_path", lambda *args, **kwargs: installer)
    monkeypatch.setenv("V10_OFFICIAL_INPUT_IDENTITY", manifest.fingerprint(receipt))
    transport = run_v10_api.StdioMCP

    class ChangedAfterSetup(transport):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            (inputs / "constructed/input.step").write_bytes(b"changed after MCP setup")

    monkeypatch.setattr(run_v10_api, "StdioMCP", ChangedAfterSetup)
    with pytest.raises(SystemExit, match="official input identity failed before API launch"):
        run_v10_api.main()
    assert run.requests == [] and run.tools == []
    assert len(run.connections) == 1 and run.connections[0].closed


@pytest.fixture
def prepared_source(tmp_path, monkeypatch):
    source, bench = tmp_path, tmp_path / "data/bench/cadgenbench"
    fixture = bench / "101"
    fixture.mkdir(parents=True)
    (fixture / "drawing.png").write_bytes(b"own constructed drawing bytes")
    (fixture / "description.yaml").write_text("task_type: generation\ninput_files: [drawing.png]\n")
    receipt = install_seam(source, bench, ["101"])
    parser = source / "scripts/fixture_inputs_v10.py"
    parser.write_bytes((ROOT / "scripts/fixture_inputs_v10.py").read_bytes())
    vendor = source / "vendor_v10/build123d_mcp/session.py"
    vendor.parent.mkdir(parents=True)
    vendor.write_text("# pure source inventory placeholder\n")
    names = ["scripts/fixture_inputs_v10.py", "scripts/install_inputs_v10.py",
             "infra/cadgenbench_inputs_v10.json", "vendor_v10/build123d_mcp/session.py"]
    monkeypatch.setattr(manifest, "source_paths", lambda root: [source / name for name in names])
    monkeypatch.setattr(manifest, "source_diff", lambda *args: "")
    monkeypatch.setattr(manifest, "git", lambda *args: "synthetic source")
    monkeypatch.setattr(manifest, "dependency_hashes", lambda: [])
    monkeypatch.setattr(manifest, "installed_inventory", lambda: synthetic_expected(tmp_path))
    config = {"tag": "own", "runner": "run_v10_api.py", "provider": "openai",
              "source_execution": "snapshot", "fixtures": ["101"],
              "official_input_source": {key: receipt[key] for key in ("repository", "revision")}}
    return source, bench, config, receipt


def test_official_provenance_and_archive_keep_the_same_input_source(prepared_source):
    source, bench, config, receipt = prepared_source
    provenance = manifest.capture_provenance(source, bench, config, {})
    assert provenance["official_inputs"] == receipt
    assert provenance["source_files"]["infra/cadgenbench_inputs_v10.json"] == receipt["lock_sha256"]
    board = source / "results/boards/own"
    board.mkdir(parents=True)
    manifest.snapshot_source(source, board, provenance)
    (source / "scripts/install_inputs_v10.py").write_text("raise AssertionError('live installer used')\n")
    (source / "infra/cadgenbench_inputs_v10.json").write_text("live pin changed\n")
    archived = manifest.capture_provenance(source, bench, config, {}, source_provenance=provenance)
    assert archived == provenance
    assert manifest.official_input_identity(source, bench, config, ["101"], archived=True) == receipt
    (bench / "101/drawing.png").write_bytes(b"changed during board")
    with pytest.raises(ValueError, match="official input bytes changed"):
        manifest.capture_provenance(source, bench, config, {}, source_provenance=provenance)


@pytest.mark.parametrize("mode", ["generation", "editing"])
def test_unused_legacy_sidecar_does_not_change_official_input_identity(prepared_source, mode):
    source, bench, config, receipt = prepared_source
    if mode == "editing":
        (bench / "101/drawing.png").unlink()
        (bench / "101/input.step").write_bytes(b"own edit input placeholder")
        (bench / "101/description.yaml").write_text(
            "task_type: editing\ndescription: Own edit instruction.\ninput_files: [input.step]\n")
        receipt = install_seam(source, bench, ["101"])
    (bench / "101/edit_description.txt").write_text("unused legacy notes")
    provenance = manifest.capture_provenance(source, bench, config, {})
    assert provenance["official_inputs"] == receipt
    assert set(provenance["inputs"]["101"]) == {"description.yaml", "drawing.png" if mode == "generation" else "input.step"}
    historical = manifest.capture_provenance(source, bench, {**config, "official_input_source": None}, {})
    assert "edit_description.txt" in historical["inputs"]["101"]


def test_unlocked_legacy_edit_instruction_cannot_enter_official_provenance(prepared_source):
    source, bench, config, _ = prepared_source
    (bench / "101/drawing.png").unlink()
    (bench / "101/input.step").write_bytes(b"own edit input placeholder")
    (bench / "101/description.yaml").write_text("task_type: editing\ninput_files: [input.step]\n")
    install_seam(source, bench, ["101"])
    (bench / "101/edit_description.txt").write_text("unlocked fallback edit text")
    with pytest.raises(ValueError, match="declared model inputs differ"):
        manifest.capture_provenance(source, bench, config, {})


def test_config_pin_cannot_relabel_a_verified_input_source(prepared_source):
    source, bench, config, _ = prepared_source
    config["official_input_source"]["revision"] = "2" * 40
    with pytest.raises(ValueError, match="differs from its locked pin"):
        manifest.capture_provenance(source, bench, config, {})


@pytest.mark.parametrize("missing", ["pin", "receipt", "source_lock", "changed_lock_binding"])
def test_packaging_refuses_missing_or_rebound_official_source(tmp_path, missing):
    pin = {"repository": "own", "revision": "1" * 40}
    receipt = {"schema_version": 1, **pin, "lock_sha256": "a" * 64,
               "fixtures": list(manifest.OFFICIAL_FIXTURES), "files": {}}
    provenance = {"config": {"tag": "own", "official_input_source": pin}, "official_inputs": receipt,
                  "source_files": {"infra/cadgenbench_inputs_v10.json": "a" * 64}}
    if missing == "pin":
        provenance["config"].pop("official_input_source")
    elif missing == "receipt":
        provenance.pop("official_inputs")
    elif missing == "source_lock":
        provenance["source_files"].clear()
    else:
        receipt["lock_sha256"] = "b" * 64
    board = tmp_path / "results/boards/own"
    state = {"status": "complete", "provenance": provenance,
             "provenance_sha256": manifest.fingerprint(provenance)}
    with pytest.raises(ValueError, match="bound official input source"):
        manifest.verify_full_board(tmp_path, board, state, {})
