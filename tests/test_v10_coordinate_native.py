"""Read an external arc centre from an independently authored saved solid."""
import math

import pytest
bd = pytest.importorskip("build123d")
Solid, Plane, export_step, import_step = bd.Solid, bd.Plane, bd.export_step, bd.import_step

from cadai.v10.dimension_measurement import evaluate_measurement
from cadai.v10.section_witness import evaluate


def test_saved_trimmed_arc_center_outside_material_has_direct_source_bound_coordinates(tmp_path):
    cylinder = Solid.make_cylinder(7, 5, Plane(origin=(13, -21, 0)))
    pieces = cylinder.intersect(Solid.make_box(10, 10, 5, Plane(origin=(14, -20, 0))))
    assert len(pieces) == 1
    part = pieces[0]
    output = tmp_path / "own-trimmed-arc.step"
    assert export_step(part, output)
    distance = math.sqrt(48)
    start, end = [14, -21 + distance], [13 + distance, -20]
    source = {"sheet": 1, "view": "authored XY section", "callout": "Radius 7, centre X13 Y-21"}
    ledger = {"schema_version": 1, "frame": "own-part", "sections": [{
        "id": "own-profile", "source": source,
        "plane": {"origin": [0, 0, 2.5], "normal": [0, 0, 1], "x_direction": [1, 0, 0]},
        "tolerance": {"linear_mm": .001, "angular_deg": .01}, "topology_policy": "single_edge",
        "coverage": "complete_profile", "loops": [{"id": "outer", "primitives": ["arc", "lower", "left"]}],
        "primitives": [{"id": "arc", "kind": "arc", "center": [13, -21], "radius_mm": 7,
            "start": start, "end": end, "midpoint": [13 + 7 / math.sqrt(2), -21 + 7 / math.sqrt(2)],
            "sweep_deg": 90 - 2 * math.degrees(math.asin(1 / 7))},
            {"id": "lower", "kind": "line", "start": end, "end": [14, -20]},
            {"id": "left", "kind": "line", "start": [14, -20], "end": start}], "tangencies": []}]}
    saved = import_step(output)
    assert not saved.is_inside((13, -21, 2.5))
    report = evaluate(saved, ledger)
    assert report["status"] == "consistent"
    for axis, value in [("x", 13), ("y", -21), ("z", 2.5)]:
        binding = {"unit": "mm", "tolerance": .001, "expression": {
            "kind": "section", "id": "own-profile", "primitive_id": "arc",
            "metric": "coordinate", "point": "center", "axis": axis}}
        facts = dict(allowed_checks=[{"kind": "section", "id": "own-profile"}],
                     section_ledger=ledger, section_report=report)
        assert evaluate_measurement(binding, value, **facts)["status"] == "consistent"
        assert evaluate_measurement(binding, value + .1, **facts)["status"] == "contradicted"
        assert evaluate_measurement(binding, value, **dict(facts, allowed_checks=[]))["status"] == "unknown"
