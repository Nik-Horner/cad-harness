"""Bounded repair guidance from current harness-validated reading reports.

The caller validates bank, ledger, epoch and saved-report identities. This
module performs no I/O, geometry queries or completion approval.
"""
import math

from cadai.v11.requirement_checks import normalize_checks, status_for_checks

LIMITS = ("Repair guidance for current recorded readings only. The caller must validate "
          "saved-bank report provenance before supplying reports. Examples are bounded "
          "and paginated; omitted observations are not successful checks. Finite feature "
          "samples and located sections do not establish full drawing fidelity. Material "
          "preservation concerns only changes outside declared edit regions. Callout "
          "assignment and source interpretation remain caller readings; numeric "
          "bindings expose only typed quantities from current validated reports.")
_BINDING_KEYS = ("output_sha256", "ledger_sha256", "policy_sha256", "geometry_revision", "session_epoch")
_MEMBER_KEYS = ("entry", "axis", "opening", "depth", "exit", "diameter", "profile",
                "floor_thickness", "radial_tolerance", "axial_tolerance", "wall_directions",
                "origin", "range", "material_intervals", "min", "max", "tolerance_mm")
_CURVE_KEYS = ("id", "index", "kind", "start", "end", "center", "midpoint", "radius_mm", "sweep_deg")
_JOIN_KEYS = ("id", "first", "second", "point")
_PROFILE_JOIN_KEYS = ("first", "second", "first_endpoint", "second_endpoint", "endpoint_gap_mm",
                      "native_join_tolerance_mm", "native_resolution_mm", "source_linear_tolerance_mm",
                      "native_vertex_ids", "shared_vertex", "shared_vertex_precision_verified", "connection_method", "reason")
_PROFILE_CURVE_KEYS = (*_CURVE_KEYS, "start_vertex", "end_vertex", "curve_type", "length_mm",
                       "source_face_index", "native_resolution_mm", "native_tolerances_mm",
                       "coordinate_resolution_mm", "transverse_status", "transverse_reason",
                       "start_vertex_point", "end_vertex_point", "start_vertex_tolerance_mm", "end_vertex_tolerance_mm",
                       "start_vertex_residual_mm", "end_vertex_residual_mm")
_MATERIAL_KEYS = ("removed_outside_mm3", "added_outside_mm3", "changed_outside_mm3",
                  "changed_outside_estimated_absolute_error_mm3", "removed_outside_bounds_mm",
                  "added_outside_bounds_mm", "reconciliation_residual_mm3",
                  "reconciliation_estimated_absolute_error_mm3")


def _integer(value, name, maximum=None, minimum=0):
    if type(value) is not int or value < minimum or value > 2 ** 63 - 1 or maximum is not None and value > maximum:
        raise ValueError(f"{name} must be an integer from {minimum}" +
                         (f" to {maximum}" if maximum is not None else " upwards"))
    return value


def _clip(value, limit=1024):
    prefix, marker, suffix = value.rpartition(" [truncated ")
    if marker and suffix.endswith(" chars]") and suffix[:-7].isdigit() and len(suffix) < 32:
        if len(prefix) <= limit:
            return value
        return prefix[:limit] + f" [truncated {len(prefix) - limit + int(suffix[:-7])} chars]"
    if len(value) <= limit:
        return value
    return value[:limit] + f" [truncated {len(value) - limit} chars]"


def _safe(value, *, text_limit=1024, depth=0):
    if isinstance(value, str):
        return _clip(value, text_limit)
    if value is None or type(value) is bool:
        return value
    if type(value) is int:
        return value if _finite_number(value) else "[nonfinite value omitted]"
    if type(value) is float:
        return value if math.isfinite(value) else "[nonfinite value omitted]"
    if depth >= 5:
        return "[nested value omitted]"
    if isinstance(value, (list, tuple)):
        omitted, items = 0, value
        if value and isinstance(value[-1], dict) and set(value[-1]) == {"items_omitted"} \
                and type(value[-1]["items_omitted"]) is int and 0 < value[-1]["items_omitted"] <= 2 ** 63 - 1:
            omitted, items = value[-1]["items_omitted"], value[:-1]
        result = [_safe(item, text_limit=text_limit, depth=depth + 1) for item in items[:16]]
        omitted += max(0, len(items) - 16)
        if omitted:
            result.append({"items_omitted": omitted})
        return result
    if isinstance(value, dict):
        items = list(value.items())
        omitted = value.get("fields_omitted", 0)
        if type(omitted) is int and 0 < omitted <= 2 ** 63 - 1:
            items = [(key, item) for key, item in items if key != "fields_omitted"]
        else:
            omitted = 0
        result = {_clip(key, text_limit): _safe(item, text_limit=text_limit, depth=depth + 1)
                  for key, item in items[:32] if isinstance(key, str)}
        omitted += max(0, len(items) - 32)
        if omitted:
            result["fields_omitted"] = omitted
        return result
    return "[malformed value omitted]"


def _select(row, keys, text_limit=1024):
    return {key: _safe(row[key], text_limit=text_limit) for key in keys if key in row}


def _measurement(value):
    """Preserve a parsed bounded formula without relaxing other metadata limits."""
    from cadai.v11.dimension_measurement import normalize_measurement
    try:
        value = normalize_measurement(value)
    except (ValueError, TypeError, OverflowError, RecursionError):
        return "[malformed measurement omitted]"

    def copy(item):
        if isinstance(item, str):
            return _clip(item)
        if isinstance(item, list):
            return [copy(part) for part in item]
        if isinstance(item, dict):
            return {key: copy(part) for key, part in item.items()}
        return item

    return copy(value)


def _source(row):
    source = row.get("source") if isinstance(row, dict) else None
    return _select(source, ("sheet", "view", "callout"), 512) if isinstance(source, dict) else {}


def _finite_number(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def _rows(value, label):
    """Retain malformed identities as unknown rather than silently losing rows."""
    if not isinstance(value, list):
        return {}
    result = {}
    for index, raw in enumerate(value):
        valid = isinstance(raw, dict) and isinstance(raw.get("id"), str) and raw["id"].strip()
        identity = raw["id"] if valid else f"<malformed {label} row {index}>"
        row = dict(raw) if isinstance(raw, dict) else {}
        if not valid or identity != identity.strip():
            row["_malformed"] = f"Malformed {label} row or id"
        if identity in result:
            result[identity]["_malformed"] = f"Duplicate {label} id"
        else:
            result[identity] = row
    return result


def _dimension_readings(coverage):
    rows = _rows(coverage.get("readings") if isinstance(coverage, dict) else None, "dimension")
    malformed = (not isinstance(coverage, dict) or type(coverage.get("schema_version")) is not int
                 or coverage.get("schema_version") != 1 or coverage.get("status") not in ("consistent", "unknown")
                 or not isinstance(coverage.get("readings"), list)
                 or not isinstance(coverage.get("unresolved"), list)
                 or any(not isinstance(identity, str) or not identity.strip()
                        for identity in coverage.get("unresolved", [])))
    for row in rows.values():
        links = row.get("linked_requirements")
        source = row.get("source")
        malformed_source = "source" in row and (not isinstance(source, dict)
            or not (type(source.get("sheet")) is int and source["sheet"] > 0 or source.get("sheet") == "edit_instruction")
            or any(not isinstance(source.get(key), str) or not source[key].strip() for key in ("view", "callout")))
        if (malformed or not _finite_number(row.get("v")) or not isinstance(row.get("labels"), str)
                or row.get("status") not in ("consistent", "unknown", "contradicted")
                or row.get("disposition") not in ("geometric", "annotation")
                or not isinstance(row.get("reason"), str) or not row["reason"].strip()
                or not isinstance(links, list)
                or any(not isinstance(identity, str) or not identity.strip() or identity != identity.strip()
                       for identity in links or [])
                or len(links) != len(set(links))
                or row.get("status") == "consistent" and row.get("disposition") == "geometric" and not links
                or row.get("disposition") == "annotation" and "source" not in row
                or malformed_source):
            row["_malformed"] = row.get("_malformed", "Malformed callout coverage reading")
    return rows, malformed


def _status(row, consistent):
    if not isinstance(row, dict) or row.get("_malformed"):
        return "unknown"
    value = row.get("status")
    return "consistent" if value == consistent else value if value in ("contradicted", "unknown") else "unknown"


def _reason(row, fallback):
    value = row.get("_malformed") or row.get("reason") if isinstance(row, dict) else None
    return _clip(value) if isinstance(value, str) and value.strip() else fallback


def _observations(value):
    if not isinstance(value, list):
        return [{"status": "unknown", "reason": "Malformed or missing observation list", "malformed": True}]
    result = []
    for row in value:
        if not isinstance(row, dict):
            result.append({"status": "unknown", "reason": "Malformed observation row", "malformed": True})
            continue
        point = row.get("point")
        valid_point = isinstance(point, (list, tuple)) and len(point) == 3 and all(
            _finite_number(component) for component in point)
        if (not isinstance(row.get("role"), str) or not row["role"].strip() or not valid_point
                or row.get("expected") not in ("material", "void")
                or row.get("observed") not in ("material", "void", "boundary", "unknown")):
            result.append({"status": "unknown", "reason": "Malformed point observation fields", "malformed": True})
            continue
        status = _status(row, "sampled_consistent")
        if status == "consistent":
            continue
        item = _select(row, ("role", "object", "point", "expected", "observed", "reason"))
        item["status"] = status
        if "reason" not in item:
            item["reason"] = "Point observation contradicts the recorded expectation" if status == "contradicted" else "Point observation is unresolved"
        result.append(item)
    return result


def _dimensional_observations(row):
    detail = row.get("dimensional_check") if isinstance(row, dict) else None
    if detail is None:
        return []
    if (not isinstance(detail, dict) or detail.get("kind") not in ("material_span", "envelope")
            or detail.get("status") not in ("sampled_consistent", "contradicted", "unknown")):
        return [{"status": "unknown", "reason": "Malformed dimensional comparison", "malformed": True}]
    status = _status(detail, "sampled_consistent")
    if status == "consistent":
        return []
    result = [dict(_select(detail, ("kind", "expected", "observed", "reason", "comparison",
                                   "endpoint_precision_checks", "extremum_precision_checks", "deviations_mm", "native_tolerances_mm",
                                   "classifier_tolerance_mm", "coordinate_resolution_mm", "limits")), status=status)]
    if detail["kind"] == "material_span" and isinstance(detail.get("endpoint_precision_checks"), list):
        for check in detail["endpoint_precision_checks"]:
            if isinstance(check, dict) and check.get("status") != "consistent":
                result.append(dict(_select(check, ("observed_mm", "expected_mm", "absolute_error_mm",
                                                   "native_station_resolution_mm")),
                                   kind="material_span_endpoint", status=_status(check, "consistent")))
    observed = detail.get("observed")
    if detail["kind"] == "material_span" and isinstance(observed, dict):
        for field, keys in (("hits", ("station", "point", "face_state", "transition", "normal_dot_axis", "station_resolution_mm")),
                            ("intervals", ("start", "end", "state", "classifications"))):
            if isinstance(observed.get(field), list):
                result.extend({"status": "unknown", "relation": "Native line context; not an independently matched substitute",
                               "kind": "material_span_" + field, "observed": _select(row, keys)}
                              for row in observed[field] if isinstance(row, dict))
    return result


def _profile_diagnostic(reading, section, unavailable):
    """Keep whole-boundary failures separate from passing local curve readings."""
    if not isinstance(section, dict) or section.get("_malformed"):
        return {"status": "unknown", "reason": "Current saved-bank section report is unavailable" if unavailable
                else "Current complete-profile section report is missing or malformed", "observations": []}
    profile = section.get("profile_coverage")
    if not isinstance(profile, dict):
        return {"status": "unknown", "reason": "Current complete-profile coverage report is missing or malformed",
                "observations": []}
    statuses = ("consistent", "contradicted", "unknown")
    valid_index = lambda value: type(value) is int and 0 <= value <= 2 ** 63 - 1
    expected_loops = _rows(reading.get("loops"), "profile loop reading")
    loops = _rows(profile.get("loops"), "profile loop report")
    malformed = (type(profile.get("schema_version")) is not int or profile.get("schema_version") != 1
                 or profile.get("mode") != "complete_profile" or profile.get("status") not in statuses
                 or not isinstance(reading.get("loops"), list) or not expected_loops
                 or not isinstance(profile.get("loops"), list) or set(loops) != set(expected_loops)
                 or any(row.get("_malformed") for row in loops.values())
                 or any(not valid_index(profile.get(key)) for key in
                        ("expected_edge_count", "observed_edge_count", "matched_edge_count")))
    unmatched = profile.get("unmatched_edge_indices")
    if not isinstance(unmatched, list) or any(not valid_index(index) for index in unmatched) \
            or len(unmatched) != len(set(unmatched)):
        malformed, unmatched = True, []
    unsupported = profile.get("unsupported_edge_indices", [])
    if not isinstance(unsupported, list) or any(not valid_index(index) for index in unsupported) \
            or len(unsupported) != len(set(unsupported)):
        malformed, unsupported = True, []
    curves, duplicate_curves = {}, set()
    if isinstance(section.get("observed_curves"), list):
        for curve in section["observed_curves"]:
            if isinstance(curve, dict) and valid_index(curve.get("index")):
                index = curve["index"]
                if index in curves:
                    duplicate_curves.add(index)
                curves[index] = curve
            else:
                malformed = True
    else:
        malformed = True
    if duplicate_curves:
        malformed = True
    observations, edge_indices, child_statuses = [], [], []
    expected_edge_count = 0
    for identity in dict.fromkeys([*expected_loops, *loops]):
        expected, loop = expected_loops.get(identity, {}), loops.get(identity)
        primitives = expected.get("primitives")
        if expected.get("_malformed") or not isinstance(primitives, list) or not primitives \
                or any(not isinstance(value, str) or not value.strip() for value in primitives):
            malformed, primitives = True, []
        expected_edge_count += len(primitives)
        pairs = list(zip(primitives, primitives[1:] + primitives[:1]))
        invalid = (not isinstance(loop, dict) or loop.get("_malformed")
                   or loop.get("primitives") != primitives or loop.get("status") not in statuses
                   or not isinstance(loop.get("edge_indices"), list)
                   or any(index is not None and not valid_index(index) for index in loop.get("edge_indices", []))
                   or len(loop.get("edge_indices", [])) != len(primitives)
                   or not isinstance(loop.get("joins"), list) or len(loop.get("joins", [])) != len(pairs))
        if invalid:
            malformed = True
        if isinstance(loop, dict):
            indices = loop.get("edge_indices")
            if isinstance(indices, list):
                edge_indices.extend(index for index in indices if valid_index(index))
            joins = loop.get("joins") if isinstance(loop.get("joins"), list) else []
            for index, join in enumerate(joins):
                valid = (isinstance(join, dict) and join.get("status") in statuses and index < len(pairs)
                         and (join.get("first"), join.get("second")) == pairs[index])
                if valid and join["status"] in ("consistent", "contradicted"):
                    vertices = join.get("native_vertex_ids")
                    valid = (join.get("first_endpoint") in ("start", "end")
                             and join.get("second_endpoint") in ("start", "end")
                             and all(_finite_number(join.get(key)) and join[key] >= 0 for key in
                                     ("endpoint_gap_mm", "native_join_tolerance_mm", "native_resolution_mm",
                                      "source_linear_tolerance_mm"))
                             and isinstance(vertices, list) and len(vertices) == 2
                             and all(vertex is None or valid_index(vertex) for vertex in vertices)
                             and type(join.get("shared_vertex")) is bool
                             and isinstance(join.get("connection_method"), str) and join["connection_method"].strip())
                status = _status(join, "consistent") if valid else "unknown"
                if not valid:
                    malformed = True
                child_statuses.append(status)
                if status != "consistent":
                    observations.append({"kind": "profile_loop_join", "loop_id": _clip(identity),
                        "join_index": index, "status": status,
                        "expected": {"first": _safe(pairs[index][0]), "second": _safe(pairs[index][1])}
                            if index < len(pairs) else {},
                        **(_select(join, _PROFILE_JOIN_KEYS) if isinstance(join, dict) else {}),
                        "reason": _reason(join, "Complete-profile loop join is unresolved" if valid else
                                          "Malformed complete-profile loop join")})
        status = "unknown" if invalid else _status(loop, "consistent")
        child_statuses.append(status)
        if status != "consistent" and not any(row.get("loop_id") == identity for row in observations):
            observations.append({"kind": "profile_loop", "loop_id": _clip(identity), "status": status,
                "expected": _select(expected, ("primitives",)),
                "observed": _select(loop, ("edge_indices",)) if isinstance(loop, dict) else {},
                "reason": "Malformed or missing complete-profile loop report" if invalid else
                          _reason(loop, "Complete-profile loop is unresolved")})
    if profile.get("status") == "consistent" and (unmatched or unsupported or duplicate_curves
            or len(edge_indices) != len(set(edge_indices)) or any(index not in curves for index in edge_indices)
            or any(index not in edge_indices for index in curves)
            or profile.get("expected_edge_count") != expected_edge_count
            or profile.get("matched_edge_count") != len(edge_indices)
            or profile.get("observed_edge_count") != len(curves)):
        malformed = True
    status = "unknown" if malformed or section.get("section_status") != "resolved" \
        or profile.get("status") == "unknown" else "contradicted" if profile.get("status") == "contradicted" \
        or "contradicted" in child_statuses else "unknown" if "unknown" in child_statuses else "consistent"
    if status == "consistent":
        return None
    summary = dict(_select(profile, ("mode", "expected_edge_count", "observed_edge_count", "matched_edge_count", "reason")),
                   kind="profile_coverage", status=status)
    observations.insert(0, summary)
    for relation, indices in (("unmatched", unmatched), ("unsupported", unsupported)):
        for index in indices:
            curve = curves.get(index) if index not in duplicate_curves else None
            item_status = "contradicted" if relation == "unmatched" and status == "contradicted" else "unknown"
            observations.append({"kind": "profile_" + relation + "_edge", "edge_index": index,
                "status": item_status if curve is not None else "unknown",
                "observed": _select(curve, _PROFILE_CURVE_KEYS) if curve is not None else {},
                "reason": "Native section edge is not accounted for by a recorded profile loop" if relation == "unmatched"
                          else "Native section edge is unsupported by the analytic profile check"})
    precision = profile.get("source_precision_issues")
    if isinstance(precision, list):
        observations.extend({"kind": "profile_source_precision", "status": "unknown", "detail": _safe(row)}
                            for row in precision)
    return {"status": status, "reason": "Malformed complete-profile coverage report" if malformed else
            _reason(profile, _reason(section, "Complete-profile boundary coverage is unresolved")),
            "observations": observations}


def diagnostic_page(completion, *, feature_report=None, section_report=None, material_report=None,
                    feature_ledger=None, section_ledger=None, offset=0, limit=8,
                    requirement_id=None, observations_offset=0, observations_limit=4):
    """Page every unresolved reading and its bounded current observation examples."""
    offset = _integer(offset, "offset")
    limit = _integer(limit, "limit", 32, 1)
    observations_offset = _integer(observations_offset, "observations_offset")
    observations_limit = _integer(observations_limit, "observations_limit", 16, 1)
    if requirement_id is not None and (not isinstance(requirement_id, str) or not requirement_id.strip()):
        raise ValueError("requirement_id must be a nonempty known id")
    completion = completion if isinstance(completion, dict) else {}
    has_dimension_coverage = "dimension_coverage" in completion
    dimension_coverage = completion.get("dimension_coverage")
    dimensions, malformed_dimension_coverage = _dimension_readings(dimension_coverage) \
        if has_dimension_coverage else ({}, False)
    dimension_unresolved = {identity for identity in dimension_coverage.get("unresolved", [])
                            if isinstance(identity, str)} if isinstance(dimension_coverage, dict) \
        and isinstance(dimension_coverage.get("unresolved"), list) else set()
    requirements = _rows(completion.get("entries"), "requirement")
    unresolved = completion.get("unresolved", [])
    if isinstance(unresolved, list):
        for identity in unresolved:
            if isinstance(identity, str) and identity.startswith("dimension:") and identity[10:] in dimensions:
                dimension_unresolved.add(identity[10:])
                continue
            if isinstance(identity, str) and identity.strip() and identity not in requirements:
                requirements[identity] = {"id": identity, "status": "unknown", "reason": completion.get("issue", "Requirement inventory is unresolved")}
    if not requirements and completion.get("status") != "reported_checked":
        requirements["<requirement inventory>"] = {"status": "unknown", "reason": completion.get("issue", "Requirement inventory is missing or malformed")}
    if requirement_id is not None and requirement_id not in requirements:
        raise ValueError("Unknown requirement_id")

    bindings, references, verification = {}, {}, {}
    reports = {"feature_report": feature_report, "section_report": section_report, "material_report": material_report}
    for identity, requirement in requirements.items():
        try:
            references[identity] = normalize_checks(requirement.get("checks", []))
        except ValueError:
            references[identity] = []
        verification[identity] = status_for_checks(requirement.get("checks", []), **reports)
    for name, report in (("feature", feature_report), ("section", section_report), ("material", material_report)):
        if isinstance(report, dict):
            bindings[name] = _select(report, _BINDING_KEYS)
    issues, generated_kinds = [], set()

    def linked(kind, identity=None):
        return [rid for rid, refs in references.items()
                if any(ref["kind"] == kind and (identity is None or ref.get("id") == identity) for ref in refs)]

    def add(kind, identifiers, status, source, expected, reason, observations, links):
        generated_kinds.add(kind)
        if requirement_id is not None and requirement_id not in links:
            return
        bounded_expected = _safe(expected)
        if kind == "dimension" and "measurement" in expected:
            bounded_expected["measurement"] = _measurement(expected["measurement"])
        issues.append({"kind": kind, "identifiers": _safe(identifiers), "status": status,
                       "source": source, "expected": bounded_expected, "reason": _clip(reason),
                       "linked_requirements": [_clip(identity) for identity in links[:16]],
                       "linked_requirements_total": len(links), "linked_requirements_omitted": max(0, len(links) - 16),
                       "_observations": observations})

    dimension_links = []
    for identity, reading in dimensions.items():
        raw_links = reading.get("linked_requirements")
        links = list(dict.fromkeys(value for value in raw_links if isinstance(value, str) and value.strip())) \
            if isinstance(raw_links, list) else []
        dimension_links.extend(value for value in links if value not in dimension_links)
        status = _status(reading, "consistent")
        if identity in dimension_unresolved and status == "consistent":
            status = "unknown"
        if status == "consistent":
            continue
        reason = _reason(reading, "Callout reading has no resolved assignment to current requirements")
        if reading.get("status") == "consistent" and identity in dimension_unresolved and not reading.get("_malformed"):
            reason = "Callout coverage marks this reading unresolved"
        quantity = reading.get("quantity_verification")
        observations = []
        if (not reading.get("_malformed") and isinstance(quantity, dict)
                and quantity.get("status") == reading.get("status")):
            summary = _select(quantity, ("status", "unit", "source_value", "expected_value", "observed_value",
                "tolerance", "native_resolution", "expected_resolution", "expected_status", "observed_status",
                "expected_error", "observed_error", "reason", "limits"))
            if "expected_value" in summary or "observed_value" in summary:
                observations.append(dict(summary, kind="dimension_quantity"))
            checks = quantity.get("checks")
            if isinstance(checks, list):
                observations.extend(dict(_safe(check), kind="dimension_quantity_leaf")
                                    for check in checks if isinstance(check, dict))
        expected = _select(reading, ("v", "labels", "disposition"))
        if "measurement" in reading:
            expected["measurement"] = reading["measurement"]
        add("dimension", {"dimension_id": identity}, status, _source(reading),
            expected, reason, observations, links)
    if has_dimension_coverage and (malformed_dimension_coverage
            or _status(dimension_coverage, "consistent") != "consistent" or dimension_unresolved) \
            and "dimension" not in generated_kinds:
        coverage_issue = dimension_coverage.get("issue") if isinstance(dimension_coverage, dict) else None
        fallback = coverage_issue if isinstance(coverage_issue, str) and coverage_issue.strip() \
            else "Current callout coverage is unresolved without reading details"
        add("dimension", {"check": "dimension_coverage"}, "unknown", {}, {},
            "Malformed current callout coverage readings" if malformed_dimension_coverage else
            _reason(dimension_coverage, fallback), [], dimension_links)

    for identity, requirement in requirements.items():
        result = verification[identity]
        declared = requirement.get("status")
        if declared == "checked" and result["status"] == "consistent" and not requirement.get("_malformed"):
            continue
        status = "contradicted" if result["status"] == "contradicted" else "unknown"
        reason = _reason(requirement, "Requirement remains " + str(declared or "unresolved"))
        if declared == "blocked" and isinstance(requirement.get("evidence"), str):
            reason = _clip(requirement["evidence"])
        if declared == "checked" and result["status"] != "consistent":
            reason = "Checked declaration lacks consistent current linked evidence"
        observations = [_safe(item) for item in result["checks"]]
        if result.get("reason"):
            observations.append({"status": "unknown", "reason": _clip(result["reason"])})
        add("requirement", {"requirement_id": identity}, status, _source(requirement),
            {"requirement": requirement.get("requirement", ""), "requirement_status": declared,
             "checks_total": len(references[identity])}, reason, observations, [identity])

    ledger_features = _rows(feature_ledger.get("features") if isinstance(feature_ledger, dict) else None, "feature reading")
    report_features = _rows(feature_report.get("features") if isinstance(feature_report, dict) else None, "feature report")
    for fid in dict.fromkeys([*ledger_features, *report_features]):
        reading, family = ledger_features.get(fid, {}), report_features.get(fid)
        members = _rows(reading.get("members"), "member reading")
        observed = _rows(family.get("members") if isinstance(family, dict) else None, "member report")
        leaf_issues = 0
        for mid in dict.fromkeys([*members, *observed]):
            member, row = members.get(mid, {}), observed.get(mid)
            status = _status(row, "sampled_consistent")
            malformed = isinstance(family, dict) and (family.get("_malformed") or not isinstance(family.get("members"), list))
            observations = _observations(row.get("checks")) if isinstance(row, dict) and not row.get("_malformed") and not malformed else []
            observations += _dimensional_observations(row)
            if malformed or isinstance(row, dict) and row.get("status") not in ("sampled_consistent", "contradicted", "unknown") \
                    or any(item.get("malformed") for item in observations):
                status = "unknown"
            elif any(item["status"] == "contradicted" for item in observations):
                status = "contradicted"
            elif status == "consistent" and observations:
                status = "unknown"
            if status == "consistent":
                continue
            leaf_issues += 1
            missing = "Current saved-bank feature report is unavailable" if feature_report is None else "Current feature report is missing this member"
            reason = _reason(row, missing if row is None else "Feature member has unresolved observations")
            if malformed:
                reason = _reason(family, "Malformed feature report members")
            expected = {"feature_kind": reading.get("kind"), **_select(member, _MEMBER_KEYS)}
            if isinstance(member.get("witnesses"), list):
                expected["declared_witnesses_total"] = len(member["witnesses"])
            add("feature_member", {"feature_id": fid, "member_id": mid}, status, _source(reading),
                expected, reason, observations, linked("feature", fid))
        if not leaf_issues and _status(family, "sampled_consistent") != "consistent":
            add("feature", {"feature_id": fid}, _status(family, "sampled_consistent"), _source(reading),
                _select(reading, ("kind", "quantity")), _reason(family, "Feature report is missing or unresolved"), [], linked("feature", fid))

    ledger_points = _rows(feature_ledger.get("protected_points") if isinstance(feature_ledger, dict) else None, "protected reading")
    report_points = _rows(feature_report.get("protected_points") if isinstance(feature_report, dict) else None, "protected report")
    for pid in dict.fromkeys([*ledger_points, *report_points]):
        reading, row = ledger_points.get(pid, {}), report_points.get(pid)
        status = _status(row, "sampled_consistent")
        observations = _observations(row.get("checks")) if isinstance(row, dict) and not row.get("_malformed") else []
        if isinstance(row, dict) and row.get("status") not in ("sampled_consistent", "contradicted", "unknown") \
                or any(item.get("malformed") for item in observations):
            status = "unknown"
        elif any(item["status"] == "contradicted" for item in observations):
            status = "contradicted"
        elif status == "consistent" and observations:
            status = "unknown"
        if status != "consistent":
            add("protected_point", {"protected_point_id": pid}, status, _source(reading),
                _select(reading, ("datum", "point", "expected")), _reason(row, "Current protected-point evidence is missing or unresolved"),
                observations, linked("protected_point", pid))
    malformed_feature_report = feature_report is not None and (not isinstance(feature_report, dict)
        or not isinstance(feature_report.get("features"), list) or not isinstance(feature_report.get("protected_points"), list))
    if feature_report is not None and (malformed_feature_report or _status(feature_report, "sampled_consistent") != "consistent") \
            and not generated_kinds.intersection(("feature", "feature_member", "protected_point")):
        all_links = list(dict.fromkeys([*linked("feature"), *linked("protected_point")]))
        add("feature", {"check": "feature_inventory"}, "unknown" if malformed_feature_report else _status(feature_report, "sampled_consistent"), {}, {},
            "Malformed current feature report rows" if malformed_feature_report else _reason(feature_report, "Current feature report headline is unresolved without leaf details"), [], all_links)

    ledger_sections = _rows(section_ledger.get("sections") if isinstance(section_ledger, dict) else None, "section reading")
    report_sections = _rows(section_report.get("sections") if isinstance(section_report, dict) else None, "section report")
    for sid in dict.fromkeys([*ledger_sections, *report_sections]):
        reading, section = ledger_sections.get(sid, {}), report_sections.get(sid)
        leaf_issues = 0
        section_unknown = not isinstance(section, dict) or section.get("_malformed") or section.get("section_status") != "resolved"
        if reading.get("coverage") == "complete_profile":
            profile = _profile_diagnostic(reading, section, section_report is None)
            if profile is not None:
                leaf_issues += 1
                add("section_profile", {"section_id": sid}, profile["status"], _source(reading),
                    _select(reading, ("coverage", "plane", "tolerance", "topology_policy", "loops")),
                    profile["reason"], profile["observations"], linked("section", sid))
        for field, kind, keys in (("primitives", "section_primitive", _CURVE_KEYS), ("tangencies", "section_tangency", _JOIN_KEYS)):
            expected_rows = _rows(reading.get(field), field + " reading")
            actual_rows = _rows(section.get(field) if isinstance(section, dict) else None, field + " report")
            for identity in dict.fromkeys([*expected_rows, *actual_rows]):
                row = actual_rows.get(identity)
                status = "unknown" if section_unknown else _status(row, "consistent")
                if status == "consistent":
                    continue
                leaf_issues += 1
                observations = []
                if isinstance(row, dict) and not row.get("_malformed"):
                    item = _select(row, ("observed", "edge_index", "reason", "endpoint_gap_mm", "native_join_tolerance_mm",
                                         "native_vertex_ids", "shared_vertex", "connection_method", "tangent_angle_deg",
                                         "native_angular_resolution_deg", "source_angular_tolerance_deg"))
                    if "observed" in row:
                        item["observed"] = _select(row["observed"], _CURVE_KEYS) if isinstance(row["observed"], dict) else "[malformed observed curve omitted]"
                    item["status"] = status
                    observations.append(item)
                if kind == "section_primitive" and isinstance(section, dict) and isinstance(section.get("observed_curves"), list):
                    observations.extend({"status": "unknown", "relation": "section context; not a matched substitute",
                                         "observed": _select(curve, _CURVE_KEYS)}
                                        for curve in section["observed_curves"] if isinstance(curve, dict))
                expected = {**_select(reading, ("plane", "tolerance", "topology_policy")),
                            field[:-1]: _select(expected_rows.get(identity, {}), keys)}
                fallback = "Current saved-bank section report is unavailable" if section_report is None else "Current section detail is missing or unresolved"
                reason = _reason(row, _reason(section, fallback) if section_unknown else fallback)
                add(kind, {"section_id": sid, "primitive_id" if field == "primitives" else "tangency_id": identity},
                    status, _source(reading), expected, reason, observations, linked("section", sid))
        if not leaf_issues and (section_unknown or _status(section, "consistent") != "consistent"):
            add("section", {"section_id": sid}, "unknown" if section_unknown else _status(section, "consistent"),
                _source(reading), _select(reading, ("plane", "tolerance", "topology_policy")),
                _reason(section, "Current section report is missing or unresolved"), [], linked("section", sid))
    malformed_section_report = section_report is not None and (not isinstance(section_report, dict)
        or not isinstance(section_report.get("sections"), list))
    if section_report is not None and (malformed_section_report or _status(section_report, "consistent") != "consistent") \
            and not generated_kinds.intersection(("section", "section_primitive", "section_tangency", "section_profile")):
        add("section", {"check": "section_inventory"}, "unknown" if malformed_section_report else _status(section_report, "consistent"), {}, {},
            "Malformed current section report rows" if malformed_section_report else _reason(section_report, "Current section report headline is unresolved without leaf details"), [], linked("section"))

    material_links = linked("material_preservation")
    if material_report is not None or material_links:
        status = _status(material_report, "consistent")
        if status != "consistent":
            row = material_report if isinstance(material_report, dict) else {}
            measurements = _select(row, _MATERIAL_KEYS)
            observations = [dict(measurements, status=status)] if measurements else []
            add("material", {"check": "material_preservation"}, status, {},
                _select(row, ("frame", "regions", "volume_tolerance_mm3")),
                _reason(row, "Current saved-bank material report is unavailable or unresolved"), observations, material_links)

    issues.sort(key=lambda issue: (issue["status"] != "contradicted", issue["kind"] == "requirement"))
    counts = {status: sum(issue["status"] == status for issue in issues) for status in ("contradicted", "unknown")}
    counts["by_kind"] = {kind: sum(issue["kind"] == kind for issue in issues) for kind in sorted({issue["kind"] for issue in issues})}
    total = len(issues)
    page = issues[offset:offset + limit]
    for issue in page:
        observations = issue.pop("_observations")
        observations.sort(key=lambda item: item.get("status") != "contradicted")
        issue["observations"] = observations[observations_offset:observations_offset + observations_limit]
        issue["observations_total"] = len(observations)
        issue["observations_offset"] = observations_offset
        issue["observations_omitted"] = len(observations) - len(issue["observations"])
        issue["observations_next_offset"] = observations_offset + len(issue["observations"]) \
            if observations_offset + len(issue["observations"]) < len(observations) else None
    return {"schema_version": 1, "issues": page, "total_issues": total, "returned_issues": len(page),
            "counts": counts, "offset": offset, "limit": limit,
            "next_offset": offset + len(page) if offset + len(page) < total else None,
            "bindings": bindings, "covers_current_readings_only": True, "limits": LIMITS}
