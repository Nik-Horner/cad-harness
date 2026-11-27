"""Retain recorded expectations across partial updates and audit corrections."""
import copy

from cadai.v11.feature_witness import validate_ledger


def validate_correction(correction):
    if correction is None:
        return None
    if not isinstance(correction, dict) or not isinstance(correction.get("reason"), str) \
            or not correction["reason"].strip():
        raise ValueError("correction requires an explanation of the changed drawing reading")
    source = correction.get("source")
    if (not isinstance(source, dict)
            or not (source.get("sheet") == "edit_instruction"
                    or type(source.get("sheet")) is int and source["sheet"] >= 1)
            or any(not isinstance(source.get(key), str) or not source[key].strip()
                   for key in ("view", "callout"))):
        raise ValueError("correction requires source {sheet,view,callout}")
    return {"reason": correction["reason"], "source": {
        key: source[key] for key in ("sheet", "view", "callout")}}


def reconcile(previous, incoming, *, correction=None, retire=()):
    correction = validate_correction(correction)
    incoming = validate_ledger(incoming)
    if not isinstance(retire, (list, tuple)) or any(not isinstance(item, str) for item in retire):
        raise ValueError("retire must list feature:<id> or point:<id> targets")
    if len(set(retire)) != len(retire):
        raise ValueError("do not repeat a retirement target")
    if previous is None:
        if retire:
            raise ValueError("no previous expectation exists to retire")
        return incoming, {"changed": True, "added": [
            *("feature:" + f["id"] for f in incoming["features"]),
            *("point:" + p["id"] for p in incoming["protected_points"])],
            "updated": [], "retired": []}
    previous = validate_ledger(previous)
    known = {*("feature:" + f["id"] for f in previous["features"]),
             *("point:" + p["id"] for p in previous["protected_points"])}
    if any(target not in known for target in retire):
        raise ValueError("retirement must name a previously recorded expectation")
    if retire and correction is None:
        raise ValueError("retiring an expectation requires a drawing-sourced correction")
    updated, added = [], []
    if previous["frame"] != incoming["frame"]:
        updated.append("frame")
    result = {"schema_version": 1, "frame": incoming["frame"]}
    for key, prefix in (("features", "feature:"), ("protected_points", "point:")):
        merged = {item["id"]: copy.deepcopy(item) for item in previous[key]
                  if prefix + item["id"] not in retire}
        prior = {item["id"]: item for item in previous[key]}
        for item in incoming[key]:
            target = prefix + item["id"]
            if target in retire:
                raise ValueError("an expectation cannot be updated and retired in the same call")
            if item["id"] not in prior:
                added.append(target)
            elif item != prior[item["id"]]:
                updated.append(target)
            merged[item["id"]] = item
        result[key] = list(merged.values())
    if updated and correction is None:
        raise ValueError("changing recorded expectations requires a drawing-sourced correction: "
                         + ", ".join(updated))
    # A frame change must explicitly transform every retained entry; this also
    # applies all size/member-count limits to the full merged inventory.
    result = validate_ledger(result)
    return result, {"changed": result != previous, "added": added,
                    "updated": updated, "retired": list(retire)}
