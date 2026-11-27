"""Shared derived evidence preserves strict reconciliation and numeric checks."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from cadai.v11.dimension_coverage import verified_coverage
from cadai.v11.evidence_snapshot import reconciled_coverage
from cadai.v11.section_witness import evaluate as evaluate_section, validate_ledger
from cadai.v11.verification import VerificationMixin


def facts():
    ledger = validate_ledger({"schema_version": 1, "frame": "authored-world", "sections": [{
        "id": "edge", "source": {"sheet": 1, "view": "authored front", "callout": "20 mm edge"},
        "plane": {"origin": [3, -4, 5], "normal": [0, 0, 1], "x_direction": [1, 0, 0]},
        "tolerance": {"linear_mm": .01, "angular_deg": .1}, "topology_policy": "single_edge",
        "primitives": [{"id": "line", "kind": "line", "start": [0, 0], "end": [20, 0]}],
        "tangencies": []}]})
    edge = {"index": 0, "kind": "line", "start": [0., 0.], "midpoint": [10., 0.], "end": [20., 0.],
            "length_mm": 20., "native_resolution_mm": 1e-7}
    solid = SimpleNamespace(wrapped=SimpleNamespace(ShapeType=lambda: SimpleNamespace(name="TopAbs_SOLID")))
    shape = SimpleNamespace(is_valid=True, volume=100, solids=lambda: [solid], get_top_level_shapes=lambda: [solid])
    report = evaluate_section(shape, ledger, section_reader=lambda *args: {
        "status": "resolved", "truncated": False, "edges": [edge]})
    assert report["status"] == "consistent"
    return ledger, report


def readings(count):
    return [{"id": f"width-{index}", "v": 20, "measurement": {
        "unit": "mm", "tolerance": .01, "expression": {
            "kind": "section", "id": "edge", "primitive_id": "line", "metric": "length"}}}
        for index in range(count)]


def owners(rows, status="checked", verification="consistent"):
    return [{"id": "body", "status": status, "checks": [{"kind": "section", "id": "edge"}],
        "dimension_ids": [row["id"] for row in rows], "verification": {"status": verification}}]


@pytest.mark.parametrize("count", [1, 81, 512])
@pytest.mark.parametrize("status", ["checked", "pending", "stale", "unverified", "blocked"])
def test_projection_matches_original_strict_quantity_evaluation_for_all_owner_states(count, status):
    ledger, report = facts()
    rows = readings(count)
    eligible = owners(rows)
    entries = owners(rows, status=status)
    options = {"section_ledger": ledger, "section_report": report}
    numerical = verified_coverage(rows, eligible, **options)
    before = deepcopy((rows, entries, numerical))
    assert reconciled_coverage(rows, entries, numerical) == verified_coverage(rows, entries, **options)
    assert (rows, entries, numerical) == before
    if status != "checked":
        assert all("observed_value" not in row["quantity_verification"]
                   for row in reconciled_coverage(rows, entries, numerical)["readings"])


@pytest.mark.parametrize("problem", ["unlinked", "no_measurement", "contradicted", "missing_report", "invalid_owner"])
def test_projection_preserves_unknowns_contradictions_and_unlinked_readings(problem):
    ledger, report = facts()
    rows, entries = readings(2), owners(readings(2))
    if problem == "unlinked":
        entries[0]["dimension_ids"].pop()
    elif problem == "no_measurement":
        rows[-1].pop("measurement")
    elif problem == "contradicted":
        rows[-1]["v"] = 19
    elif problem == "missing_report":
        report = None
    else:
        entries[0]["dimension_ids"].append("unrecorded")
    options = {"section_ledger": ledger, "section_report": report}
    numerical = verified_coverage(rows, entries, **options)
    assert reconciled_coverage(rows, entries, numerical) == numerical
    assert numerical["status"] == "unknown"


class AuthoredSession(VerificationMixin):
    def __init__(self, tmp_path, count=81):
        self.work = tmp_path
        source = tmp_path / "authored.png"
        source.write_bytes(b"own generated unit control")
        self.drawings, self.out = [str(source)], str(tmp_path / "output.step")
        (tmp_path / "output.step").write_bytes(b"unit bank identity")
        self.mode, self._build_n, self._banked_revision = "gen", 1, 1
        import hashlib
        self._banked_sha256 = hashlib.sha256((tmp_path / "output.step").read_bytes()).hexdigest()
        self._requirement_epoch = self._verification_session_epoch = 1
        self._read_sheets = {1}
        self.features, self._baseline_frame = None, None
        self.sections, self.report = facts()
        self.dims = readings(count)
        self._requirements = {"body": {**owners(self.dims, "pending")[0],
            "requirement": "authored straight edge", "geometry_revision": 1, "session_epoch": 1}}
        self.dimension_evaluations = self.saved_report_reads = 0

    def _requirement_inventory(self):
        return self._requirements

    def _requirement_check_reports(self):
        self.saved_report_reads += 1
        return {"section_report": self.report}

    def _dimension_completion(self, entries, reports=None):
        self.dimension_evaluations += 1
        return verified_coverage(self.dims, entries, section_ledger=self.sections,
            section_report=(reports or {}).get("section_report"))

    def _record_requirements(self, entries):
        for entry in entries:
            self._requirements[entry["id"]] = entry
        return {"updated": [entry["id"] for entry in entries]}


@pytest.mark.parametrize("count", [1, 81, 512])
def test_scheduling_completion_and_reconciliation_share_one_numeric_snapshot(count, tmp_path):
    server = AuthoredSession(tmp_path, count)
    before = deepcopy(server._requirements)
    snapshot = server._verification_snapshot()
    assert snapshot["bank_current"] and snapshot["numerical"]["status"] == "consistent"
    assert snapshot["completion"]["status"] == "unresolved"
    assert snapshot["requirements"] == server._requirements == before
    assert all(row["status"] == "unknown" for row in snapshot["completion"]["dimension_coverage"]["readings"])
    assert server._completion_status() == snapshot["completion"]
    assert server._reconcile_requirements(["body"]) == {"updated": ["body"]}
    assert server.dimension_evaluations == server.saved_report_reads == 1
    assert server._completion_status()["status"] == "reported_checked"
    assert server.dimension_evaluations == 2
    server._build_n += 1  # A failed geometry operation also advances this revision.
    stale = server._completion_status()
    assert stale["status"] == "unresolved" and stale["entries"][0]["status"] == "stale"
    assert all("observed_value" not in row["quantity_verification"]
               for row in stale["dimension_coverage"]["readings"])


def test_source_correction_and_report_loss_cannot_reuse_old_numeric_success(tmp_path):
    server = AuthoredSession(tmp_path, 81)
    first = server._verification_snapshot()
    server.dims[-1]["v"] = 19
    correction = server._verification_snapshot()
    assert first["key_sha256"] != correction["key_sha256"]
    assert correction["numerical"]["readings"][-1]["status"] == "contradicted"
    server.report = None
    # Production reports are part of the key through _banked_section_checks;
    # this authored validator fixture uses report directly, so declare its loss.
    server._banked_section_checks = None
    server._invalidate_verification_snapshot()
    unknown = server._verification_snapshot()
    assert unknown["checks_by_requirement"]["body"]["status"] == "unknown"
    assert server._reconcile_requirements(["body"])["updated"] == []


def test_shared_reading_requires_all_owners_to_reconcile_together(tmp_path):
    server = AuthoredSession(tmp_path, 1)
    server._requirements["detail"] = dict(server._requirements["body"], id="detail")
    before = deepcopy(server._requirements)
    assert server._verification_snapshot()["numerical"]["status"] == "consistent"
    assert server._reconcile_requirements(["body"])["updated"] == []
    assert server._requirements == before
    assert server._reconcile_requirements(["body", "detail"]) == {"updated": ["body", "detail"]}
    assert server._completion_status()["status"] == "reported_checked"


def test_a_missing_quantity_snapshot_cannot_grant_completion():
    rows = readings(1)
    result = reconciled_coverage(rows, owners(rows), {"readings": []})
    assert result["status"] == "unknown" and result["unresolved"] == ["width-0"]
    assert "observed_value" not in result["readings"][0]["quantity_verification"]
