"""Owned recognition of full-rim analytic internal cone-to-bore openings.

Native parameters, boundary incidence and material side support these diagnostic
records. Recognition does not establish fastener intent or drawing coverage and
does not approve a saved candidate. Unsupported candidates remain explicit.
"""
import math


LIMITS = ("Diagnostic recognition of native analytic cones with two complete circular rims "
          "and an incident internal cylindrical bore on the same valid solid. "
          "Their boundaries must be clear of other selected solids and finite "
          "material/void witnesses must agree in the selected material context. "
          "Includes shallow lead-ins; does not establish fastener intent, complete "
          "drawing coverage, whole-cavity volume, accessibility, bore depth or "
          "saved-candidate completion. "
          "Clipped, split or unreadable candidates remain unknown.")


class _Unknown(ValueError):
    pass


def _number(value):
    if isinstance(value, bool):
        raise _Unknown("native parameter is not a finite number")
    value = float(value)
    if not math.isfinite(value):
        raise _Unknown("native parameter is not a finite number")
    return value


def _xyz(point):
    return tuple(_number(component()) for component in (point.X, point.Y, point.Z))


def _dot(first, second):
    return math.fsum(a * b for a, b in zip(first, second))


def _sub(first, second):
    return tuple(a - b for a, b in zip(first, second))


def _unit(vector):
    length = math.hypot(*vector)
    if not math.isfinite(length) or length <= 0:
        raise _Unknown("native axis or normal is degenerate")
    return tuple(component / length for component in vector)


def _resolution(faces, edges, values):
    from OCP.BRep import BRep_Tool

    tolerances = [_number(BRep_Tool.Tolerance_s(item.wrapped)) for item in (*faces, *edges)]
    if any(value < 0 for value in tolerances):
        raise _Unknown("native topology has a negative tolerance")
    magnitude = max((abs(_number(value)) for value in values), default=1.)
    return max([math.ulp(max(1., magnitude)) * 32, *tolerances])


def _axis(primitive):
    axis = primitive.Axis()
    return _xyz(axis.Location()), _unit(_xyz(axis.Direction()))


def _native_box(shape):
    from OCP.BRepBndLib import BRepBndLib
    from OCP.Bnd import Bnd_Box

    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape.wrapped, box, False, True)
    if box.IsVoid() or box.IsWhole() or box.IsOpen():
        raise _Unknown("selected material context has no finite closed native bounds")
    bounds = tuple(_number(value) for value in box.Get())
    if any(bounds[index] > bounds[index + 3] for index in range(3)):
        raise _Unknown("selected material context has reversed native bounds")
    return bounds


def _box_separation(first, second):
    return math.hypot(*(max(first[index] - second[index + 3],
                           second[index] - first[index + 3], 0.) for index in range(3)))


def _material_contexts(solids):
    from OCP.BRepClass3d import BRepClass3d_SolidClassifier

    contexts = []
    for solid in solids:
        bounds = _native_box(solid)
        resolution = _resolution(list(solid.faces()), list(solid.edges()) + list(solid.vertices()), bounds)
        contexts.append({"solid": solid, "bounds": bounds, "resolution": resolution,
                         "classifier": BRepClass3d_SolidClassifier(solid.wrapped)})
    return contexts


def _clear_boundary(solid, face, resolution, contexts):
    """Certify the entire analytic face is separate from other selected material."""
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape

    bounds = None
    for context in contexts:
        if context["solid"].wrapped.IsSame(solid.wrapped):
            continue
        precision = resolution + context["resolution"]
        try:
            if bounds is None:
                bounds = _native_box(face)
            if _box_separation(bounds, context["bounds"]) > precision:
                continue
            distance = BRepExtrema_DistShapeShape(face.wrapped, context["solid"].wrapped, precision)
            if not distance.IsDone():
                raise _Unknown("native boundary distance did not complete")
            if distance.InnerSolution():
                raise _Unknown("other selected solid contains part of the candidate boundary")
            measured = _number(distance.Value())
            # The requested extrema deflection also contributes to uncertainty.
            if measured <= 2 * precision:
                raise _Unknown("other selected solid touches, overlaps or fills the candidate boundary")
        except MemoryError:
            raise
        except Exception as exc:
            raise _Unknown("selected material context is unknown: " + str(exc)) from exc


def _selected_state(point, resolution, contexts):
    from OCP.TopAbs import TopAbs_IN, TopAbs_OUT
    from OCP.gp import gp_Pnt

    unresolved = False
    for context in contexts:
        precision = max(resolution, context["resolution"])
        context["classifier"].Perform(gp_Pnt(*point), precision)
        state = context["classifier"].State()
        if state == TopAbs_IN:
            return TopAbs_IN
        if state != TopAbs_OUT:
            unresolved = True
    if unresolved:
        raise _Unknown("selected material context has an unresolved material/void witness")
    return TopAbs_OUT


def _circle(edge):
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.GeomAbs import GeomAbs_Circle

    curve = BRepAdaptor_Curve(edge.wrapped)
    if curve.GetType() != GeomAbs_Circle:
        return None
    circle = curve.Circle()
    radius = _number(circle.Radius())
    if radius <= 0:
        raise _Unknown("circular rim has no positive radius")
    return {"edge": edge, "radius": radius, "center": _xyz(circle.Location()),
            "normal": _unit(_xyz(circle.Axis().Direction())),
            "span": _number(curve.LastParameter()) - _number(curve.FirstParameter())}


def _full_circle(rim, resolution):
    from OCP.BRep import BRep_Tool

    return (BRep_Tool.IsClosed_s(rim["edge"].wrapped)
            and abs(rim["span"] - math.tau) <= resolution / rim["radius"])


def _rims(face, surface):
    from OCP.BRep import BRep_Tool

    edges = list(face.edges())
    readings = [(edge, _circle(edge)) for edge in edges]
    circles = [rim for _, rim in readings if rim is not None]
    resolution = _resolution([face], edges, [value for rim in circles
                                            for value in (*rim["center"], rim["radius"])])
    ordinary = [edge for edge, rim in readings if rim is None
                and not BRep_Tool.IsClosed_s(edge.wrapped, face.wrapped)
                and not BRep_Tool.Degenerated_s(edge.wrapped)]
    # A complete single rim plus an apex is a point cone, not a flared opening.
    if len(circles) == 1 and not ordinary and _full_circle(circles[0], resolution):
        return None
    if (len(circles) != 2 or ordinary
            or not all(_full_circle(rim, resolution) for rim in circles)):
        raise _Unknown("candidate does not have two full circular rims; clipped or split geometry")
    minor, major = sorted(circles, key=lambda rim: rim["radius"])
    if minor["radius"] <= 4 * resolution or major["radius"] - minor["radius"] <= 4 * resolution:
        raise _Unknown("rim radii cannot be resolved at native precision")
    displacement = _sub(minor["center"], major["center"])
    depth = math.hypot(*displacement)
    if depth <= 4 * resolution:
        raise _Unknown("rim separation cannot be resolved at native precision")
    inward = _unit(displacement)
    origin, direction = _axis(surface.Cone())
    for rim in (minor, major):
        radial = _sub(rim["center"], origin)
        radial = _sub(radial, tuple(_dot(radial, direction) * component for component in direction))
        if (math.hypot(*radial) > resolution
                or math.hypot(*_sub(rim["normal"], direction)) > resolution / rim["radius"]
                and math.hypot(*_sub(rim["normal"], tuple(-d for d in direction))) > resolution / rim["radius"]):
            raise _Unknown("circular rims do not resolve on the native cone axis")
    angle = 2 * abs(math.degrees(_number(surface.Cone().SemiAngle())))
    if not 0 < angle < 180:
        raise _Unknown("native cone angle is degenerate")
    expected = depth * math.tan(math.radians(angle / 2))
    if abs(expected - (major["radius"] - minor["radius"])) > 4 * resolution:
        raise _Unknown("native cone angle, rim radii and depth are inconsistent")
    return minor, major, inward, depth, angle, resolution


def _material_side(solid, face, surface, resolution, contexts):
    """Return internal/external only with oriented native material/void support."""
    from OCP.BRepClass import BRepClass_FaceClassifier
    from OCP.BRepClass3d import BRepClass3d_SolidClassifier
    from OCP.BRepTools import BRepTools
    from OCP.GeomAbs import GeomAbs_Cone
    from OCP.TopAbs import TopAbs_FORWARD, TopAbs_IN, TopAbs_OUT, TopAbs_REVERSED
    from OCP.gp import gp_Pnt, gp_Pnt2d, gp_Vec

    primitive = surface.Cone() if surface.GetType() == GeomAbs_Cone else surface.Cylinder()
    origin, direction = _axis(primitive)
    u0, u1, v0, v1 = [_number(value) for value in BRepTools.UVBounds_s(face.wrapped)]
    if not u0 < u1 or not v0 < v1:
        raise _Unknown("native face parameter bounds are degenerate")
    orientation = face.wrapped.Orientation()
    if orientation not in (TopAbs_FORWARD, TopAbs_REVERSED):
        raise _Unknown("candidate has no oriented material-side boundary")
    classifier = BRepClass3d_SolidClassifier(solid.wrapped)
    sides = []
    for fraction in (.125, .375, .625, .875):
        u, v = u0 + (u1 - u0) * fraction, (v0 + v1) / 2
        if BRepClass_FaceClassifier(face.wrapped, gp_Pnt2d(u, v), resolution).State() != TopAbs_IN:
            raise _Unknown("native material-side sample lies outside the candidate face")
        point, du, dv = gp_Pnt(), gp_Vec(), gp_Vec()
        surface.D1(u, v, point, du, dv)
        position = _xyz(point)
        radial = _sub(position, origin)
        radial = _sub(radial, tuple(_dot(radial, direction) * component for component in direction))
        radius = math.hypot(*radial)
        radial = _unit(radial)
        normal = _unit(_xyz(du.Crossed(dv)))
        if orientation == TopAbs_REVERSED:
            normal = tuple(-component for component in normal)
        distance = max(16 * resolution, max(math.ulp(abs(value)) for value in position) * 32)
        axial_span = math.hypot(*_sub(_xyz(surface.Value(u, v1)), _xyz(surface.Value(u, v0))))
        if distance >= min(radius, axial_span) / 8:
            raise _Unknown("material side cannot be resolved at native precision")
        states = []
        selected = []
        for sign in (-1, 1):
            sample = tuple(value + sign * distance * component for value, component in zip(position, radial))
            if math.dist(sample, position) < distance / 2:
                raise _Unknown("material-side displacement cannot be represented")
            classifier.Perform(gp_Pnt(*sample), resolution)
            states.append(classifier.State())
            selected.append(_selected_state(sample, resolution, contexts))
        if selected != states:
            raise _Unknown("selected material context changes the candidate material/void witnesses")
        if states == [TopAbs_OUT, TopAbs_IN] and _dot(normal, radial) < 0:
            sides.append("internal")
        elif states == [TopAbs_IN, TopAbs_OUT] and _dot(normal, radial) > 0:
            sides.append("external")
        else:
            raise _Unknown("native orientation and material/void side do not resolve consistently")
    if len(set(sides)) != 1:
        raise _Unknown("candidate material side is ambiguous")
    return sides[0]


def _bore_extent(stations, resolution):
    stations = [_number(value) for value in stations]
    if max(abs(station) for station in stations) <= resolution:
        raise _Unknown("incident cylinder extent cannot be resolved at native precision")
    if min(abs(station) for station in stations) > resolution:
        raise _Unknown("incident cylinder does not begin at the minor rim")
    extent = max(stations, key=abs)
    if extent < -resolution:
        return False  # A resolved cylinder extends toward the opening.
    if min(stations) < -resolution:
        raise _Unknown("incident cylinder crosses the minor rim ambiguously")
    return True


def _connected_bore(solid, face, minor, inward, resolution, contexts):
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepTools import BRepTools
    from OCP.GeomAbs import GeomAbs_Cylinder
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE
    from OCP.TopExp import TopExp
    from OCP.TopTools import TopTools_IndexedDataMapOfShapeListOfShape
    from build123d import Face

    ancestors = TopTools_IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndAncestors_s(solid.wrapped, TopAbs_EDGE, TopAbs_FACE, ancestors)
    edge = minor["edge"].wrapped
    if not ancestors.Contains(edge):
        raise _Unknown("minor rim has no native face incidence on its owning solid")
    neighbors = []
    for native in ancestors.FindFromKey(edge):
        if not native.IsSame(face.wrapped) and not any(native.IsSame(item.wrapped) for item in neighbors):
            neighbors.append(Face(native))
    if len(neighbors) != 1:
        raise _Unknown("minor rim has ambiguous native face incidence")
    cylinder_face = neighbors[0]
    surface = BRepAdaptor_Surface(cylinder_face.wrapped)
    if surface.GetType() != GeomAbs_Cylinder:
        return False
    cylinder = surface.Cylinder()
    radius = _number(cylinder.Radius())
    origin, direction = _axis(cylinder)
    resolution = max(resolution, _resolution([cylinder_face], [minor["edge"]],
                                             [*origin, *minor["center"], radius]))
    if radius <= 4 * resolution:
        raise _Unknown("incident cylinder radius cannot be resolved at native precision")
    offset = _sub(minor["center"], origin)
    radial = _sub(offset, tuple(_dot(offset, direction) * component for component in direction))
    parallel_error = math.hypot(*_sub(inward, tuple(_dot(inward, direction) * component for component in direction)))
    if (abs(radius - minor["radius"]) > resolution
            or math.hypot(*radial) > resolution or parallel_error > resolution / radius):
        raise _Unknown("incident cylinder does not resolve on the minor rim")
    u0, u1, v0, v1 = [_number(value) for value in BRepTools.UVBounds_s(cylinder_face.wrapped)]
    if not u0 < u1 or not v0 < v1:
        raise _Unknown("incident cylinder has degenerate native bounds")
    stations = [_dot(_sub(_xyz(surface.Value((u0 + u1) / 2, v)), minor["center"]), inward)
                for v in (v0, v1)]
    if not _bore_extent(stations, resolution):
        return False
    _clear_boundary(solid, cylinder_face, resolution, contexts)
    return _material_side(solid, cylinder_face, surface, resolution, contexts) == "internal"


def _record(solid, face, surface, contexts):
    evidence = _rims(face, surface)
    if evidence is None:
        return None
    minor, major, inward, depth, angle, resolution = evidence
    _clear_boundary(solid, face, resolution, contexts)
    if _material_side(solid, face, surface, resolution, contexts) == "external":
        return None
    if not _connected_bore(solid, face, minor, inward, resolution, contexts):
        return None
    return {"location": list(major["center"]), "axis": list(inward),
            "major_diameter": 2 * major["radius"], "drill_diameter": 2 * minor["radius"],
            "included_angle": angle, "depth": depth}


def _face_owners(faces, solids):
    from OCP.TopTools import TopTools_IndexedMapOfShape

    indexed = TopTools_IndexedMapOfShape()
    for position, face in enumerate(faces, 1):
        if indexed.Add(face.wrapped) != position:
            raise _Unknown("selected face census has duplicate native identities")
    owners = {position: [] for position in range(1, len(faces) + 1)}
    for solid in solids:
        seen = set()
        for member in solid.faces():
            position = indexed.FindIndex(member.wrapped)
            if position <= 0 or not indexed.FindKey(position).IsSame(member.wrapped):
                raise _Unknown("owning solid face is missing from the selected native census")
            if position not in seen:
                owners[position].append(solid)
                seen.add(position)
    if any(not owners[position] for position in owners):
        raise _Unknown("selected geometry contains faces outside material solids")
    return indexed, owners


def countersink_report(part):
    """Return records, explicit unknown candidates and a scoped scan-complete flag."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import GeomAbs_Cone

    records, unknowns = [], []

    def unknown(index, exc):
        unknowns.append({"cone_face_index": index, "reason": str(exc)[:240] or type(exc).__name__})

    try:
        valid = part.is_valid
        valid = valid() if callable(valid) else valid
        if valid is not True:
            raise _Unknown("selected geometry is not valid")
        faces, solids = list(part.faces()), list(part.solids())
        if not solids:
            raise _Unknown("selected geometry has no material solid")
        for solid in solids:
            valid = solid.is_valid
            valid = valid() if callable(valid) else valid
            if valid is not True or _number(solid.volume) <= 0:
                raise _Unknown("selected geometry contains an invalid or nonpositive material solid")
        indexed, face_owners = _face_owners(faces, solids)
        contexts = _material_contexts(solids)
    except MemoryError:
        raise
    except Exception as exc:
        unknown(None, exc)
        return {"records": records, "unknowns": unknowns, "complete": False, "limits": LIMITS}
    for index, face in enumerate(faces):
        try:
            surface = BRepAdaptor_Surface(face.wrapped)
            if surface.GetType() != GeomAbs_Cone:
                continue
            position = indexed.FindIndex(face.wrapped)
            if position <= 0 or not indexed.FindKey(position).IsSame(face.wrapped):
                raise _Unknown("candidate face has no native census correspondence")
            owners = face_owners[position]
            if len(owners) != 1:
                raise _Unknown("candidate has no unambiguous owning solid")
            solid = owners[0]
            valid = solid.is_valid
            valid = valid() if callable(valid) else valid
            if valid is not True or _number(solid.volume) <= 0:
                raise _Unknown("candidate does not belong to a valid positively oriented solid")
            record = _record(solid, face, surface, contexts)
            if record is not None:
                records.append(record)
        except MemoryError:
            raise
        except Exception as exc:
            unknown(index, exc)
    records.sort(key=lambda item: (item["location"], item["major_diameter"]))
    return {"records": records, "unknowns": unknowns, "complete": not unknowns, "limits": LIMITS}


def recognise_countersinks(part):
    """Compatibility records; refuse a partial or unreadable candidate scan."""
    report = countersink_report(part)
    if not report["complete"]:
        reasons = "; ".join(f"face {item['cone_face_index']}: {item['reason']}"
                            for item in report["unknowns"][:8])
        raise RuntimeError("Countersink recognition is unknown and incomplete: " + reasons)
    return report["records"]
