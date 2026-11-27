"""Drawing-declared cylindrical and conical bore samples, without CAD imports.

Profiles and wall directions are caller readings. These finite material/void
samples do not establish full conicity, sharp joins, tangency or drawing coverage.
"""
import math

MAX_SEGMENTS = 16
_SEGMENT_KEYS = {"start_depth", "end_depth", "start_diameter", "end_diameter"}


def _number(value, name, *, positive=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number")
    try:
        number = float(value)
    except (OverflowError, ValueError):
        raise ValueError(f"{name} must be a finite number") from None
    if not math.isfinite(number) or positive and number <= 0:
        raise ValueError(f"{name} must be {'positive and ' if positive else ''}finite")
    return number


def normalize_profile(value, depth):
    """Normalize 1-16 ordered segments spanning zero through the declared depth.

    Interior joins are exact. Only the final endpoint may differ from depth by
    at most 1e-9 mm of numerical roundoff; it is then canonicalized to depth.
    """
    depth = _number(depth, "depth", positive=True)
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_SEGMENTS:
        raise ValueError("profile must contain between 1 and 16 segments")
    result, previous = [], 0.0
    for index, raw in enumerate(value):
        if not isinstance(raw, dict) or set(raw) != _SEGMENT_KEYS:
            raise ValueError("profile segments require exactly start_depth, end_depth, start_diameter and end_diameter")
        segment = {key: _number(raw[key], key, positive=key.endswith("diameter"))
                   for key in ("start_depth", "end_depth", "start_diameter", "end_diameter")}
        start, end = segment["start_depth"], segment["end_depth"]
        if start != previous:
            raise ValueError("profile segments must be ordered and exactly contiguous from depth zero")
        if not start < end:
            raise ValueError("profile segments must declare a positive length before numerical normalization")
        if index == len(value) - 1:
            if abs(end - depth) > 1e-9:
                raise ValueError("profile must end at the declared depth")
            end = segment["end_depth"] = depth
        if not start < end or end > depth:
            raise ValueError("profile segments must have positive length within the declared depth")
        previous = end
        result.append(segment)
    return result


def _vector(value, name):
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError(f"{name} must have three finite coordinates")
    return [_number(component, name) for component in value]


def _direction(value, name):
    vector = _vector(value, name)
    magnitude = math.hypot(*vector)
    if not math.isfinite(magnitude) or not math.isclose(magnitude, 1, rel_tol=0, abs_tol=1e-7):
        raise ValueError(f"{name} must be a normalized finite direction")
    return [component / magnitude for component in vector]


def _basis(axis):
    seed = [0., 0., 0.]
    seed[min(range(3), key=lambda index: abs(axis[index]))] = 1.
    u = [axis[1] * seed[2] - axis[2] * seed[1],
         axis[2] * seed[0] - axis[0] * seed[2],
         axis[0] * seed[1] - axis[1] * seed[0]]
    magnitude = math.hypot(*u)
    u = [component / magnitude for component in u]
    v = [axis[1] * u[2] - axis[2] * u[1],
         axis[2] * u[0] - axis[0] * u[2],
         axis[0] * u[1] - axis[1] * u[0]]
    return u, v


def _radius(segment, station):
    fraction = (station - segment["start_depth"]) / (segment["end_depth"] - segment["start_depth"])
    radius = (1 - fraction) * (segment["start_diameter"] / 2) + fraction * (segment["end_diameter"] / 2)
    if not math.isfinite(radius) or radius <= 0:
        raise ValueError("derived profile radius is not positive and finite")
    return radius


def profile_probes(member, tolerance):
    """Return bounded-profile probe specifications or a reason to remain unknown.

    The evaluator owns query budgets and classification. No queries are made
    here, and resolution/coordinate failures discard all generated probes.
    """
    try:
        if not isinstance(member, dict):
            raise ValueError("profile member must be an object")
        if "diameter" in member:
            raise ValueError("profile members must not also declare a plain diameter")
        tolerance = _number(tolerance, "classifier tolerance", positive=True)
        depth = _number(member.get("depth"), "depth", positive=True)
        profile = normalize_profile(member.get("profile"), depth)
        entry = _vector(member.get("entry"), "entry")
        axis = _direction(member.get("axis"), "axis")
        radial = _number(member.get("radial_tolerance"), "radial_tolerance", positive=True)
        axial = _number(member.get("axial_tolerance"), "axial_tolerance", positive=True)
        minimum_radius = min(min(segment["start_diameter"], segment["end_diameter"]) / 2
                             for segment in profile)
        minimum_length = min(segment["end_depth"] - segment["start_depth"] for segment in profile)
        if not 4 * tolerance < radial < minimum_radius:
            raise ValueError("radial tolerance must exceed classifier resolution and be smaller than every radius")
        if not 4 * tolerance < axial < minimum_length / 4:
            raise ValueError("axial tolerance must exceed classifier resolution and be smaller than a quarter of every segment")
        opening = member.get("opening")
        if opening not in ("through", "blind"):
            raise ValueError("profile opening must be through or blind")
        floor = None
        if opening == "blind":
            floor = _number(member.get("floor_thickness"), "floor_thickness", positive=True)
            if axial >= floor / 4:
                raise ValueError("axial tolerance must be smaller than a quarter of the blind floor thickness")
        elif "floor_thickness" in member:
            raise ValueError("floor_thickness requires a blind opening")
        raw_directions = member.get("wall_directions")
        if not isinstance(raw_directions, list) or not 1 <= len(raw_directions) <= 8:
            raise ValueError("profile requires between 1 and 8 material-backed wall directions")
        directions = []
        for raw in raw_directions:
            direction = _direction(raw, "wall direction")
            axial_component = sum(a * d for a, d in zip(axis, direction))
            if abs(axial_component) > 1e-7:
                raise ValueError("wall directions must be perpendicular to the profile axis")
            direction = [d - axial_component * a for a, d in zip(axis, direction)]
            magnitude = math.hypot(*direction)
            direction = [component / magnitude for component in direction]
            if any(math.dist(direction, previous) <= 1e-9 for previous in directions):
                raise ValueError("profile wall directions must be distinct")
            directions.append(direction)
        slopes = []
        for segment in profile:
            slope = ((segment["end_diameter"] - segment["start_diameter"]) / 2
                     / (segment["end_depth"] - segment["start_depth"]))
            if not math.isfinite(slope) or radial / math.hypot(1, slope) <= 4 * tolerance:
                raise ValueError("profile wall brackets are too close to classifier resolution normal to the taper")
            slopes.append(slope)
        u, v = _basis(axis)
        probes = []

        def shifted_station(base, offset):
            try:
                station = math.fsum((base, offset))
            except OverflowError:
                raise ValueError("derived profile probe coordinates are not finite") from None
            if not math.isfinite(station):
                raise ValueError("derived profile probe coordinates are not finite")
            if abs((station - base) - offset) > tolerance:
                raise ValueError("profile axial probe stations cannot be represented at classifier resolution")
            return station

        def point_at(station, offset):
            try:
                displacement = [math.fsum((station * a, r)) for a, r in zip(axis, offset)]
                point = [math.fsum((p, d)) for p, d in zip(entry, displacement)]
            except OverflowError:
                raise ValueError("derived profile probe coordinates are not finite") from None
            if not all(math.isfinite(component) for component in displacement + point):
                raise ValueError("derived profile probe coordinates are not finite")
            recovered = [coordinate - datum for coordinate, datum in zip(point, entry)]
            if math.dist(recovered, displacement) > tolerance:
                raise ValueError("profile probe displacements cannot be represented at classifier resolution")
            return point

        def add(role, station, radius, direction, expected):
            offset = [radius * component for component in direction]
            probes.append((role, point_at(station, offset), expected))

        def core(role, station, radius, expected):
            probes.append((role, point_at(station, [0., 0., 0.]), expected))
            # Keep core points inside the declared minimum permitted radius.
            core_radius = 0.9 * (radius - radial)
            for direction in (u, v):
                for sign in (-1, 1):
                    add(role, station, sign * core_radius, direction, expected)

        for index, segment in enumerate(profile):
            start, end = segment["start_depth"], segment["end_depth"]
            near_start, near_end = shifted_station(start, axial), shifted_station(end, -axial)
            midpoint = math.fsum((start / 2, end / 2))
            if not start < near_start < midpoint < near_end < end:
                raise ValueError("profile axial probe stations cannot be represented inside each segment")
            for station in (near_start, midpoint, near_end):
                radius = _radius(segment, station)
                core(f"profile_core[{index}]", station, radius, "void")
                for direction in directions:
                    add(f"profile_wall_inner[{index}]", station, radius - radial, direction, "void")
                    add(f"profile_wall_outer[{index}]", station, radius + radial, direction, "material")
        for index, (left, right) in enumerate(zip(profile, profile[1:])):
            jump = right["start_diameter"] / 2 - left["end_diameter"] / 2
            if jump == 0:
                continue
            join = left["end_depth"]
            before_station, after_station = shifted_station(join, -axial), shifted_station(join, axial)
            before, after = _radius(left, before_station), _radius(right, after_station)
            gap = after - before
            if gap == 0 or (gap > 0) != (jump > 0):
                raise ValueError("the declared step cannot be resolved on both sides at this axial tolerance")
            half_gap = abs(gap) / 2
            if any((half_gap - radial) / math.hypot(1, slopes[side]) <= 4 * tolerance
                   for side in (index, index + 1)):
                raise ValueError("step shelf probes are too close to either allowed wall band at classifier resolution")
            shelf_radius = before / 2 + after / 2
            for direction in directions:
                add(f"profile_step_before[{index}]", before_station, shelf_radius, direction,
                    "void" if before > after else "material")
                add(f"profile_step_after[{index}]", after_station, shelf_radius, direction,
                    "void" if after > before else "material")
        probes.append(("opening_entry", point_at(-axial, [0., 0., 0.]), "void"))
        final_radius = profile[-1]["end_diameter"] / 2
        if opening == "through":
            probes.append(("opening_exit", point_at(shifted_station(depth, axial), [0., 0., 0.]), "void"))
        else:
            probes.append(("blind_depth_before", point_at(shifted_station(depth, -axial), [0., 0., 0.]), "void"))
            core("blind_depth_after", shifted_station(depth, axial), final_radius, "material")
            for fraction in (0.25, 0.5, 0.75):
                core("blind_floor", shifted_station(depth, floor * fraction), final_radius, "material")
        witnesses = member.get("witnesses", [])
        if not isinstance(witnesses, list):
            raise ValueError("profile witnesses must be a list")
        for witness in witnesses:
            if not isinstance(witness, dict) or witness.get("expected") not in ("material", "void"):
                raise ValueError("profile witness must declare material or void")
            probes.append(("declared_witness", _vector(witness.get("point"), "witness point"), witness["expected"]))
        return probes, None
    except (ValueError, TypeError, OverflowError) as exc:
        return [], str(exc)
