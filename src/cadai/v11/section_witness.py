"""Located analytic section details against one own solid.

Expectations are caller readings of a declared drawing or edit. Local details
check specified curves; explicit complete profiles account for all boundaries
in the declared plane. Neither establishes intent or whole surface fidelity.
CAD imports are lazy. Curves are never fitted to unsupported native geometry.
"""
import math


MAX_SECTIONS = 32
MAX_PRIMITIVES = 256
MAX_EDGES = 512
NATIVE_JOIN_TOLERANCE_MM = 1e-7
NATIVE_CLASSIFIER_TOLERANCE_MM = 1e-7
MIN_TRANSVERSE_SINE = 1e-7
LIMITATION = ("Located analytic curves in the declared sections only. Reading and "
              "plane choices are caller assertions; this is not full dimensional "
              "or surface proof. Split substitutes require a revised explicit contract. "
              "A missing expectation remains unknown if any unsupported curve is in "
              "that section; unrelated unsupported curves do not invalidate a located match. "
              "Explicit complete profiles require every resolved native edge and every source loop join; "
              "unsupported or under-resolved boundaries prevent completeness. "
              "Native source-normal and material-side checks use finite interior stations; "
              "they do not prove transversality between every station.")


def _text(value, name):
    if not isinstance(value, str) or not value.strip() or len(value) > 4096:
        raise ValueError(f"{name} requires a nonempty bounded string")
    return value.strip()


def _number(value, name, low=None, high=None):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} requires a finite number")
    try:
        value = float(value)
    except (OverflowError, ValueError):
        raise ValueError(f"{name} requires a finite number") from None
    if not math.isfinite(value) or (low is not None and value <= low) \
            or (high is not None and value > high):
        raise ValueError(f"{name} is outside its finite bounds")
    return value


def _vector(value, name, length):
    if not isinstance(value, (list, tuple)) or len(value) != length:
        raise ValueError(f"{name} requires {length} coordinates")
    return [_number(v, name) for v in value]


def _list(value, name, maximum):
    if not isinstance(value, list) or len(value) > maximum:
        raise ValueError(f"{name} requires a bounded list")
    return value


def _object(value, name):
    if not isinstance(value, dict):
        raise ValueError(f"{name} requires an object")
    return value


def _unit(value, name):
    value = _vector(value, name, 3)
    size = math.hypot(*value)
    if not math.isfinite(size) or size <= 0:
        raise ValueError(f"{name} must have a finite nonzero length")
    return [v / size for v in value]


def _cross(a, b):
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2],
            a[0] * b[1] - a[1] * b[0]]


def _angle(a, b):
    size = math.hypot(*a) * math.hypot(*b)
    if size <= 0 or not math.isfinite(size):
        raise ValueError("unresolved tangent")
    cosine = abs(sum(x * y for x, y in zip(a, b)) / size)
    return math.degrees(math.acos(min(1.0, cosine)))


def _smooth_angle(first, second):
    """Away vectors must be opposite at a smooth join, including curve orientation."""
    sizes = [math.hypot(*first), math.hypot(*second)]
    if any(size <= 0 or not math.isfinite(size) for size in sizes):
        raise ValueError("unresolved tangent")
    first, second = [[value / size for value in vector] for vector, size in zip((first, second), sizes)]
    cross = math.fsum((first[0] * second[1], -first[1] * second[0]))
    cosine = -math.fsum(a * b for a, b in zip(first, second))
    return math.degrees(math.atan2(abs(cross), cosine))


def _tangent_resolution(curve):
    scale = curve["length_mm"] if curve["kind"] == "line" else curve["radius_mm"]
    return math.degrees(math.asin(min(1., 2 * curve["native_resolution_mm"] / scale)))


def _arc_sign(curve):
    center, start, midpoint = curve["center"], curve["start"], curve["midpoint"]
    a = math.atan2(start[1] - center[1], start[0] - center[0])
    b = math.atan2(midpoint[1] - center[1], midpoint[0] - center[0])
    positive = (b - a) % (2 * math.pi)
    return 1 if positive <= math.pi + 1e-12 else -1


def _tangent(curve, point):
    if curve["kind"] == "line":
        return [b - a for a, b in zip(curve["start"], curve["end"])]
    delta = [a - b for a, b in zip(point, curve["center"])]
    return [-delta[1], delta[0]]


def _endpoint(curve, point, tolerance):
    matches = [key for key in ("start", "end") if math.dist(curve[key], point) <= tolerance]
    if len(matches) != 1:
        raise ValueError("join endpoint is missing or ambiguous on a closed curve")
    return matches[0]


def _away_tangent(curve, endpoint):
    if curve["kind"] == "line":
        other = "end" if endpoint == "start" else "start"
        return [b - a for a, b in zip(curve[endpoint], curve[other])]
    sign = _arc_sign(curve) * (1 if endpoint == "start" else -1)
    return [sign * value for value in _tangent(curve, curve[endpoint])]


def validate_ledger(data):
    """Normalize sourced local line/arc expectations and endpoint tangencies.

    Coordinates of primitives are millimetres in each plane's x/y basis; y is
    normal cross x_direction. An arc requires start/midpoint/end, center, radius
    and positive sweep <=360 degrees. Reversed native orientation is accepted.
    The explicit single_edge policy refuses to silently merge split topology.
    Tolerances are positive, bounded linear mm and angular degrees per section.
    """
    data = _object(data, "ledger")
    if type(data.get("schema_version")) is not int or data["schema_version"] != 1:
        raise ValueError("ledger.schema_version must be 1")
    result = {"schema_version": 1, "frame": _text(data.get("frame"), "frame"), "sections": []}
    sections = _list(data.get("sections"), "sections", MAX_SECTIONS)
    ids, primitive_count = set(), 0
    for raw in sections:
        raw = _object(raw, "section")
        identity = _text(raw.get("id"), "section.id")
        if identity in ids:
            raise ValueError("duplicate section id")
        ids.add(identity)
        source = _object(raw.get("source"), "section.source")
        sheet = source.get("sheet")
        if sheet != "edit_instruction" and (type(sheet) is not int or sheet < 1):
            raise ValueError("source.sheet must name a declared sheet or edit_instruction")
        source = {"sheet": sheet, "view": _text(source.get("view"), "source.view"),
                  "callout": _text(source.get("callout"), "source.callout")}
        plane = _object(raw.get("plane"), "plane")
        plane = {"origin": _vector(plane.get("origin"), "plane.origin", 3),
                 "normal": _unit(plane.get("normal"), "plane.normal"),
                 "x_direction": _unit(plane.get("x_direction"), "plane.x_direction")}
        if abs(sum(a * b for a, b in zip(plane["normal"], plane["x_direction"]))) > 1e-9:
            raise ValueError("plane.x_direction must be perpendicular to normal")
        tolerance = _object(raw.get("tolerance"), "tolerance")
        tolerance = {"linear_mm": _number(tolerance.get("linear_mm"), "linear_mm", 0, 1),
                     "angular_deg": _number(tolerance.get("angular_deg"), "angular_deg", 0, 5)}
        if tolerance["linear_mm"] < 1e-9:
            raise ValueError("linear_mm is below the supported numerical floor")
        if raw.get("topology_policy") != "single_edge":
            raise ValueError("topology_policy must explicitly be single_edge")
        primitives = _list(raw.get("primitives"), "primitives", MAX_PRIMITIVES)
        if not primitives:
            raise ValueError("a section requires at least one located primitive")
        normalized, known = [], {}
        for primitive in primitives:
            primitive = _object(primitive, "primitive")
            pid = _text(primitive.get("id"), "primitive.id")
            if pid in known:
                raise ValueError("duplicate primitive id")
            kind = primitive.get("kind")
            if kind not in ("line", "arc"):
                raise ValueError("primitive.kind must be line or arc")
            item = {"id": pid, "kind": kind,
                    "start": _vector(primitive.get("start"), "primitive.start", 2),
                    "end": _vector(primitive.get("end"), "primitive.end", 2)}
            if kind == "line":
                span = math.dist(item["start"], item["end"])
                if not math.isfinite(span) or span <= 10 * tolerance["linear_mm"]:
                    raise ValueError(f"section {identity!r} primitive {pid!r}: line span is too small for its linear tolerance; span_mm={span:.17g}, linear_mm={tolerance['linear_mm']:.17g}; requires span > 10 * linear_mm")
            else:
                item.update(center=_vector(primitive.get("center"), "arc.center", 2),
                            midpoint=_vector(primitive.get("midpoint"), "arc.midpoint", 2),
                            radius_mm=_number(primitive.get("radius_mm"), "radius_mm", 0),
                            sweep_deg=_number(primitive.get("sweep_deg"), "sweep_deg", 0, 360))
                span = math.radians(item["sweep_deg"]) * item["radius_mm"]
                if not math.isfinite(span) or item["radius_mm"] <= 10 * tolerance["linear_mm"] \
                        or span <= 10 * tolerance["linear_mm"]:
                    raise ValueError("arc span/radius is too small for its linear tolerance")
                for key in ("start", "midpoint", "end"):
                    if abs(math.dist(item[key], item["center"]) - item["radius_mm"]) > tolerance["linear_mm"]:
                        raise ValueError("arc points must agree with its declared center and radius")
                sign = _arc_sign(item)
                angle = math.atan2(item["start"][1] - item["center"][1],
                                   item["start"][0] - item["center"][0])
                for key, fraction in (("midpoint", .5), ("end", 1)):
                    expected = angle + sign * math.radians(item["sweep_deg"]) * fraction
                    point = [item["center"][0] + item["radius_mm"] * math.cos(expected),
                             item["center"][1] + item["radius_mm"] * math.sin(expected)]
                    if math.dist(point, item[key]) > tolerance["linear_mm"]:
                        raise ValueError("arc points and sweep disagree")
            if any({k: v for k, v in item.items() if k != "id"} ==
                   {k: v for k, v in prior.items() if k != "id"} for prior in normalized):
                raise ValueError("duplicate primitive expectation")
            normalized.append(item)
            known[pid] = item
        tangencies, tids = [], set()
        for raw_join in _list(raw.get("tangencies", []), "tangencies", MAX_PRIMITIVES):
            raw_join = _object(raw_join, "tangency")
            tid = _text(raw_join.get("id"), "tangency.id")
            first = _text(raw_join.get("first"), "tangency.first")
            second = _text(raw_join.get("second"), "tangency.second")
            if tid in tids or first == second or first not in known or second not in known:
                raise ValueError("tangency requires a distinct id and two recorded primitives")
            tids.add(tid)
            point = _vector(raw_join.get("point"), "tangency.point", 2)
            endpoints = [_endpoint(known[pid], point, tolerance["linear_mm"]) for pid in (first, second)]
            if _smooth_angle(_away_tangent(known[first], endpoints[0]),
                             _away_tangent(known[second], endpoints[1])) > tolerance["angular_deg"]:
                raise ValueError("declared primitives do not define a smooth tangent join")
            tangencies.append({"id": tid, "first": first, "second": second, "point": point})
        primitive_count += len(normalized)
        from cadai.v11.section_profile import normalize_profile
        profile = normalize_profile(raw, normalized)
        result["sections"].append({"id": identity, "source": source, "plane": plane,
                                  "tolerance": tolerance, "topology_policy": "single_edge",
                                  "primitives": normalized, "tangencies": tangencies, **profile})
    if primitive_count > MAX_PRIMITIVES:
        raise ValueError("ledger exceeds its total primitive limit")
    return result


def _local(point, plane):
    delta = [point[i] - plane["origin"][i] for i in range(3)]
    y_direction = _cross(plane["normal"], plane["x_direction"])
    return [sum(a * b for a, b in zip(delta, basis))
            for basis in (plane["x_direction"], y_direction)]


def _point(native):
    return [native.X(), native.Y(), native.Z()]


def _native_boundary_closed(edges):
    from cadai.v11.section_profile_coverage import shared_vertex_precision
    endpoints = [(edge, key) for edge in edges for key in ("start", "end")]
    for index, (edge, key) in enumerate(endpoints):
        peers = 0
        for other_index, (other, other_key) in enumerate(endpoints):
            if index == other_index:
                continue
            shared = False
            identity = edge.get(key + "_vertex")
            if type(identity) is int and identity >= 0 and identity == other.get(other_key + "_vertex"):
                resolution = max(edge.get("native_resolution_mm", 0), other.get("native_resolution_mm", 0))
                if math.isfinite(resolution) and resolution > 0:
                    shared = shared_vertex_precision(edge, other, (key, other_key),
                                                     math.nextafter(resolution, math.inf))
            # Retain the original coordinate screen for ambiguity. Exact
            # native vertex proof adds bounded joins without moving endpoints;
            # source tolerance and complete-profile precision are checked later.
            if shared or math.dist(edge[key], other[other_key]) <= 1e-6:
                peers += 1
        if peers != 1:
            return False
    return bool(endpoints)


def _native_section(shape, plane):
    from OCP.BRep import BRep_Tool
    from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Curve2d, BRepAdaptor_Surface
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Section
    from OCP.BRepClass3d import BRepClass3d_SolidClassifier
    from OCP.BRepLProp import BRepLProp_SLProps
    from OCP.GeomAbs import GeomAbs_Plane, GeomAbs_Line, GeomAbs_Circle
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_IN, TopAbs_OUT
    from OCP.TopExp import TopExp, TopExp_Explorer
    from OCP.TopoDS import TopoDS, TopoDS_Shape
    from OCP.gp import gp_Dir, gp_Pln, gp_Pnt, gp_Vec

    # A plane on a material face can produce a boundary without a transverse
    # material section. Keep that degeneracy explicit rather than certifying it.
    source_faces = list(shape.faces())
    for face in source_faces:
        adaptor = BRepAdaptor_Surface(face.wrapped)
        if adaptor.GetType() == GeomAbs_Plane:
            native = adaptor.Plane()
            direction = _point(native.Axis().Direction())
            delta = [a - b for a, b in zip(_point(native.Location()), plane["origin"])]
            if abs(abs(sum(a * b for a, b in zip(direction, plane["normal"]))) - 1) < 1e-9 \
                    and abs(sum(a * b for a, b in zip(delta, plane["normal"]))) <= 1e-7:
                return {"status": "unknown", "reason": "section plane is coincident with a planar material face", "edges": []}
    operation = BRepAlgoAPI_Section(shape.wrapped,
        gp_Pln(gp_Pnt(*plane["origin"]), gp_Dir(*plane["normal"])), False)
    operation.Approximation(False)
    operation.ComputePCurveOn1(True)
    operation.Build()
    if not operation.IsDone() or operation.Shape().IsNull():
        return {"status": "unknown", "reason": "native section did not complete", "edges": []}
    explorer = TopExp_Explorer(operation.Shape(), TopAbs_EDGE)
    native_edges, native_vertices, edges = [], [], []
    classifier = BRepClass3d_SolidClassifier(shape.solids()[0].wrapped)
    y_direction = _cross(plane["normal"], plane["x_direction"])
    while explorer.More():
        native = TopoDS.Edge_s(explorer.Current())
        explorer.Next()
        if any(native.IsSame(prior) for prior in native_edges):
            continue
        if len(native_edges) >= MAX_EDGES:
            return {"status": "unknown", "reason": "section edge budget exceeded", "edges": edges,
                    "truncated": True}
        native_edges.append(native)
        adaptor = BRepAdaptor_Curve(native)
        first, last = adaptor.FirstParameter(), adaptor.LastParameter()
        if not all(math.isfinite(v) for v in (first, last)) or last <= first:
            return {"status": "unknown", "reason": "section contains a degenerate curve", "edges": edges}
        world_samples = {key: _point(adaptor.Value(value))
                   for key, value in (("start", first), ("midpoint", (first + last) / 2), ("end", last))}
        samples = {key: _local(value, plane) for key, value in world_samples.items()}
        row = {"index": len(edges), "curve_type": str(adaptor.GetType()), **samples}
        endpoint_vertices, vertex_tolerances = [], []
        for vertex in (TopExp.FirstVertex_s(native), TopExp.LastVertex_s(native)):
            if vertex.IsNull():
                return {"status": "unknown", "reason": "section endpoint vertex is unavailable", "edges": edges}
            identity = next((i for i, previous in enumerate(native_vertices) if vertex.IsSame(previous)), None)
            if identity is None:
                identity = len(native_vertices)
                native_vertices.append(vertex)
            endpoint_vertices.append((identity, _local(_point(BRep_Tool.Pnt_s(vertex)), plane), BRep_Tool.Tolerance_s(vertex)))
            vertex_tolerances.append(BRep_Tool.Tolerance_s(vertex))
        for key in ("start", "end"):
            identity, point, vertex_tolerance = min(endpoint_vertices, key=lambda entry: math.dist(entry[1], row[key]))
            residual = math.dist(point, row[key])
            guard = max(NATIVE_JOIN_TOLERANCE_MM, vertex_tolerance)
            if not math.isfinite(vertex_tolerance) or vertex_tolerance < 0 or not math.isfinite(residual) or residual > guard:
                return {"status": "unknown", "reason": "curve endpoint and native vertex disagree", "edges": edges,
                        "endpoint_failure": {"edge_index": row["index"], "endpoint": key,
                                             "residual_mm": residual, "vertex_tolerance_mm": vertex_tolerance,
                                             "guard_mm": guard}}
            # Preserve curve coordinates. Kernel uncertainty is propagated below;
            # it does not snap endpoints or relax source/native loop closure.
            row[key + "_vertex"] = identity
            row[key + "_vertex_residual_mm"] = residual
            row[key + "_vertex_point"] = point
            row[key + "_vertex_tolerance_mm"] = vertex_tolerance
        coordinates = [value for point in list(world_samples.values()) + list(samples.values())
                       + [plane["origin"]] for value in point]
        coordinate_resolution = 16 * max(math.ulp(value) for value in coordinates)
        row["native_tolerances_mm"] = {"edge": BRep_Tool.Tolerance_s(native), "vertices": vertex_tolerances}
        row["coordinate_resolution_mm"] = coordinate_resolution
        row["native_resolution_mm"] = max(NATIVE_JOIN_TOLERANCE_MM, NATIVE_CLASSIFIER_TOLERANCE_MM,
                                          coordinate_resolution, row["native_tolerances_mm"]["edge"], *vertex_tolerances)
        if adaptor.GetType() == GeomAbs_Line:
            row.update(kind="line", length_mm=math.dist(row["start"], row["end"]))
        elif adaptor.GetType() == GeomAbs_Circle:
            circle = adaptor.Circle()
            direction = _point(circle.Axis().Direction())
            if abs(abs(sum(a * b for a, b in zip(direction, plane["normal"]))) - 1) > 1e-7:
                return {"status": "unknown", "reason": "section circle is not in the declared plane", "edges": edges}
            row.update(kind="arc", center=_local(_point(circle.Location()), plane),
                       radius_mm=circle.Radius(), sweep_deg=math.degrees(last - first),
                       length_mm=circle.Radius() * (last - first))
        else:
            row["kind"] = "unsupported"
        ancestor = TopoDS_Shape()
        has_ancestor = operation.HasAncestorFaceOn1(native, ancestor)
        if has_ancestor:
            face = TopoDS.Face_s(ancestor)
            row["source_face_method"] = "section_intersection_ancestor"
        else:
            # Section ancestry omits common native edges (for example a torus
            # seam). Accept only exact source-edge identity in one source face.
            common = [source for source in source_faces
                      if any(native.IsSame(edge.wrapped) for edge in source.edges())]
            if len(common) == 1:
                face = common[0].wrapped
                has_ancestor = True
                row["source_face_method"] = "native_shared_source_edge"
        if not has_ancestor:
            row["transverse_status"] = "unknown"
            row["transverse_reason"] = "source face for the section curve is unavailable"
        else:
            surface = BRepAdaptor_Surface(face)
            row["native_tolerances_mm"]["face"] = BRep_Tool.Tolerance_s(face)
            row["native_resolution_mm"] = max(row["native_resolution_mm"], row["native_tolerances_mm"]["face"])
            pcurve = BRepAdaptor_Curve2d(native, face)
            row["source_face_index"] = next((i for i, source in enumerate(source_faces)
                                             if face.IsSame(source.wrapped)), None)
            row["transverse_checks"] = []
            row["transverse_status"] = "consistent"
            for fraction in (.25, .5, .75):
                parameter = first + fraction * (last - first)
                uv = pcurve.Value(parameter)
                properties = BRepLProp_SLProps(surface, uv.X(), uv.Y(), 1, 1e-9)
                point = adaptor.Value(parameter)
                surface_gap = surface.Value(uv.X(), uv.Y()).Distance(point)
                check = {"fraction": fraction, "status": "unknown",
                         "source_surface_gap_mm": surface_gap,
                         "source_surface_guard_mm": row["native_resolution_mm"]}
                if not properties.IsNormalDefined():
                    check["reason"] = "source surface normal is undefined"
                elif not math.isfinite(surface_gap) or surface_gap > row["native_resolution_mm"]:
                    check["reason"] = "source surface UV and section point disagree"
                else:
                    normal = _point(properties.Normal())
                    sine = math.hypot(*_cross(normal, plane["normal"]))
                    check["source_normal_transverse_sine"] = sine
                    if sine <= MIN_TRANSVERSE_SINE:
                        check["reason"] = "source surface is tangent to the section plane"
                    else:
                        derivative = gp_Vec()
                        derivative_point = gp_Pnt()
                        adaptor.D1(parameter, derivative_point, derivative)
                        direction = [sum(a * b for a, b in zip(_point(derivative), basis))
                                     for basis in (plane["x_direction"], y_direction)]
                        magnitude = math.hypot(*direction)
                        if magnitude <= 1e-12:
                            check["reason"] = "section tangent is undefined"
                        else:
                            in_plane_normal = [-direction[1] / magnitude, direction[0] / magnitude]
                            world_normal = [in_plane_normal[0] * plane["x_direction"][i]
                                            + in_plane_normal[1] * y_direction[i] for i in range(3)]
                            span = row.get("length_mm", point.Distance(adaptor.Value(first)))
                            offset = min(1e-3, span * .001)
                            check["side_witnesses"] = []
                            for _ in range(4):
                                if offset < 10 * NATIVE_CLASSIFIER_TOLERANCE_MM:
                                    break
                                states = []
                                for sign in (-1, 1):
                                    query = [v + sign * offset * n for v, n in zip(_point(point), world_normal)]
                                    classifier.Perform(gp_Pnt(*query), NATIVE_CLASSIFIER_TOLERANCE_MM)
                                    state = classifier.State()
                                    states.append("material" if state == TopAbs_IN else
                                                  "void" if state == TopAbs_OUT else "boundary_or_unknown")
                                check["side_witnesses"].append({"offset_mm": offset, "states": states})
                                if set(states) == {"material", "void"}:
                                    check["status"] = "consistent"
                                    break
                                offset /= 10
                            if check["status"] != "consistent":
                                check["reason"] = "transverse material/void sides could not be resolved"
                row["transverse_checks"].append(check)
                if check["status"] != "consistent":
                    row["transverse_status"] = "unknown"
        edges.append(row)
    if not edges:
        return {"status": "unknown", "reason": "no nondegenerate section profile resolved", "edges": []}
    if not _native_boundary_closed(edges):
        return {"status": "unknown", "reason": "section has an open or branching boundary", "edges": edges}
    if any(edge.get("transverse_status") != "consistent" for edge in edges):
        return {"status": "unknown", "reason": "section contains an unresolved or tangent material boundary", "edges": edges}
    return {"status": "resolved", "edges": edges, "truncated": False}


def _match(expected, actual, tolerance):
    if expected["kind"] != actual["kind"]:
        return False
    linear = tolerance["linear_mm"]
    endpoints = any(math.dist(expected["start"], actual[a]) <= linear
                    and math.dist(expected["end"], actual[b]) <= linear
                    for a, b in (("start", "end"), ("end", "start")))
    if not endpoints:
        return False
    if expected["kind"] == "line":
        return True
    return (math.dist(expected["center"], actual["center"]) <= linear
            and abs(expected["radius_mm"] - actual["radius_mm"]) <= linear
            and math.dist(expected["midpoint"], actual["midpoint"]) <= linear
            and abs(expected["sweep_deg"] - actual["sweep_deg"]) <= tolerance["angular_deg"])


def _partial(expected, actual, tolerance):
    """Recognize a possible split substitute, never approve it implicitly."""
    if expected["kind"] != actual["kind"]:
        return False
    linear = tolerance["linear_mm"]
    if expected["kind"] == "arc":
        if math.dist(expected["center"], actual["center"]) > linear \
                or abs(expected["radius_mm"] - actual["radius_mm"]) > linear:
            return False
        return actual["sweep_deg"] < expected["sweep_deg"] - tolerance["angular_deg"]
    direction = [b - a for a, b in zip(expected["start"], expected["end"])]
    length = math.hypot(*direction)
    for point in (actual["start"], actual["end"]):
        delta = [p - a for p, a in zip(point, expected["start"])]
        projection = sum(a * b for a, b in zip(delta, direction)) / length
        perpendicular = abs(delta[0] * direction[1] - delta[1] * direction[0]) / length
        if perpendicular > linear or not -linear <= projection <= length + linear:
            return False
    return actual["length_mm"] < length - linear


def _status(values):
    values = list(values)
    if "contradicted" in values:
        return "contradicted"
    return "consistent" if values and all(v == "consistent" for v in values) else "unknown"


def evaluate(shape, ledger, *, section_reader=None):
    """Check every declared constraint; native failure and truncation stay unknown.

    section_reader is injectable for error/coverage tests, not a curve fitter.
    Each primitive must match one unique analytic native edge. A possible split
    or unsupported substitute is unknown, rather than a missing-detail verdict.
    """
    ledger = validate_ledger(ledger)
    report = {"schema_version": 1, "frame": ledger["frame"], "limits": LIMITATION,
              "sections": [], "status": "unknown"}
    if not ledger["sections"]:
        report["reason"] = "No section expectations are recorded."
        return report
    try:
        valid = shape.is_valid
        valid = valid() if callable(valid) else valid
        if valid is not True or len(shape.solids()) != 1 or not math.isfinite(shape.volume) or shape.volume <= 0:
            raise ValueError("candidate must be one valid positive-volume solid")
        top_level = shape.get_top_level_shapes()
        if len(top_level) != 1 or top_level[0].wrapped.ShapeType().name != "TopAbs_SOLID":
            raise ValueError("candidate must contain only one solid, with no extra face, wire or edge geometry")
    except MemoryError:
        raise
    except Exception as exc:
        report["reason"] = f"Cannot evaluate candidate: {type(exc).__name__}: {exc}"
        return report
    reader = section_reader or _native_section
    for section in ledger["sections"]:
        result = {key: section[key] for key in ("id", "source", "plane", "tolerance", "topology_policy")}
        result.update(primitives=[], tangencies=[])
        complete = section.get("coverage") == "complete_profile"
        if complete:
            from cadai.v11.section_profile_coverage import evaluate_coverage, match_status, native_issue
            result.update(coverage="complete_profile", loops=section["loops"])
        try:
            native = reader(shape, section["plane"])
            edges = native.get("edges", [])
            resolved = native.get("status") == "resolved" and native.get("truncated") is not True \
                and len(edges) <= MAX_EDGES
            if complete:
                issue = native_issue(native, section["tolerance"])
                if issue:
                    native = dict(native, reason=(str(native["reason"]) + "; " + issue) if native.get("reason") else issue)
                    resolved = False
        except MemoryError:
            raise
        except Exception as exc:
            native, edges, resolved = {"reason": f"{type(exc).__name__}: {exc}"}, [], False
        result["section_status"] = "resolved" if resolved else "unknown"
        result["observed_edge_count"] = len(edges)
        result["observed_curves"] = edges
        result["unsupported_edge_count"] = sum(edge.get("kind") == "unsupported" for edge in edges)
        if complete:
            result["native_section_truncated"] = native.get("truncated")
        if not resolved:
            result["reason"] = native.get("reason", "section could not be resolved completely")
            if "endpoint_failure" in native:
                result["endpoint_failure"] = native["endpoint_failure"]
                failure = native["endpoint_failure"]
                result["reason"] += (f"; edge {failure['edge_index']} {failure['endpoint']}, "
                                     f"residual_mm={failure['residual_mm']:.17g}, "
                                     f"guard_mm={failure['guard_mm']:.17g}")
        mapped, used = {}, set()
        for primitive in section["primitives"]:
            item = {"id": primitive["id"], "kind": primitive["kind"], "expected": primitive,
                    "status": "unknown"}
            if not resolved:
                item["reason"] = result["reason"]
            else:
                decisions = [(edge, match_status(primitive, edge, section["tolerance"])) for edge in edges] if complete else []
                matches = [edge for edge, status in decisions if status == "consistent"] if complete else \
                    [edge for edge in edges if _match(primitive, edge, section["tolerance"])]
                uncertain = [edge for edge, status in decisions if status == "unknown" and edge["kind"] != "unsupported"]
                if len(matches) == 1 and matches[0]["index"] not in used:
                    if complete and uncertain:
                        item["reason"] = "Additional native curves leave the unique correspondence numerically ambiguous"
                        result["primitives"].append(item)
                        continue
                    edge = matches[0]
                    mapped[primitive["id"]] = edge
                    used.add(edge["index"])
                    item.update(status="consistent", observed=edge, edge_index=edge["index"])
                elif matches:
                    item["reason"] = "ambiguous or reused edge; distinct expectations need distinct native edges"
                elif uncertain or any(edge["kind"] == "unsupported" or _partial(primitive, edge, section["tolerance"])
                         for edge in edges):
                    item["reason"] = "unsupported or split substitute requires explicit resolution"
                else:
                    item.update(status="contradicted", reason="no located analytic edge meets the declared curve")
            result["primitives"].append(item)
        for join in section["tangencies"]:
            item = dict(join, status="unknown")
            first, second = mapped.get(join["first"]), mapped.get(join["second"])
            if first is None or second is None:
                item["reason"] = "both primitive edges must resolve before testing their join"
            else:
                try:
                    endpoints = [_endpoint(edge, join["point"], section["tolerance"]["linear_mm"])
                                 for edge in (first, second)]
                    points = [edge[key] for edge, key in zip((first, second), endpoints)]
                    gap = math.dist(*points)
                    identities = [edge.get(key + "_vertex") for edge, key in zip((first, second), endpoints)]
                    shared = all(type(identity) is int for identity in identities) and identities[0] == identities[1]
                    connected = shared or gap <= NATIVE_JOIN_TOLERANCE_MM
                    angle = _smooth_angle(_away_tangent(first, endpoints[0]),
                                          _away_tangent(second, endpoints[1]))
                    status = "consistent" if connected and angle <= section["tolerance"]["angular_deg"] else "contradicted"
                    if complete:
                        resolution = max(first["native_resolution_mm"], second["native_resolution_mm"])
                        from cadai.v11.section_profile_coverage import shared_vertex_precision
                        bounded_shared = shared_vertex_precision(first, second, endpoints,
                            section["tolerance"]["linear_mm"])
                        connected = shared and gap <= NATIVE_JOIN_TOLERANCE_MM \
                            or bounded_shared or gap + resolution <= NATIVE_JOIN_TOLERANCE_MM
                        item["shared_vertex_precision_verified"] = bounded_shared
                        angular_resolution = _tangent_resolution(first) + _tangent_resolution(second) \
                            + math.degrees(64 * math.ulp(1.))
                        angular_tolerance = section["tolerance"]["angular_deg"]
                        status = ("contradicted" if gap - resolution > NATIVE_JOIN_TOLERANCE_MM else "unknown") \
                            if not connected else "consistent" if angle + angular_resolution < angular_tolerance \
                            else "contradicted" if angle - angular_resolution > angular_tolerance else "unknown"
                        item.update(native_angular_resolution_deg=angular_resolution,
                                    source_angular_tolerance_deg=angular_tolerance)
                        if connected and status == "unknown":
                            item["reason"] = "Native tangent precision does not resolve the declared angular tolerance"
                    item.update(endpoint_gap_mm=gap, native_join_tolerance_mm=NATIVE_JOIN_TOLERANCE_MM,
                                native_vertex_ids=identities, shared_vertex=shared,
                                connection_method="native_shared_vertex" if shared else "strict_endpoint_coordinates",
                                tangent_angle_deg=angle, status=status)
                    if not connected:
                        item["reason"] = "matched edges do not resolve one strict native endpoint; a source tolerance cannot bridge a shoulder"
                except ValueError as exc:
                    item["reason"] = str(exc)
            result["tangencies"].append(item)
        statuses = [item["status"] for item in result["primitives"] + result["tangencies"]]
        if complete:
            result["profile_coverage"] = evaluate_coverage(section, dict(native, status=result["section_status"]),
                                                          result["primitives"], mapped)
            statuses.append(result["profile_coverage"]["status"])
        result["status"] = _status(statuses)
        report["sections"].append(result)
    report["status"] = _status(section["status"] for section in report["sections"])
    report["summary"] = {status: sum(section["status"] == status for section in report["sections"])
                         for status in ("consistent", "contradicted", "unknown")}
    return report


def report_covers_inventory(ledger, report):
    """Require all recorded identities exactly once, including every join."""
    def indexed(items):
        if not isinstance(items, list):
            return None
        result = {}
        for item in items:
            if not isinstance(item, dict) or not isinstance(item.get("id"), str) or item["id"] in result:
                return None
            result[item["id"]] = item
        return result

    if not isinstance(report, dict) or report.get("frame") != ledger["frame"]:
        return False
    expected, observed = indexed(ledger["sections"]), indexed(report.get("sections"))
    if observed is None or observed.keys() != expected.keys():
        return False
    for identity, section in expected.items():
        actual = observed[identity]
        for key in ("primitives", "tangencies"):
            items = indexed(actual.get(key))
            if items is None or items.keys() != indexed(section[key]).keys():
                return False
        consistent = [item.get("edge_index") for item in actual["primitives"] if item.get("status") == "consistent"]
        if any(type(index) is not int for index in consistent) or len(set(consistent)) != len(consistent):
            return False
        if section.get("coverage") == "complete_profile":
            from cadai.v11.section_profile_coverage import report_covers_profile
            if not report_covers_profile(section, actual):
                return False
    return True
