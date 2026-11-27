"""Full MCP countersink routes on independently authored native solids.

No drawing, fixture, model or grading inputs are used. Recognition is a bounded
full-rim feature check, not drawing coverage or a numeric requirement proof.
"""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "vendor_v10"))
bd = pytest.importorskip("build123d")

from cadai.v10.defeature_trial import content_sha256
from cadai.v10.ocp_compat import install_shape_list_alias
from build123d_mcp.worker import InProcessSession


FIELDS = {"location", "axis", "major_diameter", "drill_diameter",
          "included_angle", "depth"}


def authored_countersink():
    block = bd.Solid.make_box(30, 24, 12)
    bore = bd.Solid.make_cylinder(2, 14, bd.Plane(origin=(11, 9, -1)))
    mouth = bd.Solid.make_cone(2, 5, 3, bd.Plane(origin=(11, 9, 9)))
    shape = block.cut(bore).cut(mouth)
    assert shape.is_valid and len(shape.solids()) == 1
    return shape


def trimmed_faces(source, kinds):
    """Wrap native analytic surfaces while preserving internal orientation."""
    install_shape_list_alias()
    from OCP.BRep import BRep_Tool
    from OCP.BRepTools import BRepTools
    from OCP.BRepBuilderAPI import (BRepBuilderAPI_MakeFace,
                                  BRepBuilderAPI_MakeSolid,
                                  BRepBuilderAPI_Sewing)
    from OCP.Geom import Geom_RectangularTrimmedSurface
    from OCP.TopoDS import TopoDS

    before = content_sha256(source)
    sewing = BRepBuilderAPI_Sewing(1e-6)
    for face in source.faces():
        if face.geom_type.name in kinds:
            trim = Geom_RectangularTrimmedSurface(
                BRep_Tool.Surface_s(face.wrapped),
                *BRepTools.UVBounds_s(face.wrapped))
            wrapped = BRepBuilderAPI_MakeFace(trim, 1e-7).Face()
            wrapped.Orientation(face.wrapped.Orientation())
            sewing.Add(wrapped)
        else:
            sewing.Add(face.wrapped)
    sewing.Perform()
    shape = bd.Solid(BRepBuilderAPI_MakeSolid(
        TopoDS.Shell_s(sewing.SewedShape())).Solid())
    assert shape.is_valid and len(shape.solids()) == 1
    assert shape.volume == pytest.approx(source.volume, abs=1e-6)
    assert content_sha256(source) == before
    for face in shape.faces():
        if face.geom_type.name == "CYLINDER" and "CYLINDER" in kinds:
            assert face.radius is None, "must exercise missing wrapper radius"
        if face.geom_type.name == "CONE" and "CONE" in kinds:
            assert face.semi_angle is None, "must exercise missing wrapper angle"
    return shape


def session_for(shape):
    install_shape_list_alias()
    session = InProcessSession(library_path=None, allow_all_imports=False,
                               extra_allowed_imports=set(), exec_timeout=0,
                               no_sandbox=False)
    state = session._session
    state.namespace["part"] = shape
    state.namespace["show"](shape, "part")
    return session


def assert_unchanged(session, shape, before):
    assert content_sha256(shape) == before
    assert session._session.namespace["part"] is shape
    assert session._session.objects["part"] is shape
    assert session._session.current_shape is shape


def assert_record(record, *, transformed=False):
    assert set(record) == FIELDS
    expected_location = [19, 6, -6] if transformed else [11, 9, 12]
    expected_axis = [-1, 0, 0] if transformed else [0, 0, -1]
    assert record["location"] == pytest.approx(expected_location, abs=1e-7)
    assert record["axis"] == pytest.approx(expected_axis, abs=1e-7)
    for field, expected in {"major_diameter": 10, "drill_diameter": 4,
                            "included_angle": 90, "depth": 3}.items():
        assert record[field] == pytest.approx(expected, abs=1e-7)


@pytest.mark.parametrize("kinds,transformed", [
    (set(), False), ({"CYLINDER"}, False), ({"CONE"}, False),
    ({"CYLINDER", "CONE"}, False), ({"CYLINDER", "CONE"}, True),
], ids=["original", "trimmed-cylinder", "trimmed-cone", "both-trimmed",
        "both-trimmed-transformed"])
def test_full_mcp_and_execute_routes_measure_all_native_countersink_fields(kinds, transformed):
    shape = authored_countersink()
    if kinds:
        shape = trimmed_faces(shape, kinds)
    if transformed:
        shape = shape.rotate(bd.Axis.Y, 90).translate((7, -3, 5))
    before = content_sha256(shape)
    session = session_for(shape)

    report = json.loads(session.find_countersinks(object_name="part"))
    assert report["status"] == "complete", report
    assert report["unknowns"] == []
    assert report["count"] == len(report["countersinks"]) == 1
    assert isinstance(report["limits"], str) and report["limits"]
    assert_record(report["countersinks"][0], transformed=transformed)
    assert_unchanged(session, shape, before)

    result = session.execute("inline_countersinks = find_countersinks(part)")
    assert "Error" not in result and "Traceback" not in result, result
    inline = session._session.namespace["inline_countersinks"]
    assert len(inline) == 1
    assert_record(inline[0], transformed=transformed)
    assert_unchanged(session, shape, before)

    spec = {"features": [{"kind": "countersink", "count": 1,
                           "major_diameter_mm": 10, "drill_diameter_mm": 4,
                           "included_angle_deg": 90, "depth_mm": 3}]}
    verification = json.loads(session.verify_spec(spec=json.dumps(spec), object_name="part"))
    assert "error" not in verification, verification
    assert verification["summary"] == {"pass": 1, "fail": 0, "unverified": 0,
                                         "checked": 1, "conforms": True}
    assert verification["conformance"][0]["tier"] == "recognised"
    assert verification["conformance"][0]["found"] == 1
    assert_unchanged(session, shape, before)


def authored_non_countersink(kind):
    if kind == "external_flare":
        stem = bd.Solid.make_cylinder(2, 9, bd.Plane(origin=(11, 9, 0)))
        flare = bd.Solid.make_cone(2, 5, 3, bd.Plane(origin=(11, 9, 9)))
        shape = stem.fuse(flare)
    elif kind == "remote_coaxial_cylinder":
        block = bd.Solid.make_box(30, 24, 12)
        lower_bore = bd.Solid.make_cylinder(2, 8, bd.Plane(origin=(11, 9, -1)))
        upper_recess = bd.Solid.make_cone(2, 5, 3, bd.Plane(origin=(11, 9, 9)))
        shape = block.cut(lower_bore).cut(upper_recess)
    else:
        raise AssertionError(kind)
    assert shape.is_valid and len(shape.solids()) == 1
    assert len(shape.faces().filter_by(bd.GeomType.CYLINDER)) == 1
    assert len(shape.faces().filter_by(bd.GeomType.CONE)) == 1
    return shape


@pytest.mark.parametrize("kind", ["external_flare", "remote_coaxial_cylinder"])
def test_full_mcp_routes_do_not_promote_an_exterior_or_remote_cylinder_to_a_bore(kind):
    shape = authored_non_countersink(kind)
    before = content_sha256(shape)
    session = session_for(shape)
    report = json.loads(session.find_countersinks(object_name="part"))
    assert report["status"] == "complete", report
    assert report["count"] == 0 and report["countersinks"] == []
    assert report["unknowns"] == []
    result = session.execute("inline_countersinks = find_countersinks(part)")
    assert "Error" not in result and "Traceback" not in result, result
    assert session._session.namespace["inline_countersinks"] == []
    spec = {"features": [{"kind": "countersink", "count": 1}]}
    verification = json.loads(session.verify_spec(spec=json.dumps(spec), object_name="part"))
    assert "error" not in verification, verification
    assert verification["conformance"][0]["status"] == "FAIL"
    assert verification["conformance"][0]["found"] == 0
    assert verification["summary"]["conforms"] is False
    assert_unchanged(session, shape, before)


def authored_clipped_bore():
    # Split across the axis, leaving a valid half bore with circular arcs.
    half_space = bd.Solid.make_box(40, 15, 20, bd.Plane(origin=(-5, 9, -1)))
    intersection = authored_countersink().intersect(half_space)
    assert len(intersection) == 1
    shape = intersection[0]
    assert shape.is_valid and len(shape.solids()) == 1
    assert len(shape.faces().filter_by(bd.GeomType.CYLINDER)) == 1
    assert len(shape.faces().filter_by(bd.GeomType.CONE)) == 1
    return shape


@pytest.mark.parametrize("expected_count", [0, 1])
def test_partial_rims_stay_unknown_in_the_full_tool_execute_and_verification_routes(expected_count):
    shape = authored_clipped_bore()
    before = content_sha256(shape)
    session = session_for(shape)
    report = json.loads(session.find_countersinks(object_name="part"))
    assert report["status"] == "unknown", report
    assert report["count"] == 0 and report["countersinks"] == []
    assert isinstance(report["error"], str) and report["error"]
    assert report["unknowns"]
    assert any("full circular rims" in item["reason"] for item in report["unknowns"])
    assert all(type(item["cone_face_index"]) is int for item in report["unknowns"])
    assert_unchanged(session, shape, before)

    result = session.execute("inline_countersinks = find_countersinks(part)")
    assert "RuntimeError" in result and "full circular rims" in result, result
    assert "inline_countersinks" not in session._session.namespace
    assert_unchanged(session, shape, before)

    # An incomplete recognizer must not certify absence from an empty record list.
    spec = {"features": [{"kind": "countersink", "count": expected_count}]}
    verification = json.loads(session.verify_spec(spec=json.dumps(spec), object_name="part"))
    assert "error" not in verification, verification
    assert verification["summary"] == {"pass": 0, "fail": 0, "unverified": 1,
                                         "checked": 0, "conforms": False}
    requirement = verification["conformance"][0]
    assert requirement["status"] == "UNVERIFIED"
    assert requirement["tier"] == "unverified"
    assert any(word in requirement["note"].lower() for word in ("unknown", "incomplete"))
    assert_unchanged(session, shape, before)


def test_mixed_valid_and_partial_rims_do_not_certify_a_matching_partial_inventory():
    good = trimmed_faces(authored_countersink(), {"CYLINDER", "CONE"})
    clipped = authored_clipped_bore().translate((40, 0, 0))
    shape = bd.Compound([good, clipped])
    assert shape.is_valid and len(shape.solids()) == 2
    before = content_sha256(shape)
    session = session_for(shape)

    report = json.loads(session.find_countersinks(object_name="part"))
    assert report["status"] == "unknown", report
    assert report["count"] == len(report["countersinks"]) == 1
    assert_record(report["countersinks"][0])
    assert report["unknowns"] and report["error"]
    assert any("full circular rims" in item["reason"] for item in report["unknowns"])
    assert_unchanged(session, shape, before)

    result = session.execute("inline_countersinks = find_countersinks(part)")
    assert "RuntimeError" in result and "full circular rims" in result, result
    assert "inline_countersinks" not in session._session.namespace
    assert_unchanged(session, shape, before)

    # The requested count matches the retained record, but the inventory is partial.
    spec = {"features": [{"kind": "countersink", "count": 1,
                           "major_diameter_mm": 10, "drill_diameter_mm": 4,
                           "included_angle_deg": 90, "depth_mm": 3}]}
    verification = json.loads(session.verify_spec(spec=json.dumps(spec), object_name="part"))
    assert "error" not in verification, verification
    assert verification["summary"] == {"pass": 0, "fail": 0, "unverified": 1,
                                         "checked": 0, "conforms": False}
    assert verification["conformance"][0]["status"] == "UNVERIFIED"
    assert verification["conformance"][0]["tier"] == "unverified"
    assert_unchanged(session, shape, before)


def test_saved_authored_step_roundtrip_retains_full_tool_and_inline_countersink_fields(tmp_path):
    source = trimmed_faces(authored_countersink(), {"CYLINDER", "CONE"})
    output = tmp_path / "own-countersink.step"
    bd.export_step(source, output)
    saved_bytes = output.read_bytes()
    # STEP export can populate native caches; recognition must preserve this state.
    source_before = content_sha256(source)
    shape = bd.import_step(output)
    assert shape.is_valid and len(shape.solids()) == 1
    assert shape.volume == pytest.approx(source.volume, abs=1e-5)
    before = content_sha256(shape)
    session = session_for(shape)

    report = json.loads(session.find_countersinks(object_name="part"))
    assert report["status"] == "complete", report
    assert report["unknowns"] == []
    assert report["count"] == len(report["countersinks"]) == 1
    assert_record(report["countersinks"][0])
    result = session.execute("inline_countersinks = find_countersinks(part)")
    assert "Error" not in result and "Traceback" not in result, result
    inline = session._session.namespace["inline_countersinks"]
    assert len(inline) == 1
    assert_record(inline[0])

    spec = {"features": [{"kind": "countersink", "count": 1,
                           "major_diameter_mm": 10, "drill_diameter_mm": 4,
                           "included_angle_deg": 90, "depth_mm": 3}]}
    verification = json.loads(session.verify_spec(spec=json.dumps(spec), object_name="part"))
    assert "error" not in verification, verification
    assert verification["summary"] == {"pass": 1, "fail": 0, "unverified": 0,
                                         "checked": 1, "conforms": True}
    assert verification["conformance"][0]["tier"] == "recognised"
    assert_unchanged(session, shape, before)
    assert content_sha256(source) == source_before
    assert output.read_bytes() == saved_bytes


def authored_filled_compound():
    def cavity():
        bore = bd.Solid.make_cylinder(3, 8, bd.Plane(origin=(11, 9, 0)))
        flare = bd.Solid.make_cone(3, 5, 2, bd.Plane(origin=(11, 9, 8)))
        return bore.fuse(flare)

    plain = bd.Solid.make_box(30, 24, 10)
    cut_tool = cavity()
    open_block = plain.cut(cut_tool)
    filler = cavity()
    assert not filler.wrapped.IsSame(cut_tool.wrapped)
    assert not any(a.wrapped.IsSame(b.wrapped)
                   for a in open_block.edges() for b in filler.edges())
    shape = bd.Compound([open_block, filler])
    assert shape.is_valid and len(shape.solids()) == 2
    assert open_block.is_valid and filler.is_valid

    # The actual selected material fills the cavity, despite separate native faces.
    fused = open_block.fuse(filler)
    assert fused.is_valid and len(fused.solids()) == 1
    assert fused.volume == pytest.approx(plain.volume, abs=1e-7)
    for first, second in ((fused, plain), (plain, fused)):
        difference = first.cut(second)
        assert difference.volume == pytest.approx(0, abs=1e-7)
        assert len(difference.solids()) == 0
    return shape


@pytest.mark.parametrize("expected_count", [0, 1])
def test_fresh_topology_filler_keeps_selected_material_context_unknown_in_all_routes(expected_count):
    shape = authored_filled_compound()
    # Establish preservation after the semantic Boolean checks populate native caches.
    before = content_sha256(shape)
    session = session_for(shape)
    report = json.loads(session.find_countersinks(object_name="part"))
    assert report["status"] == "unknown", report
    assert isinstance(report["error"], str) and report["error"]
    assert report["unknowns"]
    assert any("selected material context" in item["reason"]
               for item in report["unknowns"])
    assert_unchanged(session, shape, before)

    result = session.execute("inline_countersinks = find_countersinks(part)")
    assert "RuntimeError" in result and "selected material context" in result, result
    assert "inline_countersinks" not in session._session.namespace
    assert_unchanged(session, shape, before)

    spec = {"features": [{"kind": "countersink", "count": expected_count}]}
    verification = json.loads(session.verify_spec(spec=json.dumps(spec), object_name="part"))
    assert "error" not in verification, verification
    assert verification["summary"] == {"pass": 0, "fail": 0, "unverified": 1,
                                         "checked": 0, "conforms": False}
    requirement = verification["conformance"][0]
    assert requirement["status"] == "UNVERIFIED"
    assert requirement["tier"] == "unverified"
    assert any(word in requirement["note"].lower() for word in ("unknown", "incomplete"))
    assert_unchanged(session, shape, before)
