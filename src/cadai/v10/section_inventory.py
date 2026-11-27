"""Retain sourced section expectations and audit corrected readings."""
import copy

from cadai.v10.feature_inventory import validate_correction
from cadai.v10.section_witness import validate_ledger


def reconcile(previous, incoming, *, correction=None, retire=()):
    incoming = validate_ledger(incoming)
    correction = validate_correction(correction)
    if not isinstance(retire, (list, tuple)) or any(
            not isinstance(identity, str) or not identity.strip() for identity in retire):
        raise ValueError("retire must list previously recorded section ids")
    if len(set(retire)) != len(retire):
        raise ValueError("do not repeat a section retirement")
    if previous is None:
        if retire:
            raise ValueError("no previous section exists to retire")
        if not incoming["sections"]:
            raise ValueError("record at least one sourced section expectation")
        return incoming, {"changed": True, "added": [s["id"] for s in incoming["sections"]],
                          "updated": [], "retired": []}
    previous = validate_ledger(previous)
    prior = {section["id"]: section for section in previous["sections"]}
    if any(identity not in prior for identity in retire):
        raise ValueError("retirement must name a previously recorded section")
    if retire and correction is None:
        raise ValueError("retiring a section requires a drawing-sourced correction")
    added, updated = [], []
    if previous["frame"] != incoming["frame"]:
        updated.append("frame")
        retained = set(prior) - set(retire)
        if not retained.issubset(section["id"] for section in incoming["sections"]):
            raise ValueError("a frame correction must explicitly update every retained section")
    merged = {identity: copy.deepcopy(section) for identity, section in prior.items()
              if identity not in retire}
    for section in incoming["sections"]:
        identity = section["id"]
        if identity in retire:
            raise ValueError("a section cannot be updated and retired in the same call")
        if identity not in prior:
            added.append(identity)
        elif section != prior[identity]:
            updated.append(identity)
        merged[identity] = section
    if updated and correction is None:
        raise ValueError("changing section expectations requires a drawing-sourced correction: "
                         + ", ".join(updated))
    result = validate_ledger({"schema_version": 1, "frame": incoming["frame"],
                              "sections": list(merged.values())})
    return result, {"changed": result != previous, "added": added,
                    "updated": updated, "retired": list(retire)}
