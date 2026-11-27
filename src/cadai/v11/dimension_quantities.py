"""Fixed numeric selectors on source readings and current saved-bank reports.

This performs no geometry, fitting, alignment or drawing interpretation. The
caller establishes report provenance and freshness. Resolution propagates the
reports' numerical indicators plus floating arithmetic guards; it is not a
certified bound on native geometric error or full feature/drawing fidelity.
"""
import copy
import json
import math


_AXES = {"x": 0, "y": 1, "z": 2}


def _number(value, name, *, positive=False):
    if type(value) not in (int, float):
        raise ValueError(name + " must be finite numeric evidence")
    try:
        value = float(value)
    except OverflowError:
        raise ValueError(name + " must be finite numeric evidence") from None
    if not math.isfinite(value) or (positive and value <= 0):
        raise ValueError(name + " must be finite" + (" and positive" if positive else ""))
    return value


def _vector(value, size, name):
    if not isinstance(value, (list, tuple)) or len(value) != size:
        raise ValueError(name + " must contain the required coordinates")
    return [_number(item, name) for item in value]


def _text(value, name):
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError(name + " must be an explicit nonempty identity")
    return value


def _indexed(rows, key="id"):
    if not isinstance(rows, list):
        raise ValueError("An explicit evidence inventory is required")
    result = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Malformed evidence inventory")
        identity = row.get(key)
        if key == "index":
            if type(identity) is not int or identity < 0:
                raise ValueError("Native edge index must be a nonnegative integer")
        else:
            identity = _text(identity, key)
        if identity in result:
            raise ValueError("Duplicate evidence identity")
        result[identity] = row
    return result


def _row(rows, identity):
    result = _indexed(rows)
    if identity not in result:
        raise ValueError("Selected identity is absent from the evidence")
    return result[identity]


def _keys(ref, required):
    if set(ref) != {"kind", "id", "metric", *required}:
        raise ValueError("Quantity selector has missing or unsupported keys")


def _sum(*values):
    try:
        result = math.fsum(values)
    except (OverflowError, ValueError):
        raise ValueError("Quantity arithmetic is not finite") from None
    return _number(result, "Derived quantity")


def _guard(*values):
    # Account for the small, fixed arithmetic graphs below, including datum
    # cancellation. These are numerical resolution margins, not CAD proofs.
    return _sum(*(16 * math.ulp(_number(value, "Arithmetic operand")) for value in values))


def _resolution(*values):
    values = [_number(value, "Numerical resolution") for value in values]
    if any(value < 0 for value in values):
        raise ValueError("Numerical resolution cannot be negative")
    result = _sum(*values)
    if result:
        result = math.nextafter(result, math.inf)
    return _number(result, "Propagated numerical resolution")


def _finish(ref, frame, expected, observed, unit, resolution, scope, expected_resolution=0):
    if isinstance(expected, list):
        expected, observed = _vector(expected, 3, "Expected position/vector"), _vector(observed, 3, "Observed position/vector")
    elif unit == "count":
        if type(expected) is not int or type(observed) is not int:
            raise ValueError("Recorded member counts must remain exact integers")
    else:
        expected, observed = _number(expected, "Expected quantity"), _number(observed, "Observed quantity")
    return {"expected": expected, "observed": observed, "unit": unit,
            "resolution": _resolution(resolution), "expected_resolution": _resolution(expected_resolution),
            "frame": _text(frame, "frame"),
            "check": {"kind": ref["kind"], "id": ref["id"]}, "scope": scope}


def _feature(ref, ledger, report):
    from cadai.v11.feature_witness import validate_ledger, report_covers_inventory

    ledger = validate_ledger(ledger)
    if not report_covers_inventory(ledger, report):
        raise ValueError("Feature report does not cover the source inventory")
    return _feature_quantity(ref, ledger, report, _row)


def _feature_quantity(ref, ledger, report, row):
    source = row(ledger["features"], ref["id"])
    actual = row(report["features"], ref["id"])
    if actual.get("status") != "sampled_consistent" or any(
            actual.get(key) != source[key] for key in ("source", "datum", "kind", "quantity")):
        raise ValueError("Selected feature lacks consistent source-bound evidence")
    if type(actual.get("quantity")) is not int:
        raise ValueError("Feature quantity must be an integer")
    if ref["metric"] == "member_count":
        _keys(ref, ())
        members = _indexed(actual.get("members"))
        if not members or any(row.get("status") != "sampled_consistent" for row in members.values()):
            raise ValueError("Every distinct recorded member must have positive evidence")
        return _finish(ref, ledger["frame"], source["quantity"], len(members), "count", 0,
                       "Verified recorded distinct members only; not a native feature census")
    member_id = _text(ref.get("member_id"), "member_id")
    member = row(source["members"], member_id)
    checked = row(actual["members"], member_id)
    detail = checked.get("dimensional_check")
    if (checked.get("status") != "sampled_consistent" or not isinstance(detail, dict)
            or detail.get("kind") != source["kind"] or detail.get("status") != "sampled_consistent"):
        raise ValueError("Selected member has no resolved numeric dimensional evidence")
    if source["kind"] == "envelope":
        return _envelope(ref, ledger["frame"], member, detail)
    if source["kind"] == "material_span":
        return _span(ref, ledger["frame"], member, detail)
    raise ValueError("Bore samples and unsupported feature kinds are not numeric measurements")


def _envelope(ref, frame, member, detail):
    from cadai.v11.dimensional_reading import normalize_member

    expected = detail.get("expected")
    if not isinstance(expected, dict) or set(expected) != {"min", "max", "tolerance_mm"}:
        raise ValueError("Envelope source expectation is malformed")
    if normalize_member("envelope", {"id": member["id"], **expected}) != member:
        raise ValueError("Envelope expected quantities disagree with the source ledger")
    observed = detail.get("observed")
    if not isinstance(observed, dict):
        raise ValueError("Native envelope is unresolved")
    low, high = _vector(observed.get("min"), 3, "Native minimum"), _vector(observed.get("max"), 3, "Native maximum")
    if any(a >= b for a, b in zip(low, high)):
        raise ValueError("Native envelope is degenerate")
    observed = {"min": low, "max": high}
    rows = detail.get("extremum_precision_checks")
    if not isinstance(rows, list) or len(rows) != 6:
        raise ValueError("Every native envelope extremum needs precision evidence")
    resolutions = {}
    for row in rows:
        if not isinstance(row, dict) or row.get("extremum") not in ("min", "max") or row.get("axis") not in _AXES:
            raise ValueError("Malformed extremum precision evidence")
        key, axis = row["extremum"], _AXES[row["axis"]]
        identity = (key, axis)
        if identity in resolutions or row.get("status") != "consistent":
            raise ValueError("Duplicate or unresolved extremum precision evidence")
        if (_number(row.get("expected_mm"), "Extremum expected") != member[key][axis]
                or _number(row.get("observed_mm"), "Extremum observed") != observed[key][axis]):
            raise ValueError("Extremum precision evidence disagrees with its coordinates")
        resolutions[identity] = _resolution(row.get("native_resolution_mm"))
        if abs(observed[key][axis] - member[key][axis]) + resolutions[identity] >= member["tolerance_mm"]:
            raise ValueError("Envelope precision does not support a consistent extremum")
    metric = ref["metric"]
    if metric == "position":
        _keys(ref, ("member_id", "point"))
        point = ref["point"]
        if point not in ("min", "max"):
            raise ValueError("Envelope position requires point min or max")
        values = member[point] + observed[point]
        q = math.hypot(*(resolutions[(point, axis)] for axis in range(3)))
        return _finish(ref, frame, member[point], observed[point], "mm", _resolution(q, _guard(*values)),
                       "Source-declared world envelope corner; not interior material", _guard(*member[point]))
    _keys(ref, ("member_id", "axis"))
    if ref["axis"] not in _AXES or metric not in ("extent", "minimum", "maximum"):
        raise ValueError("Unsupported envelope scalar selector")
    axis = _AXES[ref["axis"]]
    if metric == "extent":
        wanted, measured = _sum(member["max"][axis], -member["min"][axis]), _sum(high[axis], -low[axis])
        q = _resolution(resolutions[("min", axis)], resolutions[("max", axis)],
                        _guard(member["min"][axis], member["max"][axis], low[axis], high[axis], wanted, measured))
        source_q = _guard(member["min"][axis], member["max"][axis], wanted)
    else:
        key = "min" if metric == "minimum" else "max"
        wanted, measured = member[key][axis], observed[key][axis]
        q = _resolution(resolutions[(key, axis)], _guard(wanted, measured))
        source_q = _guard(wanted)
    return _finish(ref, frame, wanted, measured, "mm", q, "Source-declared world envelope extrema only", source_q)


def _span(ref, frame, member, detail):
    from cadai.v11.dimensional_reading import normalize_member

    if normalize_member("material_span", detail.get("expected")) != member:
        raise ValueError("Material-span expectation disagrees with the source ledger")
    observed = detail.get("observed")
    if not isinstance(observed, dict) or observed.get("status") != "resolved":
        raise ValueError("Native material intervals are unresolved")
    intervals = observed.get("material_intervals")
    if not isinstance(intervals, list) or len(intervals) != len(member["material_intervals"]):
        raise ValueError("Native material interval count disagrees with the source")
    intervals = [_vector(row, 2, "Native material interval") for row in intervals]
    if any(start >= end or (index and start <= intervals[index - 1][1])
           for index, (start, end) in enumerate(intervals)):
        raise ValueError("Native material intervals must be positive, ordered and disjoint")
    rows = detail.get("endpoint_precision_checks")
    if not isinstance(rows, list) or len(rows) != 2 * len(intervals):
        raise ValueError("Every material endpoint needs precision evidence")
    resolutions = []
    for index, (wanted, measured) in enumerate(zip(
            [value for interval in member["material_intervals"] for value in interval],
            [value for interval in intervals for value in interval])):
        row = rows[index]
        if (not isinstance(row, dict) or row.get("status") != "consistent"
                or _number(row.get("expected_mm"), "Endpoint expected") != wanted
                or _number(row.get("observed_mm"), "Endpoint observed") != measured):
            raise ValueError("Material endpoint precision evidence is unresolved or mismatched")
        resolutions.append(_resolution(row.get("native_station_resolution_mm")))
        if abs(measured - wanted) + resolutions[-1] >= member["tolerance_mm"]:
            raise ValueError("Material precision does not support a consistent endpoint")
    index = ref.get("index")
    if type(index) is not int or not 0 <= index < len(intervals):
        raise ValueError("index must select one recorded material interval")
    expected = member["material_intervals"]
    metric = ref["metric"]
    if metric == "position":
        _keys(ref, ("member_id", "index", "point"))
        if ref["point"] not in ("start", "end"):
            raise ValueError("Material-span position requires start or end")
        endpoint = 0 if ref["point"] == "start" else 1
        wanted, measured = expected[index][endpoint], intervals[index][endpoint]
        wp, wg = _line_position(member, wanted)
        mp, mg = _line_position(member, measured)
        q = _resolution(resolutions[2 * index + endpoint] * math.hypot(*member["axis"]), wg, mg)
        return _finish(ref, frame, wp, mp, "mm", q, "Boundary station on the source-declared finite material line", wg)
    _keys(ref, ("member_id", "index"))
    if metric in ("interval_start", "interval_end"):
        endpoint = 0 if metric == "interval_start" else 1
        wanted, measured = expected[index][endpoint], intervals[index][endpoint]
        q = _resolution(resolutions[2 * index + endpoint], _guard(wanted, measured))
        source_q = _guard(wanted)
    elif metric in ("interval_length", "gap_length"):
        if metric == "gap_length":
            if index + 1 >= len(intervals):
                raise ValueError("gap_length needs a following material interval")
            starts, ends = (expected[index][1], expected[index + 1][0]), (intervals[index][1], intervals[index + 1][0])
            positions = (2 * index + 1, 2 * index + 2)
        else:
            starts, ends = expected[index], intervals[index]
            positions = (2 * index, 2 * index + 1)
        wanted, measured = _sum(starts[1], -starts[0]), _sum(ends[1], -ends[0])
        q = _resolution(*(resolutions[position] for position in positions), _guard(*starts, *ends, wanted, measured))
        source_q = _guard(*starts, wanted)
    else:
        raise ValueError("Unsupported material-span metric")
    return _finish(ref, frame, wanted, measured, "mm", q, "Ordered stations on the source-declared finite material line only", source_q)


def _line_position(member, station):
    offsets = [_number(station * direction, "Station offset") for direction in member["axis"]]
    result = [_sum(origin, offset) for origin, offset in zip(member["origin"], offsets)]
    return result, _guard(station, *member["origin"], *member["axis"], *offsets, *result)


def _full_circle(curve):
    return curve["kind"] == "arc" and abs(curve["sweep_deg"] - 360) <= max(64 * math.ulp(360.), 1e-10)


def _section(ref, ledger, report):
    from cadai.v11.section_witness import validate_ledger, report_covers_inventory

    ledger = validate_ledger(ledger)
    if not report_covers_inventory(ledger, report):
        raise ValueError("Section report does not cover the source inventory")
    return _section_quantity(ref, ledger, report, _row)


def _section_quantity(ref, ledger, report, row):
    source = row(ledger["sections"], ref["id"])
    actual = row(report["sections"], ref["id"])
    if (actual.get("status") != "consistent" or actual.get("section_status") != "resolved"
            or any(actual.get(key) != source[key] for key in ("source", "plane", "tolerance", "topology_policy"))):
        raise ValueError("Selected section lacks consistent source-bound evidence")
    for key in ("origin", "normal", "x_direction"):
        _vector(actual["plane"].get(key), 3, "Reported source plane " + key)
    for key in ("linear_mm", "angular_deg"):
        _number(actual["tolerance"].get(key), "Reported source tolerance", positive=True)
    pid = _text(ref.get("primitive_id"), "primitive_id")
    expected = row(source["primitives"], pid)
    checked = row(actual["primitives"], pid)
    if checked.get("status") != "consistent" or checked.get("expected") != expected:
        raise ValueError("Selected primitive expectation is unresolved or changed")
    for key in ("start", "end"):
        _vector(checked["expected"].get(key), 2, "Reported source " + key)
    if expected["kind"] == "arc":
        for key in ("center", "midpoint"):
            _vector(checked["expected"].get(key), 2, "Reported source arc " + key)
        for key in ("radius_mm", "sweep_deg"):
            _number(checked["expected"].get(key), "Reported source arc " + key, positive=True)
    curves = _indexed(actual.get("observed_curves"), "index")
    edge_index = checked.get("edge_index")
    if type(edge_index) is not int or edge_index not in curves or checked.get("observed") != curves[edge_index]:
        raise ValueError("Selected primitive has no unique matching native edge")
    observed = curves[edge_index]
    if observed.get("kind") != expected["kind"]:
        raise ValueError("Native curve is unsupported or of another kind")
    for key in ("start", "end", "midpoint"):
        _vector(observed.get(key), 2, "Native curve " + key)
    q = _resolution(observed.get("native_resolution_mm"))
    if q >= source["tolerance"]["linear_mm"]:
        raise ValueError("Native section precision cannot resolve the source linear tolerance")
    length = _number(observed.get("length_mm"), "Native curve length", positive=True)
    if expected["kind"] == "arc":
        _vector(observed.get("center"), 2, "Native arc center")
        radius = _number(observed.get("radius_mm"), "Native arc radius", positive=True)
        sweep = _number(observed.get("sweep_deg"), "Native arc sweep", positive=True)
        if sweep > 360 + 1e-10:
            raise ValueError("Native arc sweep exceeds one circle")
        angular = _number(math.degrees(q / min(expected["radius_mm"], radius)), "Arc angular resolution")
        derived_length = _number(radius * math.radians(sweep), "Native analytic arc length", positive=True)
    else:
        derived_length = _number(math.dist(observed["start"], observed["end"]), "Native analytic line length", positive=True)
    if abs(derived_length - length) > _guard(derived_length, length):
        raise ValueError("Native curve length disagrees with its analytic parameters")
    metric = ref["metric"]
    if metric in ("position", "vector", "coordinate"):
        _keys(ref, ("primitive_id", "point", "axis") if metric == "coordinate" else
                   ("primitive_id", "point") if metric == "position" else ("primitive_id",))
        if metric == "coordinate" and ref["axis"] not in _AXES:
            raise ValueError("Section coordinate requires a world axis x, y or z")
        point = ref.get("point")
        source_q = 0
        if metric in ("position", "coordinate") and point not in ("start", "end", "center"):
            raise ValueError("Section position requires start, end or arc center")
        if point == "center":
            if expected["kind"] != "arc":
                raise ValueError("Only an analytic arc has a center")
            wanted, measured = expected[point], observed[point]
        else:
            if _full_circle(expected) or _full_circle(observed):
                raise ValueError("A full circle has no unambiguous source endpoint phase")
            orientations = []
            for first, second in (("start", "end"), ("end", "start")):
                error = max(math.dist(expected["start"], observed[first]), math.dist(expected["end"], observed[second]))
                if error + q < source["tolerance"]["linear_mm"]:
                    orientations.append((first, second))
            if len(orientations) != 1:
                raise ValueError("Source/native endpoint orientation is unresolved or ambiguous")
            first, second = orientations[0]
            if metric == "vector":
                wanted = [_sum(end, -start) for start, end in zip(expected["start"], expected["end"])]
                measured = [_sum(end, -start) for start, end in zip(observed[first], observed[second])]
                q = _resolution(2 * q, _guard(*expected["start"], *expected["end"], *observed[first], *observed[second]))
                source_q = _guard(*expected["start"], *expected["end"], *wanted)
            else:
                wanted, measured = expected[point], observed[first if point == "start" else second]
        wp, wg, scale = _world(source["plane"], wanted, vector=metric == "vector")
        mp, mg, _ = _world(source["plane"], measured, vector=metric == "vector")
        if metric == "coordinate":
            axis = _AXES[ref["axis"]]
            wp, mp = wp[axis], mp[axis]
        return _finish(ref, ledger["frame"], wp, mp, "mm", _resolution(q * scale, wg, mg),
                       "Matched analytic section primitive in the source-declared world datum", _resolution(source_q * scale, wg))
    _keys(ref, ("primitive_id",))
    if metric in ("radius", "diameter", "sweep"):
        if expected["kind"] != "arc":
            raise ValueError("This metric requires an analytic circular arc")
        if metric == "sweep":
            wanted, measured, unit = expected["sweep_deg"], sweep, "deg"
            q = _resolution(angular, _guard(wanted, measured))
            source_q = _guard(wanted)
        else:
            scale = 2 if metric == "diameter" else 1
            wanted, measured, unit = scale * expected["radius_mm"], scale * radius, "mm"
            q = _resolution(scale * q, _guard(wanted, measured))
            source_q = _guard(expected["radius_mm"], wanted)
    elif metric == "length":
        wanted = math.dist(expected["start"], expected["end"]) if expected["kind"] == "line" else expected["radius_mm"] * math.radians(expected["sweep_deg"])
        measured, unit = length, "mm"
        source_q = _guard(*expected["start"], *expected["end"], wanted) if expected["kind"] == "line" else _arc_guard(expected, wanted)
        q = _resolution(2 * q, _guard(*expected["start"], *expected["end"], *observed["start"], *observed["end"], wanted, measured)) if expected["kind"] == "line" else _resolution(
            max(math.radians(expected["sweep_deg"]), math.radians(sweep)) * q,
            max(expected["radius_mm"], radius) * math.radians(angular),
            q * math.radians(angular), _guard(wanted, measured, radius, sweep), source_q)
    else:
        raise ValueError("Unsupported analytic section metric")
    return _finish(ref, ledger["frame"], wanted, measured, unit, q,
                   "Matched analytic curve in one source-declared section only", source_q)


def _arc_guard(curve, length):
    radius, sweep = curve["radius_mm"], curve["sweep_deg"]
    theta = math.radians(sweep)
    angular_q = _resolution(math.radians(_guard(sweep)), _guard(theta))
    return _resolution(theta * _guard(radius), radius * angular_q, _guard(length))


def _world(plane, point, *, vector=False):
    x, normal = plane["x_direction"], plane["normal"]
    cross_terms = [(normal[1] * x[2], -normal[2] * x[1]),
                   (normal[2] * x[0], -normal[0] * x[2]),
                   (normal[0] * x[1], -normal[1] * x[0])]
    y = [_sum(*terms) for terms in cross_terms]
    origin = [0., 0., 0.] if vector else plane["origin"]
    terms = [[point[0] * a, point[1] * b] for a, b in zip(x, y)]
    result = [_sum(datum, *offsets) for datum, offsets in zip(origin, terms)]
    operands = [*point, *origin, *x, *normal, *y, *(value for row in terms for value in row), *result]
    basis_q = _guard(*(value for terms in cross_terms for value in terms), *y)
    return result, _resolution(_guard(*operands), abs(point[1]) * basis_q), math.hypot(math.hypot(*x), math.hypot(*y))


def resolve_quantity(ref, *, feature_ledger=None, section_ledger=None,
                     feature_report=None, section_report=None):
    """Resolve a fixed selector or reject missing, malformed or unknown evidence.

    Scalars use mm, degrees or recorded-member counts. Position and vector
    selectors return three world coordinates/components. No raw metadata,
    checking tolerance or point-classification result is a measurable quantity.
    """
    if not isinstance(ref, dict):
        raise ValueError("Quantity reference must be an object")
    for key in ("kind", "id", "metric"):
        _text(ref.get(key), key)
    try:
        if ref["kind"] == "feature":
            return _feature(ref, feature_ledger, feature_report)
        if ref["kind"] == "section":
            return _section(ref, section_ledger, section_report)
        raise ValueError("Quantity kind must be feature or section")
    except (KeyError, TypeError, OverflowError, ZeroDivisionError) as exc:
        raise ValueError("Malformed or unsupported quantity evidence") from exc


class _QuantitySnapshot:
    """Reuse normalization and selectors only inside one coverage evaluation.

    No cache survives a new completion check. Callers still establish saved-bank
    provenance and freshness; each expression still checks its own ownership.
    """

    def __init__(self, **facts):
        self._facts = copy.deepcopy(facts)
        self._inventories = {}
        self._inventory_errors = {}
        self._indices = {}
        self._quantities = {}

    def _inventory(self, kind):
        if kind in self._inventory_errors:
            raise ValueError(self._inventory_errors[kind])
        if kind not in self._inventories:
            if kind == "feature":
                from cadai.v11.feature_witness import validate_ledger, report_covers_inventory
            else:
                from cadai.v11.section_witness import validate_ledger, report_covers_inventory
            try:
                ledger = validate_ledger(self._facts.get(kind + "_ledger"))
                report = self._facts.get(kind + "_report")
                if not report_covers_inventory(ledger, report):
                    raise ValueError(kind.capitalize() + " report does not cover the source inventory")
            except ValueError as exc:
                self._inventory_errors[kind] = str(exc)
                raise
            self._inventories[kind] = (ledger, report)
        return self._inventories[kind]

    def _row(self, rows, identity):
        # Rows belong to the retained snapshot, so their identities cannot be
        # reused by a later report or modified by the caller during this check.
        key = id(rows)
        if key not in self._indices:
            self._indices[key] = _indexed(rows)
        if identity not in self._indices[key]:
            raise ValueError("Selected identity is absent from the evidence")
        return self._indices[key][identity]

    def __call__(self, ref):
        if not isinstance(ref, dict):
            raise ValueError("Quantity reference must be an object")
        for key in ("kind", "id", "metric"):
            _text(ref.get(key), key)
        if ref["kind"] not in ("feature", "section"):
            raise ValueError("Quantity kind must be feature or section")
        try:
            key = json.dumps(ref, sort_keys=True, allow_nan=False)
            if key not in self._quantities:
                ledger, report = self._inventory(ref["kind"])
                resolve = _feature_quantity if ref["kind"] == "feature" else _section_quantity
                self._quantities[key] = resolve(ref, ledger, report, self._row)
            return copy.deepcopy(self._quantities[key])
        except (KeyError, TypeError, OverflowError, ZeroDivisionError) as exc:
            raise ValueError("Malformed or unsupported quantity evidence") from exc
