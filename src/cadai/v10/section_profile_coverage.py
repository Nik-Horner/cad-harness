"""Complete declared contour accounting, using resolved native section data."""
import json
import math

JOIN_MM = 1e-7
MAX_EDGES = 512


def _finite(value):
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _point(value):
    return isinstance(value, (list, tuple)) and len(value) == 2 and all(_finite(item) for item in value)


def native_issue(native, tolerance):
    """Completeness requires untruncated edges with resolved native precision."""
    if not isinstance(native, dict) or native.get("status") != "resolved" or native.get("truncated") is not False:
        return "Complete native section data is unavailable or truncated"
    edges = native.get("edges")
    if not isinstance(edges, list) or not edges or len(edges) > MAX_EDGES:
        return "Complete native edge inventory is unavailable or exceeds its budget"
    indices = []
    for row in edges:
        if not isinstance(row, dict) or type(row.get("index")) is not int:
            return "Native edge identity is missing or invalid"
        indices.append(row["index"])
        if row.get("kind") not in ("line", "arc", "unsupported") or any(
                not _point(row.get(key)) for key in ("start", "end", "midpoint")):
            return "Native curve coordinates are unavailable or nonfinite"
        if any(type(row.get(key)) is not int or row[key] < 0 for key in ("start_vertex", "end_vertex")):
            return "Native endpoint identities are unavailable"
        resolution = row.get("native_resolution_mm")
        if not _finite(resolution) or resolution <= 0 or resolution >= tolerance["linear_mm"]:
            return "Native section precision does not resolve the declared linear tolerance"
        if row.get("transverse_status") != "consistent":
            return "Native material boundary is unresolved or tangent"
        if row["kind"] in ("line", "arc") and (
                not _finite(row.get("length_mm")) or row["length_mm"] <= 0):
            return "Native curve length is degenerate or unavailable"
        if row["kind"] == "arc" and (not _point(row.get("center"))
                or not _finite(row.get("radius_mm")) or row["radius_mm"] <= 0
                or not _finite(row.get("sweep_deg")) or not 0 < row["sweep_deg"] <= 360 + 1e-10):
            return "Native arc parameters are invalid"
    if sorted(indices) != list(range(len(edges))):
        return "Native section edge identities are duplicated or incomplete"
    return None


def _full_circle(row):
    sweep = row.get("sweep_deg")
    return row.get("kind") == "arc" and _finite(sweep) and abs(sweep - 360) <= max(64 * math.ulp(360.), 1e-10)


def match_status(expected, actual, tolerance):
    """Compare source and analytic edge without certifying a straddling margin."""
    if actual["kind"] == "unsupported":
        return "unknown"
    if expected["kind"] != actual["kind"]:
        return "contradicted"
    resolution = actual["native_resolution_mm"]
    if _full_circle(expected):
        errors = [math.dist(expected["center"], actual["center"]),
                  abs(expected["radius_mm"] - actual["radius_mm"])]
        if any(error - resolution > tolerance["linear_mm"] for error in errors):
            return "contradicted"
        if not _full_circle(actual) or math.dist(actual["start"], actual["end"]) > JOIN_MM:
            return "unknown"
    else:
        errors = [min(max(math.dist(expected["start"], actual[first]),
                          math.dist(expected["end"], actual[second]))
                      for first, second in (("start", "end"), ("end", "start")))]
        if expected["kind"] == "arc":
            errors.extend([math.dist(expected["center"], actual["center"]),
                           abs(expected["radius_mm"] - actual["radius_mm"]),
                           math.dist(expected["midpoint"], actual["midpoint"])])
    decisions = []
    for error in errors:
        decisions.append("consistent" if error + resolution < tolerance["linear_mm"] else
                         "contradicted" if error - resolution > tolerance["linear_mm"] else "unknown")
    if expected["kind"] == "arc":
        angular_resolution = math.degrees(resolution / min(expected["radius_mm"], actual["radius_mm"]))
        error = abs(expected["sweep_deg"] - actual["sweep_deg"])
        decisions.append("consistent" if error + angular_resolution < tolerance["angular_deg"] else
                         "contradicted" if error - angular_resolution > tolerance["angular_deg"] else "unknown")
    if "contradicted" in decisions:
        return "contradicted"
    return "consistent" if all(value == "consistent" for value in decisions) else "unknown"


def _endpoint(actual, expected, tolerance):
    matches = [key for key in ("start", "end") if math.dist(actual[key], expected) <= tolerance]
    if len(matches) != 1:
        raise ValueError("Native loop endpoint is missing or ambiguous")
    return matches[0]


def shared_vertex_precision(first, second, keys, tolerance):
    """Exact shared topology plus bounded curve-to-vertex kernel evidence.

    A drawing tolerance cannot connect distinct vertices. Native uncertainty must
    fit inside it, and neither curve endpoint is moved to make a join pass.
    """
    points, identities = [], []
    for row, key in zip((first, second), keys):
        point = row.get(key + "_vertex_point")
        precision = row.get(key + "_vertex_tolerance_mm")
        resolution = row.get("native_resolution_mm")
        identity = row.get(key + "_vertex")
        if (not _point(point) or not _point(row.get(key)) or type(identity) is not int or identity < 0
                or not _finite(precision) or precision < 0 or not _finite(resolution)
                or not max(JOIN_MM, precision) <= resolution < tolerance
                or math.dist(point, row[key]) > max(JOIN_MM, precision)):
            return False
        points.append(point)
        identities.append(identity)
    return identities[0] == identities[1] and points[0] == points[1]


def _join(first_id, second_id, first, second, expected_first, expected_second, tolerance, *, circle=False):
    row = {"first": first_id, "second": second_id, "status": "unknown"}
    if first is None or second is None:
        return dict(row, reason="Both source primitives need distinct resolved native edges")
    try:
        keys = ("end", "start") if circle else (
            _endpoint(first, expected_first["end"], tolerance),
            _endpoint(second, expected_second["start"], tolerance))
        gap = math.dist(first[keys[0]], second[keys[1]])
        resolution = max(first["native_resolution_mm"], second["native_resolution_mm"])
        vertices = [first[keys[0] + "_vertex"], second[keys[1] + "_vertex"]]
        shared = vertices[0] == vertices[1]
        bounded_shared = shared_vertex_precision(first, second, keys, tolerance)
        connected = shared and gap <= JOIN_MM or bounded_shared or gap + resolution <= JOIN_MM
        status = "consistent" if connected else "contradicted" if gap - resolution > JOIN_MM else "unknown"
        row.update(first_endpoint=keys[0], second_endpoint=keys[1], endpoint_gap_mm=gap,
                   native_join_tolerance_mm=JOIN_MM, native_resolution_mm=resolution,
                   source_linear_tolerance_mm=tolerance, native_vertex_ids=vertices, shared_vertex=shared,
                   shared_vertex_precision_verified=bounded_shared,
                   connection_method="native_shared_vertex" if shared else "strict_endpoint_coordinates", status=status)
        if not connected:
            row["reason"] = "Matched contour edges do not resolve one strict native endpoint"
    except (KeyError, TypeError, ValueError) as exc:
        row["reason"] = str(exc)
    return row


def evaluate_coverage(section, native, primitives, mapped):
    """Account for every native edge and every declared closed loop join."""
    edges = native.get("edges", []) if isinstance(native, dict) else []
    edges = edges if isinstance(edges, list) else []
    used = {row["index"] for row in mapped.values()}
    identities = [row.get("index") for row in edges if isinstance(row, dict) and type(row.get("index")) is int]
    unsupported = [row["index"] for row in edges if isinstance(row, dict)
                   and row.get("kind") == "unsupported" and type(row.get("index")) is int]
    result = {"schema_version": 1, "mode": "complete_profile", "status": "unknown",
              "expected_edge_count": len(section["primitives"]), "observed_edge_count": len(edges),
              "matched_edge_count": len(used), "unmatched_edge_indices": sorted(set(identities) - used),
              "unsupported_edge_indices": unsupported, "loops": []}
    known = {row["id"]: row for row in section["primitives"]}
    for loop in section["loops"]:
        ids = loop["primitives"]
        joins = [_join(first, second, mapped.get(first), mapped.get(second), known[first], known[second],
                       section["tolerance"]["linear_mm"], circle=len(ids) == 1)
                 for first, second in zip(ids, ids[1:] + ids[:1])]
        statuses = [row["status"] for row in joins]
        status = "contradicted" if "contradicted" in statuses else "consistent" \
            if all(value == "consistent" for value in statuses) else "unknown"
        result["loops"].append({"id": loop["id"], "primitives": ids,
                                "edge_indices": [mapped[identity]["index"] if identity in mapped else None for identity in ids],
                                "status": status, "joins": joins})
    issue = native_issue(native, section["tolerance"])
    statuses = [row["status"] for row in primitives] + [row["status"] for row in result["loops"]]
    if issue or unsupported:
        result["reason"] = issue or "Unsupported native curves prevent complete analytic contour accounting"
    elif "unknown" in statuses:
        result["reason"] = "Ambiguous, split or unresolved source curves or loop joins prevent completeness"
    elif "contradicted" in statuses:
        result.update(status="contradicted", reason="The complete declared contour or its strict native joins differ")
    elif result["unmatched_edge_indices"]:
        result.update(status="contradicted", reason="Additional resolved native section boundaries are not in the complete source profile")
    elif len(used) != len(section["primitives"]) or len(used) != len(edges):
        result["reason"] = "Source and native section edges do not form a complete distinct correspondence"
    else:
        result["status"] = "consistent"
    return result


def report_covers_profile(section, actual):
    """A local-detail report cannot satisfy a complete source profile."""
    profile = actual.get("profile_coverage")
    if (actual.get("coverage") != "complete_profile" or actual.get("loops") != section["loops"]
            or not isinstance(profile, dict) or type(profile.get("schema_version")) is not int
            or profile["schema_version"] != 1 or profile.get("mode") != "complete_profile"
            or profile.get("status") not in ("consistent", "contradicted", "unknown")):
        return False
    edges, primitives = actual.get("observed_curves"), actual.get("primitives")
    if not isinstance(edges, list) or not isinstance(primitives, list):
        return False
    lookup = {row.get("index"): row for row in edges if isinstance(row, dict) and type(row.get("index")) is int}
    mapped = {}
    known = {row["id"]: row for row in section["primitives"]}
    for row in primitives:
        if not isinstance(row, dict) or row.get("id") not in known:
            return False
        if row.get("status") == "consistent":
            if type(row.get("edge_index")) is not int or row["edge_index"] not in lookup:
                return False
            mapped[row["id"]] = lookup[row["edge_index"]]
    native = {"status": actual.get("section_status"), "edges": edges,
              "truncated": actual.get("native_section_truncated")}
    try:
        expected = evaluate_coverage(section, native, primitives, mapped)
        if json.dumps(profile, sort_keys=True, allow_nan=False) != json.dumps(expected, sort_keys=True, allow_nan=False):
            return False
        tangencies = actual.get("tangencies")
        if not isinstance(tangencies, list) or any(not isinstance(row, dict) for row in tangencies):
            return False
        statuses = [row.get("status") for row in primitives + tangencies] + [profile["status"]]
        if any(status not in ("consistent", "contradicted", "unknown") for status in statuses):
            return False
        status = "contradicted" if "contradicted" in statuses else "consistent" \
            if all(value == "consistent" for value in statuses) else "unknown"
        if actual.get("status") != status:
            return False
        if profile["status"] == "consistent":
            if native_issue(native, section["tolerance"]):
                return False
            if any(match_status(known[identity], edge, section["tolerance"]) != "consistent"
                   for identity, edge in mapped.items()):
                return False
        elif actual.get("status") == "consistent":
            return False
    except (KeyError, TypeError, ValueError, OverflowError):
        return False
    return True
