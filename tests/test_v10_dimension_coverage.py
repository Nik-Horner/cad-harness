"""Known-callout ownership controls without drawings, geometry, files or models."""
import copy
import hashlib
import json
import math
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from cadai.v10.dimension_coverage import (
    coverage, normalize_dimension_ids, normalize_readings, reading_id,
)


def reading(identity="wall", **changes):
    row = {"v": 2, "labels": "wall thickness"}
    if identity is not None:
        row["id"] = identity
    row.update(changes)
    return row


def source(**changes):
    row = {"sheet": 1, "view": "front section", "callout": "2 mm wall"}
    row.update(changes)
    return row


def requirement(identity="shell-wall", dimensions=None, status="checked", verification="consistent", **changes):
    row = {"id": identity, "dimension_ids": ["wall"] if dimensions is None else dimensions,
           "status": status, "verification": {"status": verification}}
    row.update(changes)
    return row


def test_anonymous_identity_has_independent_canonical_json_and_numeric_identity():
    expected = "reading:" + hashlib.sha256(b'{"labels":"wall","v":2.0}').hexdigest()
    assert reading_id({"labels": "wall", "v": 2}) == expected
    assert reading_id({"v": 2.0, "labels": "wall"}) == expected
    assert reading_id({"v": -0.0}) == reading_id({"v": 0})
    assert reading_id({"v": 2, "labels": "wall"}) != reading_id({"v": 2, "labels": "diameter"})


def test_normalization_keeps_absent_id_disposition_and_labels_and_independent_metadata():
    raw = [{"v": 2, "source": source(view="  front section  "),
            "metadata": {"note": ["independent", {"count": 2, "flag": True, "unset": None}]}}]
    before = copy.deepcopy(raw)
    canonical = normalize_readings(raw)
    assert canonical[0]["v"] == 2.0 and type(canonical[0]["v"]) is float
    assert "id" not in canonical[0] and "disposition" not in canonical[0] and "labels" not in canonical[0]
    assert canonical[0]["source"]["view"] == "front section"
    assert raw == before
    canonical[0]["metadata"]["note"][1]["count"] = 99
    canonical[0]["source"]["callout"] = "changed"
    assert raw == before


def test_equal_values_for_different_source_contexts_remain_distinct():
    rows = [reading(None, source=source()), reading(None, source=source(view="back section")),
            reading(None, labels="bore diameter")]
    canonical = normalize_readings(rows)
    assert len(canonical) == 3 and len({reading_id(row) for row in canonical}) == 3
    reordered = normalize_readings(list(reversed(rows)))
    assert {reading_id(row) for row in reordered} == {reading_id(row) for row in canonical}


def test_explicit_id_is_stripped_stable_and_not_derived_from_measurement_changes():
    canonical = normalize_readings([reading("  stable-wall  ", source=source())])[0]
    assert canonical["id"] == "stable-wall"
    assert reading_id(canonical) == "stable-wall"
    assert reading_id(reading("stable-wall", v=3, labels="corrected floor", source=source(view="side"))) == "stable-wall"


@pytest.mark.parametrize("rows", [
    [reading(), reading()], [reading("wall"), reading(" wall ", v=3)],
    [{"v": 2, "labels": "wall"}, {"labels": "wall", "v": 2.0}],
])
def test_duplicate_reading_identities_are_rejected(rows):
    with pytest.raises(ValueError, match="identity"):
        normalize_readings(rows)
    report = coverage(rows, [requirement()])
    assert report["status"] == "unknown" and "Invalid dimension readings" in report["issue"]


def test_explicit_id_aliasing_an_anonymous_derived_id_is_rejected():
    raw = reading(None)
    with pytest.raises(ValueError, match="identity"):
        normalize_readings([raw, reading(reading_id(raw), v=3)])


def test_dimension_bindings_sort_without_mutating_and_include_returned_anonymous_ids():
    identity = reading_id(reading(None))
    raw = ["z", " a ", identity]
    before = list(raw)
    assert normalize_dimension_ids(raw) == sorted(["z", "a", identity])
    assert raw == before and normalize_dimension_ids([]) == []


@pytest.mark.parametrize("value", [None, {}, "wall", True, [None], [True], [3], [""], ["  "],
                                   ["x" * 4097], ["wall", "wall"], ["wall", " wall "]])
def test_invalid_or_ambiguous_dimension_bindings_are_rejected(value):
    with pytest.raises(ValueError):
        normalize_dimension_ids(value)


def test_reading_and_binding_count_and_id_boundaries():
    rows = [reading(str(index)) for index in range(2048)]
    assert len(normalize_readings(rows)) == 2048
    assert len(normalize_dimension_ids([str(index) for index in range(2048)])) == 2048
    with pytest.raises(ValueError, match="2048"):
        normalize_readings(rows + [reading("extra")])
    with pytest.raises(ValueError, match="2048"):
        normalize_dimension_ids([str(index) for index in range(2049)])
    assert reading_id(reading("x" * 4096)) == "x" * 4096


@pytest.mark.parametrize("raw", [None, [], True, {}, {"v": True}, {"v": None}, {"v": "2"},
    {"v": math.inf}, {"v": -math.inf}, {"v": math.nan}, {"v": 10 ** 400},
    reading(None, id=None), reading(None, id=True), reading(""), reading("   "), reading("x" * 4097),
    reading(labels=None), reading(labels=True), reading(reason=[]),
    reading(metadata={1: "non-string key"}), reading(metadata={"nan": math.nan}),
    reading(metadata=(1, 2)), reading(metadata={1, 2}), reading(metadata=object()),
])
def test_malformed_reading_values_ids_and_metadata_raise_and_coverage_fails_closed(raw):
    with pytest.raises(ValueError):
        normalize_readings([raw])
    report = coverage([raw], [requirement()])
    assert report["status"] == "unknown" and report["readings"] == [] and report["counts"]["total"] == 0


def test_recursive_or_excessively_nested_metadata_is_rejected_without_recursion_error():
    cyclic = []
    cyclic.append(cyclic)
    for value in (cyclic,):
        with pytest.raises(ValueError, match="nested"):
            normalize_readings([reading(metadata=value)])
    nested = "leaf"
    for _ in range(66):
        nested = [nested]
    with pytest.raises(ValueError, match="nested"):
        normalize_readings([reading(metadata=nested)])


@pytest.mark.parametrize("value", [None, {}, [], source(sheet=True), source(sheet=0), source(sheet=-1),
    source(sheet=1.0), source(sheet="1"), source(sheet="undeclared"), source(view=""),
    source(view=None), source(callout=" "), source(callout=True),
])
def test_present_source_requires_typed_sheet_view_and_callout(value):
    with pytest.raises(ValueError, match="source"):
        normalize_readings([reading(source=value)])


def test_source_can_refer_to_edit_instruction_and_preserve_independent_extra_metadata():
    raw = reading(source=source(sheet="edit_instruction", metadata={"orientation": [0, 0, 1]}))
    canonical = normalize_readings([raw])[0]
    assert canonical["source"] == raw["source"] and canonical["source"] is not raw["source"]
    report = coverage([canonical], [requirement()])
    assert report["status"] == "consistent"
    assert report["readings"][0]["source"] == {"sheet": "edit_instruction", "view": "front section", "callout": "2 mm wall"}


def test_all_known_callouts_need_requirement_owners_even_if_other_geometric_reports_are_consistent():
    report = coverage([reading(), reading("counterbore", v=5, labels="second detail remains unbuilt")], [requirement()])
    assert report["status"] == "unknown" and report["unresolved"] == ["counterbore"]
    assert report["counts"] == {"total": 2, "consistent": 1, "unknown": 1, "geometric": 2, "annotation": 0, "unlinked": 1}
    assert report["readings"][0]["linked_requirements"] == ["shell-wall"]
    assert report["readings"][1]["linked_requirements"] == []
    assert report["readings"][1]["status"] == "unknown"


@pytest.mark.parametrize("status", ["pending", "built", "blocked", "stale", "unverified", "unknown", "verified", None, True])
def test_non_checked_owners_do_not_cover_a_reading_even_with_consistent_verification(status):
    report = coverage([reading()], [requirement(status=status)])
    assert report["status"] == "unknown" and report["unresolved"] == ["wall"]
    assert report["readings"][0]["linked_requirements"] == ["shell-wall"]


@pytest.mark.parametrize("verification", [None, [], "consistent", {}, {"status": "unknown"},
    {"status": "contradicted"}, {"status": "unbound"}, {"status": "sampled_consistent"}, {"status": True}])
def test_checked_declaration_requires_explicit_consistent_current_verification(verification):
    owner = requirement()
    owner["verification"] = verification
    report = coverage([reading()], [owner])
    assert report["status"] == "unknown" and report["readings"][0]["status"] == "unknown"


def test_every_linked_owner_must_be_current_and_consistent_not_just_one():
    owners = [requirement("verified"), requirement("unfinished", status="blocked")]
    report = coverage([reading()], owners)
    assert report["status"] == "unknown"
    assert report["readings"][0]["linked_requirements"] == ["unfinished", "verified"]
    assert "unfinished" in report["readings"][0]["reason"]
    owners[1]["status"] = "checked"
    assert coverage([reading()], owners)["status"] == "consistent"


def test_one_checked_requirement_can_own_multiple_independent_readings():
    rows = [reading(), reading("floor", labels="floor thickness"), reading("body", v=20, labels="overall body length")]
    report = coverage(rows, [requirement(dimensions=["wall", "floor", "body"])])
    assert report["status"] == "consistent" and report["unresolved"] == []
    assert all(row["linked_requirements"] == ["shell-wall"] for row in report["readings"])


def test_anonymous_reading_binds_through_its_returned_id_without_changing_storage():
    raw = reading(None)
    identity = reading_id(raw)
    report = coverage([raw], [requirement(dimensions=[identity])])
    assert report["status"] == "consistent" and report["readings"][0]["id"] == identity
    assert "id" not in raw and "disposition" not in raw


def test_prose_evidence_without_current_verification_does_not_prove_a_callout():
    owner = requirement(evidence="The dimensions are all complete and exact")
    owner.pop("verification")
    report = coverage([reading()], [owner])
    assert report["status"] == "unknown"
    assert "numeric" in report["limits"] and "semantic association" in report["limits"]


@pytest.mark.parametrize("owners", [None, {}, "requirements", [None], [{}], [requirement(id=None)],
    [requirement(id=True)], [requirement(id="")], [requirement(id="x" * 4097)],
    [requirement(), requirement()], [requirement(), requirement(" shell-wall ")],
    [requirement(dimension_ids=None)], [requirement(dimension_ids=["wall", " wall "])],
    [requirement(dimension_ids=["never-recorded"])],
])
def test_malformed_or_ambiguous_requirement_ownership_fails_closed(owners):
    report = coverage([reading()], owners)
    assert report["status"] == "unknown" and report["unresolved"] == ["wall"]
    assert report["readings"][0]["status"] == "unknown" and "Invalid dimension ownership" in report["issue"]


def test_missing_dimension_ids_binding_does_not_infer_ownership_from_equal_text_or_value():
    owner = requirement(requirement="2 mm wall", v=2, labels="wall thickness", checks=[{"kind": "feature", "id": "wall"}])
    owner.pop("dimension_ids")
    report = coverage([reading()], [owner])
    assert report["unresolved"] == ["wall"] and report["counts"]["unlinked"] == 1


def test_annotation_exemption_needs_explicit_disposition_source_and_reason():
    row = reading("scale-note", v=2, labels="drawing scale", disposition="annotation", source=source(callout="SCALE 2:1"),
                  reason="This number describes the drawing scale rather than the part geometry")
    report = coverage([row], [])
    assert report["status"] == "consistent" and report["counts"]["annotation"] == 1
    assert report["readings"][0]["linked_requirements"] == []
    assert report["readings"][0]["disposition"] == "annotation"
    assert "drawing scale" in report["readings"][0]["reason"]


@pytest.mark.parametrize("changes", [
    {"disposition": "annotation"}, {"disposition": "annotation", "source": source()},
    {"disposition": "annotation", "reason": "A non-geometric note"},
    {"disposition": "annotation", "source": source(), "reason": " "},
    {"disposition": "annotation", "source": source(), "reason": True},
    {"disposition": "ignored"}, {"disposition": "reference"}, {"disposition": "redundant"},
    {"disposition": None}, {"disposition": True}, {"disposition": []},
])
def test_generic_exclusions_or_incomplete_annotations_cannot_waive_known_callouts(changes):
    row = reading(**changes)
    with pytest.raises(ValueError):
        normalize_readings([row])
    assert coverage([row], [])["status"] == "unknown"


def test_source_and_reason_alone_do_not_implicitly_make_a_geometric_callout_an_annotation():
    row = reading(source=source(), reason="An explanation alone is not an annotation disposition")
    report = coverage([row], [])
    assert report["status"] == "unknown" and report["readings"][0]["disposition"] == "geometric"


def test_annotation_does_not_waive_an_unlinked_geometric_reading():
    row = reading("note", disposition="annotation", source=source(), reason="Drawing scale")
    report = coverage([row, reading()], [])
    assert report["status"] == "unknown" and report["unresolved"] == ["wall"]
    assert report["counts"]["consistent"] == 1 and report["counts"]["unknown"] == 1


def test_empty_inventory_is_consistent_only_for_valid_ownership_and_does_not_claim_drawing_coverage():
    report = coverage([], [])
    assert report["status"] == "consistent" and report["counts"]["total"] == 0
    assert "only already recorded readings" in report["limits"] and "complete drawing transcription" in report["limits"]
    assert coverage([], [requirement()])["status"] == "unknown"
    assert coverage([], None)["status"] == "unknown"


def test_coverage_is_json_safe_and_does_not_mutate_readings_requirements_or_nested_metadata():
    dimensions = [reading(source=source(metadata={"independent": [1, True, None]}), metadata={"context": ["a", "b"]})]
    owners = [requirement(dimension_ids=[" wall "], extra={"historical": ["unchanged"]})]
    before = copy.deepcopy((dimensions, owners))
    report = coverage(dimensions, owners)
    assert report["status"] == "consistent" and (dimensions, owners) == before
    json.dumps(report, allow_nan=False)
    report["readings"][0]["source"]["callout"] = "different"
    report["readings"][0]["linked_requirements"].append("extra")
    assert (dimensions, owners) == before
