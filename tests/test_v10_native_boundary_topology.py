"""Native topology uncertainty is separate from declared source closure."""
import copy
import pytest
from cadai.v10.section_witness import _native_boundary_closed


def loop(gap=7e-6):
    rows = [{'start': [0, 0], 'end': [2, 0], 'start_vertex': 0, 'end_vertex': 1},
            {'start': [2 + gap, 0], 'end': [0, 0], 'start_vertex': 1, 'end_vertex': 0}]
    for row in rows:
        row['native_resolution_mm'] = 1e-5
        for key in ('start', 'end'):
            identity = row[key + '_vertex']
            row[key + '_vertex_point'] = [0, 0] if identity == 0 else [2, 0]
            row[key + '_vertex_tolerance_mm'] = 1e-5
    return rows


def test_bounded_exact_native_vertex_connects_without_snapping_curve_points():
    rows = loop()
    before = copy.deepcopy(rows)
    assert _native_boundary_closed(rows)
    assert rows == before


@pytest.mark.parametrize('damage', ['distinct_vertex', 'missing_precision', 'unbounded_gap', 'different_vertex_point'])
def test_topology_cannot_bridge_a_gap_without_exact_bounded_native_proof(damage):
    rows = loop()
    if damage == 'distinct_vertex':
        rows[1]['start_vertex'] = 2
    elif damage == 'missing_precision':
        rows[1].pop('start_vertex_tolerance_mm')
    elif damage == 'unbounded_gap':
        rows[1]['start'] = [2.001, 0]
    else:
        rows[1]['start_vertex_point'] = [2 + 7e-6, 0]
    assert not _native_boundary_closed(rows)


def test_an_actual_branch_remains_unresolved():
    rows = loop(0)
    rows.append(copy.deepcopy(rows[0]))
    assert not _native_boundary_closed(rows)


def test_native_precision_does_not_relax_source_profile_closure():
    from cadai.v10.section_witness import validate_ledger
    data = {'schema_version': 1, 'frame': 'part', 'sections': [{
        'id': 'own-section', 'source': {'sheet': 1, 'view': 'own', 'callout': 'two boundaries'},
        'plane': {'origin': [0, 0, 0], 'normal': [0, 0, 1], 'x_direction': [1, 0, 0]},
        'tolerance': {'linear_mm': .01, 'angular_deg': .1}, 'topology_policy': 'single_edge',
        'coverage': 'complete_profile', 'loops': [{'id': 'own-loop', 'primitives': ['one', 'two']}],
        'primitives': [{'id': 'one', 'kind': 'line', 'start': [0, 0], 'end': [2, 0]},
                       {'id': 'two', 'kind': 'line', 'start': [2.000007, 0], 'end': [0, 0]}],
        'tangencies': []}]}
    with pytest.raises(ValueError, match='clos|join'):
        validate_ledger(data)
