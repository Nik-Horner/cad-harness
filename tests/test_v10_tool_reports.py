"""Exact historical evidence paging, independent of geometry or bench inputs."""
import copy
import hashlib
import json
import pytest
from cadai.v10.tool_reports import compact, read


def response(data):
    return {"content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False)}]}


def report():
    return {"status": "unknown", "summary": {"consistent": 98, "unknown": 1, "contradicted": 1},
            "unresolved": ["member99", "member98"], "sections": [
                {"id": "member" + str(i), "status": "contradicted" if i == 99 else "unknown" if i == 98 else "consistent",
                 "reason": "Source expectation differs" if i >= 98 else "Within source tolerance",
                 "source": {"sheet": 1, "view": "own section", "callout": "R2"},
                 "observed_curves": [{"radius": i + .1234567890123456, "text": "é" * 500} for j in range(8)]}
                for i in range(100)], "a/b~c": {"exact": [1.2345678901234567, "é漢字"]}}


def test_compact_statuses_and_failure_preview_retain_exact_historical_evidence(tmp_path):
    original = report()
    full = response(original)
    before = copy.deepcopy(full)
    result = compact(tmp_path, "verify_sections", full)
    assert full == before
    view = json.loads(result["content"][0]["text"])
    assert len(result["content"][0]["text"]) < len(full["content"][0]["text"]) / 10
    assert view["status"] == original["status"] and view["summary"] == original["summary"]
    assert view["unresolved"] == original["unresolved"]
    assert view["sections"]["preview"][0]["index"] == 99
    assert view["sections"]["preview"][1]["index"] == 98
    receipt = view["full_report"]
    text, offset = "", 0
    while True:
        page = read(tmp_path, {**receipt, "offset": offset, "limit": 397})
        text += page["json_text"]
        if page["next_offset"] is None:
            break
        offset = page["next_offset"]
    assert json.loads(text) == original
    page = read(tmp_path, {**receipt, "pointer": "/a~1b~0c/exact"})
    assert json.loads(page["json_text"]) == original["a/b~c"]["exact"]
    assert "Historical" in page["scope"]


@pytest.mark.parametrize("key,value", [("evidence_id", "../secret"), ("sha256", "0" * 64),
    ("pointer", "/sections/-1"), ("pointer", "/a~2"), ("offset", -1), ("limit", 16001)])
def test_invalid_or_changed_receipts_are_refused(tmp_path, key, value):
    receipt = json.loads(compact(tmp_path, "verify_sections", response(report()))["content"][0]["text"])["full_report"]
    with pytest.raises(ValueError):
        read(tmp_path, {**receipt, key: value})


def test_nonreport_images_errors_and_small_replies_stay_verbatim(tmp_path):
    image = {"content": [{"type": "image", "data": "abc", "mimeType": "image/png"}]}
    for name, value in [("render_view", image), ("verify_sections", image),
                        ("execute", response(report())), ("verify_sections", response({"status": "unknown"})),
                        ("verify_sections", dict(response(report()), isError=True))]:
        assert compact(tmp_path, name, value) is value


def test_evidence_storage_failure_returns_full_reply(tmp_path):
    (tmp_path / "tool-report-evidence").write_text("obstructed")
    original = response(report())
    assert compact(tmp_path, "verify_sections", original) is original


def test_owned_validation_message_is_complete_without_repeating_internal_stack(tmp_path):
    message = "ValueError: section 'own' primitive 'arc'\nresidual_mm=0.1, expected=[1, 2]"
    full = {"content": [{"type": "text", "text": message + "\nTraceback (most recent call last):\n  internal frame"}], "isError": True}
    original = copy.deepcopy(full)
    view = compact(tmp_path, "record_sections", full)
    assert view["isError"] is True
    assert view["content"][0]["text"].startswith(message)
    assert "internal frame" not in view["content"][0]["text"]
    assert full == original
    assert compact(tmp_path, "execute", full) is full


def test_medium_reports_lose_only_serialization_whitespace(tmp_path):
    data = {"status": "unknown", "observations": [
        {"id": "own" + str(i), "value": .1234567890123456, "reason": "é漢字 source reading"}
        for i in range(30)]}
    original = {"content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False, indent=3)}]}
    before = copy.deepcopy(original)
    view = compact(tmp_path, "verify_banked_features", original)
    assert json.loads(view["content"][0]["text"]) == data
    assert len(view["content"][0]["text"]) < len(original["content"][0]["text"])
    assert "full_report" not in json.loads(view["content"][0]["text"])
    assert not (tmp_path / "tool-report-evidence").exists()
    assert original == before


def test_large_current_diagnostics_keep_failure_identity_and_exact_paged_observations(tmp_path):
    data = {"status": "unknown", "total_issues": 40, "issues": [
        {"kind": "section", "status": "contradicted" if i == 39 else "unknown",
         "reason": "Own mismatch", "identifiers": {"section_id": "own" + str(i)},
         "observations": [{"actual": .1234567890123456, "detail": "x" * 500}] * 8}
        for i in range(40)]}
    view = json.loads(compact(tmp_path, "verification_issues", response(data))["content"][0]["text"])
    assert view["total_issues"] == 40 and view["status"] == "unknown"
    first = view["issues"]["preview"][0]
    assert first["index"] == 39 and first["value"]["identifiers"] == {"section_id": "own39"}
    page = read(tmp_path, {**view["full_report"], "pointer": "/issues/39/observations", "limit": 16000})
    assert json.loads(page["json_text"]) == data["issues"][39]["observations"]
