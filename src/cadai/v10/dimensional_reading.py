"""Source-declared dimensional readings and complete interval comparisons.

No geometry or files are consulted. A raw observed interval list is a complete
result certified by the caller; unresolved native results must not be supplied
as a partial list. An explicit resolved wrapper can carry that distinction.
"""
import math

_FIELDS = {
    "material_span": {"id", "origin", "axis", "range", "material_intervals", "tolerance_mm"},
    "envelope": {"id", "min", "max", "tolerance_mm"},
}
_MAX_INTERVALS = 16


def _number(value, name, *, positive=False):
    if type(value) not in (int, float):
        raise ValueError(f"{name} must be a finite number")
    try:
        value = float(value)
    except OverflowError:
        raise ValueError(f"{name} must be a finite number") from None
    if not math.isfinite(value) or positive and value <= 0:
        raise ValueError(f"{name} must be {'positive and ' if positive else ''}finite")
    return 0.0 if value == 0 else value


def _array(value, length, name):
    if not isinstance(value, list) or len(value) != length:
        raise ValueError(f"{name} must have exactly {length} finite coordinates")
    return [_number(item, name) for item in value]


def _difference(end, start, name):
    try:
        value = math.fsum((end, -start))
    except OverflowError:
        raise ValueError(f"{name} must have a finite positive span") from None
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must have a finite positive span")
    return value


def _precision(value, tolerance, name):
    if math.ulp(value) > tolerance:
        raise ValueError(f"{name} cannot be represented at the declared tolerance")
    lower, upper = value - tolerance, value + tolerance
    if not math.isfinite(lower) or not math.isfinite(upper) or not lower < value < upper:
        raise ValueError(f"{name} tolerance brackets are not finite and representable")


def _intervals(value, name, maximum=None):
    if not isinstance(value, list) or maximum is not None and len(value) > maximum:
        raise ValueError(f"{name} must be an ordered interval list" +
                         (f" with at most {maximum} intervals" if maximum is not None else ""))
    result = []
    for index, row in enumerate(value):
        start, end = _array(row, 2, f"{name}[{index}]")
        _difference(end, start, f"{name}[{index}]")
        if result and start <= result[-1][1]:
            raise ValueError(f"{name} must be ordered and disjoint with positive gaps")
        result.append([start, end])
    return result


def _point(origin, axis, station, tolerance):
    displacement = [station * direction for direction in axis]
    try:
        point = [math.fsum((datum, offset)) for datum, offset in zip(origin, displacement)]
    except OverflowError:
        raise ValueError("material_span derived coordinates are not finite") from None
    if not all(math.isfinite(value) for value in displacement + point):
        raise ValueError("material_span derived coordinates are not finite")
    recovered = [value - datum for value, datum in zip(point, origin)]
    if math.dist(recovered, displacement) > tolerance:
        raise ValueError("material_span displacements cannot be represented at the declared tolerance")
    for value in point:
        _precision(value, tolerance, "material_span derived coordinate")


def normalize_member(kind, raw):
    """Return an independent canonical reading; extra or incomplete keys fail."""
    if not isinstance(kind, str) or kind not in _FIELDS:
        raise ValueError("Unsupported dimensional reading kind")
    if not isinstance(raw, dict) or set(raw) != _FIELDS[kind]:
        raise ValueError(f"{kind} member requires exactly " + ", ".join(sorted(_FIELDS[kind])))
    identity = raw["id"]
    if not isinstance(identity, str) or not identity.strip() or len(identity) > 4096:
        raise ValueError("member id must be a nonempty string with at most 4096 characters")
    tolerance = _number(raw["tolerance_mm"], "tolerance_mm", positive=True)
    margin = 4 * tolerance
    if not math.isfinite(margin):
        raise ValueError("tolerance margin must remain finite")
    result = {"id": identity.strip()}
    if kind == "envelope":
        lower, upper = _array(raw["min"], 3, "min"), _array(raw["max"], 3, "max")
        extents = [_difference(end, start, "envelope") for start, end in zip(lower, upper)]
        if tolerance >= min(extents) / 4:
            raise ValueError("envelope tolerance must be smaller than a quarter of every extent")
        for value in lower + upper:
            _precision(value, tolerance, "envelope coordinate")
        result.update(min=lower, max=upper, tolerance_mm=tolerance)
        return result
    origin = _array(raw["origin"], 3, "origin")
    axis = _array(raw["axis"], 3, "axis")
    scale = max(abs(value) for value in axis)
    if scale == 0:
        raise ValueError("axis must have a finite nonzero direction")
    # Preserve a unit vector to machine precision on readback, so a saved
    # reading does not change its receipt merely by being normalized again.
    if not math.isclose(math.hypot(*axis), 1, rel_tol=0, abs_tol=4 * math.ulp(1.)):
        scaled = [value / scale for value in axis]
        magnitude = math.hypot(*scaled)
        axis = [0.0 if value == 0 else value / magnitude for value in scaled]
    span = _array(raw["range"], 2, "range")
    _difference(span[1], span[0], "range")
    intervals = _intervals(raw["material_intervals"], "material_intervals", _MAX_INTERVALS)
    for index, (start, end) in enumerate(intervals):
        if start < span[0] or end > span[1]:
            raise ValueError("material intervals must lie inside the declared range")
        if start <= span[0] + margin or end >= span[1] - margin:
            raise ValueError("material interval endpoints need outside-range margins greater than four tolerances")
        if end <= start + margin:
            raise ValueError("material interval spans must exceed four tolerances")
        if index and start <= intervals[index - 1][1] + margin:
            raise ValueError("material interval gaps must exceed four tolerances")
    for value in origin + span + [endpoint for interval in intervals for endpoint in interval]:
        _precision(value, tolerance, "material_span coordinate")
    for station in span + [endpoint for interval in intervals for endpoint in interval]:
        _point(origin, axis, station, tolerance)
    result.update(origin=origin, axis=axis, range=span, material_intervals=intervals, tolerance_mm=tolerance)
    return result


def compare_intervals(expected, observed, tolerance_mm):
    """Compare ordered complete intervals; inclusive endpoint bounds use floats.

    Observed may be a caller-certified complete list or the exact wrapper
    {status:'resolved', material_intervals:[...]}. Any unresolved/partial wrapper
    stays unknown. The native evaluator, not this arithmetic, establishes that
    every intersection was found and classified.
    """
    result = {"status": "unknown", "reason": "Interval comparison is unresolved", "endpoint_errors": []}
    try:
        tolerance = _number(tolerance_mm, "tolerance_mm", positive=True)
        expected = _intervals(expected, "expected", _MAX_INTERVALS)
        for interval in expected:
            for value in interval:
                _precision(value, tolerance, "expected endpoint")
    except ValueError as exc:
        return dict(result, reason="Invalid expected reading: " + str(exc))
    result.update(expected_count=len(expected), tolerance_mm=tolerance)
    if isinstance(observed, dict):
        if set(observed) != {"status", "material_intervals"} or observed.get("status") != "resolved":
            return dict(result, reason="Observed native intervals are incomplete or unresolved")
        observed = observed["material_intervals"]
    try:
        observed = _intervals(observed, "observed")
        for interval in observed:
            for value in interval:
                _precision(value, tolerance, "observed endpoint")
    except ValueError as exc:
        return dict(result, reason="Malformed or incomplete observed intervals: " + str(exc))
    errors, consistent = [], True
    for index, (reading, actual) in enumerate(zip(expected, observed)):
        values = []
        for wanted, measured in zip(reading, actual):
            error = measured - wanted
            if not math.isfinite(error):
                return dict(result, reason="Observed endpoint differences are not finite")
            # Inclusive bounds avoid turning e.g. 1.1 versus 1 +/- .1 into a
            # contradiction merely because subtraction rounds upwards.
            within = wanted - tolerance <= measured <= wanted + tolerance
            consistent = consistent and within
            values.append((error, within))
        errors.append({"interval_index": index, "start_error_mm": values[0][0],
                       "end_error_mm": values[1][0],
                       "max_absolute_error_mm": max(abs(value[0]) for value in values),
                       "within_tolerance": all(value[1] for value in values)})
    result.update(observed_count=len(observed), endpoint_errors=errors)
    if len(expected) != len(observed):
        return dict(result, status="contradicted", reason="Material interval count differs from the source reading")
    if not consistent:
        return dict(result, status="contradicted", reason="Material interval endpoints exceed the declared tolerance")
    return dict(result, status="consistent", reason="All material interval counts and endpoints agree within the declared tolerance")
