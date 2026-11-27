"""Finite-line material intervals against independent source readings.

Native intersections and finite interior classifications provide numerical
evidence along a bounded line. They do not establish whole-shape fidelity.
"""
import math


MAX_HITS = 128
MAX_QUERIES = 512
MIN_NORMAL_DOT = 1e-7
LIMITS = ("Native boundary intersections and finite interval classifications on one "
          "source-declared bounded line only; not full shape/drawing fidelity or a "
          "mathematical completeness proof. IsDone does not certify every surface "
          "root. Face-domain IN is not solid material. Tangent, edge, coincident, "
          "uncertain, under-resolved and truncated paths remain unknown. Native "
          "tolerances and angular projection describe numerical resolution, not "
          "certified geometric error bounds. No mesh, alignment or fitted fallback.")


def _number(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be finite")
    value = float(value)
    if not math.isfinite(value):
        raise ValueError(f"{name} must be finite")
    return value


def _native_shape(shape):
    from cadai.v11.material_measure import _solids
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps

    if shape is None or not hasattr(shape, "wrapped") or shape.wrapped is None:
        raise ValueError("missing native material geometry")
    solids = _solids(shape.wrapped)
    if len(solids) != 1:
        raise ValueError("candidate must contain exactly one valid closed solid")
    properties = GProp_GProps()
    BRepGProp.VolumeProperties_s(solids[0], properties, OnlyClosed=True,
                                SkipShared=False, UseTriangulation=False)
    if _number(properties.Mass(), "native material volume") <= 0:
        raise ValueError("candidate must have positive material volume")
    return solids[0]


def _native_tolerance(solid):
    from OCP.BRep import BRep_Tool
    from OCP.TopAbs import TopAbs_FACE, TopAbs_EDGE, TopAbs_VERTEX
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    values = []
    for kind, cast in ((TopAbs_FACE, TopoDS.Face_s), (TopAbs_EDGE, TopoDS.Edge_s),
                       (TopAbs_VERTEX, TopoDS.Vertex_s)):
        explorer = TopExp_Explorer(solid, kind)
        while explorer.More():
            value = _number(BRep_Tool.Tolerance_s(cast(explorer.Current())), "native topology tolerance")
            if value < 0:
                raise ValueError("negative native topology tolerance")
            values.append(value)
            explorer.Next()
    if not values:
        raise ValueError("native topology tolerances are unavailable")
    return max(values)


def evaluate_member(shape, member, *, tolerance=1e-6, query_budget=256):
    """Return a bounded numerical report without modifying or constructing CAD.

    Intersection counts as one query; every solid-point classification counts
    individually. UV normal reads are bounded by MAX_HITS. Expected intervals
    come only from the normalized source member, never from the candidate.
    """
    report = {"status": "unknown", "checks": [], "probes_used": 0,
              "budget_exhausted": False, "limits": LIMITS,
              "dimensional_check": {"kind": "material_span", "status": "unknown",
                                    "expected": {}, "observed": {"status": "unknown"},
                                    "limits": LIMITS}}
    detail = report["dimensional_check"]
    observed = detail["observed"]
    if type(query_budget) is int and query_budget == 0:
        report["budget_exhausted"] = True
        report["reason"] = detail["reason"] = "native query budget exhausted before intersection"
        return report
    try:
        from cadai.v11.dimensional_reading import normalize_member, compare_intervals
        from OCP.BRep import BRep_Tool
        from OCP.BRepAdaptor import BRepAdaptor_Surface
        from OCP.BRepClass3d import BRepClass3d_SolidClassifier
        from OCP.BRepLProp import BRepLProp_SLProps
        from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector
        from OCP.IntCurveSurface import IntCurveSurface_TransitionOnCurve as Transition
        from OCP.TopAbs import TopAbs_IN, TopAbs_OUT
        from OCP.gp import gp_Dir, gp_Lin, gp_Pnt

        spec = normalize_member("material_span", member)
        detail["expected"] = spec
        tolerance = _number(tolerance, "classifier tolerance")
        if tolerance <= 0:
            raise ValueError("classifier tolerance must be positive")
        if type(query_budget) is not int or not 1 <= query_budget <= MAX_QUERIES:
            raise ValueError(f"query_budget must be between 1 and {MAX_QUERIES}")
        solid = _native_shape(shape)
        native_tolerance = _native_tolerance(solid)
        effective = max(tolerance, native_tolerance)
        if spec["tolerance_mm"] <= 4*effective:
            raise ValueError("source station tolerance is too close to native query resolution")
        observed.update(native_max_tolerance_mm=native_tolerance,
                        classifier_tolerance_mm=tolerance, effective_query_tolerance_mm=effective,
                        hit_budget=MAX_HITS, query_budget=query_budget,
                        hits=[], intervals=[], endpoint_classifications=[])
        start, end = spec["range"]

        def point(station):
            offsets = [station*component for component in spec["axis"]]
            result = [math.fsum((origin, offset)) for origin, offset in zip(spec["origin"], offsets)]
            recovered = [coordinate-origin for coordinate, origin in zip(result, spec["origin"])]
            if not all(math.isfinite(value) for value in result+recovered) \
                    or math.dist(recovered, offsets) > effective:
                raise ValueError("line station is not representable at the source datum")
            return result

        def use_query():
            if report["probes_used"] >= query_budget:
                report["budget_exhausted"] = True
                raise ValueError("native query budget exhausted; material intervals are incomplete")
            report["probes_used"] += 1

        point(start), point(end)
        intersector = IntCurvesFace_ShapeIntersector()
        intersector.Load(solid, effective)
        use_query()
        intersector.Perform(gp_Lin(gp_Pnt(*spec["origin"]), gp_Dir(*spec["axis"])), start, end)
        if not intersector.IsDone():
            raise ValueError("native finite-line intersection did not complete")
        count = intersector.NbPnt()
        observed["native_hit_count"] = count
        if type(count) is not int or not 0 <= count <= MAX_HITS:
            raise ValueError("native hit budget exceeded or unavailable; material intervals are incomplete")
        hits = []
        for index in range(1, count+1):
            station = _number(intersector.WParameter(index), "native hit station")
            face_state, transition = intersector.State(index), intersector.Transition(index)
            native_point, face = intersector.Pnt(index), intersector.Face(index)
            coordinates = [_number(component, "native hit coordinate")
                           for component in (native_point.X(), native_point.Y(), native_point.Z())]
            hit = {"station": station, "point": coordinates, "face_state": face_state.name,
                   "transition": transition.name,
                   "face_tolerance_mm": _number(BRep_Tool.Tolerance_s(face), "native hit face tolerance")}
            hits.append(hit)
            observed["hits"] = hits
            if face_state != TopAbs_IN:
                raise ValueError("native hit lies on a face boundary or edge")
            if transition == Transition.IntCurveSurface_Tangent:
                raise ValueError("native tangent hit cannot define a material crossing")
            if not start+4*effective < station < end-4*effective:
                raise ValueError("native hit lies outside or too close to a bounded-line endpoint")
            if math.dist(point(station), coordinates) > effective:
                raise ValueError("native hit and source line station disagree")
            surface = BRepAdaptor_Surface(face)
            properties = BRepLProp_SLProps(surface, intersector.UParameter(index),
                                          intersector.VParameter(index), 1, effective)
            if not properties.IsNormalDefined():
                raise ValueError("native hit surface normal is undefined")
            normal = properties.Normal()
            cosine = abs(math.fsum(a*b for a,b in zip(spec["axis"], (normal.X(), normal.Y(), normal.Z()))))
            hit["normal_dot_axis"] = _number(cosine, "native crossing cosine")
            if cosine <= MIN_NORMAL_DOT:
                raise ValueError("native hit is tangent or nearly tangent to the line")
            hit["station_resolution_mm"] = effective/cosine
            if spec["tolerance_mm"] <= 4*hit["station_resolution_mm"]:
                raise ValueError("source station tolerance cannot resolve the projected native crossing precision")
        hits.sort(key=lambda row: row["station"])
        boundaries = [start, *(row["station"] for row in hits), end]
        if any(high-low <= 4*effective for low,high in zip(boundaries,boundaries[1:])):
            raise ValueError("adjacent native crossings cannot be resolved distinctly")
        classifier = BRepClass3d_SolidClassifier(solid)

        def classify(station):
            use_query()
            coordinates = point(station)
            classifier.Perform(gp_Pnt(*coordinates), effective)
            state = classifier.State()
            return {"station": station, "point": coordinates,
                    "observed": "material" if state == TopAbs_IN else "void" if state == TopAbs_OUT else "unknown"}

        intervals = []
        for low, high in zip(boundaries,boundaries[1:]):
            samples = [classify(low+(high-low)*fraction) for fraction in (.25,.5,.75)]
            states = [sample["observed"] for sample in samples]
            interval = {"start": low, "end": high, "classifications": samples}
            intervals.append(interval)
            observed["intervals"] = intervals
            if "unknown" in states or len(set(states)) != 1:
                raise ValueError("interval classifications are unresolved or inconsistent")
            interval["state"] = states[0]
        endpoints = [classify(start), classify(end)]
        observed["endpoint_classifications"] = endpoints
        if endpoints[0]["observed"] != intervals[0]["state"] or endpoints[1]["observed"] != intervals[-1]["state"]:
            raise ValueError("bounded-line endpoint classifications are unresolved or inconsistent")
        if any(left["state"] == right["state"] for left,right in zip(intervals,intervals[1:])):
            raise ValueError("native hit does not change classified material state")
        material = [[row["start"],row["end"]] for row in intervals if row["state"] == "material"]
        observed.update(status="resolved", material_intervals=material)
        comparison = compare_intervals(spec["material_intervals"],
                                       {"status": "resolved", "material_intervals": material},
                                       spec["tolerance_mm"])
        detail["comparison"] = comparison
        state = comparison["status"]
        if len(material) == len(spec["material_intervals"]):
            resolutions = {row["station"]: row["station_resolution_mm"] for row in hits}
            endpoint_checks = []
            for actual, expected in zip(material,spec["material_intervals"]):
                for measured, declared in zip(actual,expected):
                    error = abs(measured-declared)
                    resolution = resolutions.get(measured,effective)
                    decision = ("consistent" if error+resolution < spec["tolerance_mm"] else
                                "contradicted" if error-resolution > spec["tolerance_mm"] else "unknown")
                    endpoint_checks.append({"observed_mm": measured, "expected_mm": declared,
                                            "absolute_error_mm": error, "native_station_resolution_mm": resolution,
                                            "status": decision})
            detail["endpoint_precision_checks"] = endpoint_checks
            if any(row["status"] == "contradicted" for row in endpoint_checks):
                state = "contradicted"
            elif any(row["status"] == "unknown" for row in endpoint_checks):
                state = "unknown"
        status = "sampled_consistent" if state == "consistent" else state
        report["status"] = detail["status"] = status
        if status != "sampled_consistent":
            detail["reason"] = ("endpoint disagreement straddles source tolerance at native resolution"
                                if status == "unknown" else
                                "resolved material intervals disagree with independent source stations")
            report["reason"] = detail["reason"]
    except MemoryError:
        raise
    except Exception as exc:
        report["reason"] = detail["reason"] = f"{type(exc).__name__}: {exc}"
    return report
