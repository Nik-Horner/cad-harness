"""Native analytic measurements of wrapped surfaces; constructed data only."""
import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "vendor_v10"))
bd = pytest.importorskip("build123d")
from cadai.v10.geometry_inspection import inspect
from cadai.v10.ocp_compat import install_shape_list_alias
from cadai.v10.defeaturing import defeature_snippet


def trimmed_cylinder():
    install_shape_list_alias()
    from OCP.Geom import Geom_RectangularTrimmedSurface
    from OCP.BRep import BRep_Tool
    from OCP.BRepTools import BRepTools
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_Sewing, BRepBuilderAPI_MakeSolid
    from OCP.TopoDS import TopoDS
    source = bd.Solid.make_cylinder(10, 20)
    lateral = next(face for face in source.faces() if face.geom_type.name == "CYLINDER")
    trim = Geom_RectangularTrimmedSurface(BRep_Tool.Surface_s(lateral.wrapped),
                                         *BRepTools.UVBounds_s(lateral.wrapped))
    wrapped = BRepBuilderAPI_MakeFace(trim, 1e-7).Face()
    sewing = BRepBuilderAPI_Sewing(1e-6)
    sewing.Add(wrapped)
    for face in source.faces():
        if face.geom_type.name == "PLANE":
            sewing.Add(face.wrapped)
    sewing.Perform()
    return bd.Solid(BRepBuilderAPI_MakeSolid(TopoDS.Shell_s(sewing.SewedShape())).Solid())


def test_valid_trimmed_cylinder_has_native_radius_when_wrapper_returns_none():
    shape = trimmed_cylinder()
    assert shape.is_valid and len(shape.solids()) == 1
    assert shape.volume == pytest.approx(math.pi * 10 ** 2 * 20)
    face = next(face for face in shape.faces() if face.geom_type.name == "CYLINDER")
    assert face.radius is None, "The case must exercise unavailable wrapper data"
    row = inspect(shape, kind="faces", geometry_type="CYLINDER")["rows"][0]
    assert row["radius_mm"] == pytest.approx(10)
    assert row["axis"]["direction"] == pytest.approx([0, 0, 1])
    assert "issues" not in row


def test_defeaturing_selector_measures_trimmed_cylinder_without_none_arithmetic():
    from build123d_mcp.worker import InProcessSession
    shape = trimmed_cylinder()
    session = InProcessSession(library_path=None, allow_all_imports=False,
                               extra_allowed_imports=set(), exec_timeout=0,
                               no_sandbox=False)
    state = session._session
    state.namespace["part"] = shape
    state.namespace["show"](shape, "part")
    result = session.execute(defeature_snippet(surface_type="CYLINDER", radius=10))
    assert "requested faces survived" in result, result
    assert state.namespace["part"] is shape
    assert state.objects["part"] is shape


@pytest.mark.parametrize("kind", ["SPHERE", "TORUS"])
def test_trimmed_sphere_and_torus_retain_their_analytic_radii(kind):
    install_shape_list_alias()
    from OCP.Geom import Geom_RectangularTrimmedSurface, Geom_SphericalSurface, Geom_ToroidalSurface
    from OCP.gp import gp_Ax3, gp_Pnt, gp_Dir
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
    axis = gp_Ax3(gp_Pnt(3, -4, 7), gp_Dir(0, 0, 1))
    base = Geom_SphericalSurface(axis, 5) if kind == "SPHERE" else Geom_ToroidalSurface(axis, 10, 2)
    trim = Geom_RectangularTrimmedSurface(base, 0, math.pi / 2, -math.pi / 4, math.pi / 4)
    face = bd.Face(BRepBuilderAPI_MakeFace(trim, 1e-7).Face())
    assert face.is_valid
    row = inspect(face, kind="faces", geometry_type=kind)["rows"][0]
    assert row["axis"]["direction"] == pytest.approx([0, 0, 1])
    assert "issues" not in row
    if kind == "SPHERE":
        assert face.radius is None
        assert row["radius_mm"] == pytest.approx(5)
    else:
        assert row["radii_mm"] == {"major": pytest.approx(10), "minor": pytest.approx(2)}


def test_trimmed_measurements_follow_the_transformed_surface_frame():
    shape = trimmed_cylinder().rotate(bd.Axis.Y, 90).translate((7, -3, 5))
    row = inspect(shape, kind="faces", geometry_type="CYLINDER")["rows"][0]
    assert row["radius_mm"] == pytest.approx(10)
    assert row["axis"]["direction"] == pytest.approx([1, 0, 0], abs=1e-7)
    origin = row["axis"]["origin"]
    assert origin[1:] == pytest.approx([-3, 5])
