"""Synthetic geometry witnesses; no CAD kernel, task data, or model calls."""
import copy
import json
import math
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from cadai.v10 import feature_witness as fw


def _ledger(opening="through", **member_changes):
    member = {"id": "bore-1", "entry": [0, 0, 0], "axis": [0, 0, 1],
              "diameter": 2, "opening": opening, "depth": 10,
              "witnesses": [{"point": [0, 2, 5], "expected": "material"}]}
    if opening == "blind":
        member.update(depth=6, floor_thickness=4)
    member.update(member_changes)
    return {"schema_version": 1, "frame": "part_datum",
            "features": [{"id": "mounting-bores", "source": {
                "sheet": 1, "view": "front", "callout": "1x diameter 2"},
                "datum": "part_datum", "kind": "plain_bore", "quantity": 1,
                "members": [member]}], "protected_points": []}


def _shape(*holes):
    return {"holes": holes}


def _hole(entry=(0, 0, 0), axis=(0, 0, 1), radius=1, depth=10):
    return {"entry": entry, "axis": axis, "radius": radius, "depth": depth}


def _box_oracle(shape, point, tolerance):
    """Independent containment oracle: a rectangular block minus cylinders."""
    x, y, z = point
    if x < -5 - tolerance or x > 5 + tolerance or y < -5 - tolerance \
            or y > 5 + tolerance or z < -tolerance or z > 10 + tolerance:
        return "void"
    boundary = False
    for hole in shape["holes"]:
        delta = [p - e for p, e in zip(point, hole["entry"])]
        station = sum(d * a for d, a in zip(delta, hole["axis"]))
        radial = math.hypot(*(d - station * a for d, a in zip(delta, hole["axis"])))
        if -tolerance <= station <= hole["depth"] + tolerance:
            if radial < hole["radius"] - tolerance:
                if tolerance < station < hole["depth"] - tolerance:
                    return "void"
                boundary = True
            elif abs(radial - hole["radius"]) <= tolerance:
                boundary = True
    if boundary or min(abs(x - 5), abs(x + 5), abs(y - 5), abs(y + 5),
                       abs(z), abs(z - 10)) <= tolerance:
        return "boundary"
    return "material"


def test_normalized_ledger_is_json_and_does_not_mutate_the_record():
    ledger = _ledger(axis=[0, 0, 5], exit=[0, 0, 10])
    del ledger["features"][0]["members"][0]["depth"]
    before = copy.deepcopy(ledger)

    normalized = fw.validate_ledger(ledger)

    member = normalized["features"][0]["members"][0]
    assert member["axis"] == [0, 0, 1]
    assert member["depth"] == 10
    assert ledger == before
    assert json.loads(json.dumps(normalized, allow_nan=False)) == normalized


def test_edit_instruction_is_a_valid_source_without_a_drawing_sheet():
    ledger = _ledger()
    ledger["features"][0]["source"] = {
        "sheet": "edit_instruction", "view": "text", "callout": "Resize the mounting bore."}
    assert fw.validate_ledger(ledger)["features"][0]["source"]["sheet"] == "edit_instruction"


def _wide_family(count):
    ledger = _ledger()
    template = ledger["features"][0]["members"][0]
    ledger["features"][0].update(quantity=count, members=[{
        **template, "id": f"bore-{i}", "entry": [4 * i, 0, 0],
        "witnesses": [{"point": [4 * i, 2, 5], "expected": "material"}],
    } for i in range(count)])
    return ledger


def _wide_oracle(shape, point, tolerance):
    x, y, z = point
    if not (-3 < x < shape["width"] and -3 < y < 3 and 0 < z < 10):
        return "void"
    return "void" if any(math.hypot(x - center, y) < 1 for center in shape["centers"]) else "material"


def test_inventory_checks_late_members_with_fresh_budgets_and_one_classifier(monkeypatch):
    ledger = _wide_family(32)
    shape = {"width": 128, "centers": [4 * i for i in range(32)]}
    prepared = []

    def prepare(obj, tolerance):
        prepared.append(obj)
        return lambda point: _wide_oracle(obj, point, tolerance)

    monkeypatch.setattr(fw, "_prepare_classifier", prepare)
    report = fw.evaluate_inventory(shape, ledger, probe_budget=64)
    assert report["status"] == "sampled_consistent"
    assert report["batches"] == 32 and report["probes_used"] > 512
    assert report["budget_exhausted"] is False
    assert prepared == [shape]
    missing = {**shape, "centers": shape["centers"][:-1]}
    report = fw.evaluate_inventory(missing, ledger, classifier=_wide_oracle, probe_budget=64)
    assert report["features"][0]["members"][-1]["status"] == "contradicted"


def test_inventory_batches_protected_points_and_prepares_each_shape_once(monkeypatch):
    ledger = _wide_family(1)
    ledger["features"] = []
    ledger["protected_points"] = [{"id": f"unchanged-{i}", "datum": "part_datum",
        "point": [i, 2, 5], "expected": "material"} for i in range(40)]
    baseline = {"width": 128, "centers": []}
    candidate = {"width": 128, "centers": []}
    prepared = []

    def prepare(obj, tolerance):
        prepared.append(obj)
        return lambda point: _wide_oracle(obj, point, tolerance)

    monkeypatch.setattr(fw, "_prepare_classifier", prepare)
    report = fw.evaluate_inventory(candidate, ledger, baseline=baseline,
                                   baseline_frame="part_datum", probe_budget=64)
    assert report["status"] == "sampled_consistent"
    assert report["batches"] == 2 and report["probes_used"] == 80
    assert len(prepared) == 2


@pytest.mark.parametrize("path,value", [
    (("schema_version",), True),
    (("schema_version",), 1.0),
    (("features", 0, "source", "sheet"), 0),
    (("features", 0, "source", "sheet"), True),
    (("features", 0, "source", "view"), ""),
    (("features", 0, "source", "callout"), ""),
    (("features", 0, "datum"), "another_frame"),
    (("features", 0, "quantity"), 2),
    (("features", 0, "quantity"), True),
    (("features", 0, "members", 0, "entry"), [math.nan, 0, 0]),
    (("features", 0, "members", 0, "axis"), [0, 0, 0]),
    (("features", 0, "members", 0, "diameter"), math.inf),
    (("features", 0, "members", 0, "diameter"), -1),
    (("features", 0, "members", 0, "depth"), math.nan),
    (("features", 0, "members", 0, "opening"), "unspecified"),
    (("features", 0, "members", 0, "exit"), [1, 0, 10]),
    (("features", 0, "members", 0, "exit"), [0, 0, 9]),
    (("features", 0, "members", 0, "floor_thickness"), 2),
    (("features", 0, "members", 0, "witnesses"), [
        {"point": [0, 0, 5], "expected": "surface"}]),
])
def test_incomplete_or_nonfinite_expectations_are_rejected(path, value):
    ledger = _ledger()
    target = ledger
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    with pytest.raises(ValueError):
        fw.validate_ledger(ledger)


def test_blind_floor_requires_positive_explicit_thickness():
    ledger = _ledger("blind")
    del ledger["features"][0]["members"][0]["floor_thickness"]
    with pytest.raises(ValueError, match="floor_thickness"):
        fw.validate_ledger(ledger)


def test_through_requires_known_depth_or_exit():
    ledger = _ledger()
    del ledger["features"][0]["members"][0]["depth"]
    with pytest.raises(ValueError, match="depth or"):
        fw.validate_ledger(ledger)


def test_duplicate_centers_cannot_satisfy_a_family_quantity():
    ledger = _ledger()
    feature = ledger["features"][0]
    duplicate = copy.deepcopy(feature["members"][0])
    duplicate["id"] = "a-different-label"
    feature.update(quantity=2, members=feature["members"] + [duplicate])
    with pytest.raises(ValueError, match="cannot count twice"):
        fw.validate_ledger(ledger)


def test_identical_member_cannot_count_again_under_another_family_id():
    ledger = _ledger()
    duplicate = copy.deepcopy(ledger["features"][0])
    duplicate["id"] = "another-family"
    duplicate["members"][0]["id"] = "another-member"
    ledger["features"].append(duplicate)
    with pytest.raises(ValueError, match="identical member"):
        fw.validate_ledger(ledger)


@pytest.mark.parametrize("ledger,shape", [
    (_ledger(), _shape(_hole())),
    (_ledger("blind"), _shape(_hole(depth=6))),
    (_ledger(entry=[-5, 0, 5], axis=[1, 0, 0]),
     _shape(_hole(entry=(-5, 0, 5), axis=(1, 0, 0)))),
])
def test_plain_bore_samples_agree_in_an_arbitrary_supported_axis(ledger, shape):
    report = fw.evaluate(shape, ledger, classifier=_box_oracle)
    assert report["status"] == "sampled_consistent"
    assert report["summary"]["members_sampled_consistent"] == 1
    assert report["limitation"] == "Sample checks only; not full dimensional proof."
    assert 0 < report["probes_used"] <= fw.MAX_PROBES
    assert json.loads(json.dumps(report, allow_nan=False)) == report


@pytest.mark.parametrize("shape", [
    _shape(),
    _shape(_hole(entry=(3, 0, 0))),
    _shape(_hole(entry=(-5, 0, 5), axis=(1, 0, 0))),
])
def test_missing_wrong_location_and_wrong_axis_are_detected(shape):
    report = fw.evaluate(shape, _ledger(), classifier=_box_oracle)
    assert report["status"] == "contradicted"
    failures = [c for c in report["features"][0]["members"][0]["checks"]
                if c["status"] == "contradicted"]
    assert any(c["role"] == "bore_core" and c["expected"] == "void"
               and c["observed"] == "material" for c in failures)


@pytest.mark.parametrize("built_count,expected", [(1, "contradicted"), (2, "sampled_consistent")])
def test_each_distinct_member_of_a_repeated_family_is_checked(built_count, expected):
    ledger = _ledger()
    feature = ledger["features"][0]
    members = []
    for i, x in enumerate((-2, 2)):
        member = copy.deepcopy(feature["members"][0])
        member.update(id=f"bore-{i + 1}", entry=[x, 0, 0],
                      witnesses=[{"point": [x, 2, 5], "expected": "material"}])
        members.append(member)
    feature.update(quantity=2, members=members)
    holes = [_hole(entry=(x, 0, 0)) for x in (-2, 2)[:built_count]]

    report = fw.evaluate(_shape(*holes), ledger, classifier=_box_oracle)

    assert report["status"] == expected
    assert report["summary"]["members_total"] == 2
    assert report["summary"]["members_sampled_consistent"] == built_count
    assert report["summary"]["members_contradicted"] == 2 - built_count


def test_a_through_cut_cannot_satisfy_a_blind_floor():
    report = fw.evaluate(_shape(_hole()), _ledger("blind"), classifier=_box_oracle)
    assert report["status"] == "contradicted"
    failures = [c for c in report["features"][0]["members"][0]["checks"]
                if c["role"] == "blind_floor" and c["status"] == "contradicted"]
    assert failures
    assert all(c["expected"] == "material" and c["observed"] == "void" for c in failures)


def test_declared_surrounding_material_detects_an_overcut():
    ledger = _ledger(witnesses=[{"point": [2, 0, 5], "expected": "material"}])
    report = fw.evaluate(_shape(_hole(radius=3)), ledger, classifier=_box_oracle)
    assert report["status"] == "contradicted"
    assert any(c["role"] == "declared_witness" and c["observed"] == "void"
               and c["expected"] == "material"
               for c in report["features"][0]["members"][0]["checks"])


@pytest.mark.parametrize("radius,role", [(0.95, "bore_wall_inner"), (1.05, "bore_wall_outer")])
def test_declared_radial_tolerance_detects_size_errors_that_core_samples_miss(radius, role):
    shape = _shape(_hole(radius=radius))
    coarse = fw.evaluate(shape, _ledger(), classifier=_box_oracle)
    assert coarse["status"] == "sampled_consistent"

    ledger = _ledger(radial_tolerance=0.02, wall_directions=[[1, 0, 0], [0, 1, 0]])
    report = fw.evaluate(shape, ledger, classifier=_box_oracle)

    assert report["status"] == "contradicted"
    assert any(check["role"] == role and check["status"] == "contradicted"
               for check in report["features"][0]["members"][0]["checks"])


def test_tolerance_brackets_supply_local_support_only_when_surrounding_material_agrees():
    ledger = _ledger(witnesses=[], radial_tolerance=0.02,
                     wall_directions=[[1, 0, 0], [0, 1, 0]])
    report = fw.evaluate(_shape(_hole()), ledger, classifier=_box_oracle)
    assert report["status"] == "sampled_consistent"

    displaced = fw.evaluate(_shape(), ledger, classifier=lambda *args: "void")
    assert displaced["status"] == "contradicted"
    assert any(check["role"] == "bore_wall_outer" and check["observed"] == "void"
               for check in displaced["features"][0]["members"][0]["checks"])


@pytest.mark.parametrize("changes", [
    {"radial_tolerance": 0.02},
    {"wall_directions": [[1, 0, 0]]},
    {"radial_tolerance": 1, "wall_directions": [[1, 0, 0]]},
    {"radial_tolerance": -0.02, "wall_directions": [[1, 0, 0]]},
    {"radial_tolerance": 0.02, "wall_directions": []},
    {"radial_tolerance": 0.02, "wall_directions": [[0, 0, 0]]},
    {"radial_tolerance": 0.02, "wall_directions": [[0, 0, 1]]},
    {"radial_tolerance": 0.02, "wall_directions": [[1, 0, 0], [2, 0, 0]]},
])
def test_incomplete_or_invalid_material_backed_wall_declarations_are_rejected(changes):
    with pytest.raises(ValueError):
        fw.validate_ledger(_ledger(**changes))


def test_radial_tolerance_below_classifier_resolution_remains_unknown():
    ledger = _ledger(radial_tolerance=1e-7, wall_directions=[[1, 0, 0]])
    report = fw.evaluate(_shape(_hole()), ledger, classifier=_box_oracle)
    assert report["status"] == "unknown"
    assert report["probes_used"] == 0


@pytest.mark.parametrize("with_material_witness,expected", [(False, "unknown"),
                                                            (True, "contradicted")])
def test_displaced_solid_cannot_establish_a_through_bore(with_material_witness, expected):
    ledger = _ledger()
    if not with_material_witness:
        ledger["features"][0]["members"][0]["witnesses"] = []

    def displaced_oracle(shape, point, tolerance):
        return _box_oracle(shape, tuple(c - 100 for c in point), tolerance)

    report = fw.evaluate(_shape(_hole()), ledger, classifier=displaced_oracle)
    assert report["status"] == expected
    if not with_material_witness:
        assert "material witness" in report["features"][0]["members"][0]["reason"]


def test_remote_material_in_a_displaced_block_cannot_support_the_claimed_bore():
    ledger = _ledger(witnesses=[{"point": [100, 100, 105], "expected": "material"}])

    def displaced_oracle(shape, point, tolerance):
        return _box_oracle(shape, tuple(c - 100 for c in point), tolerance)

    report = fw.evaluate(_shape(), ledger, classifier=displaced_oracle)
    assert report["status"] == "unknown"
    checks = report["features"][0]["members"][0]["checks"]
    assert all(c["status"] == "sampled_consistent" for c in checks)
    assert "local positive material witness" in report["features"][0]["members"][0]["reason"]


def test_unsupported_complex_bore_never_claims_consistency_or_queries_geometry():
    ledger = _ledger()
    ledger["features"][0]["kind"] = "counterbored_blended_stack"

    def forbidden(*args):
        pytest.fail("unsupported geometry must not be queried")

    report = fw.evaluate(object(), ledger, classifier=forbidden)
    assert report["status"] == "unknown"
    assert report["probes_used"] == 0
    assert report["features"][0]["reason"] == "unsupported feature kind"


@pytest.mark.parametrize("observed", ["boundary", "unknown", "unrecognised"])
def test_ambiguous_classification_is_unknown(observed):
    report = fw.evaluate(object(), _ledger(), classifier=lambda *args: observed)
    assert report["status"] == "unknown"
    assert report["summary"]["members_unknown"] == 1


@pytest.mark.parametrize("evaluate", [fw.evaluate, fw.evaluate_inventory])
def test_classifier_failure_is_unknown(evaluate):
    def unavailable(*args):
        raise RuntimeError("synthetic unavailable classifier")

    assert evaluate(object(), _ledger(), classifier=unavailable)["status"] == "unknown"


@pytest.mark.parametrize("evaluate", [fw.evaluate, fw.evaluate_inventory])
@pytest.mark.parametrize("protected", [False, True])
def test_injected_classifier_memory_error_propagates(evaluate, protected):
    calls = []

    def allocation_failure(*args):
        calls.append(args)
        raise MemoryError("synthetic classifier allocation refused")

    ledger = _protected() if protected else _ledger()
    with pytest.raises(MemoryError, match="synthetic classifier allocation refused"):
        evaluate(object(), ledger, classifier=allocation_failure,
                 baseline=object(), baseline_frame="part_datum")
    assert len(calls) == 1


def test_dimensions_below_classifier_resolution_are_not_claimed_consistent():
    report = fw.evaluate(object(), _ledger(diameter=1e-7), classifier=lambda *args: "void")
    assert report["status"] == "unknown"
    assert report["probes_used"] == 0


def test_finite_large_dimensions_do_not_generate_infinite_report_points():
    report = fw.evaluate(object(), _ledger("blind", floor_thickness=1e308),
                         classifier=lambda *args: "unknown")
    assert report["status"] == "unknown"
    json.dumps(report, allow_nan=False)


def _protected(expected="material", point=(2, 0, 5)):
    return {"schema_version": 1, "frame": "part_datum", "features": [],
            "protected_points": [{"id": "untouched-wall", "datum": "part_datum",
                                  "point": list(point), "expected": expected}]}


@pytest.mark.parametrize("expected,point,original,candidate", [
    ("material", (2, 0, 5), _shape(), _shape(_hole(radius=3))),
    ("void", (0, 0, 5), _shape(_hole()), _shape()),
])
def test_edit_protection_detects_lost_material_and_filled_void(expected, point, original, candidate):
    report = fw.evaluate(candidate, _protected(expected, point), baseline=original,
                         baseline_frame="part_datum", classifier=_box_oracle)
    assert report["status"] == "contradicted"
    checks = report["protected_points"][0]["checks"]
    assert checks[0]["object"] == "baseline"
    assert checks[0]["status"] == "sampled_consistent"
    assert checks[1]["object"] == "candidate"
    assert checks[1]["status"] == "contradicted"


def test_edit_protection_checks_the_same_expected_type_on_both_shapes():
    report = fw.evaluate(_shape(_hole()), _protected("void", (0, 0, 5)),
                         baseline=_shape(), baseline_frame="part_datum", classifier=_box_oracle)
    assert report["status"] == "contradicted"
    checks = report["protected_points"][0]["checks"]
    assert checks[0]["expected"] == checks[1]["expected"] == "void"
    assert checks[0]["status"] == "contradicted"


@pytest.mark.parametrize("baseline,frame", [(None, "part_datum"), (object(), None),
                                             (object(), "different_frame")])
def test_missing_or_unconfirmed_baseline_frame_is_unknown_without_queries(baseline, frame):
    def forbidden(*args):
        pytest.fail("an unconfirmed frame must not be queried")

    report = fw.evaluate(object(), _protected(), baseline=baseline,
                         baseline_frame=frame, classifier=forbidden)
    assert report["status"] == "unknown"
    assert report["probes_used"] == 0


def test_single_global_budget_covers_candidate_and_baseline_queries():
    calls = []

    def classify(shape, point, tolerance):
        calls.append((shape, point))
        return "material"

    report = fw.evaluate("candidate", _protected(), baseline="original",
                         baseline_frame="part_datum", classifier=classify, probe_budget=1)
    assert calls == [("original", (2, 0, 5))]
    assert report["status"] == "unknown"
    assert report["probes_used"] == 1
    assert report["budget_exhausted"]
    assert report["protected_points"][0]["checks"][1]["reason"] == "global probe budget exhausted"


def test_budget_exhaustion_does_not_erase_an_observed_contradiction():
    calls = []

    def classify(*args):
        calls.append(args)
        return "material"

    report = fw.evaluate(object(), _ledger(), classifier=classify, probe_budget=1)
    assert len(calls) == report["probes_used"] == 1
    assert report["budget_exhausted"]
    assert report["status"] == "contradicted"


@pytest.mark.parametrize("budget", [0, True, fw.MAX_PROBES + 1])
def test_probe_budget_has_a_fixed_upper_bound(budget):
    with pytest.raises(ValueError, match="probe_budget"):
        fw.evaluate(object(), _ledger(), classifier=lambda *args: "void", probe_budget=budget)


def test_empty_ledger_does_not_imply_geometry_is_correct():
    ledger = {"schema_version": 1, "frame": "part_datum", "features": []}
    report = fw.evaluate(object(), ledger)
    assert report["status"] == "unknown"
    assert report["probes_used"] == 0


def _fake_occt(monkeypatch, calls=None):
    ocp, brep, gp, topabs = (ModuleType(name) for name in
                            ("OCP", "OCP.BRepClass3d", "OCP.gp", "OCP.TopAbs"))
    topabs.TopAbs_IN, topabs.TopAbs_OUT, topabs.TopAbs_ON = "IN", "OUT", "ON"

    class Classifier:
        def __init__(self, wrapped):
            self.wrapped = wrapped
            if calls is not None:
                calls["construct"] += 1

        def Perform(self, point, tolerance):
            self.point, self.tolerance = point, tolerance
            if calls is not None:
                calls["perform"] += 1

        def State(self):
            return self.wrapped

    brep.BRepClass3d_SolidClassifier = Classifier
    gp.gp_Pnt = lambda *coords: coords
    ocp.TopAbs = topabs
    for name, module in (("OCP", ocp), ("OCP.BRepClass3d", brep),
                         ("OCP.gp", gp), ("OCP.TopAbs", topabs)):
        monkeypatch.setitem(sys.modules, name, module)


@pytest.mark.parametrize("entrypoint", ["point", "live", "inventory"])
@pytest.mark.parametrize("method", ["__init__", "Perform", "State"])
@pytest.mark.parametrize("error", [MemoryError, RuntimeError])
def test_default_classifier_allocation_propagates_but_native_errors_stay_unknown(
        monkeypatch, entrypoint, method, error):
    _fake_occt(monkeypatch)
    shape = SimpleNamespace(is_valid=True,
                            solids=lambda: [SimpleNamespace(wrapped="OUT")])
    calls = []

    def failure(*args):
        calls.append(args)
        raise error("synthetic native classifier failure")

    classifier = sys.modules["OCP.BRepClass3d"].BRepClass3d_SolidClassifier
    monkeypatch.setattr(classifier, method, failure)

    def evaluate():
        if entrypoint == "point":
            return fw.classify_point(shape, (0, 0, 5))
        evaluator = fw.evaluate if entrypoint == "live" else fw.evaluate_inventory
        return evaluator(shape, _ledger())["status"]

    if error is MemoryError:
        with pytest.raises(MemoryError, match="synthetic native classifier failure"):
            evaluate()
        assert len(calls) == 1
    else:
        assert evaluate() == "unknown"
        assert calls


@pytest.mark.parametrize("states,expected", [
    (["IN"], "material"), (["OUT"], "void"), (["ON"], "boundary"),
    (["UNRESOLVED"], "unknown"), ([], "unknown"),
    (["OUT", "ON"], "unknown"), (["ON", "IN"], "unknown"),
])
def test_lazy_occt_adapter_preserves_boundary_and_rejects_multiple_solids(monkeypatch, states, expected):
    _fake_occt(monkeypatch)
    shape = SimpleNamespace(is_valid=True,
                            solids=lambda: [SimpleNamespace(wrapped=state) for state in states])
    assert fw.classify_point(shape, (0, 0, 0)) == expected


def test_default_evaluation_prepares_each_shape_once_and_bounds_occt_queries(monkeypatch):
    calls = {"construct": 0, "perform": 0}
    _fake_occt(monkeypatch, calls)

    class Shape:
        def __init__(self):
            self.valid_reads = 0
            self.solid_reads = 0

        @property
        def is_valid(self):
            self.valid_reads += 1
            return True

        def solids(self):
            self.solid_reads += 1
            return [SimpleNamespace(wrapped="OUT")]

    candidate, original = Shape(), Shape()
    ledger = _ledger()
    ledger["protected_points"] = _protected("void", (0, 0, 5))["protected_points"]
    report = fw.evaluate(candidate, ledger, baseline=original, baseline_frame="part_datum")
    assert candidate.valid_reads == candidate.solid_reads == 1
    assert original.valid_reads == original.solid_reads == 1
    assert calls["construct"] == 2
    assert calls["perform"] == report["probes_used"] <= fw.MAX_PROBES


def test_invalid_default_shape_stays_unknown_without_classifier_queries(monkeypatch):
    calls = {"construct": 0, "perform": 0}
    _fake_occt(monkeypatch, calls)
    invalid = SimpleNamespace(is_valid=False, solids=lambda: [SimpleNamespace(wrapped="IN")])
    assert fw.evaluate(invalid, _ledger())["status"] == "unknown"
    assert calls == {"construct": 0, "perform": 0}
