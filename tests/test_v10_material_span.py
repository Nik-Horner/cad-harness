"""Bounded material-line readings on independently constructed native solids."""
import copy
import json
import math
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from cadai.v10.material_span import evaluate_member


@pytest.fixture
def bd():
    return pytest.importorskip("build123d")


def member(intervals=None, **changes):
    result = {"id": "authored-span", "origin": [0,6,5], "axis": [1,0,0],
              "range": [-1,21], "material_intervals": [[0,8],[12,20]] if intervals is None else intervals,
              "tolerance_mm": .01}
    result.update(changes)
    return result


def slotted(bd, *, start=8, width=4):
    block = bd.Solid.make_box(20,12,10)
    cutter = bd.Solid.make_box(width,6,12,plane=bd.Plane(origin=(start,3,-1)))
    return block.cut(cutter)


def test_correct_non_circular_slot_position_width_and_depth(bd):
    shape = slotted(bd)
    across = evaluate_member(shape, member())
    assert across["status"] == "sampled_consistent", across
    assert across["dimensional_check"]["observed"]["material_intervals"] == [[0,8],[12,20]]
    through = evaluate_member(shape, member([], origin=[10,6,0],axis=[0,0,1],range=[-1,11]))
    assert through["status"] == "sampled_consistent", through
    assert through["dimensional_check"]["observed"]["native_hit_count"] == 0
    assert through["dimensional_check"]["observed"]["material_intervals"] == []
    assert "not full shape" in through["limits"]


@pytest.mark.parametrize("start,width", [(9,4),(8,5),(7,4)])
def test_wrong_slot_location_or_width_is_contradicted(bd, start, width):
    report = evaluate_member(slotted(bd,start=start,width=width),member())
    assert report["status"] == "contradicted", report
    assert report["dimensional_check"]["observed"]["status"] == "resolved"


def test_small_rectangular_slot_detail_uses_source_precision_not_circle_proxy(bd):
    expected = member([[0,8],[8.02,20]],origin=[0,3.025,5],tolerance_mm=.0001)
    block = bd.Solid.make_box(20,12,10)
    cutter = bd.Solid.make_box(.02,.05,12,plane=bd.Plane(origin=(8,3,-1)))
    report = evaluate_member(block.cut(cutter),expected)
    assert report["status"] == "sampled_consistent", report
    wrong = bd.Solid.make_box(.03,.05,12,plane=bd.Plane(origin=(8,3,-1)))
    assert evaluate_member(block.cut(wrong),expected)["status"] == "contradicted"


@pytest.mark.parametrize("floor,status", [(7,"sampled_consistent"),(6,"contradicted"),(0,"contradicted")])
def test_rectangular_blind_recess_depth_and_floor(bd, floor, status):
    block = bd.Solid.make_box(20,12,10)
    cutter = bd.Solid.make_box(4,6,11-floor,plane=bd.Plane(origin=(8,3,floor)))
    expected = member([[3,10]],origin=[10,6,10],axis=[0,0,-1],range=[-1,11])
    report = evaluate_member(block.cut(cutter),expected)
    assert report["status"] == status, report


def test_independent_lines_resolve_a_stepped_wall_without_global_thickness_claim(bd):
    block = bd.Solid.make_box(20,12,10)
    cut = bd.Solid.make_box(18,20,8,plane=bd.Plane(origin=(4,-4,3)))
    shape = block.cut(cut)
    upper = evaluate_member(shape,member([[0,4]],origin=[0,6,6]))
    lower = evaluate_member(shape,member([[0,20]],origin=[0,6,1]))
    assert upper["status"] == lower["status"] == "sampled_consistent"


def test_enclosed_void_differs_from_filled_body_with_identical_outer_bounds(bd):
    block=bd.Solid.make_box(20,12,10)
    cavity=bd.Solid.make_box(8,6,6,plane=bd.Plane(origin=(6,3,2)))
    hollow=block.cut(cavity)
    assert hollow.bounding_box().min == block.bounding_box().min
    assert hollow.bounding_box().max == block.bounding_box().max
    expected=member([[0,2],[8,10]],origin=[10,6,0],axis=[0,0,1],range=[-1,11])
    hollow_report=evaluate_member(hollow,expected)
    filled_report=evaluate_member(block,expected)
    assert hollow_report["status"] == "sampled_consistent",hollow_report
    assert filled_report["status"] == "contradicted",filled_report
    assert hollow_report["dimensional_check"]["observed"]["material_intervals"] == [[0,2],[8,10]]
    assert filled_report["dimensional_check"]["observed"]["material_intervals"] == [[0,10]]


def test_authored_rigid_transform_preserves_station_readings(bd):
    cy,sy,cz,sz = math.cos(math.radians(30)),math.sin(math.radians(30)),math.cos(math.radians(37)),math.sin(math.radians(37))
    def rotate(value):
        x,y,z=value
        x,z=cy*x+sy*z,-sy*x+cy*z
        return [cz*x-sz*y,sz*x+cz*y,z]
    shift=[13,-20,4]
    shape=slotted(bd).rotate(bd.Axis.Y,30).rotate(bd.Axis.Z,37).translate(shift)
    origin=[value+delta for value,delta in zip(rotate([0,6,5]),shift)]
    expected=member(origin=origin,axis=rotate([1,0,0]))
    report=evaluate_member(shape,expected)
    assert report["status"] == "sampled_consistent",report
    wrong=member(origin=[origin[0]+1,origin[1],origin[2]],axis=rotate([1,0,0]))
    assert evaluate_member(shape,wrong)["status"] == "contradicted"


@pytest.mark.parametrize("origin", [[0,0,5],[0,0,0]])
def test_face_coincident_and_edge_lines_remain_unknown(bd, origin):
    shape=bd.Solid.make_box(20,12,10)
    report=evaluate_member(shape,member([[0,20]],origin=origin))
    assert report["status"] == "unknown",report
    assert "boundary or edge" in report["reason"]
    assert report["dimensional_check"]["observed"]["status"] == "unknown"


def test_tangent_native_hit_is_unknown(bd):
    report=evaluate_member(bd.Solid.make_sphere(5),member([],origin=[0,5,0],range=[-6,6]))
    assert report["status"] == "unknown" and "tangent" in report["reason"]


def test_hits_near_actual_range_endpoints_and_under_resolved_material_are_unknown(bd):
    block=bd.Solid.make_box(20,12,10)
    report=evaluate_member(block,member([],range=[0,21]))
    assert report["status"] == "unknown" and "bounded-line endpoint" in report["reason"]
    thin=bd.Solid.make_box(20,12,2e-6)
    report=evaluate_member(thin,member([],origin=[5,5,0],axis=[0,0,1],range=[-1,1]))
    assert report["status"] == "unknown" and "crossings" in report["reason"]


def test_large_native_tolerance_is_usable_only_under_resolved_source_allowance(bd):
    from OCP.BRep import BRep_Builder
    block=bd.Solid.make_box(20,12,10)
    builder=BRep_Builder()
    for face in block.faces():
        builder.UpdateFace(face.wrapped,1e-4)
    expected=member([[0,20]])
    report=evaluate_member(block,expected)
    assert report["status"] == "sampled_consistent",report
    assert report["dimensional_check"]["observed"]["effective_query_tolerance_mm"] >= 1e-4
    tight=member([[0,20]],tolerance_mm=.0001)
    unknown=evaluate_member(block,tight)
    assert unknown["status"] == "unknown" and "native query resolution" in unknown["reason"]


def test_native_endpoint_uncertainty_cannot_approve_source_tolerance_boundary(bd):
    block=bd.Solid.make_box(20,12,10)
    exact_boundary=member([[.01,20]],tolerance_mm=.01)
    report=evaluate_member(block,exact_boundary)
    assert report["status"] == "unknown",report
    assert "straddles" in report["reason"]


def test_empty_void_result_is_distinct_from_unfinished_or_missing_intersections(bd,monkeypatch):
    import OCP.IntCurvesFace as native
    shape=slotted(bd)
    empty=member([],origin=[10,6,0],axis=[0,0,1],range=[-1,11])
    assert evaluate_member(shape,empty)["status"] == "sampled_consistent"
    class Unfinished:
        def Load(self,*args): pass
        def Perform(self,*args): pass
        def IsDone(self): return False
    monkeypatch.setattr(native,"IntCurvesFace_ShapeIntersector",Unfinished)
    report=evaluate_member(shape,empty)
    assert report["status"] == "unknown" and "did not complete" in report["reason"]
    assert "material_intervals" not in report["dimensional_check"]["observed"]
    class Missing(Unfinished):
        def IsDone(self): return True
        def NbPnt(self): return 0
    monkeypatch.setattr(native,"IntCurvesFace_ShapeIntersector",Missing)
    missing=evaluate_member(shape,member())
    assert missing["status"] == "unknown" and "inconsistent" in missing["reason"]


def test_intersection_and_every_classification_consume_member_query_budget(bd):
    shape=slotted(bd)
    expected=member([],origin=[10,6,0],axis=[0,0,1],range=[-1,11])
    incomplete=evaluate_member(shape,expected,query_budget=5)
    assert incomplete["status"] == "unknown" and incomplete["budget_exhausted"] is True
    assert incomplete["probes_used"] == 5
    assert "material_intervals" not in incomplete["dimensional_check"]["observed"]
    complete=evaluate_member(shape,expected,query_budget=6)
    assert complete["status"] == "sampled_consistent" and complete["probes_used"] == 6
    assert complete["budget_exhausted"] is False


def test_zero_remaining_budget_returns_unknown_without_native_calls(monkeypatch):
    import cadai.v10.material_span as module
    def must_not_run(shape):
        raise AssertionError("zero-budget call attempted native geometry work")
    monkeypatch.setattr(module,"_native_shape",must_not_run)
    report=module.evaluate_member(object(),member(),query_budget=0)
    assert report["status"] == "unknown" and report["budget_exhausted"] is True
    assert report["probes_used"] == 0
    assert "exhausted before intersection" in report["reason"]


def test_truncated_native_hit_inventory_cannot_become_empty_success(bd,monkeypatch):
    import OCP.IntCurvesFace as native
    class Excessive:
        def Load(self,*args): pass
        def Perform(self,*args): pass
        def IsDone(self): return True
        def NbPnt(self): return 129
    monkeypatch.setattr(native,"IntCurvesFace_ShapeIntersector",Excessive)
    report=evaluate_member(slotted(bd),member())
    assert report["status"] == "unknown" and "hit budget" in report["reason"]


def test_invalid_extra_and_multiple_geometry_remains_unknown(bd):
    block=bd.Solid.make_box(20,12,10)
    extra=bd.Face.make_rect(2,2,plane=bd.Plane(origin=(30,0,0)))
    for shape in (None,extra,bd.Compound([block,extra]),bd.Compound([block,block.translate((30,0,0))])):
        assert evaluate_member(shape,member())["status"] == "unknown"


def test_single_solid_compound_and_step_round_trip_are_supported_without_mutation(bd,tmp_path):
    shape=slotted(bd)
    path=tmp_path/"constructed-slot.step"
    bd.export_step(shape,path)
    before=path.read_bytes()
    expected=member()
    source=copy.deepcopy(expected)
    candidate=bd.import_step(path)
    report=evaluate_member(candidate,expected)
    assert report["status"] == "sampled_consistent",report
    assert path.read_bytes() == before and expected == source
    assert evaluate_member(bd.Compound([shape]),expected)["status"] == "sampled_consistent"
    json.dumps(report,allow_nan=False)


@pytest.mark.parametrize("changes", [{"origin":[1e16,6,5]}, {"axis":[0,0,0]}, {"tolerance_mm":4e-6},
                                      {"material_intervals":None}, {"range":[1,1]}, {"unknown":1}])
def test_unresolvable_or_malformed_source_readings_stay_unknown(bd,changes):
    report=evaluate_member(slotted(bd),member(**changes))
    assert report["status"] == "unknown" and report["reason"]


def test_module_import_is_lazy_and_memory_failures_are_not_hidden(bd,monkeypatch):
    code=("import sys;sys.path.insert(0,"+repr(str(ROOT/"src"))+");"
          "import cadai.v10.material_span;assert 'OCP' not in sys.modules and 'build123d' not in sys.modules")
    result=subprocess.run([sys.executable,"-P","-c",code],capture_output=True,text=True)
    assert result.returncode == 0,result.stderr
    import cadai.v10.material_span as module
    def fail(shape): raise MemoryError("native allocation")
    monkeypatch.setattr(module,"_native_shape",fail)
    with pytest.raises(MemoryError):
        module.evaluate_member(slotted(bd),member())
