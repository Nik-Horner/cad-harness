"""Owned numerical-volume checks using constructed solids only."""
import math
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from cadai.v10.material_measure import REQUESTED_RELATIVE_ERROR, measure


@pytest.fixture
def bd():
    return pytest.importorskip("build123d")


def constructed_loft(bd, scale=1):
    wires = [bd.Wire.make_circle(radius*scale,
                                plane=bd.Plane(origin=(x*scale, y*scale, z*scale)))
             for radius, x, y, z in [(10, 0, 0, 0), (12, 2, 1, 4),
                                    (8, -1, 1, 12), (11, 0, 0, 20)]]
    return bd.Solid.make_loft(wires)


@pytest.mark.parametrize("kind", ["box", "sphere", "torus", "bore", "closed_cavity"])
def test_analytic_volumes_and_known_voids(bd, kind):
    block = bd.Solid.make_box(20, 16, 8)
    if kind == "box":
        shape, expected = block, 20*16*8
    elif kind == "sphere":
        shape, expected = bd.Solid.make_sphere(5), 4*math.pi*5**3/3
    elif kind == "torus":
        shape, expected = bd.Solid.make_torus(10, 2), 2*math.pi**2*10*2**2
    elif kind == "bore":
        drill = bd.Solid.make_cylinder(2, 12, plane=bd.Plane(origin=(5, 8, -2)))
        shape, expected = block.cut(drill), 20*16*8-math.pi*2**2*8
    else:
        void = bd.Solid.make_sphere(2, plane=bd.Plane(origin=(10, 8, 4)))
        shape, expected = block.cut(void), 20*16*8-4*math.pi*2**3/3
    report = measure(shape)
    assert report["volume_mm3"] == pytest.approx(expected, abs=1e-9)
    assert report["solid_count"] == 1
    assert report["precision_achieved"] is True
    assert 0 <= report["estimated_relative_error"] <= REQUESTED_RELATIVE_ERROR
    assert "Boolean construction" in report["limits"]


@pytest.mark.parametrize("round_trip", [False, True])
def test_split_loft_recovers_numerical_reconciliation_without_relaxing_tolerance(bd, tmp_path, round_trip):
    from cadai.v10.edit_preservation import _cut
    baseline = constructed_loft(bd)
    drill = bd.Solid.make_cylinder(1.4, 40, plane=bd.Plane(origin=(2, 8, -10)))
    candidate = baseline.cut(drill)
    if round_trip:
        path = tmp_path / "constructed-loft.step"
        bd.export_step(candidate, path)
        candidate = bd.import_step(path)
    removed, added = _cut(baseline, candidate), _cut(candidate, baseline)
    default_residual = candidate.volume-baseline.volume-added.volume+removed.volume
    assert abs(default_residual) > 1e-3
    reports = [measure(shape) for shape in (baseline, candidate, removed, added)]
    values = [report["volume_mm3"] for report in reports]
    residual = values[1]-values[0]-values[3]+values[2]
    estimated = math.fsum(report["estimated_absolute_error_mm3"] for report in reports)
    assert all(report["precision_achieved"] for report in reports)
    assert abs(residual)+estimated < 1e-6


def test_better_quadrature_does_not_hide_a_remaining_native_boolean_discrepancy(bd):
    from cadai.v10.edit_preservation import _cut
    baseline = constructed_loft(bd, 10)
    drill = bd.Solid.make_cylinder(14, 400, plane=bd.Plane(origin=(20, 80, -100)))
    candidate = baseline.cut(drill)
    removed, added = _cut(baseline, candidate), _cut(candidate, baseline)
    reports = [measure(shape) for shape in (baseline, candidate, removed, added)]
    values = [report["volume_mm3"] for report in reports]
    residual = values[1]-values[0]-values[3]+values[2]
    assert all(report["precision_achieved"] for report in reports)
    assert abs(residual) > 1e-6
    assert math.fsum(report["estimated_absolute_error_mm3"] for report in reports) < abs(residual)


def test_multi_solid_difference_and_empty_compound(bd):
    first = bd.Solid.make_box(2, 3, 4)
    second = bd.Solid.make_box(5, 6, 7, plane=bd.Plane(origin=(100, 0, 0)))
    compound = bd.Compound([first, bd.Compound([second])])
    report = measure(compound)
    assert report["volume_mm3"] == pytest.approx(2*3*4+5*6*7, abs=1e-10)
    assert report["solid_count"] == 2 and report["precision_achieved"] is True
    empty = measure(bd.Compound([]))
    assert empty["volume_mm3"] == empty["estimated_absolute_error_mm3"] == 0
    assert empty["solid_count"] == 0 and empty["precision_achieved"] is True


@pytest.mark.parametrize("kind", ["face", "shell", "wire", "extra_face", "extra_shell", "duplicate"])
def test_valid_non_material_geometry_is_refused(bd, kind):
    solid = bd.Solid.make_box(2, 3, 4)
    face = bd.Face.make_rect(5, 5, plane=bd.Plane(origin=(20, 0, 0)))
    shapes = {"face": face, "shell": solid.shells()[0], "wire": face.outer_wire(),
              "extra_face": bd.Compound([solid, face]),
              "extra_shell": bd.Compound([solid, solid.shells()[0]]),
              "duplicate": bd.Compound([solid, solid])}
    with pytest.raises(ValueError, match="loose|duplicate"):
        measure(shapes[kind])


def test_open_native_solid_is_refused(bd):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeSolid
    shell = bd.Shell(bd.Face.make_rect(5, 5))
    open_solid = bd.Solid(BRepBuilderAPI_MakeSolid(shell.wrapped).Solid())
    with pytest.raises(ValueError, match="invalid native"):
        measure(open_solid)


def test_reversed_material_solid_is_refused(bd):
    solid = bd.Solid.make_box(2, 3, 4)
    reversed_solid = bd.Compound.cast(solid.wrapped.Reversed())
    with pytest.raises(ValueError, match="positive integrated"):
        measure(reversed_solid)


@pytest.mark.parametrize("orientation,closed", [("INTERNAL", True), ("INTERNAL", False), ("EXTERNAL", False)])
def test_boundaries_silently_omitted_by_native_integration_are_refused(bd, orientation, closed):
    from OCP.BRep import BRep_Builder
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    from OCP.TopAbs import TopAbs_INTERNAL, TopAbs_EXTERNAL
    from OCP.TopoDS import TopoDS_Solid
    outer = bd.Solid.make_box(10, 10, 10)
    if closed:
        extra = bd.Solid.make_box(2, 2, 2, plane=bd.Plane(origin=(4, 4, 4))).shells()[0]
    else:
        extra = bd.Shell(bd.Face.make_rect(2, 2, plane=bd.Plane(origin=(5, 5, 5))))
    builder, native = BRep_Builder(), TopoDS_Solid()
    builder.MakeSolid(native)
    builder.Add(native, outer.shells()[0].wrapped)
    builder.Add(native, extra.wrapped.Oriented(
        TopAbs_INTERNAL if orientation == "INTERNAL" else TopAbs_EXTERNAL))
    assert BRepCheck_Analyzer(native).IsValid()
    properties = GProp_GProps()
    estimated = BRepGProp.VolumeProperties_s(native, properties, Eps=REQUESTED_RELATIVE_ERROR,
                                             OnlyClosed=True, SkipShared=False)
    assert properties.Mass() == pytest.approx(1000, abs=1e-9) and estimated == 0
    with pytest.raises(ValueError, match="unsupported material boundary"):
        measure(bd.Compound.cast(native))


def test_proper_reversed_cavity_shell_remains_supported(bd):
    from OCP.BRep import BRep_Builder
    from OCP.TopoDS import TopoDS_Solid
    outer = bd.Solid.make_box(10, 10, 10)
    inner = bd.Solid.make_box(2, 2, 2, plane=bd.Plane(origin=(4, 4, 4)))
    builder, native = BRep_Builder(), TopoDS_Solid()
    builder.MakeSolid(native)
    builder.Add(native, outer.shells()[0].wrapped)
    builder.Add(native, inner.shells()[0].wrapped.Reversed())
    report = measure(bd.Compound.cast(native))
    assert report["volume_mm3"] == pytest.approx(1000-8, abs=1e-9)
    assert report["precision_achieved"] is True


def test_translation_rotation_and_scaling_preserve_volume(bd):
    sphere = bd.Solid.make_sphere(5)
    transformed = sphere.moved(bd.Location((1e6, -1e6, 1e6), (20, 30, 40)))
    expected = 4*math.pi*5**3/3
    assert measure(transformed)["volume_mm3"] == pytest.approx(expected, abs=1e-9)
    assert measure(sphere.scale(10))["volume_mm3"] == pytest.approx(expected*1000, abs=1e-6)


def test_missing_wrapped_geometry_never_uses_a_volume_fallback():
    for shape in (None, SimpleNamespace(volume=100, is_valid=True),
                  SimpleNamespace(volume=100, wrapped=None, is_valid=True)):
        with pytest.raises(ValueError, match="missing native"):
            measure(shape)


def test_unachieved_precision_is_explicit(bd, monkeypatch):
    import cadai.v10.material_measure as module
    monkeypatch.setattr(module, "_integrate", lambda solid: (100, 2e-12, 2e-10))
    report = module.measure(bd.Solid.make_box(2, 3, 4))
    assert report["precision_achieved"] is False
    assert report["requested_relative_error"] == REQUESTED_RELATIVE_ERROR
    assert report["estimated_relative_error"] == 2e-12


def test_module_import_does_not_bootstrap_cad_runtime():
    code = ("import sys; sys.path.insert(0, " + repr(str(ROOT / "src")) + "); "
            "import cadai.v10.material_measure; "
            "assert 'build123d' not in sys.modules and 'OCP' not in sys.modules")
    result = subprocess.run([sys.executable, "-P", "-c", code], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
