"""Exact identity controls for diagnostic execution; constructed geometry only."""
from types import SimpleNamespace
import pytest
bd = pytest.importorskip("build123d")
from cadai.v10.execution_identity import capture


def session(shape):
    return SimpleNamespace(current_shape=shape, objects={"part": shape},
                           namespace={"part": shape}, object_groups={}, drawing_annotations={},
                           drawing_page=None, geometry_refs={})


def test_source_calculation_and_read_only_native_queries_keep_identity():
    solid = bd.Solid.make_box(20, 12, 10)
    state = session(solid)
    before = capture(state)
    assert before is not None
    state.namespace["source_reading"] = {"radius": 2 ** .5, "source": "own drawing"}
    assert solid.volume == pytest.approx(2400)
    assert len(solid.edges()) == 12
    assert capture(state) == before


@pytest.mark.parametrize("change", ["binding", "current", "addition", "removal", "location", "drawing"])
def test_mutations_cannot_retain_identity(change):
    solid = bd.Solid.make_box(20, 12, 10)
    state = session(solid)
    before = capture(state)
    if change == "binding":
        state.namespace["part"] = solid.moved(bd.Location((1, 0, 0)))
    elif change == "current":
        state.current_shape = solid.moved(bd.Location((1, 0, 0)))
    elif change == "addition":
        state.objects["other"] = solid
    elif change == "removal":
        del state.objects["part"]
    elif change == "location":
        solid.move(bd.Location((1, 0, 0)))
    else:
        state.drawing_page = {"width": 30}
    assert capture(state) != before


def test_equal_bounds_volume_and_face_count_do_not_prove_identity():
    block = bd.Solid.make_box(20, 12, 10)
    first = block.cut(bd.Solid.make_cylinder(2, 12, bd.Plane(origin=(4, 6, -1))))
    second = block.cut(bd.Solid.make_cylinder(2, 12, bd.Plane(origin=(16, 6, -1))))
    assert first.volume == pytest.approx(second.volume)
    assert len(first.faces()) == len(second.faces())
    assert first.bounding_box().size == second.bounding_box().size
    assert capture(session(first)) != capture(session(second))


def test_missing_or_unsupported_state_is_not_identity():
    state = session(None)
    assert capture(state) is None
    state = session(bd.Solid.make_box(2, 2, 2))
    state.objects["unsupported"] = object()
    assert capture(state) is None


def test_known_empty_identity_can_support_source_algebra_but_cannot_hide_geometry():
    state = session(None)
    state.objects = {}
    state.namespace = {}
    before = capture(state, allow_empty=True)
    assert before is not None
    state.namespace['source_plan'] = {'radius': 2 ** .5}
    assert capture(state, allow_empty=True) == before
    state.namespace['part'] = bd.Solid.make_box(2, 2, 2)
    assert capture(state, allow_empty=True) != before


def test_analysis_before_construction_preserves_proven_empty_session_revision():
    from scripts.harness_v10 import Server
    state = session(None)
    state.objects = {}
    state.namespace = {}
    server = Server.__new__(Server)
    server._bd = SimpleNamespace(_resolve_session=lambda: SimpleNamespace(_session=state))
    server.hobby = False
    server._build_n = 0
    server._execute_unchanged = False
    def execute(code):
        exec(code, {}, state.namespace)
        return {'status': 'ok'}
    server._bd_tools = lambda: {'execute': SimpleNamespace(fn=execute)}
    assert 'error' not in server._analyze("source_plan = {'radius': 2 ** .5}")
    assert server._build_n == 0 and server._execute_unchanged


def test_native_identity_does_not_waive_hobby_recipe_provenance():
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    from harness_v10 import Server
    server = Server.__new__(Server)
    state = session(bd.Solid.make_box(20, 12, 10))
    server._bd = SimpleNamespace(_resolve_session=lambda: SimpleNamespace(_session=state))
    server.hobby = True
    assert server._execution_identity() is None
    server.hobby = False
    assert server._execution_identity() == capture(state)


@pytest.mark.parametrize("code,unchanged", [
    ("source_data = {'half_width': 20 / 2}", True),
    ("part = part.moved(bd.Location((1,0,0)))", False),
    ("diagnostic_shape = bd.Solid.make_box(1,1,1)", False),
    ("raise ValueError('own error')", False),
])
def test_analysis_retains_revision_only_after_exact_successful_native_identity(code, unchanged):
    from scripts.harness_v10 import Server
    state = session(bd.Solid.make_box(20, 12, 10))
    server = Server.__new__(Server)
    server._bd = SimpleNamespace(_resolve_session=lambda: SimpleNamespace(_session=state))
    server.hobby = False
    server._build_n = 7
    server._execute_unchanged = False
    def execute(code):
        try:
            exec(code, {'bd': bd}, state.namespace)
            return {'status': 'ok'}
        except Exception as exc:
            return {'error': str(exc)}
    server._bd_tools = lambda: {'execute': SimpleNamespace(fn=execute)}
    result = server._analyze(code)
    assert ('error' not in result) is unchanged
    assert server._build_n == (7 if unchanged else 8)
    assert server._execute_unchanged is unchanged
