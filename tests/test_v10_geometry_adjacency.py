"""Native adjacency inspection on constructed geometry; no fixture or model calls."""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
bd = pytest.importorskip("build123d")
from cadai.v10 import geometry_inspection as gi
from cadai.v10.defeature_trial import content_sha256


def box():
    return bd.Box(28, 24, 16)


def rounded_corner():
    shape = box()
    edges = [edge for edge in shape.edges()
             if abs(edge.center().X - 14) < 1e-6
             and abs(edge.center().Y - 12) < 1e-6
             and abs(edge.length - 16) < 1e-6]
    assert len(edges) == 1
    return shape.fillet(2, edges)


def rounded_bore():
    shape = box().cut(bd.Cylinder(4, 20))
    edges = [edge for edge in shape.edges()
             if edge.geom_type.name == "CIRCLE"
             and abs(edge.center().Z - 8) < 1e-6]
    assert len(edges) == 1
    return shape.fillet(1, edges)


class ShapeView:
    def __init__(self, shape, *, faces=None, edges=None):
        self.shape = shape
        self.face_list = list(shape.faces()) if faces is None else faces
        self.edge_list = list(shape.edges()) if edges is None else edges

    def __getattr__(self, name):
        return getattr(self.shape, name)

    def faces(self):
        return self.face_list

    def edges(self):
        return self.edge_list


def face_boundaries(shape):
    edges = list(shape.edges())
    return {index: sorted({edge_index for boundary in face.edges()
                           for edge_index, edge in enumerate(edges)
                           if boundary.wrapped.IsSame(edge.wrapped)})
            for index, face in enumerate(shape.faces())}


def edge_faces(shape):
    boundaries = face_boundaries(shape)
    return {edge_index: sorted(face_index for face_index, edge_indices in boundaries.items()
                              if edge_index in edge_indices)
            for edge_index in range(len(shape.edges()))}


def adjacency(report, status="resolved"):
    result = report["adjacency"]
    assert result["status"] == status, result
    assert result["complete"] is (status == "resolved"), result
    assert isinstance(result["method"], str) and result["method"]
    assert isinstance(result["edge_incidence"], list)
    assert isinstance(result["neighbor_faces"], list)
    if status == "unknown":
        assert isinstance(result["reason"], str) and result["reason"]
    assert json.loads(json.dumps(report, allow_nan=False)) == report
    return result


def assert_face_facts(shape, neighbor_rows):
    facts = {row["index"]: row for row in gi.inspect(shape, kind="faces", limit=128)["rows"]}
    for row in neighbor_rows:
        assert row == facts[row["index"]]
        assert {"index", "geometry_type", "area_mm2", "center_mm", "box_mm"} <= set(row)


@pytest.mark.parametrize("kind", ["summary", "faces", "edges"])
def test_adjacency_is_opt_in_and_false_keeps_the_default_report(kind):
    shape = box()
    default = gi.inspect(shape, kind=kind)
    assert gi.inspect(shape, kind=kind, include_adjacency=False) == default
    assert "adjacency" not in default
    assert all(not ({"boundary_edge_indices", "adjacent_face_indices", "incident_face_indices"}
                    & set(row)) for row in default.get("rows", []))


@pytest.mark.parametrize("value", [None, 0, 1, "true", [], {}])
def test_adjacency_flag_requires_a_boolean(value):
    with pytest.raises(ValueError, match="include_adjacency"):
        gi.inspect(box(), kind="faces", include_adjacency=value)


def test_summary_cannot_request_adjacency():
    with pytest.raises(ValueError):
        gi.inspect(box(), include_adjacency=True)


def test_box_edges_have_two_distinct_incident_faces_and_full_neighbor_facts():
    shape = box()
    report = gi.inspect(shape, kind="edges", limit=1, include_adjacency=True)
    graph = adjacency(report)
    row = report["rows"][0]
    expected = edge_faces(shape)[row["index"]]
    assert len(expected) == 2
    assert row["incident_face_indices"] == expected
    assert graph["edge_incidence"] == [{"edge_index": row["index"],
                                       "face_indices": expected,
                                       "ancestor_occurrence_count": 2,
                                       "seam_face_indices": []}]
    assert [face["index"] for face in graph["neighbor_faces"]] == expected
    assert_face_facts(shape, graph["neighbor_faces"])


def test_box_face_boundaries_and_neighbors_are_global_sorted_indices():
    shape = box()
    report = gi.inspect(shape, kind="faces", limit=1, include_adjacency=True)
    graph = adjacency(report)
    row = report["rows"][0]
    boundaries, incidents = face_boundaries(shape), edge_faces(shape)
    boundary_indices = boundaries[row["index"]]
    neighbors = sorted({face_index for edge_index in boundary_indices
                        for face_index in incidents[edge_index]} - {row["index"]})
    assert len(boundary_indices) == len(neighbors) == 4
    assert row["boundary_edge_indices"] == boundary_indices
    assert row["adjacent_face_indices"] == neighbors
    assert [edge["edge_index"] for edge in graph["edge_incidence"]] == boundary_indices
    assert [face["index"] for face in graph["neighbor_faces"]] == neighbors
    assert_face_facts(shape, graph["neighbor_faces"])


def test_r2_corner_cylinder_reports_both_adjoining_straight_walls():
    shape = rounded_corner()
    report = gi.inspect(shape, kind="faces", geometry_type="CYLINDER", include_adjacency=True)
    graph = adjacency(report)
    assert len(report["rows"]) == 1
    row = report["rows"][0]
    assert row["radius_mm"] == pytest.approx(2)
    assert row["axis"]["direction"] == pytest.approx([0, 0, 1])
    assert len(row["boundary_edge_indices"]) == 4
    assert [face["index"] for face in graph["neighbor_faces"]] == row["adjacent_face_indices"]
    neighbors = graph["neighbor_faces"]
    assert len(neighbors) == 4 and all(face["geometry_type"] == "PLANE" for face in neighbors)
    assert any(face["center_mm"][0] == pytest.approx(14)
               and face["normal"] == pytest.approx([1, 0, 0]) for face in neighbors)
    assert any(face["center_mm"][1] == pytest.approx(12)
               and face["normal"] == pytest.approx([0, 1, 0]) for face in neighbors)
    assert_face_facts(shape, neighbors)


def test_r1_bore_mouth_torus_has_r4_cylinder_and_top_plane_neighbors():
    shape = rounded_bore()
    report = gi.inspect(shape, kind="faces", geometry_type="TORUS", include_adjacency=True)
    graph = adjacency(report)
    assert len(report["rows"]) == 1
    torus = report["rows"][0]
    assert torus["radii_mm"] == {"major": pytest.approx(5), "minor": pytest.approx(1)}
    neighbors = graph["neighbor_faces"]
    assert [face["index"] for face in neighbors] == torus["adjacent_face_indices"]
    assert sorted(face["geometry_type"] for face in neighbors) == ["CYLINDER", "PLANE"]
    cylinder = next(face for face in neighbors if face["geometry_type"] == "CYLINDER")
    plane = next(face for face in neighbors if face["geometry_type"] == "PLANE")
    assert cylinder["radius_mm"] == pytest.approx(4)
    assert cylinder["axis"]["direction"] == pytest.approx([0, 0, 1])
    assert plane["center_mm"][2] == pytest.approx(8)
    assert plane["normal"] == pytest.approx([0, 0, 1])
    assert_face_facts(shape, neighbors)


def test_cylinder_seam_retains_two_ancestor_occurrences_without_self_adjacency():
    shape = bd.Cylinder(4, 16)
    face_index = next(index for index, face in enumerate(shape.faces())
                      if face.geom_type.name == "CYLINDER")
    edge_index = next(index for index, edge in enumerate(shape.edges())
                      if edge.geom_type.name == "LINE")
    report = gi.inspect(shape, kind="edges", geometry_type="LINE", include_adjacency=True)
    graph = adjacency(report)
    assert report["rows"][0]["index"] == edge_index
    assert report["rows"][0]["incident_face_indices"] == [face_index]
    assert graph["edge_incidence"] == [{"edge_index": edge_index,
                                       "face_indices": [face_index],
                                       "ancestor_occurrence_count": 2,
                                       "seam_face_indices": [face_index]}]
    report = gi.inspect(shape, kind="faces", geometry_type="CYLINDER", include_adjacency=True)
    graph = adjacency(report)
    row = report["rows"][0]
    assert edge_index in row["boundary_edge_indices"]
    assert face_index not in row["adjacent_face_indices"]
    assert len(row["adjacent_face_indices"]) == 2
    assert [face["index"] for face in graph["neighbor_faces"]] == row["adjacent_face_indices"]


def test_filtered_face_pages_keep_global_ids_and_include_unfiltered_neighbors():
    shape = rounded_bore()
    plain = gi.inspect(shape, kind="faces", geometry_type="PLANE", offset=5, limit=1)
    report = gi.inspect(shape, kind="faces", geometry_type="PLANE", offset=5, limit=1,
                        include_adjacency=True)
    graph = adjacency(report)
    selected = {row["index"] for row in plain["rows"]}
    assert [row["index"] for row in report["rows"]] == [row["index"] for row in plain["rows"]]
    assert all(report[key] == plain[key] for key in ("total", "matched", "offset", "next_offset"))
    boundaries, incidents = face_boundaries(shape), edge_faces(shape)
    edge_indices = sorted({edge_index for face_index in selected
                           for edge_index in boundaries[face_index]})
    neighbor_indices = sorted({face_index for edge_index in edge_indices
                               for face_index in incidents[edge_index]} - selected)
    assert [edge["edge_index"] for edge in graph["edge_incidence"]] == edge_indices
    assert [face["index"] for face in graph["neighbor_faces"]] == neighbor_indices
    assert any(face["geometry_type"] != "PLANE" for face in graph["neighbor_faces"])
    assert_face_facts(shape, graph["neighbor_faces"])


def test_wrapper_order_does_not_replace_native_correspondence():
    source = rounded_bore()
    shape = ShapeView(source, faces=list(reversed(source.faces())),
                      edges=list(reversed(source.edges())))
    report = gi.inspect(shape, kind="faces", geometry_type="TORUS", include_adjacency=True)
    graph = adjacency(report)
    row = report["rows"][0]
    incidents, boundaries = edge_faces(shape), face_boundaries(shape)
    expected_edges = boundaries[row["index"]]
    expected_faces = sorted({index for edge_index in expected_edges
                             for index in incidents[edge_index]} - {row["index"]})
    assert row["boundary_edge_indices"] == expected_edges
    assert row["adjacent_face_indices"] == expected_faces
    assert [face["index"] for face in graph["neighbor_faces"]] == expected_faces
    assert_face_facts(shape, graph["neighbor_faces"])


def test_coincident_distinct_native_boxes_do_not_share_incident_faces():
    shape = bd.Compound(children=[box(), box()])
    report = gi.inspect(shape, kind="edges", limit=128, include_adjacency=True)
    graph = adjacency(report)
    expected = edge_faces(shape)
    assert len(report["rows"]) == 24
    for row in report["rows"]:
        assert len(row["incident_face_indices"]) == 2
        assert row["incident_face_indices"] == expected[row["index"]]
    assert len(graph["neighbor_faces"]) == 12


@pytest.mark.parametrize("corruption", ["duplicate_face", "missing_face", "duplicate_edge", "missing_edge"])
def test_unresolvable_native_wrapper_correspondence_is_explicitly_unknown(corruption):
    source = box()
    faces, edges = list(source.faces()), list(source.edges())
    if corruption == "duplicate_face":
        faces.append(bd.Face(faces[0].wrapped))
    elif corruption == "missing_face":
        faces = faces[1:]
    elif corruption == "duplicate_edge":
        edges.append(bd.Edge(edges[0].wrapped))
    else:
        edges = edges[1:]
    report = gi.inspect(ShapeView(source, faces=faces, edges=edges), kind="faces",
                        include_adjacency=True)
    adjacency(report, "unknown")


def test_native_map_failure_stays_unknown_with_a_reason(monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError("synthetic ancestor map failure")

    monkeypatch.setattr(gi, "_native_adjacency", fail)
    graph = adjacency(gi.inspect(box(), kind="faces", include_adjacency=True), "unknown")
    assert "synthetic ancestor map failure" in graph["reason"]


def test_native_map_without_ancestor_entries_is_unknown(monkeypatch):
    from OCP.TopExp import TopExp

    monkeypatch.setattr(TopExp, "MapShapesAndAncestors_s", lambda *args, **kwargs: None)
    graph = adjacency(gi.inspect(box(), kind="edges", include_adjacency=True), "unknown")
    assert graph["edge_incidence"] == [] and graph["neighbor_faces"] == []


def test_failed_neighbor_analytic_field_keeps_exact_topology_and_explicit_issue(monkeypatch):
    shape = rounded_bore()
    native_axis = gi._axis

    def unavailable_axis(face):
        if face.geom_type.name == "CYLINDER":
            raise ValueError("synthetic cylinder axis unavailable")
        return native_axis(face)

    monkeypatch.setattr(gi, "_axis", unavailable_axis)
    report = gi.inspect(shape, kind="faces", geometry_type="TORUS", include_adjacency=True)
    graph = adjacency(report)
    torus = report["rows"][0]
    cylinder = next(face for face in graph["neighbor_faces"] if face["geometry_type"] == "CYLINDER")
    assert cylinder["index"] in torus["adjacent_face_indices"]
    assert cylinder["radius_mm"] == pytest.approx(4)
    assert cylinder["axis"] is None
    assert cylinder["issues"] == [{"field": "axis", "error": "ValueError",
                                   "reason": "synthetic cylinder axis unavailable"}]
    assert_face_facts(shape, graph["neighbor_faces"])


def test_missing_selected_geometry_has_unknown_incomplete_adjacency():
    report = gi.inspect(None, kind="faces", include_adjacency=True)
    assert report["status"] == "unknown"
    adjacency(report, "unknown")


def test_native_adjacency_allocation_failure_is_not_hidden(monkeypatch):
    def fail(*args, **kwargs):
        raise MemoryError("synthetic native allocation failure")

    monkeypatch.setattr(gi, "_native_adjacency", fail)
    with pytest.raises(MemoryError, match="synthetic native allocation failure"):
        gi.inspect(box(), kind="edges", include_adjacency=True)


@pytest.mark.parametrize("budget,kind", [("MAX_ADJACENCY_INCIDENCES", "faces"),
                                        ("MAX_ADJACENCY_NEIGHBORS", "edges")])
def test_exhausted_adjacency_budget_is_bounded_and_cannot_claim_complete(monkeypatch, budget, kind):
    monkeypatch.setattr(gi, budget, 1)
    graph = adjacency(gi.inspect(box(), kind=kind, limit=128, include_adjacency=True), "unknown")
    assert len(graph["edge_incidence"]) <= gi.MAX_ADJACENCY_INCIDENCES
    assert len(graph["neighbor_faces"]) <= gi.MAX_ADJACENCY_NEIGHBORS


def test_adjacency_inspection_preserves_input_native_content_sha256():
    shape = rounded_bore()
    before = content_sha256(shape)
    adjacency(gi.inspect(shape, kind="faces", include_adjacency=True))
    adjacency(gi.inspect(shape, kind="edges", include_adjacency=True))
    assert content_sha256(shape) == before
