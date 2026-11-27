"""Material differences against the declared input, independent of MCP vendors.

Regions and frame are caller interpretations. Boolean results are numerical
OCCT evidence, not a proof of edit intent, drawing conformity or surface identity.
"""
import hashlib
import json
import math

from cadai.v10.feature_inventory import validate_correction
from cadai.v10.material_measure import measure as _native_measure, envelope as _native_envelope


LIMITATION = ("Checks material differences outside caller-declared boxes in an unchanged input datum. "
              "Boxes do not prove edit intent. Changes inside them still need dimensional checks. "
              "Volume tolerance is numerical mm3, not a linear or drawing tolerance. "
              "Exact-surface integration estimates are retained and reduce the acceptance margin; "
              "they do not certify Boolean construction or STEP fidelity. "
              "Native Boolean linear tolerances can hide changes whose volume exceeds the volume tolerance. "
              "Zero-difference envelope agreement is not material-equality proof. "
              "Some OCP bindings do not expose Boolean error/warning reports; availability is recorded. "
              "Sub-tolerance and zero-volume surface/topology changes are not resolved.")


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError("expected a finite number")
    return float(value)


def _point(value):
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError("region bounds must have three coordinates")
    return [_number(component) for component in value]


def validate_regions(regions):
    if not isinstance(regions, list) or not 1 <= len(regions) <= 16:
        raise ValueError("declare between 1 and 16 intended edit regions")
    result, identities = [], set()
    for region in regions:
        if not isinstance(region, dict) or not isinstance(region.get("id"), str) or not region["id"].strip():
            raise ValueError("each region needs a nonempty id")
        identity = region["id"].strip()
        if identity in identities:
            raise ValueError("region ids must be distinct")
        identities.add(identity)
        low, high = _point(region.get("min")), _point(region.get("max"))
        if any(a >= b or not math.isfinite(b - a) for a, b in zip(low, high)):
            raise ValueError("each region must have positive extent on all axes")
        source = region.get("source")
        if not isinstance(source, dict) or any(not isinstance(source.get(k), str) or not source[k].strip()
                                               for k in ("view", "callout")):
            raise ValueError("each region needs source sheet/view/callout")
        sheet = source.get("sheet")
        if sheet != "edit_instruction" and (type(sheet) is not int or sheet < 1):
            raise ValueError("region source must be a declared sheet or edit_instruction")
        result.append({"id": identity, "min": low, "max": high,
                       "source": {"sheet": sheet, "view": source["view"].strip(),
                                  "callout": source["callout"].strip()}})
    return result


def normalize_policy(frame, regions, volume_tolerance=1e-6):
    if not isinstance(frame, str) or not frame.strip():
        raise ValueError("name the unchanged input datum frame")
    tolerance = _number(volume_tolerance)
    if tolerance <= 0:
        raise ValueError("volume_tolerance must be positive mm3")
    return {"schema_version": 1, "frame": frame.strip(),
            "regions": sorted(validate_regions(regions), key=lambda region: region["id"]),
            "volume_tolerance_mm3": tolerance}


def policy_hash(policy):
    return hashlib.sha256(json.dumps(policy, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def revise_policy(previous, incoming, correction=None):
    """An unsuccessful check is not permission to relax its recorded intent."""
    if previous is not None:
        if not isinstance(previous, dict) or previous.get("schema_version") != 1:
            raise ValueError("invalid persisted edit policy")
        previous = normalize_policy(previous.get("frame"), previous.get("regions"),
                                    previous.get("volume_tolerance_mm3"))
    correction = validate_correction(correction)
    changed = previous != incoming
    if previous is not None and changed and correction is None:
        raise ValueError("changing intended edit regions, frame or tolerance requires a drawing-sourced correction; fix the geometry for an unchanged instruction")
    return {"changed": changed, "before": previous, "after": incoming, "correction": correction}


def _measurement(shape, measure):
    if shape is None:
        raise ValueError("missing geometry or Boolean result")
    valid = shape.is_valid
    valid = valid() if callable(valid) else valid
    if valid is not True:
        raise ValueError("invalid geometry or Boolean result")
    result = measure(shape)
    if not isinstance(result, dict):
        raise ValueError("invalid material measurement")
    value = _number(result.get("volume_mm3"))
    if value < 0:
        raise ValueError("negative material volume")
    relative = _number(result.get("estimated_relative_error"))
    absolute = _number(result.get("estimated_absolute_error_mm3"))
    requested = _number(result.get("requested_relative_error"))
    if relative < 0 or absolute < 0 or requested <= 0:
        raise ValueError("invalid material integration error estimate")
    count = result.get("solid_count")
    if type(count) is not int or count < 0 or (count == 0) != (value == 0):
        raise ValueError("invalid measured material topology")
    if type(result.get("precision_achieved")) is not bool \
            or not isinstance(result.get("method"), str) or not result["method"].strip():
        raise ValueError("invalid material precision report")
    return dict(result, volume_mm3=value, estimated_relative_error=relative,
                estimated_absolute_error_mm3=absolute, requested_relative_error=requested)


def _cut(left, right, *, diagnostics=None):
    from build123d import Compound
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
    from OCP.TopTools import TopTools_ListOfShape

    arguments, tools = TopTools_ListOfShape(), TopTools_ListOfShape()
    arguments.Append(left.wrapped)
    tools.Append(right.wrapped)
    operation = BRepAlgoAPI_Cut()
    operation.SetArguments(arguments)
    operation.SetTools(tools)
    operation.SetNonDestructive(True)
    operation.Build()
    errors, warnings = getattr(operation, "HasErrors", None), getattr(operation, "HasWarnings", None)
    if diagnostics is not None:
        diagnostics.append({"error_report_available": callable(errors),
                            "warning_report_available": callable(warnings)})
    if not operation.IsDone() or (callable(errors) and errors()) or (callable(warnings) and warnings()):
        raise RuntimeError("OCCT cut did not complete cleanly")
    operation.Check()
    result = operation.Shape()
    if result.IsNull():
        raise RuntimeError("OCCT cut returned a null shape")
    return Compound.cast(result)


def _box(region):
    from build123d import Plane, Solid
    size = [b - a for a, b in zip(region["min"], region["max"])]
    return Solid.make_box(*size, plane=Plane(origin=tuple(region["min"])))


def _bounds(shape, volume):
    if volume == 0:
        return None
    try:
        box = shape.bounding_box()
        return {name: [_number(getattr(value, axis)) for axis in ("X", "Y", "Z")]
                for name, value in (("min", box.min), ("max", box.max))}
    except Exception:
        return None


def compare(baseline, candidate, regions, *, frame, volume_tolerance=1e-6,
            cut=None, box=None, measure=None, envelope=None):
    """Compare both directions of material difference, without mutating inputs."""
    policy = normalize_policy(frame, regions, volume_tolerance)
    regions, tolerance = policy["regions"], policy["volume_tolerance_mm3"]
    report = dict(policy, status="unknown", policy_sha256=policy_hash(policy), limits=LIMITATION)
    if cut is None:
        diagnostics = []
        report["boolean_diagnostics"] = diagnostics
        cut = lambda left, right: _cut(left, right, diagnostics=diagnostics)
    box = box or _box
    measure = measure or _native_measure
    envelope = envelope or _native_envelope
    measurements = report["volume_measurements"] = []

    def measured(shape, role):
        result = _measurement(shape, measure)
        measurements.append(dict(result, role=role))
        if result["precision_achieved"] is not True \
                or result["estimated_relative_error"] > result["requested_relative_error"]:
            raise ValueError(f"requested integration precision was not achieved for {role}")
        return result

    try:
        baseline_measure = measured(baseline, "baseline")
        candidate_measure = measured(candidate, "candidate")
        baseline_volume, candidate_volume = baseline_measure["volume_mm3"], candidate_measure["volume_mm3"]
        report.update(baseline_volume_mm3=baseline_volume, candidate_volume_mm3=candidate_volume)
        if baseline_measure["solid_count"] != 1 or candidate_measure["solid_count"] != 1:
            raise ValueError("baseline and candidate must each be one positive-volume solid")
        removed, added = cut(baseline, candidate), cut(candidate, baseline)
        removed_measure, added_measure = measured(removed, "removed"), measured(added, "added")
        removed_volume, added_volume = removed_measure["volume_mm3"], added_measure["volume_mm3"]
        changed = math.fsum((removed_volume, added_volume))
        report.update(removed_mm3=removed_volume, added_mm3=added_volume, changed_mm3=changed,
                      material_change_detected=changed > tolerance)
        removed_source_margin = math.fsum((removed_volume, -baseline_volume,
                                          removed_measure["estimated_absolute_error_mm3"],
                                          baseline_measure["estimated_absolute_error_mm3"]))
        added_source_margin = math.fsum((added_volume, -candidate_volume,
                                        added_measure["estimated_absolute_error_mm3"],
                                        candidate_measure["estimated_absolute_error_mm3"]))
        report.update(removed_source_excess_with_estimate_mm3=removed_source_margin,
                      added_source_excess_with_estimate_mm3=added_source_margin)
        if removed_source_margin > tolerance or added_source_margin > tolerance:
            raise ValueError("material differences exceed their source volumes")
        residual = math.fsum((candidate_volume, -baseline_volume, -added_volume, removed_volume))
        residual_error = math.fsum(result["estimated_absolute_error_mm3"] for result in
                                   (baseline_measure, candidate_measure, removed_measure, added_measure))
        report.update(reconciliation_residual_mm3=residual,
                      reconciliation_estimated_absolute_error_mm3=residual_error)
        if math.fsum((abs(residual), residual_error)) > tolerance:
            raise ValueError("material differences do not reconcile with input volumes")
        if removed_volume == 0 and added_volume == 0:
            original_envelope, candidate_envelope = envelope(baseline), envelope(candidate)
            original_coordinates = _point(original_envelope["min"]) + _point(original_envelope["max"])
            candidate_coordinates = _point(candidate_envelope["min"]) + _point(candidate_envelope["max"])
            deltas = [math.fsum((new, -old)) for old, new in zip(original_coordinates, candidate_coordinates)]
            report["zero_difference_envelopes"] = {"baseline": original_envelope,
                                                    "candidate": candidate_envelope,
                                                    "coordinate_deltas_mm": deltas}
            if any(delta != 0 for delta in deltas):
                raise ValueError("native differences are empty but input envelopes differ; preservation is unresolved")
        removed_outside, added_outside = removed, added
        removed_remaining_measure, added_remaining_measure = removed_measure, added_measure
        for region in regions:
            allowed = box(region)
            # Skip empty differences; a successful empty cut is not a null result.
            if removed_remaining_measure["volume_mm3"] > 0:
                removed_outside = cut(removed_outside, allowed)
                next_measure = measured(removed_outside, f"removed_outside_after:{region['id']}")
                increase = math.fsum((next_measure["volume_mm3"], -removed_remaining_measure["volume_mm3"],
                                      next_measure["estimated_absolute_error_mm3"],
                                      removed_remaining_measure["estimated_absolute_error_mm3"]))
                if increase > tolerance:
                    raise ValueError("clipping increased material-difference volume")
                removed_remaining_measure = next_measure
            if added_remaining_measure["volume_mm3"] > 0:
                added_outside = cut(added_outside, allowed)
                next_measure = measured(added_outside, f"added_outside_after:{region['id']}")
                increase = math.fsum((next_measure["volume_mm3"], -added_remaining_measure["volume_mm3"],
                                      next_measure["estimated_absolute_error_mm3"],
                                      added_remaining_measure["estimated_absolute_error_mm3"]))
                if increase > tolerance:
                    raise ValueError("clipping increased material-difference volume")
                added_remaining_measure = next_measure
        removed_remaining, added_remaining = removed_remaining_measure["volume_mm3"], added_remaining_measure["volume_mm3"]
        outside = math.fsum((removed_remaining, added_remaining))
        outside_error = math.fsum(result["estimated_absolute_error_mm3"] for result in
                                 (removed_remaining_measure, added_remaining_measure))
        report.update(removed_outside_mm3=removed_remaining, added_outside_mm3=added_remaining,
                      changed_outside_mm3=outside,
                      changed_outside_estimated_absolute_error_mm3=outside_error,
                      removed_outside_bounds_mm=_bounds(removed_outside, removed_remaining),
                      added_outside_bounds_mm=_bounds(added_outside, added_remaining))
        if math.fsum((outside, outside_error)) <= tolerance:
            report["status"] = "consistent"
        elif math.fsum((outside, -outside_error)) > tolerance:
            report["status"] = "contradicted"
        else:
            raise ValueError("outside material estimate straddles the volume tolerance")
    except Exception as exc:
        report.update(reason=f"{type(exc).__name__}: {exc}")
    return report
