"""Persist the whole recorded inventory across corrections and partial updates."""
import copy
import json
import sys
from pathlib import Path

import pytest

from cadai.v10.feature_inventory import reconcile
from cadai.v10.feature_witness import validate_ledger

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import harness_v10  # noqa: E402


def family(identity="side-bores", x=0, diameter=2):
    return {"id": identity, "source": {"sheet": 1, "view": "side", "callout": "bore family"},
            "datum": "part", "kind": "plain_bore", "quantity": 1,
            "members": [{"id": "first", "entry": [x, 0, 0], "axis": [0, 0, 1],
                         "diameter": diameter, "opening": "through", "depth": 10,
                         "witnesses": [{"point": [x + 2, 0, 5], "expected": "material"}]}]}


def ledger(*features, protected=()):
    return {"schema_version": 1, "frame": "part", "features": list(features),
            "protected_points": list(protected)}


def correction():
    return {"reason": "Re-read the leader in the detail view and corrected the interpretation",
            "source": {"sheet": 1, "view": "detail", "callout": "corrected bore callout"}}


def test_partial_update_keeps_omitted_families_and_protected_points():
    point = {"id": "floor", "datum": "part", "point": [1, 2, 3], "expected": "material"}
    previous = ledger(family(), protected=[point])
    original = copy.deepcopy(previous)
    merged, changes = reconcile(previous, ledger(family("mounting", x=10)))
    assert [f["id"] for f in merged["features"]] == ["side-bores", "mounting"]
    assert merged["protected_points"] == validate_ledger(previous)["protected_points"]
    assert changes["added"] == ["feature:mounting"]
    assert previous == original
    repeated, changes = reconcile(merged, ledger(family("mounting", x=10)))
    assert repeated == merged and changes["changed"] is False


@pytest.mark.parametrize("field,value", [("diameter", 3), ("depth", 8), ("entry", [1, 0, 0])])
def test_changed_member_readings_require_an_explicit_sourced_correction(field, value):
    previous = ledger(family())
    updated = copy.deepcopy(previous)
    updated["features"][0]["members"][0][field] = value
    with pytest.raises(ValueError, match="drawing-sourced correction"):
        reconcile(previous, updated)
    merged, changes = reconcile(previous, updated, correction=correction())
    assert merged["features"][0]["members"][0][field] == value
    assert changes["updated"] == ["feature:side-bores"]


def test_reducing_a_family_quantity_cannot_silently_drop_a_member():
    previous = ledger(family())
    second = copy.deepcopy(previous["features"][0]["members"][0])
    second.update(id="second", entry=[10, 0, 0], witnesses=[])
    previous["features"][0]["members"].append(second)
    previous["features"][0]["quantity"] = 2
    with pytest.raises(ValueError, match="correction"):
        reconcile(previous, ledger(family()))


def test_retirement_is_explicit_and_cannot_be_a_silent_empty_inventory():
    previous = ledger(family())
    retained, _ = reconcile(previous, ledger())
    assert retained["features"] == validate_ledger(previous)["features"]
    with pytest.raises(ValueError, match="correction"):
        reconcile(previous, ledger(), retire=["feature:side-bores"])
    retired, changes = reconcile(previous, ledger(), correction=correction(), retire=["feature:side-bores"])
    assert retired["features"] == []
    assert changes["retired"] == ["feature:side-bores"]
    with pytest.raises(ValueError, match="previously recorded"):
        reconcile(previous, ledger(), correction=correction(), retire=["feature:unknown"])


@pytest.mark.parametrize("bad", [{}, {"reason": "because"},
                                  {"reason": "because", "source": {"sheet": True, "view": "detail", "callout": "bore"}}])
def test_empty_or_malformed_correction_cannot_change_an_expectation(bad):
    with pytest.raises(ValueError, match="correction"):
        reconcile(ledger(family()), ledger(family(diameter=3)), correction=bad)


def _server(monkeypatch, tmp_path):
    (tmp_path / "drawing.png").write_bytes(b"own declared drawing")
    monkeypatch.setenv("HARNESS_WORK", str(tmp_path))
    monkeypatch.setenv("HARNESS_OUT", str(tmp_path / "output.step"))
    monkeypatch.setenv("HARNESS_DRAWINGS", json.dumps([str(tmp_path / "drawing.png")]))
    monkeypatch.setenv("HARNESS_MODE", "gen")
    monkeypatch.setenv("HARNESS_INPUT_STEP", "")
    monkeypatch.delenv("HARNESS_DIMS", raising=False)
    monkeypatch.setattr(harness_v10.Server, "_build_tools", lambda self: [])
    return harness_v10.Server()


def requirement():
    return {"id": "bore-callout", "source": {"sheet": 1, "view": "side"},
            "requirement": "Bore matches the callout", "status": "checked", "evidence": "Measured the bore"}


def test_correction_archives_prior_expectations_and_stales_reported_checks(monkeypatch, tmp_path):
    srv = _server(monkeypatch, tmp_path)
    srv._call_ours("record_features", {"ledger": ledger(family())})
    srv._record_requirements([requirement()])
    srv._feature_checks = srv._banked_feature_checks = {"status": "sampled_consistent"}
    old_bytes = (tmp_path / "features.json").read_bytes()
    # A rejected update must preserve both in-memory and persisted expectations.
    with pytest.raises(ValueError, match="correction"):
        srv._call_ours("record_features", {"ledger": ledger(family(diameter=3))})
    assert (tmp_path / "features.json").read_bytes() == old_bytes
    result = srv._call_ours("record_features", {"ledger": ledger(family(diameter=3)), "correction": correction()})
    history = json.loads(Path(result["history_file"]).read_text())
    assert history["previous"]["features"][0]["members"][0]["diameter"] == 2
    assert history["current"]["features"][0]["members"][0]["diameter"] == 3
    assert history["correction"] == correction()
    assert srv._feature_checks is None and srv._banked_feature_checks is None
    assert srv._completion_status()["entries"][0]["status"] == "stale"


def test_changed_dimensions_stale_checks_but_identical_readings_do_not(monkeypatch, tmp_path):
    srv = _server(monkeypatch, tmp_path)
    reading = {"id": "bore", "v": 2, "labels": "diameter",
               "source": {"sheet": 1, "view": "side", "callout": "bore diameter"}}
    assert "error" not in srv._call_ours("record_dimensions", {"dims": [reading]})
    srv._record_requirements([{**requirement(), "dimension_ids": ["bore"]}])
    assert "error" not in srv._call_ours("record_dimensions", {"dims": [reading]})
    assert srv._completion_status()["entries"][0]["status"] == "unverified"
    assert "error" not in srv._call_ours("record_dimensions", {
        "dims": [{**reading, "v": 3}], "correction": correction()})
    assert srv._completion_status()["entries"][0]["status"] == "stale"
    assert json.loads((tmp_path / "verification-bar.json").read_text())["passed"] is False


def test_reusing_an_id_cannot_silently_replace_a_known_requirement(monkeypatch, tmp_path):
    srv = _server(monkeypatch, tmp_path)
    initial = requirement()
    initial.update(status="blocked", evidence="The specified feature is still missing")
    srv._record_requirements([initial])
    before = (tmp_path / "requirements.json").read_bytes()
    changed = {**initial, "requirement": "Corrected interpretation of the detail view"}
    assert "correction explanation" in srv._record_requirements([changed])["error"]
    assert (tmp_path / "requirements.json").read_bytes() == before
    assert srv._completion_status()["unresolved"] == [initial["id"]]
    changed.update(correction="Re-read the detail view; the leader belongs to a different surface",
                   status="checked", evidence="Measured the new interpretation")
    assert "unresolved first" in srv._record_requirements([changed])["error"]
    assert (tmp_path / "requirements.json").read_bytes() == before
    changed.update(status="pending", evidence="")
    result = srv._record_requirements([changed])
    assert result["unresolved"] == [initial["id"]]
    history = result["entries"][0]["history"]
    assert history[0]["requirement"] == initial["requirement"]
    assert history[0]["status"] == "blocked"
    assert history[0]["evidence"] == initial["evidence"]
    # A later check keeps corrected source/text stable and preserves history.
    changed.update(status="checked", evidence="Measured the corrected requirement")
    result = srv._record_requirements([changed])
    assert result["unresolved"] == [initial["id"]] and result["entries"][0]["history"] == history
    assert result["entries"][0]["verification"]["status"] == "unbound"


def test_correction_from_an_undeclared_sheet_preserves_the_current_inventory(monkeypatch, tmp_path):
    srv = _server(monkeypatch, tmp_path)
    srv._call_ours("record_features", {"ledger": ledger(family())})
    before = (tmp_path / "features.json").read_bytes()
    bad_source = correction()
    bad_source["source"]["sheet"] = 2
    result = srv._call_ours("record_features", {"ledger": ledger(family(diameter=3)), "correction": bad_source})
    assert "declared drawing sheet" in result["error"]
    assert (tmp_path / "features.json").read_bytes() == before


def test_variable_feature_and_dimension_readings_preserve_the_same_guards(monkeypatch, tmp_path):
    from types import SimpleNamespace
    srv = _server(monkeypatch, tmp_path)
    data = ledger(family())
    dims = [{"id": "bore-width", "v": 2, "labels": "own bore diameter",
             "source": {"sheet": 1, "view": "side", "callout": "diameter"}}]
    srv._bd = SimpleNamespace(_resolve_session=lambda: SimpleNamespace(
        _session=SimpleNamespace(namespace={"source_features": data, "source_dims": dims})))
    assert "error" not in srv._call_ours("record_features", {"ledger_variable": "source_features"})
    assert "error" not in srv._call_ours("record_dimensions", {"dims_variable": "source_dims"})
    original = copy.deepcopy(srv.features)
    data["features"][0]["datum"] = "wrong"
    with pytest.raises(ValueError, match="ledger frame"):
        srv._call_ours("record_features", {"ledger_variable": "source_features"})
    assert srv.features == original
    dims[0]["labels"] = "changed interpretation"
    refused = srv._call_ours("record_dimensions", {"dims_variable": "source_dims"})
    assert "correction" in refused["error"] and "only changed ids" in refused["error"]
    assert srv.dims[0]["labels"] == "own bore diameter"


@pytest.mark.parametrize('hole_radius,status', [(1, 'sampled_consistent'), (1.5, 'contradicted')])
def test_changed_feature_readings_check_the_current_saved_step(monkeypatch, tmp_path, hole_radius, status):
    import hashlib
    from types import SimpleNamespace
    bd = pytest.importorskip('build123d')
    srv = _server(monkeypatch, tmp_path)
    srv._build_n = 1
    shape = bd.Box(14, 12, 10, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN)) - bd.Cylinder(
        hole_radius, 10, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN))
    bd.export_step(shape, srv.out)
    srv._banked_sha256 = hashlib.sha256(Path(srv.out).read_bytes()).hexdigest()
    srv._banked_revision = srv._build_n
    (srv.work / 'bank-receipt.json').write_text(json.dumps({
        'output_path': str(Path(srv.out).resolve()), 'sha256': srv._banked_sha256}))
    srv._bd = SimpleNamespace(_resolve_session=lambda: SimpleNamespace(
        _session=SimpleNamespace(objects={}, current_shape=None)))
    source_family = family()
    source_family['members'][0].update(radial_tolerance=.02,
                                      wall_directions=[[1, 0, 0], [0, 1, 0]])
    result = srv._call_ours('record_features', {'ledger': ledger(source_family)})
    checks = result['banked_verification']
    assert checks['status'] == status
    assert checks['scope']['all_features'] is True
    assert checks['output_sha256'] == srv._banked_sha256
    assert srv._banked_feature_checks['status'] == status
    assert not srv._write_verification_bar()['passed'], 'A report cannot create caller requirements'
    # Opposing live diagnostics must neither displace a good saved report nor
    # promote a contradicted one. Completion still needs explicit reconciliation.
    from cadai.v10.completion_evidence import validate_current
    srv._read_sheets = {1}
    srv._record_requirements([{**requirement(), 'checks': [{'kind': 'feature', 'id': 'side-bores'}]}])
    before = srv._write_verification_bar()
    assert before['passed'] is (hole_radius == 1)
    original = (srv.work / 'feature-checks.json').read_bytes()
    live_radius = 1.5 if hole_radius == 1 else 1
    live_shape = bd.Box(14, 12, 10, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN)) - bd.Cylinder(
        live_radius, 10, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN))
    session = SimpleNamespace(objects={}, current_shape=live_shape)
    srv._bd = SimpleNamespace(_resolve_session=lambda: SimpleNamespace(_session=session))
    live = srv._verify_features()
    assert live['status'] == ('contradicted' if hole_radius == 1 else 'sampled_consistent')
    assert (srv.work / 'feature-checks.json').read_bytes() == original
    assert json.loads((srv.work / 'feature-live-checks.json').read_text())['status'] == live['status']
    assert srv._write_verification_bar()['passed'] is (hole_radius == 1)
    validate_current(srv.work, before['completion_evidence'])
    assert checks['features'][0]['members'][0]['checks'] == json.loads(original)['features'][0]['members'][0]['checks']
