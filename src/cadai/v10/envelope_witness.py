"""Source-derived world-coordinate bounds of one own native solid.

Matching extrema establish only the recorded envelope. They do not establish
interior material, wall thickness, cavities, feature completeness or fidelity.
No alignment, triangulation, file access or geometry mutation is performed.
"""
import math

from cadai.v10.material_measure import envelope


LIMITS = ("Checks only source-derived axis-aligned extrema in the declared world "
          "coordinates. Equal envelopes do not prove interior material, wall "
          "thickness, cavities, feature completeness or full drawing fidelity. "
          "Native numerical geometry tolerances remain; no auto-alignment, "
          "mesh approximation or tolerance enlargement is used. Numerical "
          "margins describe resolution, not certified error bounds.")


def _positive(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(name + " must be finite and positive")
    try:
        value = float(value)
    except (OverflowError, ValueError):
        raise ValueError(name + " must be finite and positive") from None
    if not math.isfinite(value) or value <= 0:
        raise ValueError(name + " must be finite and positive")
    return value


def _native_precision(shape):
    from OCP.BRep import BRep_Tool
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_VERTEX
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    result = {}
    for name, kind, cast in (("face", TopAbs_FACE, TopoDS.Face_s),
                             ("edge", TopAbs_EDGE, TopoDS.Edge_s),
                             ("vertex", TopAbs_VERTEX, TopoDS.Vertex_s)):
        values = []
        explorer = TopExp_Explorer(shape.wrapped, kind)
        while explorer.More():
            value = float(BRep_Tool.Tolerance_s(cast(explorer.Current())))
            if not math.isfinite(value) or value < 0:
                raise ValueError("native " + name + " tolerance is unresolved")
            values.append(value)
            explorer.Next()
        if not values:
            raise ValueError("native solid has no " + name + " tolerance evidence")
        result[name] = max(values)
    return result


def _valid_solid(shape):
    from cadai.v10.material_measure import _solids

    if shape is None or not hasattr(shape, "wrapped") or shape.wrapped is None:
        raise ValueError("candidate must be one valid positive-volume native solid")
    solids = _solids(shape.wrapped)
    valid = shape.is_valid
    valid = valid() if callable(valid) else valid
    if valid is not True or len(solids) != 1:
        raise ValueError("candidate must contain exactly one valid solid and no extra geometry")
    _positive(shape.volume, "candidate native volume")


def evaluate_member(shape, member, *, tolerance=1e-6, query_budget=256):
    """Return one bounded envelope query; native failures remain unknown.

    Source normalization is owned separately. A zero budget performs no native
    queries. One query includes topology, native precision and envelope reads.
    """
    from cadai.v10.dimensional_reading import normalize_member

    member = normalize_member("envelope", member)
    tolerance = _positive(tolerance, "classifier tolerance")
    if type(query_budget) is not int or not 0 <= query_budget <= 512:
        raise ValueError("query_budget must be an integer from 0 to 512")
    expected = {key: member[key] for key in ("min", "max", "tolerance_mm")}
    detail = {"kind": "envelope", "status": "unknown", "expected": expected,
              "observed": None, "limits": LIMITS}
    report = {"id": member["id"], "status": "unknown", "checks": [],
              "dimensional_check": detail, "probes_used": 0,
              "budget_exhausted": False, "limits": LIMITS}

    def unresolved(reason):
        detail["reason"] = report["reason"] = reason
        return report

    if query_budget == 0:
        report["budget_exhausted"] = True
        return unresolved("Envelope query budget is exhausted; no native geometry was read")
    source_tolerance = member["tolerance_mm"]
    if source_tolerance <= 4 * tolerance:
        return unresolved("Source envelope tolerance must exceed four times the classifier resolution")
    expected_resolution = max(math.ulp(value) for key in ("min", "max") for value in member[key])
    if source_tolerance <= 4 * expected_resolution:
        return unresolved("Source envelope coordinates cannot resolve the declared tolerance")
    report["probes_used"] = 1
    try:
        _valid_solid(shape)
        native_tolerances = _native_precision(shape)
        native_resolution = max(native_tolerances.values())
        detail["native_tolerances_mm"] = native_tolerances
        detail["classifier_tolerance_mm"] = tolerance
        if native_resolution > source_tolerance / 4:
            return unresolved("Native face, edge or vertex precision exceeds a quarter of the source envelope tolerance")
        observed = envelope(shape)
        if (not isinstance(observed, dict)
                or any(not isinstance(observed.get(key), (list, tuple)) or len(observed[key]) != 3
                       for key in ("min", "max"))
                or any(isinstance(value, bool) or not isinstance(value, (int, float))
                       or not math.isfinite(value) for key in ("min", "max") for value in observed[key])
                or any(low >= high for low, high in zip(observed["min"], observed["max"]))):
            raise ValueError("native envelope coordinates are unresolved")
        observed = dict(observed, min=list(observed["min"]), max=list(observed["max"]))
        detail["observed"] = observed
        actual_resolution = max(math.ulp(value) for key in ("min", "max") for value in observed[key])
        detail["coordinate_resolution_mm"] = max(expected_resolution, actual_resolution)
        if source_tolerance <= 4 * actual_resolution:
            return unresolved("Native envelope coordinates cannot resolve the declared tolerance")
        deviations = {key: [actual - declared for actual, declared in zip(observed[key], expected[key])]
                      for key in ("min", "max")}
        detail["deviations_mm"] = deviations
        precision_checks = []
        for key in ("min", "max"):
            for axis, actual, declared in zip(("x", "y", "z"), observed[key], expected[key]):
                error = abs(actual - declared)
                resolution = max(tolerance, native_resolution, math.ulp(actual), math.ulp(declared))
                decision = ("consistent" if error + resolution < source_tolerance else
                            "contradicted" if error - resolution > source_tolerance else "unknown")
                precision_checks.append({"extremum": key, "axis": axis, "expected_mm": declared,
                                         "observed_mm": actual, "absolute_error_mm": error,
                                         "native_resolution_mm": resolution, "status": decision})
        detail["extremum_precision_checks"] = precision_checks
        if any(row["status"] == "contradicted" for row in precision_checks):
            status = "contradicted"
            reason = "Native envelope extrema disagree with the recorded source bounds beyond numerical resolution"
        elif any(row["status"] == "unknown" for row in precision_checks):
            status = "unknown"
            reason = "Envelope extremum disagreement straddles the source tolerance at native numerical resolution"
        else:
            status = "sampled_consistent"
            reason = "Every recorded envelope extremum agrees within the source tolerance at native numerical resolution"
        detail.update(status=status, reason=reason)
        report.update(status=status, reason=reason)
        return report
    except MemoryError:
        raise
    except Exception as exc:
        return unresolved(f"Cannot evaluate native envelope: {type(exc).__name__}: {exc}")
