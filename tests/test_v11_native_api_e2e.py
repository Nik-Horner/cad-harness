"""Scripted provider responses drive real CAD, verification and repair for free.

Only the SDK response source is simulated. Inputs are independently authored,
not benchmark fixtures. The driver, both adapters, MCP worker, native checks,
saved STEP gate and completion evidence remain real.
"""
import copy
import hashlib
import json
import math
import os
from pathlib import Path
from types import SimpleNamespace
import sys

import pytest
from PIL import Image, ImageDraw

pytest.importorskip("build123d")
from build123d import Solid, export_step, import_step

from cadai.v11.providers import AnthropicAdapter, OpenAIAdapter
from cadai.v11.runtime_evidence import verify_native_evidence
from cadai.v11.request_journal import reconstruct
from scripts import run_v11_api
from test_v10_complete_section_native import source_ledger


@pytest.mark.parametrize("provider,compact,late_checks", [
    ("anthropic", False, "batched"), ("anthropic", True, True),
    ("anthropic", "empty", "unlinked"), ("openai", False, "batched")])
@pytest.mark.parametrize("mode", ["gen", "edit"])
def test_actual_native_driver_repairs_and_finishes_without_repeating_a_draw(tmp_path, monkeypatch, provider, compact, mode, late_checks):
    model = "claude-opus-5-5" if provider == "anthropic" else "own-model"
    inputs = tmp_path / "inputs" / "authored"
    inputs.mkdir(parents=True)
    drawing = Image.new("RGB", (640, 480), "white")
    ink = ImageDraw.Draw(drawing)
    ink.rectangle((100, 100, 500, 340), outline=(128, 128, 128), width=2)
    ink.ellipse((260, 180, 340, 260), outline=(128, 128, 128), width=2)
    ink.text((150, 40), "20 x 12 x 10 mm body; through bore diameter 4 mm", fill="black")
    drawing.save(inputs / "input.png")
    instruction = "Add a 4 mm through bore at X10 Y6 in the 20 x 12 x 10 mm box. Preserve all other material."
    if mode == "edit":
        assert export_step(Solid.make_box(20, 12, 10), inputs / "input.step")
        description = {"task_type": "editing", "description": instruction,
                       "input_files": ["input.png", "input.step"]}
    else:
        description = {"task_type": "generation", "description": "Build the authored drawing",
                       "input_files": ["input.png"]}
    (inputs / "description.yaml").write_text(json.dumps(description))
    work = tmp_path / "run"
    output = work / "output.step"
    source = {"sheet": 1, "view": "authored plan and section", "callout": "20 x 12 x 10 body, bore diameter 4"}
    features = {"schema_version": 1, "frame": "own-body", "protected_points": [], "features": [{
        "id": "envelope", "datum": "own-body", "source": source, "kind": "envelope", "quantity": 1,
        "members": [{"id": "body", "min": [0, 0, 0], "max": [20, 12, 10], "tolerance_mm": .01}]}]}
    sections = source_ledger(cavity="circle")
    dimensions = [{"id": "size-" + axis, "v": value, "labels": "authored overall " + axis,
        "source": source, "measurement": {"unit": "mm", "tolerance": .01, "expression": {
            "kind": "feature", "id": "envelope", "member_id": "body", "metric": "extent", "axis": axis}}}
        for axis, value in zip("xyz", [20, 12, 10])]
    dimensions.append({"id": "bore-size", "v": 4, "labels": "authored bore diameter", "source": source,
        "measurement": {"unit": "mm", "tolerance": .01, "expression": {
            "kind": "section", "id": "body-profile", "primitive_id": "hole-circle", "metric": "diameter"}}})
    checks = [{"kind": "feature", "id": "envelope"}, {"kind": "section", "id": "body-profile"}]
    if late_checks == "unlinked":
        # The full section inventory still blocks completion even when its
        # missing bore is not referenced by the envelope requirement.
        dimensions.pop()
        checks.pop()
    if mode == "edit" and late_checks != "unlinked":
        checks.append({"kind": "material_preservation"})
    requirement = {"id": "authored-part", "source": source,
        "requirement": "Authored dimensions and through bore, with all other material preserved",
        "status": "pending", "checks": checks, "dimension_ids": [row["id"] for row in dimensions]}
    checked = dict(requirement, status="checked", evidence="Reconcile every source value with current saved native evidence")
    preserve = {"frame": "own-body", "regions": [{"id": "requested-bore", "min": [7.9, 3.9, -.1],
        "max": [12.1, 8.1, 10.1], "source": {"sheet": "edit_instruction", "view": "authored input datum",
                                            "callout": instruction}}]}
    sequence = [("see_drawing", {"sheet": 1})]
    plan = {"region": [80 / 640, 80 / 480, 520 / 640, 360 / 480],
            "part_box": [20 / 440, 20 / 280, 420 / 440, 260 / 280],
            "mm_wide": 20, "mm_tall": 12, "sheet": 1}
    if mode == "edit":
        sequence.append(("load_input", {}))
    if not late_checks:
        sequence.extend([("record_features", {"ledger": features}), ("record_sections", {"ledger": sections})])
    sequence.append(("record_dimensions", {"dims": dimensions}))
    sequence.append(("analyze", {"code": "source_algebra_before_construction = {'diameter': 2*2}"}))
    sequence.append(("execute", {"code": "raise AssertionError('source ownership is required before construction')"}))
    sequence.append(("record_requirements", {"entries": [requirement]}))
    checked_ids = [checked["id"]]
    sequence.extend([
        ("execute", {"code": "from build123d import Solid, Plane\n"
            + ("part = original.cut(Solid.make_cylinder(2, 12, Plane(origin=(10,6,-1)))).cut(Solid.make_box(1,1,1))"
               if mode == "edit" else "part = Solid.make_box(20,12,10)") + "\nshow(part)"}),
        ("project_diff", dict(plan, axis="top")),
        ("bank_candidate", {"filename": str(output)})])
    if late_checks == "batched":
        late_dimension = dict(dimensions[0], id="later-width")
        late_requirement = dict(requirement, id="authored-later-width", checks=[checks[0]],
                                dimension_ids=[late_dimension["id"]])
        checked_ids.append(late_requirement["id"])
        verification_plan = {"features": {"ledger": features}, "sections": {"ledger": sections},
                "dimensions": {"dims": [late_dimension], "correction": {
                    "reason": "Bind the newly recorded source width to its located envelope check", "source": source}},
                "requirements": {"entries": [late_requirement]}}
        if mode == "edit":
            verification_plan["edit_preservation"] = preserve
        sequence.extend([("record_dimensions", {"dims": [{k:v for k,v in late_dimension.items() if k!='measurement'}]}),
            ("execute", {"code": "raise AssertionError('post-bank construction must not dispatch')"}),
            ("see_drawing", {"sheet": 1}),
            ("analyze", {"code": "source_plan = " + repr(verification_plan)}),
            ("publish_verification", {"plan_variable": "source_plan"})])
    elif late_checks:
        sequence.extend([("record_features", {"ledger": features}), ("record_sections", {"ledger": sections})])
    if mode == "edit" and late_checks != "batched":
        sequence.append(("compare_edit_material", preserve))
    sequence.extend([("reconcile_requirements", {"ids": checked_ids}), ("completion_status", {}), (None, None),
        ("ink_probe", dict(plan, mode="rays", centre=[10, 6], n_rays=32, r_window=[1.5, 2.5])),
        ("execute", {"code": ("part = original" if mode == "edit" else "part = Solid.make_box(20,12,10)")
            + ".cut(Solid.make_cylinder(2,12,Plane(origin=(10,6,-1))))\nshow(part)"})])
    if late_checks == "batched":
        sequence.append(("execute", {"code": "raise AssertionError('bank repair before another mutation')"}))
    sequence.extend([
        ("project_diff", dict(plan, axis="top")),
        ("bank_candidate", {"filename": str(output)})])
    if mode == "edit":
        sequence.append(("compare_edit_material", preserve))
    sequence.extend([("analyze", {"code": "source_data = {'diameter': 2*2}\nprint(source_data)"}),
                     ("reconcile_requirements", {"ids": checked_ids}), ("completion_status", {}), (None, None)])
    requests, all_requests, early_bars = [], [], []

    class Response:
        def __init__(self, raw):
            self.raw = raw

        def model_dump(self, **kwargs):
            return copy.deepcopy(self.raw)

    def request(**kwargs):
        all_requests.append(copy.deepcopy(kwargs))
        if "compaction" in kwargs.get("extra_body", {}):
            raw = {"id": "compact-" + str(len(all_requests)), "model": model,
                "type": "message", "role": "assistant", "stop_reason": "compaction",
                "content": [{"type": "compaction", "content": "Authored candidate still needs native verification",
                             "signature": "signed-own-summary"}],
                "usage": {"iterations": [{"type": "compaction", "input_tokens": 0,
                                           "cache_read_input_tokens": 450000,
                                           "output_tokens": 2000}]}}
            if compact == "empty":
                raw.update(stop_reason="max_tokens", content=[])
            return Response(raw)
        number = len(requests)
        assert number < len(sequence), "The scripted repair must finish; no unbounded continuation"
        requests.append(copy.deepcopy(kwargs))
        name, args = sequence[number]
        if name is None:
            early_bars.append(json.loads((work / "verification-bar.json").read_text()))
        identity, call = "own-response-" + str(number), "own-call-" + str(number)
        if provider == "anthropic":
            content = [{"type": "tool_use", "id": call, "name": name, "input": args}] if name else [
                {"type": "text", "text": "Own scripted attempt to finish"}]
            raw = {"id": identity, "model": model, "type": "message", "role": "assistant",
                   "content": content, "stop_reason": "tool_use" if name else "end_turn",
                   "usage": {"input_tokens": 0, "cache_read_input_tokens": 450000 if compact else 1000,
                             "output_tokens": 100}}
        else:
            content = [{"type": "function_call", "call_id": call, "name": name,
                "arguments": json.dumps(args), "status": "completed"}] if name else [{"type": "message",
                "content": [{"type": "output_text", "text": "Own scripted attempt to finish"}]}]
            raw = {"id": identity, "model": "own-model", "object": "response", "status": "completed", "output": content,
                   "usage": {"input_tokens": 1, "output_tokens": 1}}
        return Response(raw)

    class Stream:
        def __init__(self, **kwargs):
            self.response = request(**kwargs)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get_final_message(self):
            return self.response

    count_tokens = lambda **kwargs: SimpleNamespace(input_tokens=1000)
    adapter = AnthropicAdapter(SimpleNamespace(messages=SimpleNamespace(stream=Stream, count_tokens=count_tokens),
        beta=SimpleNamespace(messages=SimpleNamespace(stream=Stream, count_tokens=count_tokens))), model, "max", 65536) \
        if provider == "anthropic" else OpenAIAdapter(SimpleNamespace(responses=SimpleNamespace(create=request)),
                                                       "own-model", "max", 65536)
    for key in list(os.environ):
        if key.startswith(("V7_", "HARNESS_", "V10_", "V11_")):
            monkeypatch.delenv(key)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "offline-anthropic-only")
    monkeypatch.setenv("OPENAI_API_KEY", "offline-openai-only")
    monkeypatch.setattr(run_v11_api, "BENCH", inputs.parent)
    monkeypatch.setattr(run_v11_api, "make_adapter", lambda *args: adapter)
    real_start = run_v11_api.StdioMCP.__init__

    def start_without_credentials(self, cmd, env, err_path, cwd):
        assert not {"ANTHROPIC_API_KEY", "OPENAI_API_KEY"} & set(env)
        assert os.environ["ANTHROPIC_API_KEY"] == "offline-anthropic-only"
        real_start(self, cmd, env, err_path, cwd)

    monkeypatch.setattr(run_v11_api.StdioMCP, "__init__", start_without_credentials)
    monkeypatch.setattr(sys, "argv", ["run_v11_api.py", "--fixture", "authored", "--out", str(work),
        "--provider", provider, "--model", model, "--effort", "max", "--max-turns", "120"]
        + (["--max-cost-usd", "18"] if provider == "anthropic" else []))
    run_v11_api.main()
    status = json.loads((work / "driver-status.json").read_text())
    assert status["complete"] and status["continuations"] > 0 and status["timeout_seconds"] == 0
    if provider == "anthropic":
        assert status["max_cost_usd"] == 18 and 0 < status["logged_estimated_cost_usd"] < 18
        assert status["unresolved_reserved_cost_usd"] == 0
        spend = [json.loads(line) for line in (work / "spend.jsonl").read_text().splitlines()]
        assert sum(row["status"] == "settled" for row in spend) == len(all_requests)
    assert early_bars and not early_bars[0]["passed"]
    assert json.loads((work / "verification-bar.json").read_text())["passed"]
    if len(early_bars) == 2:
        assert early_bars[1]["passed"]
    candidate = import_step(output)
    assert candidate.is_valid and len(candidate.solids()) == 1
    assert candidate.volume == pytest.approx(20 * 12 * 10 - 4 * math.pi * 10)
    expected = json.loads((work / "native-runtime-expected.json").read_text())
    verify_native_evidence(work, expected, hashlib.sha256(output.read_bytes()).hexdigest())
    assert len(requests) == len(sequence) - 1, "No paid acknowledgement after explicit verified completion"
    receipts = [json.loads(line) for line in (work / "provider-requests.jsonl").read_text().splitlines()]
    assert [reconstruct(work, receipt) for receipt in receipts] == all_requests
    from scripts.run_manifest_v11 import request_journal_evidence
    journal_evidence = request_journal_evidence(work, {"runner": "run_v11_api.py", "provider": provider,
        "model": model, "effort": "max", "max_output_tokens": 65536})
    assert journal_evidence["dispatches"] == len(all_requests) and journal_evidence["blobs"]
    from scripts.run_manifest_v11 import api_evidence
    assert api_evidence(work / "api.jsonl", provider)[0]
    if compact:
        assert len(all_requests) > len(requests)
        if compact == "empty":
            assert all(wire["messages"][0] == requests[0]["messages"][0] for wire in requests[1:])
            assert len(all_requests) == len(requests) + 1
        else:
            assert all(wire["messages"][0]["content"][0]["type"] == "compaction" for wire in requests[1:])
    rows = [json.loads(line) for line in (work / "tools.jsonl").read_text().splitlines()]
    assert all("state_before" in row and "state_after" in row and "delivery" in row for row in rows)
    if late_checks == "unlinked":
        events = [json.loads(line) for line in (work / "verification-workflow.jsonl").read_text().splitlines()]
        check_tool = "compare_edit_material" if mode == "edit" else "record_sections"
        failed_check = next(event for event in events if event["tool"] == check_tool)
        assert ("material_preservation" if mode == "edit" else "section:body-profile") in failed_check["after"]["contradicted"]
        repairs = [event for event in events if event["tool"] == "execute"]
        assert repairs[-1]["before"]["phase"] == "repair" and repairs[-1]["dispatched"]
        assert repairs[-1]["after"]["phase"] == "bank_repair"
    if late_checks == "batched":
        blocked = [row for row in rows if any(block.get("type") == "text" and '"workflow_blocked": true' in block.get("text", "")
                   for block in row["response"]["content"])]
        assert [row["name"] for row in blocked] == ["execute", "execute", "see_drawing", "execute"]
        assert all(row["state_before"]["geometry_revision"] == row["state_after"]["geometry_revision"] for row in blocked)
        events = [json.loads(line) for line in (work / "verification-workflow.jsonl").read_text().splitlines()]
        publication = next(event for event in events if event["tool"] == "publish_verification")
        assert publication["before"]["phase"] == "publish" and publication["after"]["phase"] == "repair"
        assert events[-1]["after"]["phase"] == "reconcile"
    elif late_checks:
        recorded = [row for row in rows if row["name"] in ("record_features", "record_sections")]
        assert len(recorded) == 2
        for row in recorded:
            response = json.loads(row["response"]["content"][0]["text"])
            proof = response["banked_verification"]
            assert len(proof["output_sha256"]) == 64
            scope = "all_features" if row["name"] == "record_features" else "all_sections"
            assert proof["scope"][scope] is True
            assert proof["status"] in ("consistent", "sampled_consistent", "contradicted")
    builds = [row for row in rows if row["name"] == "execute" and not row["response"].get("isError")]
    assert len(builds) == 2 and all("geometry_revision" in row["state_changed"] for row in builds)
    assert all(row["elapsed_s"] >= 0 for row in rows)
    responses = [json.loads(line) for line in (work / "api.jsonl").read_text().splitlines()
                 if "response" in json.loads(line)]
    assert len(responses) == len(all_requests) and all(row["request"] and row["elapsed_s"] >= 0 for row in responses)
