"""Material-difference contracts with synthetic sets; no kernel or model calls."""
import copy
import hashlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from cadai.v10.edit_preservation import (compare, normalize_policy, policy_hash,
                                        revise_policy, validate_regions)
from cadai.v10.dimension_coverage import coverage


class Cells:
    def __init__(self, coordinates):
        self.cells = frozenset(coordinates)
        self.is_valid = True
        self.volume = float(len(self.cells))

    def solids(self):
        return [self] if self.cells else []

    def bounding_box(self):
        low, high = min(self.cells), max(self.cells)
        return SimpleNamespace(min=SimpleNamespace(X=low, Y=0, Z=0),
                               max=SimpleNamespace(X=high, Y=1, Z=1))


def cutting(left, right):
    return Cells(left.cells - right.cells)


def boxing(region):
    return Cells(x for x in range(-20, 21) if region["min"][0] <= x <= region["max"][0])


def measuring(shape):
    return {"volume_mm3": shape.volume, "method": "synthetic cell count",
            "requested_relative_error": 1e-13, "estimated_relative_error": 0,
            "estimated_absolute_error_mm3": 0, "precision_achieved": True,
            "solid_count": len(shape.solids()), "limits": "Synthetic sets only."}


def enveloping(shape):
    return {"min": [min(shape.cells), 0, 0], "max": [max(shape.cells)+1, 1, 1],
            "method": "synthetic cell envelope", "limits": "Synthetic sets only."}


def region(identity="target", low=1.5, high=2.5):
    return {"id": identity, "min": [low, -1, -1], "max": [high, 2, 2],
            "source": {"sheet": "edit_instruction", "view": "input datum",
                       "callout": "specified local feature"}}


def checking(baseline, candidate, regions=None, **kwargs):
    return compare(baseline, candidate, regions or [region()], frame="input_datum",
                   cut=kwargs.pop("cut", cutting), box=boxing,
                   measure=kwargs.pop("measure", measuring),
                   envelope=kwargs.pop("envelope", enveloping), **kwargs)


def test_equal_volume_cannot_hide_damage_outside_the_edit():
    original, candidate = Cells([1, 2, 3, 4]), Cells([1, 2, 3, 5])
    report = checking(original, candidate)
    assert original.volume == candidate.volume
    assert report["status"] == "contradicted"
    assert report["removed_outside_mm3"] == report["added_outside_mm3"] == 1
    assert report["changed_outside_mm3"] == 2
    assert report["removed_outside_bounds_mm"]["min"][0] == 4
    assert report["added_outside_bounds_mm"]["min"][0] == 5
    assert original.cells == frozenset([1, 2, 3, 4])


def test_expected_removal_inside_declared_region_is_localized():
    report = checking(Cells([1, 2, 3]), Cells([1, 3]))
    assert report["status"] == "consistent"
    assert report["removed_mm3"] == report["changed_mm3"] == 1
    assert report["changed_outside_mm3"] == 0
    assert report["material_change_detected"] is True


def test_multiple_overlapping_regions_are_a_union_without_double_subtraction():
    report = checking(Cells([1, 2, 3, 4, 5]), Cells([1, 5]),
                      [region("first", 1.5, 3.5), region("second", 2.5, 4.5)])
    assert report["status"] == "consistent"
    assert report["removed_mm3"] == 3 and report["removed_outside_mm3"] == 0


def test_no_op_is_reported_separately_from_preservation():
    report = checking(Cells([1, 2, 3]), Cells([1, 2, 3]))
    assert report["status"] == "consistent"
    assert report["material_change_detected"] is False
    assert report["changed_mm3"] == 0


def test_unknown_reconciliation_retains_measured_volumes_and_residual():
    def inaccurate(shape):
        result = measuring(shape)
        if shape.cells == frozenset([2]):
            result["volume_mm3"] = 1.1
        return result

    report = checking(Cells([1, 2, 3]), Cells([1, 3]), measure=inaccurate)
    assert report["status"] == "unknown"
    assert "do not reconcile" in report["reason"]
    assert report["baseline_volume_mm3"] == 3 and report["candidate_volume_mm3"] == 2
    assert report["removed_mm3"] == 1.1 and report["added_mm3"] == 0
    assert report["reconciliation_residual_mm3"] == pytest.approx(.1)
    assert [item["role"] for item in report["volume_measurements"]] == [
        "baseline", "candidate", "removed", "added"]


@pytest.mark.parametrize("damage", ["unachieved", "inconsistent_flag", "negative_error", "nonfinite_error"])
def test_unresolved_measurement_precision_cannot_be_consistent(damage):
    def uncertain(shape):
        result = measuring(shape)
        if damage == "unachieved":
            result["precision_achieved"] = False
        elif damage == "inconsistent_flag":
            result["estimated_relative_error"] = 1e-12
        elif damage == "negative_error":
            result["estimated_absolute_error_mm3"] = -1
        else:
            result["estimated_absolute_error_mm3"] = float("nan")
        return result

    report = checking(Cells([1, 2, 3]), Cells([1, 3]), measure=uncertain)
    assert report["status"] == "unknown"
    if damage in ("unachieved", "inconsistent_flag"):
        assert len(report["volume_measurements"]) == 1
        assert report["volume_measurements"][0]["role"] == "baseline"


def test_estimated_error_reduces_the_reconciliation_acceptance_margin():
    def uncertain(shape):
        result = measuring(shape)
        if shape.volume:
            result.update(estimated_relative_error=2e-14,
                          estimated_absolute_error_mm3=shape.volume * 2e-14)
        return result

    report = checking(Cells([1, 2, 3]), Cells([1, 3]), volume_tolerance=1e-14, measure=uncertain)
    assert report["status"] == "unknown"
    assert report["reconciliation_residual_mm3"] == 0
    assert report["reconciliation_estimated_absolute_error_mm3"] > report["volume_tolerance_mm3"]


@pytest.mark.parametrize("margin,status", [(0, "unknown"), (2e-14, "consistent"), (-2e-14, "contradicted")])
def test_outside_volume_estimate_must_resolve_the_tolerance(margin, status):
    def uncertain(shape):
        result = measuring(shape)
        if shape.volume:
            result.update(estimated_relative_error=1e-14,
                          estimated_absolute_error_mm3=shape.volume * 1e-14)
        return result

    report = checking(Cells([1, 2, 3]), Cells([1, 3]), [region(low=5.5, high=6.5)],
                      volume_tolerance=1+margin, measure=uncertain)
    assert report["status"] == status
    assert report["changed_outside_mm3"] == 1
    assert report["changed_outside_estimated_absolute_error_mm3"] == 1e-14


def test_default_measurement_cannot_approve_fake_geometry():
    report = compare(Cells([1, 2, 3]), Cells([1, 3]), [region()], frame="input_datum",
                     cut=cutting, box=boxing)
    assert report["status"] == "unknown"
    assert "missing native" in report["reason"]


@pytest.mark.parametrize("failure", ["exception", "null", "invalid", "nonfinite", "negative", "inconsistent"])
def test_boolean_failures_cannot_be_consistent(failure):
    def bad_cut(left, right):
        if failure == "exception":
            raise RuntimeError("OCCT did not complete cleanly")
        if failure == "null":
            return None
        result = cutting(left, right)
        if failure == "invalid":
            result.is_valid = False
        elif failure == "nonfinite":
            result.volume = float("nan")
        elif failure == "negative":
            result.volume = -1
        elif failure == "inconsistent":
            result.volume = 20
        return result

    assert checking(Cells([1, 2, 3]), Cells([1, 3]), cut=bad_cut)["status"] == "unknown"


@pytest.mark.parametrize("damage", ["empty", "duplicate", "reversed", "degenerate", "nonfinite",
                                    "overflow", "missing_source", "bool_sheet"])
def test_bad_regions_are_refused_before_geometry(damage):
    regions = [region()]
    if damage == "empty":
        regions = []
    elif damage == "duplicate":
        regions.append(copy.deepcopy(regions[0]))
    elif damage == "reversed":
        regions[0]["max"][0] = -1
    elif damage == "degenerate":
        regions[0]["max"] = regions[0]["min"]
    elif damage == "nonfinite":
        regions[0]["min"][0] = float("nan")
    elif damage == "overflow":
        regions[0]["min"][0], regions[0]["max"][0] = -1e308, 1e308
    elif damage == "missing_source":
        regions[0].pop("source")
    else:
        regions[0]["source"]["sheet"] = True
    with pytest.raises(ValueError):
        validate_regions(regions)


@pytest.mark.parametrize("tolerance", [True, 0, -1, float("nan"), float("inf")])
def test_invalid_volume_tolerance_is_refused(tolerance):
    with pytest.raises(ValueError):
        checking(Cells([1, 2]), Cells([1]), volume_tolerance=tolerance)


@pytest.mark.parametrize("change", ["bounds", "tolerance", "frame", "source", "add_region", "remove_region"])
def test_policy_changes_require_a_correction_before_any_geometry(change):
    previous = normalize_policy("input_datum", [region("first"), region("second", 3.5, 4.5)])
    incoming = copy.deepcopy(previous)
    if change == "bounds":
        incoming["regions"][0]["max"][0] += 1
    elif change == "tolerance":
        incoming["volume_tolerance_mm3"] = 10
    elif change == "frame":
        incoming["frame"] = "different_datum"
    elif change == "source":
        incoming["regions"][0]["source"]["callout"] = "different intent"
    elif change == "add_region":
        incoming["regions"].append(region("third", 5.5, 6.5))
    else:
        incoming["regions"].pop()
    with pytest.raises(ValueError, match="drawing-sourced correction"):
        revise_policy(previous, incoming)
    correction = {"reason": "Corrected an instruction reading", "source": region()["source"]}
    result = revise_policy(previous, incoming, correction)
    assert result["changed"] is True and result["before"] == previous and result["after"] == incoming
    assert result["correction"] == correction


def test_region_order_does_not_change_policy_or_hash():
    regions = [region("first"), region("second", 3.5, 4.5)]
    first = normalize_policy("input_datum", regions)
    reordered = normalize_policy("input_datum", list(reversed(regions)))
    assert revise_policy(first, reordered)["changed"] is False
    assert policy_hash(first) == policy_hash(reordered)


def test_harness_uses_private_baseline_and_saved_candidate(monkeypatch, tmp_path):
    import cadai.v10.edit_preservation as module
    sys.path.insert(0, str(ROOT / "scripts"))
    import harness_v10
    server = harness_v10.Server.__new__(harness_v10.Server)
    server.mode, server.work, server.drawings, server._build_n = "edit", tmp_path, [], 7
    server._original_baseline = original = object()
    candidate = object()
    monkeypatch.setattr(server, "_read_banked_shape", lambda: (candidate, "receipt-hash"))
    observed = []

    def compare(baseline, saved, regions, **kwargs):
        observed.append((baseline, saved))
        return {"status": "contradicted", "changed_outside_mm3": 2, "regions": regions}

    monkeypatch.setattr(module, "compare", compare)
    result = server._call_ours("compare_edit_material", {"regions": [region()], "frame": "input_datum"})
    assert observed == [(original, candidate)]
    assert result["output_sha256"] == "receipt-hash" and result["geometry_revision"] == 7
    assert Path(result["evidence_file"]).is_file()
    server.mode = "gen"
    assert "error" in server._call_ours("compare_edit_material", {})


def test_harness_rejects_undeclared_region_source_before_import(monkeypatch, tmp_path):
    sys.path.insert(0, str(ROOT / "scripts"))
    import harness_v10
    server = harness_v10.Server.__new__(harness_v10.Server)
    server.mode, server.work, server.drawings = "edit", tmp_path, []
    server._original_baseline = object()
    regions = [region()]
    regions[0]["source"]["sheet"] = 1
    assert "declared drawing sheets" in server._call_ours("compare_edit_material", {
        "regions": regions, "frame": "input_datum"})["error"]


@pytest.mark.parametrize("damage", ["contradicted", "unknown", "missing_status", "old_revision",
                                    "old_output", "old_session", "old_policy", "malformed", "symlink",
                                    "missing_policy", "malformed_policy", "policy_without_check", "policy_symlink",
                                    "never_compared"])
def test_preservation_failure_cannot_be_ignored_by_completion(monkeypatch, tmp_path, damage):
    sys.path.insert(0, str(ROOT / "scripts"))
    import harness_v10
    server = harness_v10.Server.__new__(harness_v10.Server)
    server.mode, server.work, server.drawings, server._read_sheets = "edit", tmp_path, [], set()
    server._build_n = server._banked_revision = 3
    server._requirement_epoch = 10
    server.out = str(tmp_path / "output.step")
    Path(server.out).write_bytes(b"banked STEP")
    server._banked_sha256 = hashlib.sha256(Path(server.out).read_bytes()).hexdigest()
    monkeypatch.setattr(server, "_completion_status", lambda: {
        "status": "reported_checked", "unresolved": [], "dimension_coverage": coverage([], [])})
    policy = normalize_policy("input_datum", [region()])
    policy_path = tmp_path / "edit-policy.json"
    policy_path.write_text(json.dumps(policy))
    saved = {"status": "consistent", "geometry_revision": 3, "session_epoch": 10,
             "output_sha256": server._banked_sha256, "policy_sha256": policy_hash(policy)}
    server._banked_edit_checks = copy.deepcopy(saved)
    path = tmp_path / "edit-checks.json"
    path.write_text(json.dumps(saved))
    assert server._write_verification_bar()["passed"] is True
    if damage in ("contradicted", "unknown"):
        saved["status"] = damage
    elif damage == "missing_status":
        saved.pop("status")
    elif damage == "old_revision":
        saved["geometry_revision"] = 2
    elif damage == "old_output":
        saved["output_sha256"] = "previous candidate"
    elif damage == "old_session":
        saved["session_epoch"] = 9
    elif damage == "old_policy":
        saved["policy_sha256"] = "previous intent"
    elif damage == "malformed":
        saved = []
    elif damage == "symlink":
        target = tmp_path / "external.json"
        target.write_text(json.dumps(saved))
        path.unlink()
        path.symlink_to(target)
    elif damage == "missing_policy":
        policy_path.unlink()
    elif damage == "malformed_policy":
        policy_path.write_text("[]")
    elif damage == "policy_without_check":
        path.unlink()
    elif damage == "never_compared":
        path.unlink()
        policy_path.unlink()
        server._banked_edit_checks = None
    else:
        target = tmp_path / "external-policy.json"
        target.write_text(json.dumps(policy))
        policy_path.unlink()
        policy_path.symlink_to(target)
    if damage not in ("symlink", "policy_without_check", "never_compared"):
        path.write_text(json.dumps(saved))
    report = server._write_verification_bar()
    assert report["passed"] is False
    if damage == "never_compared":
        assert any("surrounding material preservation has not been checked" in reason
                   for reason in report["reasons"])


def test_corrected_policy_stales_requirements_and_audits_the_old_interpretation(monkeypatch, tmp_path):
    import cadai.v10.edit_preservation as module
    sys.path.insert(0, str(ROOT / "scripts"))
    import harness_v10
    server = harness_v10.Server.__new__(harness_v10.Server)
    server.mode, server.work, server.drawings, server._read_sheets = "edit", tmp_path, [], set()
    server._build_n = server._banked_revision = 3
    server._requirement_epoch = 10
    server.dims = []
    server._original_baseline = object()
    server.input_step = str(tmp_path / "input.step")
    Path(server.input_step).write_bytes(b"own declared synthetic input")
    monkeypatch.setenv("HARNESS_INSTRUCTION_SHA256", hashlib.sha256(b"own edit instruction").hexdigest())
    server.out = str(tmp_path / "output.step")
    Path(server.out).write_bytes(b"banked STEP")
    server._banked_sha256 = hashlib.sha256(Path(server.out).read_bytes()).hexdigest()
    (server.work / "bank-receipt.json").write_text(json.dumps({
        "output_path": str(Path(server.out).resolve()), "sha256": server._banked_sha256}))
    monkeypatch.setattr(server, "_read_banked_shape", lambda: (object(), server._banked_sha256))
    monkeypatch.setattr(module, "compare", lambda *args, **kwargs: {"schema_version": 1, "status": "consistent"})
    entry = {"id": "preserve", "source": {"sheet": "edit_instruction", "view": "input datum"},
             "requirement": "Preserve surrounding material", "status": "checked", "evidence": "Compared geometry",
             "checks": [{"kind": "material_preservation"}]}
    server._record_requirements([entry])
    arguments = {"regions": [region()], "frame": "input_datum"}
    server._call_ours("compare_edit_material", arguments)
    assert server._write_verification_bar()["passed"] is True
    before_policy = (tmp_path / "edit-policy.json").read_bytes()
    arguments["regions"][0]["max"][0] += 1
    with pytest.raises(ValueError, match="drawing-sourced correction"):
        server._call_ours("compare_edit_material", arguments)
    assert (tmp_path / "edit-policy.json").read_bytes() == before_policy
    assert server._requirement_epoch == 10
    arguments["correction"] = {"reason": "Re-read dependent geometry in the instruction", "source": region()["source"]}
    corrected = server._call_ours("compare_edit_material", arguments)
    history = json.loads(Path(corrected["policy_history_file"]).read_text())
    assert history["before"]["regions"][0]["max"][0] == 2.5
    assert history["after"]["regions"][0]["max"][0] == 3.5
    assert server._completion_status()["unresolved"] == ["preserve"]
    assert server._write_verification_bar()["passed"] is False
    server._record_requirements([entry])
    assert server._write_verification_bar()["passed"] is True


def test_policy_is_retained_when_banked_geometry_cannot_be_read(monkeypatch, tmp_path):
    sys.path.insert(0, str(ROOT / "scripts"))
    import harness_v10
    server = harness_v10.Server.__new__(harness_v10.Server)
    server.mode, server.work, server.drawings = "edit", tmp_path, []
    server._original_baseline = object()

    def failed_import():
        raise ValueError("saved STEP does not match receipt")

    monkeypatch.setattr(server, "_read_banked_shape", failed_import)
    with pytest.raises(ValueError, match="receipt"):
        server._call_ours("compare_edit_material", {"regions": [region()], "frame": "input_datum"})
    assert json.loads((tmp_path / "edit-policy.json").read_text())["regions"][0]["id"] == "target"
    assert not (tmp_path / "edit-checks.json").exists()
