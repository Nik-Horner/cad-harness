"""Map already recorded callouts to current, independently checked obligations.

This module performs no drawing interpretation, geometry, file access or task
approval. Its callers validate source identities and geometric report freshness.
"""
import hashlib
import json
import math

MAX_READINGS = 2048
MAX_ID_LENGTH = 4096
LIMITS = ("Maps only already recorded readings to caller-declared requirement owners. "
          "Every geometric reading needs checked owners with consistent current verification. "
          "This mapping does not establish numerical agreement, correct semantic association, "
          "complete drawing transcription or full source interpretation. Sourced annotations "
          "are explicit caller assertions about non-geometric data, not geometric checks.")


def _identity(value, name):
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_ID_LENGTH:
        raise ValueError(name + " must be a nonempty string with at most 4096 characters")
    return value.strip()


def _json_value(value, depth=0):
    if depth > 64:
        raise ValueError("Reading metadata is too deeply nested")
    if value is None or type(value) in (bool, str, int):
        return value
    if type(value) is float:
        if not math.isfinite(value):
            raise ValueError("Reading metadata must contain finite JSON numbers")
        return value
    if isinstance(value, list):
        return [_json_value(item, depth + 1) for item in value]
    if isinstance(value, dict):
        if any(not isinstance(key, str) for key in value):
            raise ValueError("Reading metadata keys must be strings")
        return {key: _json_value(item, depth + 1) for key, item in value.items()}
    raise ValueError("Reading metadata must contain only JSON-safe values")


def _normalize_row(raw):
    if not isinstance(raw, dict):
        raise ValueError("Each dimension reading must be an object")
    row = _json_value(raw)
    value = row.get("v")
    if type(value) not in (int, float):
        raise ValueError("Dimension v must be a finite numeric reading")
    try:
        value = float(value)
    except OverflowError:
        raise ValueError("Dimension v must be a finite numeric reading") from None
    if not math.isfinite(value):
        raise ValueError("Dimension v must be a finite numeric reading")
    row["v"] = 0.0 if value == 0 else value
    if "id" in row:
        row["id"] = _identity(row["id"], "Reading id")
    if "labels" in row and not isinstance(row["labels"], str):
        raise ValueError("Dimension labels must be a string when supplied")
    if "reason" in row and not isinstance(row["reason"], str):
        raise ValueError("Dimension reason must be a string when supplied")
    if "source" in row:
        source = row["source"]
        if (not isinstance(source, dict)
                or not (type(source.get("sheet")) is int and source["sheet"] > 0
                        or source.get("sheet") == "edit_instruction")
                or any(not isinstance(source.get(key), str) or not source[key].strip()
                       for key in ("view", "callout"))):
            raise ValueError("Dimension source needs a positive sheet or edit_instruction, view and callout")
        source["view"], source["callout"] = source["view"].strip(), source["callout"].strip()
    disposition = row.get("disposition", "geometric")
    if disposition not in ("geometric", "annotation"):
        raise ValueError("Dimension disposition must be geometric or annotation")
    if disposition == "annotation" and ("source" not in row or not row.get("reason", "").strip()):
        raise ValueError("Annotation readings need their source and a nonempty reason")
    if "measurement" in row:
        from cadai.v11.dimension_measurement import normalize_measurement
        row["measurement"] = normalize_measurement(row["measurement"])
    try:
        json.dumps(row, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (ValueError, TypeError, OverflowError, RecursionError):
        raise ValueError("Reading metadata must serialize as finite JSON") from None
    return row


def _row_id(row):
    if "id" in row:
        return row["id"]
    encoded = json.dumps(row, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return "reading:" + hashlib.sha256(encoded).hexdigest()


def reading_id(row):
    """Return an explicit identity or derive one without inserting it into data."""
    return _row_id(_normalize_row(row))


def normalize_readings(rows):
    """Preserve independent metadata and absent ids; reject ambiguous inventories."""
    if not isinstance(rows, list) or len(rows) > MAX_READINGS:
        raise ValueError("Dimension readings must be a list with at most 2048 rows")
    result, seen = [], set()
    for raw in rows:
        row = _normalize_row(raw)
        identity = _row_id(row)
        if identity in seen:
            raise ValueError("Do not repeat a dimension reading identity")
        seen.add(identity)
        result.append(row)
    return result


def normalize_dimension_ids(value):
    """Return sorted distinct references to explicit or returned reading ids."""
    if not isinstance(value, list) or len(value) > MAX_READINGS:
        raise ValueError("dimension_ids must be a list with at most 2048 ids")
    identities = [_identity(identity, "Dimension id") for identity in value]
    if len(identities) != len(set(identities)):
        raise ValueError("Do not repeat a dimension binding identity")
    return sorted(identities)


def _report(readings, issue=None):
    unresolved = [row["id"] for row in readings if row["status"] != "consistent"]
    result = {"schema_version": 1, "status": "unknown" if issue or unresolved else "consistent",
              "readings": readings, "unresolved": unresolved,
              "counts": {"total": len(readings), "consistent": len(readings) - len(unresolved),
                         "unknown": len(unresolved),
                         "geometric": sum(row["disposition"] == "geometric" for row in readings),
                         "annotation": sum(row["disposition"] == "annotation" for row in readings),
                         "unlinked": sum(row["disposition"] == "geometric" and not row["linked_requirements"]
                                         for row in readings)}, "limits": LIMITS}
    if issue:
        result["issue"] = issue
    return result


def coverage(dimensions, current_requirements):
    """Map every known reading to evaluated current requirements, failing closed.

    A checked label alone is insufficient: all owners must have current
    verification.status='consistent'. The caller supplies evaluated entries,
    never raw persisted checked declarations or unvalidated geometric reports.
    """
    try:
        dimensions = normalize_readings(dimensions)
    except ValueError as exc:
        return _report([], "Invalid dimension readings: " + str(exc))
    readings = [{"id": _row_id(row), "v": row["v"], "labels": row.get("labels", ""),
                 **({"source": {key: row["source"][key] for key in ("sheet", "view", "callout")}}
                    if "source" in row else {}),
                 "disposition": row.get("disposition", "geometric"),
                 "linked_requirements": [], "status": "unknown", "reason": "No current requirement owns this reading"}
                for row in dimensions]
    known = {row["id"] for row in readings}
    owners = {identity: [] for identity in known}
    try:
        if not isinstance(current_requirements, list):
            raise ValueError("Current evaluated requirements must be a list")
        identities = set()
        for requirement in current_requirements:
            if not isinstance(requirement, dict):
                raise ValueError("Each current requirement must be an object")
            identity = _identity(requirement.get("id"), "Requirement id")
            if identity in identities:
                raise ValueError("Current requirement ids must be distinct")
            identities.add(identity)
            bindings = normalize_dimension_ids(requirement.get("dimension_ids", []))
            if any(target not in known for target in bindings):
                raise ValueError("Requirement dimension_ids refer to an unrecorded reading")
            for target in bindings:
                owners[target].append((identity, requirement))
    except ValueError as exc:
        reason = "Invalid dimension ownership: " + str(exc)
        for row in readings:
            row["reason"] = reason
        return _report(readings, reason)
    for source, row in zip(dimensions, readings):
        linked = sorted(owners[row["id"]], key=lambda owner: owner[0])
        row["linked_requirements"] = [identity for identity, _ in linked]
        if row["disposition"] == "annotation":
            row.update(status="consistent", reason="Sourced non-geometric annotation: " + source["reason"].strip())
            continue
        if not linked:
            continue
        unresolved = [identity for identity, requirement in linked
                      if requirement.get("status") != "checked"
                      or not isinstance(requirement.get("verification"), dict)
                      or requirement["verification"].get("status") != "consistent"]
        if unresolved:
            row["reason"] = "Linked requirement owners lack consistent current checks: " + ", ".join(unresolved)
        else:
            row.update(status="consistent", reason="Every linked requirement owner has consistent current verification")
    return _report(readings)


def verified_coverage(dimensions, current_requirements, *, feature_ledger=None,
                      section_ledger=None, feature_report=None, section_report=None):
    """Require numeric agreement in addition to current requirement ownership.

    Reports and source ledgers must already be validated by the caller. Unknown
    owners withhold observations, rather than exposing an old positive check.
    """
    from cadai.v11.dimension_measurement import evaluate_measurement, LIMITS as MEASUREMENT_LIMITS
    from cadai.v11.dimension_quantities import _QuantitySnapshot
    report = coverage(dimensions, current_requirements)
    report["limits"] = MEASUREMENT_LIMITS
    if report.get("issue"):
        return report
    sources = {reading_id(row): row for row in normalize_readings(dimensions)}
    owners = {entry["id"]: entry for entry in current_requirements}
    quantities = _QuantitySnapshot(feature_ledger=feature_ledger, section_ledger=section_ledger,
                                   feature_report=feature_report, section_report=section_report)
    for row in report["readings"]:
        if row["disposition"] == "annotation":
            continue
        source = sources[row["id"]]
        if "measurement" in source:
            row["measurement"] = source["measurement"]
        if row["status"] != "consistent":
            row["quantity_verification"] = {"status": "unknown", "source_value": row["v"],
                                            "checks": [], "reason": row["reason"], "limits": MEASUREMENT_LIMITS}
            continue
        if "measurement" not in source:
            row.update(status="unknown", reason="Recorded geometric reading needs an explicit typed measurement binding")
            row["quantity_verification"] = {"status": "unknown", "source_value": row["v"],
                                            "checks": [], "reason": row["reason"], "limits": MEASUREMENT_LIMITS}
            continue
        checks = {}
        try:
            from cadai.v11.requirement_checks import normalize_checks
            for identity in row["linked_requirements"]:
                for check in normalize_checks(owners[identity].get("checks", [])):
                    checks[json.dumps(check, sort_keys=True)] = check
            quantity = evaluate_measurement(source["measurement"], row["v"],
                allowed_checks=list(checks.values()), feature_ledger=feature_ledger,
                section_ledger=section_ledger, feature_report=feature_report, section_report=section_report,
                _quantity_snapshot=quantities)
        except ValueError as exc:
            quantity = {"status": "unknown", "source_value": row["v"], "checks": [],
                        "reason": str(exc), "limits": MEASUREMENT_LIMITS}
        row["quantity_verification"] = quantity
        row.update(status=quantity["status"], reason=quantity.get("reason") or
                   "The recorded value agrees with its source expectation and current native measurement")
    unresolved = [row["id"] for row in report["readings"] if row["status"] != "consistent"]
    report.update(status="unknown" if unresolved else "consistent", unresolved=unresolved)
    report["counts"].update(consistent=len(report["readings"]) - len(unresolved),
        unknown=sum(row["status"] == "unknown" for row in report["readings"]),
        contradicted=sum(row["status"] == "contradicted" for row in report["readings"]))
    return report
