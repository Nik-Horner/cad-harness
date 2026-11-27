"""Own raster/solid controls distinguish filtering mistakes from CAD mistakes."""
import sys
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

pytest.importorskip("build123d")
from build123d import Plane, Solid, export_step
from cadai.see import project_diff

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from harness_v10 import Server


@pytest.mark.parametrize("candidate", ["correct", "missing_bore", "wrong_width"])
def test_removed_dark_outline_is_visible_without_approving_raw_agreement(tmp_path, candidate):
    drawing = Image.new("RGB", (640, 480), "white")
    ink = ImageDraw.Draw(drawing)
    ink.rectangle((100, 100, 500, 340), outline="black", width=2)
    ink.ellipse((260, 180, 340, 260), outline="black", width=2)
    png, step = tmp_path / "own.png", tmp_path / "own.step"
    drawing.save(png)
    shape = Solid.make_box(18 if candidate == "wrong_width" else 20, 12, 10)
    if candidate != "missing_bore":
        shape = shape.cut(Solid.make_cylinder(2, 12, Plane(origin=(10, 6, -1))))
    assert export_step(shape, step)
    args = (step, png, [80 / 640, 80 / 480, 520 / 640, 360 / 480], "top", 20, 12,
            [20 / 440, 20 / 280, 420 / 440, 260 / 280])
    legacy = project_diff(*args)
    current = project_diff(*args, include_filter_diagnostics=True)
    assert "annotation_filter" not in legacy
    assert all(current[key] == legacy[key] for key in ("coverage", "excess", "outer_excess", "clusters_mm"))
    filtered = current["annotation_filter"]
    assert filtered["removed_ink_pixels"] > 0
    assert "do not prove" in filtered["note"]
    if candidate == "correct":
        assert current["outer_excess"] > .25
        assert filtered["raw_outer_excess"] < .01 and filtered["raw_coverage"] > .99
        assert filtered["edge_pixels_matching_removed_ink"] > 0
        assert current["_image"] != legacy["_image"]
        server = Server.__new__(Server)
        server.mode, server.png, server._build_n = "gen", str(png), 1
        server._project_diff = dict(current, built_at=1, axis="top")
        complaint = server._silhouette_complaint()
        assert "SOURCE REVIEW" in complaint and "does not waive" in complaint
        assert "Cut invented" not in complaint
    elif candidate == "missing_bore":
        assert filtered["raw_coverage"] < .9
    else:
        assert filtered["raw_outer_excess"] > .15
