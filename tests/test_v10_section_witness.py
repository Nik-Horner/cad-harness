"""Located section conformance, using constructed geometry and error records."""
import copy
import math
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from cadai.v10.section_witness import evaluate, report_covers_inventory, validate_ledger


def arc():
    return {"id": "round", "kind": "arc", "center": [12, 10], "radius_mm": 2,
            "start": [14, 10], "midpoint": [12 + math.sqrt(2), 10 + math.sqrt(2)],
            "end": [12, 12], "sweep_deg": 90}


def ledger(primitives=None, tangencies=None):
    return {"schema_version": 1, "frame": "declared_input", "sections": [{
        "id": "corner_profile", "source": {"sheet": "edit_instruction", "view": "section",
                                              "callout": "retain the corner transition"},
        "plane": {"origin": [0, 0, 0], "normal": [0, 0, 1], "x_direction": [1, 0, 0]},
        "tolerance": {"linear_mm": .01, "angular_deg": .1},
        "topology_policy": "single_edge", "primitives": primitives or [arc()],
        "tangencies": tangencies or []}]}


def synthetic_shape(**changes):
    solid = SimpleNamespace(wrapped=SimpleNamespace(
        ShapeType=lambda: SimpleNamespace(name="TopAbs_SOLID")))
    return SimpleNamespace(is_valid=True, solids=lambda: [solid], volume=100,
                           get_top_level_shapes=lambda: [solid], **changes)


def native_box(radius=2, opposite=False):
    bd = pytest.importorskip("build123d")
    base = bd.Box(28, 24, 16)
    if radius == 0:
        return base
    edges = base.edges().filter_by(bd.Axis.Z)
    pick = min if opposite else max
    target = pick(edges, key=lambda edge: edge.center().X + edge.center().Y)
    return base.fillet(radius, [target])


def test_normalization_retains_source_and_explicit_single_edge_policy():
    original = ledger()
    normalized = validate_ledger(original)
    assert normalized["sections"][0]["plane"]["normal"] == [0., 0., 1.]
    assert normalized["sections"][0]["source"]["sheet"] == "edit_instruction"
    assert normalized["sections"][0]["topology_policy"] == "single_edge"
    assert original == ledger(), "validation must not mutate caller data"
    assert validate_ledger(normalized) == normalized


def test_empty_updates_are_valid_records_but_do_not_prove_any_geometry():
    data = {"schema_version": 1, "frame": "declared_input", "sections": []}
    assert validate_ledger(data) == data
    result = evaluate(synthetic_shape(), data)
    assert result["status"] == "unknown" and "No section expectations" in result["reason"]


@pytest.mark.parametrize("field,value", [("radius_mm", float("nan")), ("radius_mm", -1),
    ("sweep_deg", 361), ("sweep_deg", True), ("midpoint", [12, 10]), ("end", [14, 10])])
def test_inconsistent_or_nonfinite_arc_readings_are_refused(field, value):
    data = ledger()
    data["sections"][0]["primitives"][0][field] = value
    with pytest.raises(ValueError):
        validate_ledger(data)


@pytest.mark.parametrize("field,value", [("linear_mm", 0), ("linear_mm", 2),
    ("linear_mm", float("inf")), ("angular_deg", 6), ("angular_deg", -1)])
def test_tolerances_are_finite_bounded_and_cannot_waive_an_entire_detail(field, value):
    data = ledger()
    data["sections"][0]["tolerance"][field] = value
    with pytest.raises(ValueError):
        validate_ledger(data)


@pytest.mark.parametrize("normal,x_direction", [([0, 0, 0], [1, 0, 0]),
    ([0, 0, 1], [0, 0, 1]), ([float("inf"), 0, 1], [1, 0, 0])])
def test_invalid_plane_frames_are_refused(normal, x_direction):
    data = ledger()
    data["sections"][0]["plane"].update(normal=normal, x_direction=x_direction)
    with pytest.raises(ValueError):
        validate_ledger(data)


def test_implicit_merging_policy_and_duplicate_details_are_refused():
    data = ledger()
    data["sections"][0].pop("topology_policy")
    with pytest.raises(ValueError, match="topology_policy"):
        validate_ledger(data)
    data = ledger()
    data["sections"][0]["primitives"].append({**arc(), "id": "same_curve"})
    with pytest.raises(ValueError, match="duplicate primitive"):
        validate_ledger(data)


def test_native_errors_and_truncation_leave_every_expected_curve_unknown():
    def failure(shape, plane):
        raise RuntimeError("native intersection failed")

    def truncated(shape, plane):
        return {"status": "resolved", "truncated": True, "edges": []}

    for reader in (failure, truncated):
        result = evaluate(synthetic_shape(), ledger(), section_reader=reader)
        assert result["status"] == "unknown"
        assert result["sections"][0]["primitives"][0]["status"] == "unknown"
        assert report_covers_inventory(validate_ledger(ledger()), result)


def test_invalid_or_multiple_solids_do_not_receive_curve_evidence():
    shape = synthetic_shape()
    shape.solids = lambda: [object(), object()]
    result = evaluate(shape, ledger())
    assert result["status"] == "unknown" and result["sections"] == []
    shape = synthetic_shape()
    shape.is_valid = "yes"
    assert evaluate(shape, ledger())["status"] == "unknown"


@pytest.mark.parametrize("phase", ["candidate", "section"])
def test_allocation_failure_escapes_section_checks_for_worker_containment(phase):
    def exhausted(*args):
        raise MemoryError("native allocation refused")

    shape = synthetic_shape()
    if phase == "candidate":
        shape.solids = exhausted
    with pytest.raises(MemoryError):
        evaluate(shape, ledger(), section_reader=exhausted)


def test_actual_rounded_profile_passes_and_sharp_replacement_is_contradicted():
    good = evaluate(native_box(), ledger())
    bad = evaluate(native_box(radius=0), ledger())
    assert good["status"] == "consistent", good
    assert good["sections"][0]["primitives"][0]["observed"]["radius_mm"] == pytest.approx(2)
    assert bad["status"] == "contradicted", bad
    assert report_covers_inventory(validate_ledger(ledger()), good)


@pytest.mark.parametrize("extra_kind", ["face", "wire"])
def test_extra_compound_geometry_cannot_supply_the_missing_section_detail(extra_kind):
    bd = pytest.importorskip("build123d")
    base = native_box(radius=0)
    extra = (native_box().faces()[0] if extra_kind == "face" else
             bd.Wire([bd.Edge.make_circle(2, plane=bd.Plane(origin=(12, 10, 0)))]))
    shape = bd.Compound([base, extra])
    assert shape.is_valid and len(shape.solids()) == 1
    result = evaluate(shape, ledger())
    assert result["status"] == "unknown" and result["sections"] == []
    assert "no extra" in result["reason"]


def test_the_reimported_step_retains_the_located_section_check(tmp_path):
    bd = pytest.importorskip("build123d")
    path = tmp_path / "constructed-rounded.step"
    bd.export_step(native_box(), path)
    result = evaluate(bd.import_step(path), ledger())
    assert result["status"] == "consistent", result


def test_same_radius_elsewhere_cannot_substitute_for_the_expected_corner():
    bd = pytest.importorskip("build123d")
    expected, wrong = native_box(), native_box(opposite=True)
    assert expected.volume == pytest.approx(wrong.volume)
    assert list(expected.bounding_box().size) == pytest.approx(list(wrong.bounding_box().size))
    assert bd.section(expected, section_by=bd.Plane.XY).area == pytest.approx(
        bd.section(wrong, section_by=bd.Plane.XY).area)
    result = evaluate(wrong, ledger())
    assert result["status"] == "contradicted", result


@pytest.mark.parametrize("change", ["radius", "position"])
def test_wrong_arc_radius_or_location_is_contradicted(change):
    shape = native_box(radius=3) if change == "radius" else native_box().translate((1, 0, 0))
    result = evaluate(shape, ledger())
    assert result["status"] == "contradicted", result


def test_chamfer_line_is_located_and_not_interchangeable_with_another_width():
    bd = pytest.importorskip("build123d")
    base = bd.Box(28, 24, 16)
    edge = max(base.edges().filter_by(bd.Axis.Z), key=lambda e: e.center().X + e.center().Y)
    spec = ledger([{"id": "chamfer", "kind": "line", "start": [14, 10], "end": [12, 12]}])
    assert evaluate(base.chamfer(2, None, [edge]), spec)["status"] == "consistent"
    assert evaluate(base.chamfer(3, None, [edge]), spec)["status"] == "contradicted"


def join_ledger():
    primitives = [{"id": "round", "kind": "arc", "center": [0, 0], "radius_mm": 2,
                   "start": [2, 0], "midpoint": [math.sqrt(2), math.sqrt(2)],
                   "end": [0, 2], "sweep_deg": 90},
                  {"id": "top", "kind": "line", "start": [0, 2], "end": [-10, 2]}]
    data = ledger(primitives, [{"id": "smooth_join", "first": "round", "second": "top", "point": [0, 2]}])
    data["sections"][0]["plane"]["origin"] = [0, 0, 2]
    data["sections"][0]["tolerance"]["angular_deg"] = .01
    return data


def extruded_profile(kink=0, split=False, spline=False):
    bd = pytest.importorskip("build123d")
    if spline:
        curved = [bd.Edge.make_bezier((2, 0, 0), (2, 1.1, 0), (1.1, 2, 0), (0, 2, 0))]
    elif split:
        curved = [bd.Edge.make_circle(2, start_angle=0, end_angle=45),
                  bd.Edge.make_circle(2, start_angle=45, end_angle=90)]
    else:
        curved = [bd.Edge.make_circle(2, start_angle=0, end_angle=90)]
    points = [(0, 2, 0), (-10, 2 + kink, 0), (-10, -10, 0), (2, -10, 0), (2, 0, 0)]
    edges = curved + [bd.Edge.make_line(a, b) for a, b in zip(points, points[1:])]
    return bd.Solid.extrude(bd.Face(bd.Wire(edges)), (0, 0, 4))


def test_tangency_requires_actual_edge_directions_even_when_endpoints_are_close():
    data = join_ledger()
    good = evaluate(extruded_profile(), data)
    bad = evaluate(extruded_profile(kink=.005), data)
    assert good["status"] == "consistent", good
    assert bad["sections"][0]["primitives"][1]["status"] == "consistent", bad
    join = bad["sections"][0]["tangencies"][0]
    assert join["status"] == "contradicted" and join["tangent_angle_deg"] > .01
    assert bad["status"] == "contradicted"


def test_source_tolerance_cannot_bridge_an_actual_shoulder_between_matched_edges():
    bd = pytest.importorskip("build123d")
    arc = bd.Edge.make_circle(2, plane=bd.Plane(origin=(0, .009, 0)), start_angle=0, end_angle=90)
    points = [(0, 2.009, 0), (0, 2, 0), (-10, 2, 0), (-10, -10, 0), (2, -10, 0), (2, .009, 0)]
    shape = bd.Solid.extrude(bd.Face(bd.Wire([arc] +
        [bd.Edge.make_line(a, b) for a, b in zip(points, points[1:])])), (0, 0, 4))
    assert shape.is_valid
    result = evaluate(shape, join_ledger())
    primitives = result["sections"][0]["primitives"]
    assert all(item["status"] == "consistent" for item in primitives), result
    join = result["sections"][0]["tangencies"][0]
    assert join["status"] == "contradicted", result
    assert join["endpoint_gap_mm"] == pytest.approx(.009)
    assert join["shared_vertex"] is False
    assert join["native_vertex_ids"][0] != join["native_vertex_ids"][1]


def test_a_common_tangent_line_with_a_direction_reversal_is_not_a_smooth_join():
    bd = pytest.importorskip("build123d")
    first = bd.Edge.make_circle(2, start_angle=0, end_angle=90)
    second = bd.Edge.make_circle(2, plane=bd.Plane(origin=(0, 4, 0)), start_angle=270, end_angle=360)
    points = [(2, 4, 0), (4, 4, 0), (4, 0, 0), (2, 0, 0)]
    shape = bd.Solid.extrude(bd.Face(bd.Wire([first, second] +
        [bd.Edge.make_line(a, b) for a, b in zip(points, points[1:])])), (0, 0, 4))
    assert shape.is_valid
    data = join_ledger()
    data["sections"][0]["primitives"][1] = {
        "id": "top", "kind": "arc", "center": [0, 4], "radius_mm": 2,
        "start": [0, 2], "midpoint": [math.sqrt(2), 4 - math.sqrt(2)],
        "end": [2, 4], "sweep_deg": 90}
    with pytest.raises(ValueError, match="smooth tangent join"):
        validate_ledger(data)
    data["sections"][0]["tangencies"] = []
    assert evaluate(shape, data)["status"] == "consistent"


def test_closed_curve_endpoint_ambiguity_cannot_declare_an_unproved_join():
    data = join_ledger()
    data["sections"][0]["primitives"][0] = {
        "id": "round", "kind": "arc", "center": [0, 0], "radius_mm": 2,
        "start": [0, 2], "midpoint": [0, -2], "end": [0, 2], "sweep_deg": 360}
    with pytest.raises(ValueError, match="ambiguous on a closed curve"):
        validate_ledger(data)


def test_a_declared_tangent_join_cannot_describe_a_kink_in_the_expectation():
    data = join_ledger()
    data["sections"][0]["primitives"][1]["end"] = [-10, 3]
    with pytest.raises(ValueError, match="tangent join"):
        validate_ledger(data)


def test_split_native_arcs_are_explicitly_unknown_instead_of_silently_combined():
    shape = extruded_profile(split=True)
    assert shape.is_valid
    result = evaluate(shape, join_ledger())
    assert result["status"] == "unknown", result
    arc_result = result["sections"][0]["primitives"][0]
    assert "split" in arc_result["reason"]


def test_polynomial_curve_is_not_fitted_and_approved_as_an_analytic_radius():
    shape = extruded_profile(spline=True)
    assert shape.is_valid
    result = evaluate(shape, join_ledger())
    assert result["status"] == "unknown", result
    assert result["sections"][0]["unsupported_edge_count"] >= 1


def test_coincident_material_face_sections_are_unknown():
    data = ledger()
    data["sections"][0]["plane"]["origin"] = [0, 0, 8]
    result = evaluate(native_box(), data)
    assert result["status"] == "unknown", result
    assert "coincident" in result["sections"][0]["reason"]


def test_tangent_cylinder_section_cannot_certify_a_material_profile():
    bd = pytest.importorskip("build123d")
    shape = bd.Solid.make_cylinder(2, 4)
    data = ledger()
    data["sections"][0]["plane"] = {"origin": [2, 0, 2], "normal": [1, 0, 0],
                                     "x_direction": [0, 1, 0]}
    result = evaluate(shape, data)
    assert result["status"] == "unknown", result
    assert result["sections"][0]["section_status"] == "unknown"


def test_a_complete_native_circle_is_checked_without_dropping_its_closed_edge():
    bd = pytest.importorskip("build123d")
    shape = bd.Solid.make_cylinder(2, 4)
    circle = {"id": "circle", "kind": "arc", "center": [0, 0], "radius_mm": 2,
              "start": [2, 0], "midpoint": [-2, 0], "end": [2, 0], "sweep_deg": 360}
    data = ledger([circle])
    data["sections"][0]["plane"]["origin"] = [0, 0, 2]
    result = evaluate(shape, data)
    assert result["status"] == "consistent", result
    assert result["sections"][0]["observed_edge_count"] == 1


def test_curved_torus_crown_is_tangent_and_cannot_supply_a_material_profile():
    bd = pytest.importorskip("build123d")
    shape = bd.Torus(10, 2)
    circle = {"id": "crown", "kind": "arc", "center": [0, 0], "radius_mm": 10,
              "start": [10, 0], "midpoint": [-10, 0], "end": [10, 0], "sweep_deg": 360}
    data = ledger([circle])
    data["sections"][0]["plane"]["origin"] = [0, 0, 2]
    result = evaluate(shape, data)
    assert result["status"] == "unknown", result
    row = result["sections"][0]["observed_curves"][0]
    assert row["transverse_status"] == "unknown"
    assert all(check["source_normal_transverse_sine"] < 1e-7 for check in row["transverse_checks"])
    assert all("tangent" in check["reason"] for check in row["transverse_checks"])


def test_transverse_torus_section_retains_both_true_material_boundaries():
    bd = pytest.importorskip("build123d")
    shape = bd.Torus(10, 2)
    circles = [{"id": f"radius_{radius}", "kind": "arc", "center": [0, 0], "radius_mm": radius,
                "start": [radius, 0], "midpoint": [-radius, 0], "end": [radius, 0], "sweep_deg": 360}
               for radius in (8, 12)]
    result = evaluate(shape, ledger(circles))
    assert result["status"] == "consistent", result
    rows = result["sections"][0]["observed_curves"]
    assert len(rows) == 2
    assert all(row["transverse_status"] == "consistent" for row in rows)
    assert all(set(check["side_witnesses"][-1]["states"]) == {"material", "void"}
               for row in rows for check in row["transverse_checks"])


def test_plane_coordinates_follow_a_proper_rotation_and_translation():
    bd = pytest.importorskip("build123d")
    angle = math.radians(70)
    shape = native_box().rotate(bd.Axis.Y, 70).translate((7, -3, 5))
    data = ledger()
    data["sections"][0]["plane"] = {"origin": [7, -3, 5],
        "normal": [math.sin(angle), 0, math.cos(angle)],
        "x_direction": [math.cos(angle), 0, -math.sin(angle)]}
    result = evaluate(shape, data)
    assert result["status"] == "consistent", result


def test_reversed_native_orientation_preserves_a_curve_match():
    data = ledger()
    normalized = validate_ledger(data)
    primitive = normalized["sections"][0]["primitives"][0]
    edge = {**primitive, "index": 0, "start": primitive["end"], "end": primitive["start"],
            "length_mm": math.pi, "curve_type": "circle"}
    result = evaluate(synthetic_shape(), data,
        section_reader=lambda shape, plane: {"status": "resolved", "edges": [edge]})
    assert result["status"] == "consistent"


def test_distinct_expectations_cannot_reuse_one_native_edge():
    data = ledger()
    duplicate = {**arc(), "id": "nearby_round", "center": [12.001, 10],
                 "start": [14.001, 10], "midpoint": [12.001 + math.sqrt(2), 10 + math.sqrt(2)],
                 "end": [12.001, 12]}
    data["sections"][0]["primitives"].append(duplicate)
    primitive = validate_ledger(data)["sections"][0]["primitives"][0]
    edge = {**primitive, "index": 0, "length_mm": math.pi, "curve_type": "circle"}
    result = evaluate(synthetic_shape(), data,
        section_reader=lambda shape, plane: {"status": "resolved", "edges": [edge]})
    assert result["status"] == "unknown"
    assert result["sections"][0]["primitives"][1]["status"] == "unknown"


def test_coincident_native_candidates_are_ambiguous_instead_of_arbitrarily_selected():
    data = ledger()
    primitive = validate_ledger(data)["sections"][0]["primitives"][0]
    edge = {**primitive, "index": 0, "length_mm": math.pi, "curve_type": "circle"}
    result = evaluate(synthetic_shape(), data, section_reader=lambda shape, plane: {
        "status": "resolved", "edges": [edge, {**edge, "index": 1}]})
    assert result["status"] == "unknown"
    assert "ambiguous" in result["sections"][0]["primitives"][0]["reason"]


def test_opposite_semicircle_cannot_match_equal_endpoints_center_radius_and_span():
    primitive = {"id": "round", "kind": "arc", "center": [0, 0], "radius_mm": 2,
                 "start": [2, 0], "midpoint": [0, 2], "end": [-2, 0], "sweep_deg": 180}
    data = ledger([primitive])
    edge = {**primitive, "index": 0, "midpoint": [0, -2], "length_mm": 2 * math.pi,
            "curve_type": "circle"}
    result = evaluate(synthetic_shape(), data, section_reader=lambda shape, plane: {
        "status": "resolved", "edges": [edge]})
    assert result["status"] == "contradicted"


def test_coverage_rejects_omitted_sections_primitives_and_tangencies():
    data = validate_ledger(join_ledger())
    report = evaluate(extruded_profile(), data)
    assert report_covers_inventory(data, report)
    for key in ("primitives", "tangencies"):
        partial = copy.deepcopy(report)
        partial["sections"][0][key].pop()
        assert not report_covers_inventory(data, partial)
    missing = copy.deepcopy(report)
    missing["sections"] = []
    assert not report_covers_inventory(data, missing)
    duplicate = copy.deepcopy(report)
    duplicate["sections"].append(copy.deepcopy(duplicate["sections"][0]))
    assert not report_covers_inventory(data, duplicate)
    reused = copy.deepcopy(report)
    reused["sections"][0]["primitives"][1]["edge_index"] = reused["sections"][0]["primitives"][0]["edge_index"]
    assert not report_covers_inventory(data, reused)
