"""Drawing-declared feature witnesses against our own BRep.

This checks finite samples, not complete dimensional conformance. Coordinates
and the drawing transcription are caller assertions. CAD imports are lazy so
ledger validation and synthetic checks do not require a geometry runtime.
"""
import json
import math


MAX_PROBES = 512
DEFAULT_PROBES = 256
LIMITATION = "Sample checks only; not full dimensional proof."
_MAX_FEATURES = 64
_MAX_MEMBERS = 256
_MAX_EXPLICIT_POINTS = 512
_SUPPORTED_KINDS = {"plain_bore", "profiled_bore", "material_span", "envelope"}


def _text(value, name):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a nonempty string")
    if len(value) > 4096:
        raise ValueError(f"{name} is too long")
    return value.strip()


def _number(value, name, positive=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number")
    try:
        value = float(value)
    except (OverflowError, ValueError):
        raise ValueError(f"{name} must be a finite number") from None
    if not math.isfinite(value) or (positive and value <= 0):
        raise ValueError(f"{name} must be {'positive and ' if positive else ''}finite")
    return value


def _integer(value, name, maximum):
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= maximum:
        raise ValueError(f"{name} must be an integer from 1 to {maximum}")
    return value


def _object(value, name):
    if not isinstance(value, dict):
        raise ValueError(f"{name} must be an object")
    return value


def _list(value, name, maximum):
    if not isinstance(value, list) or len(value) > maximum:
        raise ValueError(f"{name} must be a list with at most {maximum} entries")
    return value


def _vector(value, name):
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError(f"{name} must contain three finite coordinates")
    return [_number(v, name) for v in value]


def _datum(value, frame, name):
    datum = _text(value, name)
    if datum != frame:
        raise ValueError(f"{name} must match ledger frame {frame!r}")
    return datum


def _source(value, name):
    source = _object(value, name)
    sheet = source.get("sheet")
    if sheet != "edit_instruction":
        sheet = _integer(sheet, f"{name}.sheet", 1000000)
    return {"sheet": sheet, "view": _text(source.get("view"), f"{name}.view"),
            "callout": _text(source.get("callout"), f"{name}.callout")}


def _witness(value, name):
    witness = _object(value, name)
    expected = witness.get("expected")
    if expected not in ("material", "void"):
        raise ValueError(f"{name}.expected must be material or void")
    result = {"point": _vector(witness.get("point"), f"{name}.point"),
              "expected": expected}
    if "id" in witness:
        result["id"] = _text(witness["id"], f"{name}.id")
    return result


def validate_ledger(data):
    """Return normalized JSON data, or reject an incomplete/ambiguous ledger.

    Each feature needs id, source (sheet/view/callout), datum, kind, quantity,
    and explicit members. Material spans declare located finite lines and all
    expected material intervals; envelopes declare overall native min/max bounds.
    These contracts cover their recorded lines/bounds, not full part fidelity.
    Plain bores declare entry, inward axis, diameter,
    opening, and depth or a collinear exit. Blind bores also declare positive
    floor_thickness. Profiled bores declare ordered cylindrical/conical segments,
    axial/radial tolerances and material-backed wall directions. Unsupported kinds remain valid records but cannot receive
    a sampled_consistent result. Witnesses are explicit material/void points.
    Optional radial_tolerance and perpendicular wall_directions declare where
    a straight bore's inner void and outer material can bracket its radius.
    Through-bore consistency also requires a material witness within the bore's
    axial span, outside its radius and no farther than twice that radius.
    """
    data = _object(data, "ledger")
    version = data.get("schema_version")
    if type(version) is not int or version != 1:
        raise ValueError("ledger.schema_version must be 1")
    frame = _text(data.get("frame"), "ledger.frame")
    features = _list(data.get("features"), "ledger.features", _MAX_FEATURES)
    protected = _list(data.get("protected_points", []), "ledger.protected_points",
                      _MAX_EXPLICIT_POINTS)
    result = {"schema_version": 1, "frame": frame, "features": [],
              "protected_points": []}
    feature_ids, member_count, explicit_count = set(), 0, len(protected)
    signatures = set()
    for i, raw_feature in enumerate(features):
        name = f"features[{i}]"
        raw_feature = _object(raw_feature, name)
        feature_id = _text(raw_feature.get("id"), f"{name}.id")
        if feature_id in feature_ids:
            raise ValueError(f"duplicate feature id {feature_id!r}")
        feature_ids.add(feature_id)
        members = _list(raw_feature.get("members"), f"{name}.members", _MAX_MEMBERS)
        quantity = _integer(raw_feature.get("quantity"), f"{name}.quantity", _MAX_MEMBERS)
        if len(members) != quantity:
            raise ValueError(f"{name}.quantity must match explicit distinct members")
        feature = {"id": feature_id, "source": _source(raw_feature.get("source"),
                                                       f"{name}.source"),
                   "datum": _datum(raw_feature.get("datum"), frame, f"{name}.datum"),
                   "kind": _text(raw_feature.get("kind"), f"{name}.kind"),
                   "quantity": quantity, "members": []}
        if feature["kind"] == "envelope" and quantity != 1:
            raise ValueError("An overall envelope has exactly one member")
        member_ids, entries = set(), []
        for j, raw_member in enumerate(members):
            member_name = f"{name}.members[{j}]"
            raw_member = _object(raw_member, member_name)
            member_id = _text(raw_member.get("id"), f"{member_name}.id")
            if member_id in member_ids:
                raise ValueError(f"duplicate member id {member_id!r} in {feature_id!r}")
            member_ids.add(member_id)
            if feature["kind"] in ("material_span", "envelope"):
                from cadai.v10.dimensional_reading import normalize_member
                member = normalize_member(feature["kind"], raw_member)
                signature = (feature["kind"], json.dumps(
                    {key: value for key, value in member.items() if key != "id"}, sort_keys=True))
                if signature in signatures:
                    raise ValueError(f"{member_name} repeats an identical member in another family")
                signatures.add(signature)
                feature["members"].append(member)
                continue
            entry = _vector(raw_member.get("entry"), f"{member_name}.entry")
            if any(math.dist(entry, previous) <= 1e-9 for previous in entries):
                raise ValueError(f"{member_name} repeats an entry center; it cannot count twice")
            entries.append(entry)
            axis = _vector(raw_member.get("axis"), f"{member_name}.axis")
            length = math.hypot(*axis)
            if not math.isfinite(length) or length <= 0:
                raise ValueError(f"{member_name}.axis must have a finite nonzero length")
            axis = [v / length for v in axis]
            profiled = feature["kind"] == "profiled_bore"
            if profiled and "diameter" in raw_member:
                raise ValueError(f"{member_name} must use profile diameters, not a separate diameter")
            if not profiled and ("profile" in raw_member or "axial_tolerance" in raw_member):
                raise ValueError(f"{member_name}.profile and axial_tolerance require kind profiled_bore")
            diameter = None if profiled else _number(raw_member.get("diameter"), f"{member_name}.diameter", True)
            radial_tolerance, wall_directions = None, []
            if profiled or "radial_tolerance" in raw_member or "wall_directions" in raw_member:
                radial_tolerance = _number(raw_member.get("radial_tolerance"),
                                           f"{member_name}.radial_tolerance", True)
                if not profiled and radial_tolerance >= diameter / 2:
                    raise ValueError(f"{member_name}.radial_tolerance must be smaller than the bore radius")
                directions = _list(raw_member.get("wall_directions"),
                                   f"{member_name}.wall_directions", 8)
                if not directions:
                    raise ValueError(f"{member_name}.wall_directions must declare at least one material-backed wall")
                for k, raw_direction in enumerate(directions):
                    direction = _vector(raw_direction, f"{member_name}.wall_directions[{k}]")
                    magnitude = math.hypot(*direction)
                    if not math.isfinite(magnitude) or magnitude <= 0:
                        raise ValueError(f"{member_name}.wall_directions must be nonzero finite vectors")
                    direction = [v / magnitude for v in direction]
                    if abs(sum(a * d for a, d in zip(axis, direction))) > 1e-7:
                        raise ValueError(f"{member_name}.wall_directions must be perpendicular to the bore axis")
                    if any(math.dist(direction, prior) <= 1e-9 for prior in wall_directions):
                        raise ValueError(f"{member_name}.wall_directions contains a repeated direction")
                    wall_directions.append(direction)
            opening = raw_member.get("opening")
            if opening not in ("through", "blind"):
                raise ValueError(f"{member_name}.opening must be through or blind")
            depth = None
            if "depth" in raw_member:
                depth = _number(raw_member["depth"], f"{member_name}.depth", True)
            exit_point = None
            if "exit" in raw_member:
                if opening != "through":
                    raise ValueError(f"{member_name}.exit is only supported for through bores")
                exit_point = _vector(raw_member["exit"], f"{member_name}.exit")
                delta = [b - a for a, b in zip(entry, exit_point)]
                if not all(math.isfinite(v) for v in delta):
                    raise ValueError(f"{member_name}.exit span must be finite")
                exit_depth = sum(a * d for a, d in zip(axis, delta))
                offset = math.hypot(*(d - a * exit_depth for a, d in zip(axis, delta)))
                if not math.isfinite(exit_depth) or exit_depth <= 0 \
                        or offset > 1e-7 * max(1, exit_depth):
                    raise ValueError(f"{member_name}.exit must lie along the inward axis")
                if depth is not None and abs(depth - exit_depth) > 1e-7 * max(1, depth):
                    raise ValueError(f"{member_name}.exit and depth disagree")
                depth = exit_depth
            if depth is None:
                raise ValueError(f"{member_name} requires depth or a known through exit")
            floor = None
            if opening == "blind":
                floor = _number(raw_member.get("floor_thickness"),
                                f"{member_name}.floor_thickness", True)
            elif "floor_thickness" in raw_member:
                raise ValueError(f"{member_name}.floor_thickness requires a blind opening")
            profile, axial_tolerance = None, None
            if profiled:
                from cadai.v10.bore_profile import normalize_profile
                profile = normalize_profile(raw_member.get("profile"), depth)
                diameters = [segment[key] for segment in profile for key in ("start_diameter", "end_diameter")]
                diameter = max(diameters)
                if radial_tolerance >= min(diameters) / 2:
                    raise ValueError(f"{member_name}.radial_tolerance must be smaller than every profile radius")
                axial_tolerance = _number(raw_member.get("axial_tolerance"), f"{member_name}.axial_tolerance", True)
                lengths = [segment["end_depth"] - segment["start_depth"] for segment in profile]
                if axial_tolerance >= min(lengths + ([floor] if floor is not None else [])) / 4:
                    raise ValueError(f"{member_name}.axial_tolerance must be smaller than a quarter of every segment and blind floor")
            span = max(abs(v) for v in entry) + depth + diameter + (floor or 0)
            if not math.isfinite(span):
                raise ValueError(f"{member_name} coordinate span must be finite")
            witnesses = [_witness(w, f"{member_name}.witnesses[{k}]") for k, w in enumerate(
                _list(raw_member.get("witnesses", []), f"{member_name}.witnesses",
                      _MAX_EXPLICIT_POINTS))]
            explicit_count += len(witnesses)
            member = {"id": member_id, "entry": entry, "axis": axis,
                      "opening": opening, "depth": depth,
                      "witnesses": witnesses}
            if profile is None:
                member["diameter"] = diameter
            else:
                member.update(profile=profile, axial_tolerance=axial_tolerance)
            if exit_point is not None:
                member["exit"] = exit_point
            if floor is not None:
                member["floor_thickness"] = floor
            if radial_tolerance is not None:
                member.update(radial_tolerance=radial_tolerance, wall_directions=wall_directions)
            profile_signature = tuple(tuple(segment[key] for key in
                ("start_depth", "end_depth", "start_diameter", "end_diameter")) for segment in profile) if profile else None
            signature = (tuple(entry), tuple(axis), diameter, opening, depth, floor, profile_signature)
            if signature in signatures:
                raise ValueError(f"{member_name} repeats an identical member in another family")
            signatures.add(signature)
            feature["members"].append(member)
        member_count += len(members)
        result["features"].append(feature)
    if member_count > _MAX_MEMBERS or explicit_count > _MAX_EXPLICIT_POINTS:
        raise ValueError("ledger exceeds the member or explicit-point limit")
    protected_ids = set()
    for i, raw_point in enumerate(protected):
        name = f"protected_points[{i}]"
        raw_point = _object(raw_point, name)
        point = _witness(raw_point, name)
        point_id = _text(raw_point.get("id"), f"{name}.id")
        if point_id in protected_ids:
            raise ValueError(f"duplicate protected point id {point_id!r}")
        protected_ids.add(point_id)
        point.update(id=point_id, datum=_datum(raw_point.get("datum"), frame,
                                             f"{name}.datum"))
        result["protected_points"].append(point)
    return result


def _prepare_classifier(shape, tolerance):
    """Validate once and prepare one OCCT classifier for exactly one solid."""
    try:
        from OCP.BRepClass3d import BRepClass3d_SolidClassifier
        from OCP import TopAbs
        from OCP.gp import gp_Pnt

        tolerance = _number(tolerance, "tolerance", True)
        valid = getattr(shape, "is_valid", False)
        if not (valid() if callable(valid) else valid):
            return lambda point: "unknown"
        solids = list(shape.solids())
        if len(solids) != 1:
            return lambda point: "unknown"
        classifier = BRepClass3d_SolidClassifier(solids[0].wrapped)

        def classify(point):
            point = _vector(point, "point")
            classifier.Perform(gp_Pnt(*point), tolerance)
            state = classifier.State()
            if state == TopAbs.TopAbs_IN:
                return "material"
            return ("boundary" if state == TopAbs.TopAbs_ON else
                    "void" if state == TopAbs.TopAbs_OUT else "unknown")

        return classify
    except MemoryError:
        raise
    except Exception:
        return lambda point: "unknown"


def classify_point(shape, point, tolerance=1e-6):
    """Return material, void, boundary, or unknown for one valid solid.

    Boundary is intentionally not material. Missing CAD, invalid geometry,
    multiple solids, and ordinary classifier errors stay unknown. Allocation
    failures propagate. Evaluation reuses a prepared classifier; this
    standalone helper prepares one for each call.
    """
    try:
        return _prepare_classifier(shape, tolerance)(point)
    except MemoryError:
        raise
    except Exception:
        return "unknown"


def report_covers_inventory(ledger, report):
    """Require exact identities and multiplicities before accepting a report."""
    def indexed(records):
        if not isinstance(records, list):
            return None
        result = {}
        for record in records:
            if not isinstance(record, dict) or not isinstance(record.get("id"), str):
                return None
            if record["id"] in result:
                return None
            result[record["id"]] = record
        return result

    if not isinstance(report, dict) or report.get("frame") != ledger["frame"]:
        return False
    expected = indexed(ledger["features"])
    observed = indexed(report.get("features"))
    if observed is None or observed.keys() != expected.keys():
        return False
    for identity, feature in expected.items():
        checked = observed[identity]
        members = indexed(checked.get("members"))
        if (checked.get("quantity") != feature["quantity"] or members is None
                or members.keys() != indexed(feature["members"]).keys()):
            return False
    protected = indexed(report.get("protected_points"))
    return protected is not None and protected.keys() == indexed(ledger["protected_points"]).keys()


def _status(values):
    values = list(values)
    if "contradicted" in values:
        return "contradicted"
    if not values or any(value != "sampled_consistent" for value in values):
        return "unknown"
    return "sampled_consistent"


def _basis(axis):
    seed = [0.0, 0.0, 0.0]
    seed[min(range(3), key=lambda i: abs(axis[i]))] = 1.0
    u = [axis[1] * seed[2] - axis[2] * seed[1],
         axis[2] * seed[0] - axis[0] * seed[2],
         axis[0] * seed[1] - axis[1] * seed[0]]
    length = math.hypot(*u)
    u = [v / length for v in u]
    v = [axis[1] * u[2] - axis[2] * u[1],
         axis[2] * u[0] - axis[0] * u[2],
         axis[0] * u[1] - axis[1] * u[0]]
    return u, v


def _member_probes(member, tolerance):
    radius, depth = member["diameter"] / 2, member["depth"]
    floor = member.get("floor_thickness")
    if radius <= 8 * tolerance or depth <= 8 * tolerance \
            or (floor is not None and floor <= 8 * tolerance):
        return [], "feature dimensions are too close to the classifier tolerance"
    radial_tolerance = member.get("radial_tolerance")
    if radial_tolerance is not None and radial_tolerance <= 4 * tolerance:
        return [], "radial tolerance is too close to the classifier tolerance"
    clearance = max(4 * tolerance, min(depth, radius) * 0.005)
    u, v = _basis(member["axis"])
    radial = [[0.0, 0.0, 0.0]]
    for direction in (u, v):
        for sign in (-1, 1):
            radial.append([sign * radius * 0.9 * x for x in direction])

    def point_at(station, offset):
        return [p + station * a + r for p, a, r in
                zip(member["entry"], member["axis"], offset)]

    probes = []
    for station in (clearance, depth / 2, depth - clearance):
        for offset in radial:
            probes.append(("bore_core", point_at(station, offset), "void"))
    if radial_tolerance is not None:
        for fraction in (0.25, 0.5, 0.75):
            for direction in member["wall_directions"]:
                for role, distance, expected in (
                        ("bore_wall_inner", radius - radial_tolerance, "void"),
                        ("bore_wall_outer", radius + radial_tolerance, "material")):
                    offset = [distance * d for d in direction]
                    probes.append((role, point_at(depth * fraction, offset), expected))
    for station in (-clearance,):
        probes.append(("opening_entry", point_at(station, radial[0]), "void"))
    if member["opening"] == "through":
        probes.append(("opening_exit", point_at(depth + clearance, radial[0]), "void"))
    else:
        for station in (depth + floor * 0.25, depth + floor * 0.5, depth + floor * 0.75):
            for offset in radial:
                probes.append(("blind_floor", point_at(station, offset), "material"))
    for witness in member["witnesses"]:
        probes.append(("declared_witness", witness["point"], witness["expected"]))
    return probes, None


def _local_material_support(member, tolerance):
    radius, depth = member["diameter"] / 2, member["depth"]
    if member.get("wall_directions") and member.get("radial_tolerance", 0) > 4 * tolerance:
        # These directions explicitly assert surrounding material; their outer
        # samples must still agree before this member can be consistent.
        return True
    for witness in member["witnesses"]:
        if witness["expected"] != "material":
            continue
        delta = [p - e for p, e in zip(witness["point"], member["entry"])]
        station = sum(d * a for d, a in zip(delta, member["axis"]))
        radial = math.hypot(*(d - station * a for d, a in zip(delta, member["axis"])))
        if 4 * tolerance < station < depth - 4 * tolerance \
                and radius + 4 * tolerance < radial <= 2 * radius:
            return True
    return False


def evaluate(shape, ledger, *, baseline=None, baseline_frame=None, classifier=None,
             probe_budget=DEFAULT_PROBES, tolerance=1e-6):
    """Evaluate a validated ledger using at most MAX_PROBES point queries.

    An injectable classifier takes (shape, point, tolerance) and returns one of
    material/void/boundary/unknown. Protected witnesses require a baseline and
    an explicitly matching baseline_frame. No shape is modified or constructed.
    """
    ledger = validate_ledger(ledger)
    probe_budget = _integer(probe_budget, "probe_budget", MAX_PROBES)
    tolerance = _number(tolerance, "tolerance", True)
    prepared = {}
    used, exhausted = 0, False

    def check(obj, role, point, expected, object_name="candidate"):
        nonlocal used, exhausted
        item = {"role": role, "object": object_name, "point": list(point),
                "expected": expected}
        if used >= probe_budget:
            exhausted = True
            item.update(observed="unknown", status="unknown", reason="global probe budget exhausted")
            return item
        used += 1
        try:
            if classifier is None:
                if object_name not in prepared:
                    prepared[object_name] = _prepare_classifier(obj, tolerance)
                observed = prepared[object_name](tuple(point))
            else:
                observed = classifier(obj, tuple(point), tolerance)
        except MemoryError:
            raise
        except Exception:
            observed = "unknown"
        if observed not in ("material", "void", "boundary", "unknown"):
            observed = "unknown"
        item["observed"] = observed
        if observed in ("boundary", "unknown"):
            item.update(status="unknown", reason="boundary or unresolved point classification")
        else:
            item["status"] = "sampled_consistent" if observed == expected else "contradicted"
        return item

    features = []
    for feature in ledger["features"]:
        result = {k: feature[k] for k in ("id", "source", "datum", "kind", "quantity")}
        result["members"] = []
        for member in feature["members"]:
            member_result = {"id": member["id"], "checks": []}
            if feature["kind"] not in _SUPPORTED_KINDS:
                member_result.update(status="unknown", reason="unsupported feature kind")
            elif feature["kind"] in ("material_span", "envelope"):
                if feature["kind"] == "material_span":
                    from cadai.v10.material_span import evaluate_member
                else:
                    from cadai.v10.envelope_witness import evaluate_member
                dimensional = evaluate_member(shape, member, tolerance=tolerance,
                                               query_budget=max(0, probe_budget - used))
                member_result.update(dimensional)
                used += dimensional["probes_used"]
                exhausted = exhausted or dimensional["budget_exhausted"]
            else:
                if feature["kind"] == "profiled_bore":
                    from cadai.v10.bore_profile import profile_probes
                    probes, reason = profile_probes(member, tolerance)
                else:
                    probes, reason = _member_probes(member, tolerance)
                if reason:
                    member_result.update(status="unknown", reason=reason)
                else:
                    member_result["checks"] = [check(shape, role, point, expected)
                                                for role, point, expected in probes]
                    member_result["status"] = _status(c["status"] for c in member_result["checks"])
                    if feature["kind"] == "plain_bore" and member["opening"] == "through" \
                            and not _local_material_support(member, tolerance) \
                            and member_result["status"] == "sampled_consistent":
                        member_result.update(status="unknown",
                                             reason="through bore requires a local positive material witness outside its wall")
            result["members"].append(member_result)
        result["status"] = _status(m["status"] for m in result["members"])
        if feature["kind"] not in _SUPPORTED_KINDS:
            result["reason"] = "unsupported feature kind"
        features.append(result)

    protected = []
    for point in ledger["protected_points"]:
        result = dict(point, checks=[])
        if baseline is None or baseline_frame != ledger["frame"]:
            result.update(status="unknown", reason="baseline and an explicitly matching frame are required")
        else:
            result["checks"] = [check(baseline, "protected_baseline", point["point"],
                                      point["expected"], "baseline"),
                                check(shape, "protected_current", point["point"], point["expected"])]
            result["status"] = _status(c["status"] for c in result["checks"])
        protected.append(result)
    members = [m for f in features for m in f["members"]]
    summary = {}
    for label, records in (("features", features), ("members", members), ("protected", protected)):
        summary[f"{label}_total"] = len(records)
        for status in ("sampled_consistent", "contradicted", "unknown"):
            summary[f"{label}_{status}"] = sum(r["status"] == status for r in records)
    return {"status": _status(r["status"] for r in features + protected),
            "frame": ledger["frame"], "limitation": LIMITATION,
            "frame_assumption": "Ledger and candidate coordinates share the caller-declared datum.",
            "probe_budget": probe_budget, "probes_used": used, "budget_exhausted": exhausted,
            "summary": summary, "features": features, "protected_points": protected}


def evaluate_inventory(shape, ledger, *, baseline=None, baseline_frame=None,
                       classifier=None, probe_budget=MAX_PROBES, tolerance=1e-6):
    """Check every independent member with a fresh bounded query budget.

    A large family must not exhaust the budget before later members are checked.
    The budget applies per member, and per protected-point batch, not globally.
    A single member that exceeds it still returns unknown. Geometry and baseline
    classifiers are prepared once and reused across these independent scopes.
    """
    ledger = validate_ledger(ledger)
    probe_budget = _integer(probe_budget, "probe_budget", MAX_PROBES)
    tolerance = _number(tolerance, "tolerance", True)
    prepared = {}

    def classify(obj, point, tol):
        if classifier is not None:
            return classifier(obj, point, tol)
        key = id(obj)
        if key not in prepared:
            prepared[key] = _prepare_classifier(obj, tol)
        return prepared[key](point)

    reports, features = [], []
    for feature in ledger["features"]:
        result = {key: feature[key] for key in ("id", "source", "datum", "kind", "quantity")}
        result["members"] = []
        for member in feature["members"]:
            scope = {**ledger, "features": [{**feature, "quantity": 1, "members": [member]}],
                     "protected_points": []}
            report = evaluate(shape, scope, baseline=baseline, baseline_frame=baseline_frame,
                              classifier=classify, probe_budget=probe_budget, tolerance=tolerance)
            reports.append(report)
            result["members"].append(report["features"][0]["members"][0])
        result["status"] = _status(member["status"] for member in result["members"])
        if feature["kind"] not in _SUPPORTED_KINDS:
            result["reason"] = "unsupported feature kind"
        features.append(result)
    protected = []
    batch_size = max(1, probe_budget // 2)
    for offset in range(0, len(ledger["protected_points"]), batch_size):
        scope = {**ledger, "features": [],
                 "protected_points": ledger["protected_points"][offset:offset + batch_size]}
        report = evaluate(shape, scope, baseline=baseline, baseline_frame=baseline_frame,
                          classifier=classify, probe_budget=probe_budget, tolerance=tolerance)
        reports.append(report)
        protected.extend(report["protected_points"])
    members = [member for feature in features for member in feature["members"]]
    summary = {}
    for label, records in (("features", features), ("members", members), ("protected", protected)):
        summary[f"{label}_total"] = len(records)
        for status in ("sampled_consistent", "contradicted", "unknown"):
            summary[f"{label}_{status}"] = sum(record["status"] == status for record in records)
    return {"status": _status(record["status"] for record in features + protected),
            "frame": ledger["frame"], "limitation": LIMITATION,
            "frame_assumption": "Ledger and candidate coordinates share the caller-declared datum.",
            "probe_budget": probe_budget, "probe_budget_scope": "per member / protected-point batch",
            "batches": len(reports), "probes_used": sum(report["probes_used"] for report in reports),
            "budget_exhausted": any(report["budget_exhausted"] for report in reports),
            "summary": summary, "features": features, "protected_points": protected}
