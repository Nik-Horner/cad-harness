"""Validate caller-declared complete analytic section contours, without CAD.

This validates a source reading, not a candidate or the drawing interpretation.
Coordinates are millimetres in the declared section plane. Numerical ambiguity
is rejected; drawing tolerance never closes an open source contour.
"""
import math

MAX_PRIMITIVES = 256
MAX_SOURCE_JOIN_MM = 1e-7
MIN_SOURCE_JOIN_MM = 1e-12
SOURCE_ULPS = 32
LIMITS = ("Validates only the declared line/circular-arc source contours. "
          "Near-coincident, near-tangent and under-resolved arithmetic is rejected. "
          "No fitted curves, sampled polygon, CAD result or whole-surface proof is used.")
_TAU = 2 * math.pi


def _identity(value, name):
    if not isinstance(value, str) or not value.strip() or len(value) > 4096:
        raise ValueError(name + " must be a nonempty bounded id")
    return value.strip()


def _number(value):
    if type(value) not in (int, float):
        raise ValueError("profile geometry requires finite numbers")
    try:
        value = float(value)
    except OverflowError:
        raise ValueError("profile geometry requires finite numbers") from None
    if not math.isfinite(value):
        raise ValueError("profile geometry requires finite numbers")
    return value


def _point(value):
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise ValueError("profile point requires two finite coordinates")
    return [_number(item) for item in value]


def source_join_tolerance_mm(primitives):
    """Return a strict arithmetic guard, capped at the native 1e-7 mm join.

    The guard accounts for source-coordinate ULPs, independently of the user's
    dimensional tolerance. Coordinates too coarse for this cap are unsupported.
    """
    if not isinstance(primitives, list) or not 1 <= len(primitives) <= MAX_PRIMITIVES:
        raise ValueError("complete profile requires a bounded nonempty primitive list")
    values = []
    for primitive in primitives:
        if not isinstance(primitive, dict):
            raise ValueError("profile primitive must be an object")
        for key in ("start", "end"):
            values.extend(_point(primitive.get(key)))
        if primitive.get("kind") == "arc":
            values.extend(_point(primitive.get("center")))
            values.extend(_point(primitive.get("midpoint")))
            values.append(_number(primitive.get("radius_mm")))
    guard = max(MIN_SOURCE_JOIN_MM, SOURCE_ULPS * max(math.ulp(value) for value in values))
    if not math.isfinite(guard) or guard > MAX_SOURCE_JOIN_MM:
        raise ValueError("source profile coordinates are under-resolved for the numerical join cap")
    return guard


def _subtract(first, second):
    return [a - b for a, b in zip(first, second)]


def _cross(first, second):
    return math.fsum((first[0] * second[1], -first[1] * second[0]))


def _dot(first, second):
    return math.fsum(a * b for a, b in zip(first, second))


def _at(origin, direction, distance):
    return [math.fsum((p, distance * d)) for p, d in zip(origin, direction)]


def _curve(raw, guard):
    identity = _identity(raw.get("id"), "primitive.id")
    kind = raw.get("kind")
    if kind not in ("line", "arc"):
        raise ValueError("complete profile supports only line and circular arc primitives")
    curve = {"id": identity, "kind": kind, "start": _point(raw.get("start")),
             "end": _point(raw.get("end"))}
    if kind == "line":
        curve["length"] = math.dist(curve["start"], curve["end"])
        if curve["length"] <= 16 * guard:
            raise ValueError("source line is degenerate or under-resolved")
    else:
        curve.update(center=_point(raw.get("center")), midpoint=_point(raw.get("midpoint")),
                     radius=_number(raw.get("radius_mm")), sweep=_number(raw.get("sweep_deg")))
        if curve["radius"] <= 16 * guard or not 0 < curve["sweep"] <= 360:
            raise ValueError("source arc radius or sweep is invalid or under-resolved")
        curve["theta"] = math.radians(curve["sweep"])
        curve["length"] = curve["radius"] * curve["theta"]
        if curve["length"] <= 16 * guard:
            raise ValueError("source arc is under-resolved")
        curve["angle"] = math.atan2(curve["start"][1] - curve["center"][1],
                                    curve["start"][0] - curve["center"][0])
        midpoint_angle = math.atan2(curve["midpoint"][1] - curve["center"][1],
                                    curve["midpoint"][0] - curve["center"][0])
        positive = (midpoint_angle - curve["angle"]) % _TAU
        curve["sign"] = 1 if positive <= math.pi + 1e-12 else -1
        for key, fraction in (("start", 0), ("midpoint", .5), ("end", 1)):
            angle = curve["angle"] + curve["sign"] * curve["theta"] * fraction
            expected = _at(curve["center"], [math.cos(angle), math.sin(angle)], curve["radius"])
            residual = math.dist(expected, curve[key])
            if residual > guard:
                raise ValueError(f"primitive {identity!r} {key}: source arc points, center, radius and sweep disagree numerically; "
                                 f"residual_mm={residual:.17g}, arithmetic_guard_mm={guard:.17g}, "
                                 f"expected={expected!r}, observed={curve[key]!r}. "
                                 "Compute points from source center/radius/angles without rounding; "
                                 "drawing tolerance cannot repair inconsistent source arithmetic.")
    return curve


def _on_arc(point, curve, guard):
    if curve["sweep"] == 360:
        return True
    if any(math.dist(point, curve[key]) <= guard for key in ("start", "end")):
        return True
    angle = math.atan2(point[1] - curve["center"][1], point[0] - curve["center"][0])
    delta = (curve["sign"] * (angle - curve["angle"])) % _TAU
    angular_guard = guard / curve["radius"]
    if angular_guard < delta < curve["theta"] - angular_guard:
        return True
    if curve["theta"] + angular_guard < delta < _TAU - angular_guard:
        return False
    raise ValueError("arc endpoint intersection is numerically ambiguous")


def _line_line(first, second, guard):
    a, c = first["start"], second["start"]
    r, s = _subtract(first["end"], a), _subtract(second["end"], c)
    delta = _subtract(c, a)
    determinant = _cross(r, s)
    distances = [_cross(_subtract(point, a), r) / first["length"]
                 for point in (c, second["end"])]
    if min(distances) > guard or max(distances) < -guard:
        return []
    if determinant == 0:
        if _cross(delta, r) != 0:
            if abs(_cross(delta, r)) / first["length"] <= guard:
                raise ValueError("near-coincident source lines are ambiguous")
            return []
        # An exact shared endpoint with opposite away directions cannot overlap.
        # Avoid projecting that contact through a rounded normalized length.
        for point, other in ((a, first["end"]), (first["end"], a)):
            for contact, away in ((c, second["end"]), (second["end"], c)):
                if point == contact and _dot(_subtract(other, point), _subtract(away, point)) < 0:
                    return [point]
        unit = [value / first["length"] for value in r]
        bounds = sorted(_dot(_subtract(point, a), unit) for point in (c, second["end"]))
        low, high = max(0, bounds[0]), min(first["length"], bounds[1])
        if high < low - guard:
            return []
        if high > low:
            raise ValueError("source line primitives overlap or are under-resolved")
        points = [point for point in (a, first["end"])
                  if any(math.dist(point, other) <= guard for other in (c, second["end"]))]
        if not points:
            raise ValueError("collinear endpoint contact is numerically ambiguous")
        return points
    if abs(determinant) <= guard * (first["length"] + second["length"]):
        raise ValueError("near-parallel source line intersection is ambiguous")
    t, u = _cross(delta, s) / determinant, _cross(delta, r) / determinant
    t_guard, u_guard = guard / first["length"], guard / second["length"]
    if t < -t_guard or t > 1 + t_guard or u < -u_guard or u > 1 + u_guard:
        return []
    point = _at(a, r, t)
    if not all(math.isfinite(value) for value in point):
        raise ValueError("source line intersection is not representable")
    return [point]


def _line_arc(line, arc, guard):
    origin = line["start"]
    unit = [value / line["length"] for value in _subtract(line["end"], origin)]
    delta = _subtract(arc["center"], origin)
    station, distance = _dot(delta, unit), abs(_cross(delta, unit))
    radius = arc["radius"]
    if distance > radius + guard:
        return []
    if distance == radius:
        stations = [station]
    elif abs(distance - radius) <= guard:
        raise ValueError("near-tangent source line/arc intersection is ambiguous")
    else:
        half_span = math.sqrt((radius - distance) * (radius + distance))
        stations = [station - half_span, station + half_span]
    points = [_at(origin, unit, value) for value in stations
              if -guard <= value <= line["length"] + guard]
    return [point for point in points if _on_arc(point, arc, guard)]


def _same_circle(first, second, guard):
    start1 = first["angle"] if first["sign"] == 1 else first["angle"] - first["theta"]
    start2 = second["angle"] if second["sign"] == 1 else second["angle"] - second["theta"]
    angular_guard = guard / first["radius"]
    for shift in (-2 * _TAU, -_TAU, 0, _TAU, 2 * _TAU):
        low = max(start1, start2 + shift)
        high = min(start1 + first["theta"], start2 + shift + second["theta"])
        if high > low:
            raise ValueError("source circular arcs overlap or are numerically ambiguous")
        if abs(high - low) <= angular_guard and high != low:
            raise ValueError("source circular arc separation is numerically ambiguous")
    return [point for point in (first["start"], first["end"])
            if _on_arc(point, second, guard)]


def _arc_arc(first, second, guard):
    c1, c2, r1, r2 = first["center"], second["center"], first["radius"], second["radius"]
    if c1 == c2 and r1 == r2:
        return _same_circle(first, second, guard)
    distance = math.dist(c1, c2)
    outer, inner = r1 + r2, abs(r1 - r2)
    if distance > outer + guard or distance < inner - guard:
        return []
    if distance <= guard:
        raise ValueError("near-concentric source arcs are ambiguous")
    if distance != outer and abs(distance - outer) <= guard \
            or distance != inner and abs(distance - inner) <= guard:
        raise ValueError("near-tangent source circular arcs are ambiguous")
    unit = [value / distance for value in _subtract(c2, c1)]
    along = ((r1 - r2) * (r1 + r2) + distance * distance) / (2 * distance)
    center = _at(c1, unit, along)
    height_squared = (r1 - along) * (r1 + along)
    if height_squared < 0:
        raise ValueError("source circle intersection is numerically ambiguous")
    if distance in (outer, inner):
        points = [center]
    else:
        height = math.sqrt(height_squared)
        perpendicular = [-unit[1], unit[0]]
        points = [_at(center, perpendicular, value) for value in (-height, height)]
    return [point for point in points if _on_arc(point, first, guard) and _on_arc(point, second, guard)]


def _bounds(curve):
    if curve["kind"] == "line":
        return [(min(curve["start"][i], curve["end"][i]), max(curve["start"][i], curve["end"][i]))
                for i in range(2)]
    return [(value - curve["radius"], value + curve["radius"]) for value in curve["center"]]


def _intersections(first, second, guard):
    if any(max(a[0], b[0]) - min(a[1], b[1]) > guard
           for a, b in zip(_bounds(first), _bounds(second))):
        return []
    if first["kind"] == second["kind"] == "line":
        return _line_line(first, second, guard)
    if first["kind"] == second["kind"] == "arc":
        return _arc_arc(first, second, guard)
    return _line_arc(first, second, guard) if first["kind"] == "line" else _line_arc(second, first, guard)


def _area(curves):
    origin = curves[0]["start"]
    terms = []
    for curve in curves:
        start, end = _subtract(curve["start"], origin), _subtract(curve["end"], origin)
        if curve["kind"] == "line":
            terms.append(_cross(start, end) / 2)
        else:
            center = _subtract(curve["center"], origin)
            terms.append((_cross(center, _subtract(end, start))
                          + curve["sign"] * curve["radius"] ** 2 * curve["theta"]) / 2)
    return math.fsum(terms)


def normalize_profile(raw, primitives):
    """Return normalized explicit completeness fields, or {} for located details.

    Loop primitive references follow the source start-to-end orientation. Each
    primitive belongs once; a full circle occupies a standalone one-edge loop.
    """
    if not isinstance(raw, dict):
        raise ValueError("section profile declaration must be an object")
    coverage = raw.get("coverage", "located_details")
    if coverage not in ("located_details", "complete_profile"):
        raise ValueError("section coverage must be located_details or complete_profile")
    if coverage == "located_details":
        if "loops" in raw:
            raise ValueError("source loops require explicit complete_profile coverage")
        return {}
    guard = source_join_tolerance_mm(primitives)
    try:
        curves = [_curve(primitive, guard) for primitive in primitives]
    except ValueError as exc:
        raise ValueError(f"section {raw.get('id')!r}: {exc}") from None
    known = {curve["id"]: curve for curve in curves}
    if len(known) != len(curves):
        raise ValueError("source profile primitive ids must be distinct")
    loops = raw.get("loops")
    if not isinstance(loops, list) or not 1 <= len(loops) <= MAX_PRIMITIVES:
        raise ValueError("complete profile requires a bounded nonempty loop inventory")
    normalized, loop_ids, assigned, allowed = [], set(), set(), {}
    for loop in loops:
        if not isinstance(loop, dict) or set(loop) != {"id", "primitives"}:
            raise ValueError("source loop requires only id and ordered primitives")
        identity = _identity(loop["id"], "loop.id")
        refs = loop["primitives"]
        if identity in loop_ids or not isinstance(refs, list) or not 1 <= len(refs) <= MAX_PRIMITIVES:
            raise ValueError("source loop ids must be distinct and members bounded/nonempty")
        loop_ids.add(identity)
        refs = [_identity(value, "loop primitive reference") for value in refs]
        if any(value not in known or value in assigned for value in refs) or len(set(refs)) != len(refs):
            raise ValueError("each recorded primitive must belong to exactly one source loop")
        assigned.update(refs)
        loop_curves = [known[value] for value in refs]
        full_circles = [curve for curve in loop_curves if curve["kind"] == "arc" and curve["sweep"] == 360]
        if full_circles and len(refs) != 1 or len(refs) == 1 and not full_circles:
            raise ValueError("only a full circle may form a standalone loop, without other primitives")
        for first, second in zip(loop_curves, loop_curves[1:] + loop_curves[:1]):
            if math.dist(first["end"], second["start"]) > guard:
                raise ValueError("source loop is open; drawing tolerance cannot bridge a numeric join")
            if first["id"] != second["id"]:
                pair = frozenset((first["id"], second["id"]))
                allowed.setdefault(pair, []).append(first["end"])
        perimeter = math.fsum(curve["length"] for curve in loop_curves)
        if abs(_area(loop_curves)) <= 4 * guard * perimeter:
            raise ValueError("source loop area is degenerate or numerically under-resolved")
        normalized.append({"id": identity, "primitives": refs})
    if assigned != set(known):
        raise ValueError("complete source loops must account for every recorded primitive")
    for index, first in enumerate(curves):
        for second in curves[index + 1:]:
            points = _intersections(first, second, guard)
            joints = allowed.get(frozenset((first["id"], second["id"])), [])
            if any(not any(math.dist(point, joint) <= guard for joint in joints) for point in points):
                raise ValueError("source profile curves cross or touch away from declared adjacent endpoints: "
                                 + first["id"] + "/" + second["id"])
    return {"coverage": "complete_profile", "loops": normalized}


def source_joins(profile, primitives):
    """Return ordered source endpoint joins; standalone full circles have none."""
    normalized = normalize_profile(profile, primitives)
    known = {_identity(primitive["id"], "primitive.id"): primitive for primitive in primitives}
    return [{"loop_id": loop["id"], "first": first, "first_endpoint": "end",
             "second": second, "second_endpoint": "start", "point": list(known[first]["end"])}
            for loop in normalized.get("loops", []) if len(loop["primitives"]) > 1
            for first, second in zip(loop["primitives"], loop["primitives"][1:] + loop["primitives"][:1])]
