"""Native sandbox regression cases, using constructed shapes only."""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "vendor_v10"))
from cadai.v10.defeaturing import defeature_snippet
from build123d_mcp.worker import InProcessSession


@pytest.fixture
def session():
    from cadai.v10.ocp_compat import install_shape_list_alias
    install_shape_list_alias()
    return InProcessSession(library_path=None, allow_all_imports=False,
                            extra_allowed_imports=set(), exec_timeout=0,
                            no_sandbox=False)


def setup_part(session, code):
    result = session.execute(code + "\nshow(part, 'part')")
    assert "Registered 'part'" in result, result
    state = session._session
    return state.namespace["part"], state.objects["part"]


ROUNDED_BOX = """
from build123d import Solid, Axis, Plane
part = Solid.make_box(20, 20, 20)
part = part.fillet(2, [part.edges().filter_by(Axis.Z)[0]])
"""


def test_native_done_with_surviving_cylinder_is_rejected_without_publish(session):
    before, published = setup_part(session,
        "from build123d import Solid\npart = Solid.make_cylinder(10, 20)")
    result = session.execute(defeature_snippet(surface_type="CYLINDER", radius=10))
    assert "requested faces survived" in result, result
    assert session._session.namespace["part"] is before
    assert session._session.objects["part"] is published
    assert len(published.faces()) == 3


def test_harness_defeature_tool_rejects_the_native_no_op(session):
    sys.path.insert(0, str(ROOT))
    from scripts.harness_v10 import Server
    before, published = setup_part(session,
        "from build123d import Solid\npart = Solid.make_cylinder(10, 20)")
    server = Server.__new__(Server)
    server.png = None
    reply = server._call_ours(
        "defeature_faces", {"surface_type": "CYLINDER", "radius": 10})
    result = session.execute(reply["snippet"])
    assert "requested faces survived" in result, result
    assert session._session.namespace["part"] is before
    assert session._session.objects["part"] is published


def test_complete_corner_blend_removal_is_published_with_history(session):
    before, _ = setup_part(session, ROUNDED_BOX)
    result = session.execute(defeature_snippet(surface_type="CYLINDER", radius=2))
    assert "requested_faces_removed" in result, result
    report = next(json.loads(line) for line in result.splitlines()
                  if line.startswith('{"operation":'))
    assert report["deleted_face_count"] == report["requested_face_count"] == 1
    assert report["retained_face_count"] == 0
    after = session._session.namespace["part"]
    assert after is session._session.objects["part"]
    assert after is not before
    assert after.volume == pytest.approx(8000, abs=1e-6)
    assert len(after.faces()) == 6


def test_partial_removal_cannot_publish_when_all_selected_faces_were_requested(session):
    before, published = setup_part(session, ROUNDED_BOX + """
boss = Solid.make_cylinder(3, 10, Plane(origin=(10, 10, 15)))
part = part.fuse(boss)
""")
    result = session.execute(defeature_snippet(surface_type="CYLINDER"))
    assert "requested faces survived" in result, result
    assert session._session.namespace["part"] is before
    assert session._session.objects["part"] is published
    assert len(published.faces()) == 9


def test_selector_miss_leaves_existing_part_and_original_untouched(session):
    before, published = setup_part(session, ROUNDED_BOX + "\noriginal = part")
    result = session.execute(defeature_snippet(surface_type="CYLINDER", radius=99))
    assert "no faces matched" in result, result
    assert session._session.namespace["original"] is before
    assert session._session.namespace["part"] is before
    assert session._session.objects["part"] is published


def test_shape_list_compatibility_does_not_open_collections_or_os_imports(session):
    collection_result = session.execute("from OCP.collections import List_TopoDS_Shape")
    filesystem_result = session.execute("import os")
    assert "not allowed" in collection_result, collection_result
    assert "not allowed" in filesystem_result, filesystem_result


def test_shape_list_alias_is_idempotent(session):
    import OCP.TopTools as top_tools
    from cadai.v10.ocp_compat import install_shape_list_alias
    first = top_tools.TopTools_ListOfShape
    assert install_shape_list_alias() == {"shape_list_alias_installed": False,
                                          "topology_cast_aliases_installed": []}
    assert top_tools.TopTools_ListOfShape is first


@pytest.mark.parametrize("var", ["original", "part;print(1)", "class", "_cadai_defeature_before"])
def test_rejects_overwriting_original_or_injecting_recipe_code(var):
    with pytest.raises(ValueError):
        defeature_snippet(var=var)


@pytest.mark.parametrize("kwargs", [
    {"surface_type": "CYLINDER", "radius": float("nan")},
    {"surface_type": "CYLINDER", "radius": True},
    {"surface_type": "TORUS", "minor_radius": -1},
    {"surface_type": "CYLINDER", "zmin": 2, "zmax": 1},
    {"surface_type": "BSPLINE", "radius": 3},
])
def test_rejects_ambiguous_or_nonfinite_selectors(kwargs):
    with pytest.raises(ValueError):
        defeature_snippet(**kwargs)
