"""Exercise legacy helper calls on constructed geometry, without a model."""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "vendor_v10"))
pytest.importorskip("build123d")
pytest.importorskip("quiddity")
pytest.importorskip("augura")
from cadai.v10.ocp_compat import install_shape_list_alias
from build123d_mcp.worker import InProcessSession
from build123d_mcp.tools.recognise_features import recognise_features
from build123d_mcp.tools.analyze_printability import analyze_printability


@pytest.fixture
def session():
    install_shape_list_alias()
    session = InProcessSession(library_path=None, allow_all_imports=False,
                               extra_allowed_imports=set(), exec_timeout=0,
                               no_sandbox=False)
    result = session.execute("""
from build123d import Solid, Plane
part = Solid.make_box(20,20,8).cut(Solid.make_cylinder(2,12,Plane(origin=(10,10,-2))))
show(part,'part')
""")
    assert "Registered 'part'" in result, result
    return session


def test_recognizer_measures_the_constructed_through_hole_and_resolves_its_face(session):
    result = json.loads(recognise_features(session._session, object_name="part",
                                          families="holes", include_faces=True))
    assert result["inventory"]["holes"] == result["matched"] == 1
    hole = result["features"][0]
    assert hole["record"]["diameter"] == pytest.approx(4)
    assert hole["record"]["depth"] == pytest.approx(8)
    assert hole["record"]["bottom"] == "through"
    faces = session._session.namespace["recognition_faces"](hole["ref"])
    assert len(faces) == 1
    assert faces[0].radius == pytest.approx(2)


def test_printability_helper_evaluates_the_constructed_block_without_api_errors(session):
    result = analyze_printability(session._session, object_name="part")
    _, payload = result.split("\n\n", 1)
    report = json.loads(payload)
    assert report == {"findings": []}, result
