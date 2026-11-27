"""Independent constructed controls for owned native countersink recognition."""
import math
from pathlib import Path
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "vendor_v10"))
bd = pytest.importorskip("build123d")
from cadai.v10 import countersinks
from cadai.v10.ocp_compat import install_shape_list_alias


@pytest.fixture(autouse=True)
def native_compatibility():
    install_shape_list_alias()


def bore(*, minor=3, major=5, height=10, cone_depth=2):
    body = bd.Solid.make_box(20, 20, height).translate((-10, -10, 0))
    shaft = bd.Solid.make_cylinder(minor, height - cone_depth)
    flare = bd.Solid.make_cone(minor, major, cone_depth).translate((0, 0, height - cone_depth))
    return body.cut(shaft.fuse(flare))


def cavity():
    # Every invocation constructs independent native topology.
    return bd.Solid.make_cylinder(3, 8).fuse(bd.Solid.make_cone(3, 5, 2).translate((0, 0, 8)))


def filled_compound():
    body = bd.Solid.make_box(20, 20, 10).translate((-10, -10, 0)).cut(cavity())
    return bd.Compound([body, cavity()])


def trimmed(shape, types):
    from OCP.BRep import BRep_Tool
    from OCP.BRepTools import BRepTools
    from OCP.BRepBuilderAPI import (BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeSolid,
                                    BRepBuilderAPI_Sewing)
    from OCP.Geom import Geom_RectangularTrimmedSurface
    from OCP.TopoDS import TopoDS

    sewing = BRepBuilderAPI_Sewing(1e-6)
    for face in shape.faces():
        native = face.wrapped
        if face.geom_type.name in types:
            surface = Geom_RectangularTrimmedSurface(BRep_Tool.Surface_s(native),
                                                     *BRepTools.UVBounds_s(native))
            replacement = BRepBuilderAPI_MakeFace(surface, 1e-7).Face()
            replacement.Orientation(native.Orientation())
            native = replacement
        sewing.Add(native)
    sewing.Perform()
    result = bd.Solid(BRepBuilderAPI_MakeSolid(TopoDS.Shell_s(sewing.SewedShape())).Solid())
    assert result.is_valid and len(result.solids()) == 1
    assert result.volume == pytest.approx(shape.volume)
    return result


def record(shape):
    report = countersinks.countersink_report(shape)
    assert report["complete"] is True, report
    assert report["unknowns"] == []
    assert len(report["records"]) == 1
    assert countersinks.recognise_countersinks(shape) == report["records"]
    return report["records"][0]


@pytest.mark.parametrize("surfaces", [set(), {"CYLINDER"}, {"CONE"}, {"CYLINDER", "CONE"}])
def test_genuine_bore_reads_native_parameters_even_when_wrappers_are_trimmed(surfaces):
    shape = bore()
    if surfaces:
        shape = trimmed(shape, surfaces)
    if "CYLINDER" in surfaces:
        assert next(face for face in shape.faces() if face.geom_type.name == "CYLINDER").radius is None
    if "CONE" in surfaces:
        assert next(face for face in shape.faces() if face.geom_type.name == "CONE").semi_angle is None
    item = record(shape)
    assert set(item) == {"location", "axis", "major_diameter", "drill_diameter", "included_angle", "depth"}
    assert item["location"] == pytest.approx([0, 0, 10])
    assert item["axis"] == pytest.approx([0, 0, -1])
    assert item["major_diameter"] == pytest.approx(10)
    assert item["drill_diameter"] == pytest.approx(6)
    assert item["included_angle"] == pytest.approx(90)
    assert item["depth"] == pytest.approx(2)


@pytest.mark.parametrize("surfaces", [set(), {"CYLINDER", "CONE"}])
def test_native_records_follow_a_rotated_and_translated_material_frame(surfaces):
    shape = bore()
    if surfaces:
        shape = trimmed(shape, surfaces)
    shape = shape.rotate(bd.Axis.Y, 37).translate((17, -8, 6))
    item = record(shape)
    angle = math.radians(37)
    assert item["location"] == pytest.approx([17 + 10 * math.sin(angle), -8, 6 + 10 * math.cos(angle)])
    assert item["axis"] == pytest.approx([-math.sin(angle), 0, -math.cos(angle)])
    assert item["drill_diameter"] == pytest.approx(6)
    assert item["major_diameter"] == pytest.approx(10)
    assert item["depth"] == pytest.approx(2)


def test_external_shaft_transition_has_the_same_analytic_rims_but_is_not_a_bore():
    shape = bd.Solid.make_cylinder(3, 5).fuse(bd.Solid.make_cone(3, 5, 2).translate((0, 0, 5)))
    assert shape.is_valid and shape.is_inside((0, 0, 4))
    assert len(shape.faces().filter_by(bd.GeomType.CONE)) == 1
    report = countersinks.countersink_report(shape)
    assert report["complete"] and report["records"] == report["unknowns"] == []
    assert countersinks.recognise_countersinks(shape) == []


def test_remote_counterbore_cannot_supply_the_drill_diameter_of_an_unconnected_cone():
    body = bd.Solid.make_box(20, 20, 10).translate((-10, -10, 0))
    shaft = bd.Solid.make_cylinder(2, 10)
    remote_counterbore = bd.Solid.make_cylinder(3, 2)
    flare = bd.Solid.make_cone(3, 5, 2).translate((0, 0, 8))
    shape = body.cut(shaft.fuse(remote_counterbore).fuse(flare))
    assert shape.is_valid and len(shape.solids()) == 1
    # The Ø4 shaft is actually connected through the upper shoulder. A remote
    # Ø6 bottom counterbore must not falsely make this a simple Ø6 drilled seat.
    assert shape.is_inside((2.5, 0, 5)) and not shape.is_inside((2.5, 0, 1))
    report = countersinks.countersink_report(shape)
    assert report["complete"] and report["records"] == report["unknowns"] == []


def test_half_bore_circular_arcs_are_unknown_instead_of_complete_rims():
    shape = bore().cut(bd.Solid.make_box(20, 30, 20).translate((0, -15, -5)))
    assert shape.is_valid and len(shape.solids()) == 1
    cone = shape.faces().filter_by(bd.GeomType.CONE)[0]
    circles = cone.edges().filter_by(bd.GeomType.CIRCLE)
    assert len(circles) == 2 and all(not edge.is_closed for edge in circles)
    assert all(edge.length / edge.radius == pytest.approx(math.pi) for edge in circles)
    report = countersinks.countersink_report(shape)
    assert not report["complete"] and report["records"] == []
    assert len(report["unknowns"]) == 1
    assert isinstance(report["unknowns"][0]["cone_face_index"], int)
    assert shape.faces()[report["unknowns"][0]["cone_face_index"]].wrapped.IsSame(cone.wrapped)
    assert "full circular rims" in report["unknowns"][0]["reason"]
    with pytest.raises(RuntimeError, match="unknown.*full circular rims"):
        countersinks.recognise_countersinks(shape)


def test_a_point_cone_is_a_confirmed_negative():
    shape = bd.Solid.make_cone(5, 0, 4)
    assert shape.is_valid
    report = countersinks.countersink_report(shape)
    assert report["complete"] and report["records"] == report["unknowns"] == []


def test_valid_material_without_cones_is_a_scoped_complete_empty_scan():
    report = countersinks.countersink_report(bd.Solid.make_box(4, 5, 6))
    assert report["complete"] and report["records"] == report["unknowns"] == []
    assert "does not establish" in report["limits"]
    assert "saved-candidate completion" in report["limits"]


@pytest.mark.parametrize("shape", [None, bd.Face.make_rect(4, 5), bd.Solid.make_cylinder(3, 5).shell()])
def test_unavailable_or_nonmaterial_input_remains_unknown(shape):
    report = countersinks.countersink_report(shape)
    assert not report["complete"] and report["records"] == []
    assert report["unknowns"][0]["cone_face_index"] is None
    with pytest.raises(RuntimeError, match="unknown"):
        countersinks.recognise_countersinks(shape)


@pytest.mark.parametrize("tolerance", [float("nan"), float("inf"), -1])
def test_unreadable_native_tolerance_cannot_produce_an_empty_complete_scan(monkeypatch, tolerance):
    from OCP.BRep import BRep_Tool

    shape = bore()
    monkeypatch.setattr(BRep_Tool, "Tolerance_s", lambda native: tolerance)
    report = countersinks.countersink_report(shape)
    assert not report["complete"] and report["records"] == []
    assert "tolerance" in report["unknowns"][0]["reason"] or "finite number" in report["unknowns"][0]["reason"]
    with pytest.raises(RuntimeError, match="unknown"):
        countersinks.recognise_countersinks(shape)


@pytest.mark.parametrize("radius", [float("nan"), float("inf"), 0, -1])
def test_unreadable_incident_native_radius_remains_unknown(monkeypatch, radius):
    from OCP.gp import gp_Cylinder

    shape = bore()
    monkeypatch.setattr(gp_Cylinder, "Radius", lambda native: radius)
    report = countersinks.countersink_report(shape)
    assert not report["complete"] and report["records"] == []
    assert "radius" in report["unknowns"][0]["reason"] or "finite number" in report["unknowns"][0]["reason"]
    with pytest.raises(RuntimeError, match="unknown"):
        countersinks.recognise_countersinks(shape)


def test_native_read_error_is_an_explicit_unknown_with_bounded_reason(monkeypatch):
    shape = bore()
    marker = "native read unavailable " + "x" * 400

    def failed_read(*args):
        raise OSError(marker)

    monkeypatch.setattr(countersinks, "_record", failed_read)
    report = countersinks.countersink_report(shape)
    assert not report["complete"] and report["records"] == []
    assert report["unknowns"][0]["reason"] == marker[:240]
    with pytest.raises(RuntimeError, match="unknown.*native read unavailable"):
        countersinks.recognise_countersinks(shape)


def test_memory_error_propagates_instead_of_becoming_recognition_data(monkeypatch):
    shape = bore()

    def exhausted(*args):
        raise MemoryError("native allocation refused")

    monkeypatch.setattr(countersinks, "_record", exhausted)
    with pytest.raises(MemoryError, match="allocation refused"):
        countersinks.countersink_report(shape)


@pytest.mark.parametrize("stations", [(0, 1e-7), (-1e-8, 1e-8), (0, -1e-7)])
def test_native_axial_precision_cannot_turn_an_unresolved_extent_into_absence(stations):
    with pytest.raises(ValueError, match="extent cannot be resolved"):
        countersinks._bore_extent(stations, 1e-7)


@pytest.mark.parametrize("stations,expected", [((0, 2), True), ((0, -2), False),
                                             ((-2, 0), False), ((2, 0), True)])
def test_native_axial_direction_needs_a_resolved_extent_from_the_incident_rim(stations, expected):
    assert countersinks._bore_extent(stations, 1e-7) is expected


def test_native_axial_extent_without_a_rim_endpoint_remains_unknown():
    with pytest.raises(ValueError, match="does not begin at the minor rim"):
        countersinks._bore_extent((-2, 3), 1e-7)


def test_native_owner_index_distinguishes_instances_sharing_geometry_at_different_locations():
    from OCP.TopoDS import TopoDS

    first = bore()
    second = bd.Solid(TopoDS.Solid_s(first.wrapped.Moved(bd.Location((30, 0, 0)).wrapped)))
    assert first.wrapped.IsPartner(second.wrapped)
    assert not first.wrapped.IsSame(second.wrapped)
    shape = bd.Compound([first, second])
    report = countersinks.countersink_report(shape)
    assert report["complete"] and report["unknowns"] == []
    assert len(report["records"]) == 2
    assert report["records"][0]["location"] == pytest.approx([0, 0, 10])
    assert report["records"][1]["location"] == pytest.approx([30, 0, 10])


def test_native_owner_index_rejects_a_candidate_with_ambiguous_owning_solids():
    from types import SimpleNamespace

    solid = bore()
    selected = SimpleNamespace(is_valid=True, faces=solid.faces, solids=lambda: [solid, solid])
    report = countersinks.countersink_report(selected)
    assert not report["complete"] and report["records"] == []
    assert len(report["unknowns"]) == 1
    assert "unambiguous owning solid" in report["unknowns"][0]["reason"]
    with pytest.raises(RuntimeError, match="unknown.*owning solid"):
        countersinks.recognise_countersinks(selected)


def test_native_owner_index_rejects_material_with_additional_free_faces():
    shape = bd.Compound([bore(), bd.Face.make_rect(4, 5).translate((40, 0, 20))])
    assert shape.is_valid and len(shape.solids()) == 1
    report = countersinks.countersink_report(shape)
    assert not report["complete"] and report["records"] == []
    assert report["unknowns"][0]["cone_face_index"] is None
    assert "faces outside material solids" in report["unknowns"][0]["reason"]


def test_native_owner_index_rejects_a_selected_census_missing_an_owned_face():
    from types import SimpleNamespace

    solid = bore()
    selected = SimpleNamespace(is_valid=True, faces=lambda: list(solid.faces())[:-1],
                               solids=lambda: [solid])
    report = countersinks.countersink_report(selected)
    assert not report["complete"] and report["records"] == []
    assert "missing from the selected native census" in report["unknowns"][0]["reason"]


def test_fresh_topology_filler_cannot_leave_a_supported_bore_in_the_selected_material():
    from cadai.v10.defeature_trial import content_sha256

    shape = filled_compound()
    body, filler = shape.solids()
    assert shape.is_valid and len(shape.solids()) == 2
    assert not any(first.wrapped.IsSame(second.wrapped) for first in body.faces() for second in filler.faces())
    union = body.fuse(filler)
    assert union.is_valid and union.volume == pytest.approx(4000)
    assert len(union.faces().filter_by(bd.GeomType.CONE)) == 0
    before = content_sha256(shape)
    report = countersinks.countersink_report(shape)
    assert not report["complete"] and report["records"] == []
    assert any("selected material context" in item["reason"] for item in report["unknowns"])
    with pytest.raises(RuntimeError, match="unknown.*selected material context"):
        countersinks.recognise_countersinks(shape)
    assert content_sha256(shape) == before


@pytest.mark.parametrize("boundary", ["cone", "cylinder"])
def test_selected_angular_sector_between_probe_directions_still_blocks_the_full_boundary(boundary):
    from cadai.v10.defeature_trial import content_sha256

    body = bore()
    if boundary == "cone":
        blocker = bd.Solid.make_cone(3, 5, 2, angle=12).translate((0, 0, 8))
        radius, height = 4, 9
    else:
        blocker = bd.Solid.make_cylinder(3, 6, angle=12)
        radius, height = 3, 4
    assert blocker.is_valid
    # All four finite wall witnesses miss this 0-12° material sector. A full
    # native boundary-to-solid distance must still expose its contact.
    for fraction in (.125, .375, .625, .875):
        angle = math.tau * fraction
        assert not blocker.is_inside(((radius - 2e-6) * math.cos(angle),
                                      (radius - 2e-6) * math.sin(angle), height))
    shape = bd.Compound([body, blocker])
    assert shape.is_valid
    before = content_sha256(shape)
    report = countersinks.countersink_report(shape)
    assert not report["complete"] and report["records"] == []
    assert any("selected material context" in item["reason"] for item in report["unknowns"])
    assert content_sha256(shape) == before


@pytest.mark.parametrize("failure", ["not_done", "nonfinite", "unreadable"])
def test_failed_native_context_clearance_cannot_certify_a_complete_count(monkeypatch, failure):
    import OCP.BRepExtrema as native

    class FailedDistance:
        def __init__(self, *args):
            pass

        def IsDone(self):
            return failure != "not_done"

        def InnerSolution(self):
            return False

        def Value(self):
            if failure == "unreadable":
                raise OSError("native distance unavailable")
            return float("nan")

    shape = filled_compound()
    monkeypatch.setattr(native, "BRepExtrema_DistShapeShape", FailedDistance)
    report = countersinks.countersink_report(shape)
    assert not report["complete"] and report["records"] == []
    assert any("selected material context" in item["reason"] for item in report["unknowns"])
    with pytest.raises(RuntimeError, match="unknown.*selected material context"):
        countersinks.recognise_countersinks(shape)


def test_recognition_does_not_mutate_the_selected_topology_or_geometry():
    from cadai.v10.defeature_trial import content_sha256

    shape = trimmed(bore(), {"CYLINDER", "CONE"})
    digest = content_sha256(shape)
    faces = list(shape.faces())
    volume = shape.volume
    record(shape)
    assert content_sha256(shape) == digest
    assert shape.volume == volume
    assert all(first.wrapped.IsSame(second.wrapped) for first, second in zip(faces, shape.faces()))
