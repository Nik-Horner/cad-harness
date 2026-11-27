"""Resolve structured requirement bindings against current saved-bank checks.

The harness must validate report provenance, output identity, reading coverage
and freshness before calling this module. These references never turn evidence
prose or a successful construction operation into geometric verification.
"""

LIMITS = ("Checks only the referenced recorded expectations in reports already validated "
          "by the harness for the current banked STEP. Feature witnesses are finite samples; "
          "sections cover only their recorded planes and details. Material preservation "
          "checks changes outside declared edit regions, not intended changes inside them. "
          "References and drawing interpretation do not prove full drawing coverage.")
MAX_CHECKS = 64
_KINDS = frozenset({"feature", "section", "protected_point", "material_preservation"})


def normalize_checks(value):
    """Return deterministic bindings or reject incomplete and ambiguous references."""
    if not isinstance(value, list) or len(value) > MAX_CHECKS:
        raise ValueError("checks must be a list with at most 64 references")
    result, seen = [], set()
    for reference in value:
        if not isinstance(reference, dict):
            raise ValueError("each requirement check must be an object")
        kind = reference.get("kind")
        if not isinstance(kind, str) or kind not in _KINDS:
            raise ValueError("unsupported requirement check kind")
        keys = {"kind"} if kind == "material_preservation" else {"kind", "id"}
        if set(reference) != keys:
            raise ValueError("requirement check keys must match its kind")
        identity = None
        if "id" in keys:
            identity = reference["id"]
            if not isinstance(identity, str) or not identity.strip() or len(identity) > 4096:
                raise ValueError("requirement check id must be a nonempty string")
            identity = identity.strip()
        if (kind, identity) in seen:
            raise ValueError("do not repeat a requirement check reference")
        seen.add((kind, identity))
        result.append({"kind": kind, **({"id": identity} if identity is not None else {})})
    return sorted(result, key=lambda reference: (reference["kind"], reference.get("id", "")))


def _indexed(rows, name, *, nonempty=False):
    if not isinstance(rows, list) or nonempty and not rows:
        raise ValueError(f"{name} must be {'a nonempty' if nonempty else 'an explicit'} list")
    indexed = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError(f"{name} contains a malformed row")
        identity = row.get("id")
        if not isinstance(identity, str) or not identity.strip() or identity != identity.strip():
            raise ValueError(f"{name} contains a malformed id")
        if identity in indexed:
            raise ValueError(f"{name} contains duplicate ids")
        indexed[identity] = row
    return indexed


def _status(value, consistent):
    if not isinstance(value, str) or value not in (consistent, "unknown", "contradicted"):
        raise ValueError("check report has a missing or unsupported status")
    return "consistent" if value == consistent else value


def _combine(statuses):
    if "contradicted" in statuses:
        return "contradicted"
    if not statuses or any(status != "consistent" for status in statuses):
        return "unknown"
    return "consistent"


def _row(report, key, identity):
    if not isinstance(report, dict):
        raise ValueError("the required saved-bank report is missing or malformed")
    rows = _indexed(report.get(key), key, nonempty=True)
    if identity not in rows:
        raise ValueError("the referenced id is missing from the saved-bank report")
    return rows[identity]


def _feature(report, identity):
    row = _row(report, "features", identity)
    members = _indexed(row.get("members"), "feature members", nonempty=True)
    if "quantity" in row and (type(row["quantity"]) is not int
                              or row["quantity"] != len(members)):
        raise ValueError("feature quantity does not match its distinct members")
    return _combine([_status(row.get("status"), "sampled_consistent"),
                     *(_status(member.get("status"), "sampled_consistent")
                       for member in members.values())])


def _section(report, identity):
    row = _row(report, "sections", identity)
    primitives = _indexed(row.get("primitives"), "section primitives", nonempty=True)
    tangencies = _indexed(row.get("tangencies"), "section tangencies")
    statuses = [_status(row.get("status"), "consistent"),
                *(_status(item.get("status"), "consistent")
                  for item in (*primitives.values(), *tangencies.values()))]
    if row.get("section_status") != "resolved":
        return "unknown"
    return _combine(statuses)


def status_for_checks(checks, feature_report=None, section_report=None, material_report=None):
    """Report every bound check; missing, malformed or uncertain evidence stays unresolved."""
    try:
        references = normalize_checks(checks)
    except ValueError as exc:
        return {"status": "unknown", "checks": [], "reason": str(exc), "limits": LIMITS}
    if not references:
        return {"status": "unbound", "checks": [], "limits": LIMITS}
    results = []
    for reference in references:
        try:
            kind = reference["kind"]
            if kind == "feature":
                status = _feature(feature_report, reference["id"])
            elif kind == "section":
                status = _section(section_report, reference["id"])
            elif kind == "protected_point":
                point = _row(feature_report, "protected_points", reference["id"])
                status = _status(point.get("status"), "sampled_consistent")
            else:
                if not isinstance(material_report, dict):
                    raise ValueError("the required saved-bank material report is missing or malformed")
                status = _status(material_report.get("status"), "consistent")
            result = dict(reference, status=status)
            if status != "consistent":
                result["reason"] = "The referenced saved-bank check is " + status
        except ValueError as exc:
            result = dict(reference, status="unknown", reason=str(exc))
        results.append(result)
    return {"status": _combine([result["status"] for result in results]),
            "checks": results, "limits": LIMITS}
