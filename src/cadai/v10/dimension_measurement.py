"""Bounded numeric bindings from independent readings to typed check facts.

The caller validates report provenance and freshness. This module neither reads
CAD nor interprets drawings, and never evaluates arbitrary paths or code.
"""
import math

from cadai.v10.requirement_checks import normalize_checks


MAX_NODES = 64
MAX_DEPTH = 12
METRICS = frozenset({"extent", "minimum", "maximum", "position", "interval_length",
                     "gap_length", "interval_start", "interval_end", "radius",
                     "diameter", "length", "sweep", "vector", "coordinate", "member_count"})
LIMITS = ("Compares the recorded numeric value with the independently declared expectation "
          "and typed quantities in caller-validated current reports. Nominal source agreement "
          "uses only arithmetic resolution; geometric tolerance applies to observations. Association, drawing "
          "interpretation and report freshness remain caller obligations. Finite witnesses "
          "and declared section planes do not prove full three-dimensional fidelity. "
          "Resolution combines supplied numerical indicators and arithmetic margins; "
          "it is not a certified bound on native CAD error.")
_UNITS = frozenset({"mm", "deg", "count", "dimensionless"})
_REF_KEYS = frozenset({"kind", "id", "metric", "member_id", "primitive_id", "axis", "index", "point"})


def _identity(value, name):
    if not isinstance(value, str) or not value.strip() or len(value) > 4096:
        raise ValueError(name + " requires a nonempty bounded string")
    return value.strip()


def _number(value, name):
    if type(value) not in (int, float):
        raise ValueError(name + " requires a finite number")
    try:
        result = float(value)
    except OverflowError:
        raise ValueError(name + " requires a finite number") from None
    if not math.isfinite(result):
        raise ValueError(name + " requires a finite number")
    return 0.0 if result == 0 else result


def _expression(raw, depth, nodes):
    if depth > MAX_DEPTH:
        raise ValueError("Measurement expression exceeds its depth budget")
    nodes[0] += 1
    if nodes[0] > MAX_NODES:
        raise ValueError("Measurement expression exceeds its node budget")
    if not isinstance(raw, dict):
        raise ValueError("Measurement expression must be a typed object")
    if "op" in raw:
        if set(raw) != {"op", "args"} or raw["op"] not in ("add", "subtract", "distance", "norm", "angle"):
            raise ValueError("Measurement operator requires only a supported op and args")
        args = raw["args"]
        count = 1 if raw["op"] == "norm" else 2
        if not isinstance(args, list) or len(args) != count:
            raise ValueError("Measurement operator has the wrong argument count")
        return {"op": raw["op"], "args": [_expression(arg, depth + 1, nodes) for arg in args]}
    if not {"kind", "id", "metric"} <= set(raw) or not set(raw) <= _REF_KEYS:
        raise ValueError("Measurement reference keys must match the typed contract")
    if raw["kind"] not in ("feature", "section") or not isinstance(raw["metric"], str) or raw["metric"] not in METRICS:
        raise ValueError("Measurement reference kind or metric is unsupported")
    result = {"kind": raw["kind"], "id": _identity(raw["id"], "Measurement reference id"),
              "metric": raw["metric"]}
    for key in ("member_id", "primitive_id"):
        if key in raw:
            result[key] = _identity(raw[key], "Measurement " + key)
    if "member_id" in raw and raw["kind"] != "feature" or "primitive_id" in raw and raw["kind"] != "section":
        raise ValueError("Member and primitive selectors must match the reference kind")
    if "axis" in raw:
        if raw["axis"] not in ("x", "y", "z"):
            raise ValueError("Measurement axis must be x, y or z")
        result["axis"] = raw["axis"]
    if "index" in raw:
        if type(raw["index"]) is not int or not 0 <= raw["index"] < 256:
            raise ValueError("Measurement index requires a bounded nonnegative integer")
        result["index"] = raw["index"]
    if "point" in raw:
        if raw["point"] not in ("start", "end", "center", "min", "max"):
            raise ValueError("Measurement point selector is unsupported")
        result["point"] = raw["point"]
    return result


def normalize_measurement(raw):
    """Return an independent canonical binding, refusing unbounded expressions."""
    if not isinstance(raw, dict) or set(raw) != {"unit", "tolerance", "expression"}:
        raise ValueError("Measurement requires only unit, tolerance and expression")
    unit = raw["unit"]
    if unit not in ("mm", "deg", "count"):
        raise ValueError("Measurement unit must be mm, deg or count")
    tolerance = _number(raw["tolerance"], "Measurement tolerance")
    if unit == "count" and tolerance != 0 or unit != "count" and not 0 < tolerance <= 1:
        raise ValueError("Measurement tolerance must be positive and at most 1; count requires zero")
    return {"unit": unit, "tolerance": tolerance,
            "expression": _expression(raw["expression"], 1, [0])}


def _guard(value):
    values = value if isinstance(value, list) else [value]
    return 32 * math.hypot(*(math.ulp(item) for item in values))


def _value(raw, unit):
    if raw is None:
        return None
    if isinstance(raw, (list, tuple)):
        if len(raw) != 3 or unit not in ("mm", "dimensionless"):
            raise ValueError("Typed vector quantities require three mm or dimensionless components")
        return [_number(value, "Quantity vector") for value in raw]
    if unit == "count":
        if type(raw) is int:
            _number(raw, "Quantity count")
            return raw
        value = _number(raw, "Quantity count")
        if not value.is_integer():
            raise ValueError("Count quantities require exact integers")
        return int(value)
    return _number(raw, "Quantity scalar")


def _same_shape(first, second):
    return isinstance(first, list) == isinstance(second, list)


def _arithmetic(op, values, errors):
    if any(value is None for value in values):
        return None, None
    first = values[0]
    if op in ("add", "subtract"):
        second = values[1]
        if not _same_shape(first, second):
            raise ValueError("Addition and subtraction require compatible quantity shapes")
        sign = 1 if op == "add" else -1
        if isinstance(first, list):
            value = [math.fsum((a, sign * b)) for a, b in zip(first, second)]
        elif type(first) is int and type(second) is int:
            value = first + sign * second
        else:
            value = math.fsum((first, sign * second))
        return value, math.fsum(errors) + (0 if type(value) is int else _guard(value))
    if not isinstance(first, list) or op != "norm" and not isinstance(values[1], list):
        raise ValueError("Distance, norm and angle require three-component vectors")
    if op == "norm":
        value = math.hypot(*first)
        return value, errors[0] + _guard(value)
    if op == "distance":
        delta = [math.fsum((a, -b)) for a, b in zip(first, values[1])]
        value = math.hypot(*delta)
        return value, math.fsum(errors) + _guard(delta) + _guard(value)
    lengths = [math.hypot(*vector) for vector in values]
    if any(not math.isfinite(length) or length <= 4 * error or length == 0
           for length, error in zip(lengths, errors)):
        raise ValueError("Angle directions are zero or under-resolved")
    normalized = [[coordinate / length for coordinate in vector]
                  for vector, length in zip(values, lengths)]
    a, b = normalized
    cross = [math.fsum((a[1] * b[2], -a[2] * b[1])),
             math.fsum((a[2] * b[0], -a[0] * b[2])),
             math.fsum((a[0] * b[1], -a[1] * b[0]))]
    dot = math.fsum(x * y for x, y in zip(a, b))
    value = math.degrees(math.atan2(math.hypot(*cross), dot))
    error = math.degrees(math.fsum(math.asin(error / length)
                                   for error, length in zip(errors, lengths))) + _guard(value)
    return value, error


def _operate(op, quantities):
    units = [quantity["unit"] for quantity in quantities]
    frames = [quantity["frame"] for quantity in quantities]
    shapes = [quantity["shape"] for quantity in quantities]
    if op in ("add", "subtract"):
        if len(set(units)) != 1 or len(set(shapes)) != 1:
            raise ValueError("Addition and subtraction require the same units and compatible shapes")
        unit, shape = units[0], shapes[0]
    elif op == "angle":
        if any(unit not in ("mm", "dimensionless") for unit in units) or any(shape != "vector" for shape in shapes):
            raise ValueError("Angle requires mm or dimensionless vectors")
        unit, shape = "deg", "scalar"
    else:
        if any(unit != "mm" for unit in units) or any(shape != "vector" for shape in shapes):
            raise ValueError("Distance and norm require mm vectors")
        unit, shape = "mm", "scalar"
    if len(quantities) == 2 and shapes[0] == "vector" and (frames[0] is None or frames[0] != frames[1]):
        raise ValueError("Vector quantities require the same explicit coordinate frame")
    result = {"unit": unit, "shape": shape, "frame": frames[0], "reasons": []}
    for channel in ("expected", "observed"):
        try:
            value, error = _arithmetic(op, [quantity[channel] for quantity in quantities],
                                       [quantity[channel + "_resolution"] for quantity in quantities])
            if value is not None:
                value = _value(value, unit)
                error = _number(error, "Expression arithmetic resolution")
            result[channel], result[channel + "_resolution"] = value, error
        except (ValueError, OverflowError) as exc:
            result[channel], result[channel + "_resolution"] = None, None
            result["reasons"].append(channel + ": " + str(exc))
    result["reasons"] += [reason for quantity in quantities for reason in quantity["reasons"]]
    return result


def _compare(value, source, resolution, tolerance, count):
    if value is None:
        return "unknown", None
    error = abs(value - source)
    if count:
        return ("consistent" if value == source else "contradicted"), error
    uncertainty = resolution + _guard(source)
    if not math.isfinite(error) or not math.isfinite(uncertainty):
        return "unknown", None
    return ("consistent" if error + uncertainty < tolerance else
            "contradicted" if error - uncertainty > tolerance else "unknown"), error


def _compare_expected(value, source, resolution, tolerance, count):
    """Source readings must agree numerically, independently of CAD tolerance."""
    if value is None:
        return "unknown", None
    if count:
        return _compare(value, source, resolution, tolerance, True)
    error = abs(value - source)
    uncertainty = resolution + _guard(source)
    if not math.isfinite(error) or not math.isfinite(uncertainty):
        return "unknown", None
    if error > uncertainty:
        return "contradicted", error
    if uncertainty >= tolerance or error == uncertainty:
        return "unknown", error
    return "consistent", error


def _resolve_quantity(reference, *, _snapshot=None, **facts):
    if _snapshot is not None:
        return _snapshot(reference)
    from cadai.v10.dimension_quantities import resolve_quantity
    return resolve_quantity(reference, **facts)


def evaluate_measurement(binding, source_value, *, allowed_checks, feature_ledger=None,
                         section_ledger=None, feature_report=None, section_report=None,
                         _quantity_snapshot=None):
    """Compare both source arithmetic and observed facts, without inventing values."""
    result = {"status": "unknown", "checks": [], "limits": LIMITS}
    try:
        binding = normalize_measurement(binding)
        result.update(unit=binding["unit"], tolerance=binding["tolerance"])
        source_value = _value(source_value, binding["unit"])
        if source_value is None or isinstance(source_value, list):
            raise ValueError("Source reading must be one finite scalar")
        result["source_value"] = source_value
        allowed = {(row["kind"], row.get("id")) for row in normalize_checks(allowed_checks)}

        def walk(expression):
            if "op" in expression:
                return _operate(expression["op"], [walk(arg) for arg in expression["args"]])
            check = {"kind": expression["kind"], "id": expression["id"]}
            if (check["kind"], check["id"]) not in allowed:
                raise ValueError("Every measurement leaf must belong to an explicit allowed check")
            raw = _resolve_quantity(expression, feature_ledger=feature_ledger, section_ledger=section_ledger,
                                    feature_report=feature_report, section_report=section_report,
                                    **({"_snapshot": _quantity_snapshot} if _quantity_snapshot is not None else {}))
            if not isinstance(raw, dict) or raw.get("unit") not in _UNITS or raw.get("check") != check:
                raise ValueError("Typed quantity is malformed or belongs to another check")
            unit = raw["unit"]
            expected, observed = (_value(raw.get(channel), unit) for channel in ("expected", "observed"))
            available = expected if expected is not None else observed
            if available is None:
                raise ValueError(raw.get("reason", "Typed quantity has no resolved values"))
            shape = "vector" if isinstance(available, list) else "scalar"
            if expected is not None and observed is not None and not _same_shape(expected, observed):
                raise ValueError("Expected and observed quantities have different shapes")
            native = _number(raw.get("resolution"), "Native quantity resolution") if observed is not None else None
            if native is not None and (native < 0 or unit == "count" and native != 0):
                raise ValueError("Native resolution must be nonnegative; counts require zero")
            source_resolution = _number(raw.get("expected_resolution"), "Source quantity resolution") if expected is not None else None
            if source_resolution is not None and (source_resolution < 0 or unit == "count" and source_resolution != 0):
                raise ValueError("Source resolution must be nonnegative; counts require zero")
            expected_resolution = None if expected is None else 0 if unit == "count" else _number(
                math.fsum((source_resolution, _guard(expected))), "Propagated source resolution")
            observed_resolution = None if observed is None else 0 if unit == "count" else _number(
                math.fsum((native, _guard(observed))), "Propagated native resolution")
            frame = _identity(raw.get("frame"), "Quantity frame")
            scope = _identity(raw.get("scope"), "Quantity scope")
            row = {**expression, "unit": unit, "check": check, "scope": scope,
                   "status": "resolved" if expected is not None and observed is not None else "unknown"}
            for channel, value in (("expected", expected), ("observed", observed)):
                if value is not None:
                    row[channel + "_value"] = value
            if native is not None:
                row["native_resolution"] = native
            if source_resolution is not None:
                row["expected_resolution"] = source_resolution
            result["checks"].append(row)
            return {"unit": unit, "shape": shape, "frame": frame,
                    "expected": expected, "observed": observed,
                    "expected_resolution": expected_resolution, "observed_resolution": observed_resolution,
                    "reasons": [raw.get("reason", "Observed typed quantity is unavailable")]
                    if observed is None else []}

        quantity = walk(binding["expression"])
        if quantity["unit"] != binding["unit"] or quantity["shape"] != "scalar":
            raise ValueError("Measurement expression must produce one scalar of its declared unit")
        statuses = []
        for channel in ("expected", "observed"):
            value, resolution = quantity[channel], quantity[channel + "_resolution"]
            compare = _compare_expected if channel == "expected" else _compare
            status, error = compare(value, source_value, resolution, binding["tolerance"], binding["unit"] == "count")
            result[channel + "_status"] = status
            statuses.append(status)
            if value is not None:
                result[channel + "_value"] = value
                result["native_resolution" if channel == "observed" else "expected_resolution"] = resolution
            if error is not None:
                result[channel + "_error"] = error
        result["status"] = "contradicted" if "contradicted" in statuses else "consistent" \
            if all(status == "consistent" for status in statuses) else "unknown"
        if result["status"] != "consistent":
            result["reason"] = "The source expectation or observed quantity differs" if result["status"] == "contradicted" \
                else "; ".join(quantity["reasons"]) or "Numeric precision does not resolve the declared tolerance"
    except (ValueError, TypeError, KeyError, OverflowError, ImportError) as exc:
        result["reason"] = str(exc)
    return result
