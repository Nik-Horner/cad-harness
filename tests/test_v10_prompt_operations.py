"""Actual prompt assembly keeps v10 operations aligned with verification.

Extract only each driver's prompt loader and constant toolloop text. These
controls dispatch no driver, provider, CAD call or benchmark fixture.
"""
import ast
from pathlib import Path
import re
from types import SimpleNamespace

import pytest


ROOT = Path(__file__).resolve().parents[1]
DRIVERS = ("run_v10.py", "run_v10_api.py")
MODES = ("ours", "his", "merged")
KINDS = ("gen", "edit")
OBSOLETE = (
    "Soft budget of about 15 minutes",
    "120 s execution timeout",
    "destroys all session state",
    "by timeout",
    'import_cad_file("input.step"',
    'import_step("input.step"',
    "This verdict is AUTHORITATIVE",
    "unchanged_elsewhere=true is your proof",
    "clean baseline remains the final scored result",
    "leave the banked baseline as the final result",
    "while budget remains",
    "while budget permits",
    "while time remains",
    "while time permits",
    "(in the working directory)",
)


def toolloop_constants():
    module = ast.parse((ROOT / "scripts" / "toolloop_v10.py").read_text(encoding="utf-8"))
    return {target.id: ast.literal_eval(node.value)
            for node in module.body if isinstance(node, ast.Assign)
            for target in node.targets if isinstance(target, ast.Name)
            and target.id in ("SYSTEM", "EDITING")}


def assemble(driver, mode, kind):
    tree = ast.parse((ROOT / "scripts" / driver).read_text(encoding="utf-8"))
    loaders = [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)
               and node.name == "load_prompt"]
    assert len(loaders) == 1, "Exercise the actual driver prompt loader"
    namespace = {"ROOT": ROOT, "a": SimpleNamespace(prompt=mode), **toolloop_constants()}
    module = ast.Module(body=loaders, type_ignores=[])
    exec(compile(module, str(ROOT / "scripts" / driver), "exec"), namespace)
    return namespace["load_prompt"](kind)


def operations():
    return (ROOT / "prompts" / "v10" / "OPERATIONS.md").read_text(encoding="utf-8")


def registered_tools():
    # Inspect registrations without importing the harness or starting its worker.
    harness = ast.parse((ROOT / "scripts" / "harness_v10.py").read_text(encoding="utf-8"))
    ours = [node.value for node in harness.body if isinstance(node, ast.Assign)
            and any(isinstance(target, ast.Name) and target.id == "OURS"
                    for target in node.targets)]
    assert len(ours) == 1 and isinstance(ours[0], ast.Dict)
    names = {key.value for key in ours[0].keys if isinstance(key, ast.Constant)}
    server = ast.parse((ROOT / "vendor_v10" / "build123d_mcp" / "server.py")
                       .read_text(encoding="utf-8"))
    for node in server.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for decorator in node.decorator_list:
            if (isinstance(decorator, ast.Call)
                    and isinstance(decorator.func, ast.Attribute)
                    and isinstance(decorator.func.value, ast.Name)
                    and decorator.func.value.id == "mcp"
                    and decorator.func.attr == "tool"):
                names.add(node.name)
    return names


@pytest.mark.parametrize("driver", DRIVERS)
@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("kind", KINDS)
def test_assembled_prompt_has_no_obsolete_operation_or_finish_instruction(driver, mode, kind):
    prompt = assemble(driver, mode, kind)
    for instruction in OBSOLETE:
        assert instruction not in prompt
    assert not re.search(r"(?:soft|time|wall.clock)\s+budget", prompt, flags=re.I)


@pytest.mark.parametrize("driver", DRIVERS)
@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("kind", KINDS)
def test_every_loader_finishes_with_the_same_current_operational_policy(driver, mode, kind):
    prompt = assemble(driver, mode, kind)
    policy = operations().strip()
    assert prompt.rstrip().endswith(policy)
    assert prompt.count(policy) == 1
    assert "supersedes older operational" in policy


@pytest.mark.parametrize("driver", DRIVERS)
@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("kind", KINDS)
def test_every_mode_requires_current_saved_geometry_and_pending_call_discipline(driver, mode, kind):
    prompt = assemble(driver, mode, kind)
    # Whitespace does not change the operational meaning of wrapped prose.
    policy = " ".join(operations().split())
    assert "no default fixture or geometry wall-clock cutoff" in policy
    assert "same pending native call" in policy
    assert "never resend a pending mutation" in policy
    assert "continue the same candidate" in policy
    assert "verification bar passes for the current saved candidate and declared inputs" in policy
    for tool in ("load_input", "bank_candidate", "completion_status", "verification_issues"):
        assert f"`{tool}`" in policy
        assert f"`{tool}`" in prompt
    assert "source-derived requirements, dimensions, feature members and section details" in policy
    assert "source expectation, observed quantity and precision" in policy
    assert "unchanged fallback or partial repair remains unfinished" in policy
    assert "terminal infrastructure failure" in policy
    assert "ends the draw as incomplete" in policy
    assert "approximate `compare` results cannot replace" in policy
    assert "do not guess input paths" in policy


def test_operational_policy_references_available_registered_operations():
    references = set(re.findall(r"`([a-z][a-z0-9_]*)`", operations()))
    assert {"load_input", "bank_candidate", "completion_status", "verification_issues", "compare"} <= references
    assert not references - registered_tools()


@pytest.mark.parametrize("driver", DRIVERS)
@pytest.mark.parametrize("mode", ["his", "merged"])
def test_edit_prompt_uses_owned_baseline_and_banked_candidate_checks(driver, mode):
    prompt = assemble(driver, mode, "edit")
    assert "Call `load_input()` once" in prompt
    assert "independent editable Python variable `part`" in prompt
    assert 'bank_candidate("{OUTPUT}", object_name="original", snapshot_name="baseline")' in prompt
    assert 'inspect_geometry(source="input", ...)' in prompt
    assert 'bank_candidate("{OUTPUT}", object_name="edited", snapshot_name="candidate")' in prompt
    assert "without re-importing it" in prompt
    assert "unchanged floor still leaves the requested edit unresolved" in prompt
    assert "use `compare_edit_material` for material outside instruction-derived edit regions" in prompt
    assert "located feature/section checks for geometry inside them" in prompt
    assert "Exact added/removed volume describes material change, not a linear displacement" in prompt
    assert "`mesh_estimate`, `unchanged_elsewhere` and an empty detected region" in prompt
    assert "not authoritative preservation or dimensional proof" in prompt


@pytest.mark.parametrize("driver", DRIVERS)
@pytest.mark.parametrize("mode", ["his", "merged"])
def test_generation_keeps_source_reasoning_and_checkpoints_without_a_clock(driver, mode):
    prompt = assemble(driver, mode, "gen")
    for selector in ("stacked dimension", "extension-line endpoints", "side profile first",
                     "shell/cored body", "gaps left OPEN", "HIDES a flattened Z-profile"):
        assert selector in prompt
    assert 'bank_candidate("{OUTPUT}", snapshot_name="checkpoint")' in prompt
    assert "a checkpoint with unresolved requirements remains unfinished" in prompt
    assert "a valid checkpoint with a known omission remains unfinished" in prompt


@pytest.mark.parametrize("driver", DRIVERS)
@pytest.mark.parametrize("kind", KINDS)
def test_ours_retains_primary_geometry_and_edit_target_reasoning(driver, kind):
    prompt = " ".join(assemble(driver, "ours", kind).split())
    for selector in ("PRIMARY BODY BEFORE DETAIL", "CHIRALITY", "separate members for a frame",
                     "every declared sheet", "axis, count, blind/through status",
                     "located source-derived curves", "verify_banked_sections"):
        assert selector in prompt
    if kind == "edit":
        for selector in ("preserve all other features, interfaces and topology",
                         "Confirm the START value", "current value, target and delta",
                         "untouched holes, mating faces and dependent blends",
                         "correct axis and location", "non-circular or unrecognised features"):
            assert selector in prompt


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("kind", KINDS)
def test_cli_and_api_prompt_assembly_stay_identical(mode, kind):
    assert assemble(DRIVERS[0], mode, kind) == assemble(DRIVERS[1], mode, kind)


def test_frozen_base_prompts_retain_the_old_control_instructions():
    # The update is scoped to v10. These legacy facts also make the regression
    # controls distinguish the corrected copy from the old operational policy.
    old_gen = (ROOT / "prompts" / "gen_base.txt").read_text(encoding="utf-8")
    old_edit = (ROOT / "prompts" / "edit_base.txt").read_text(encoding="utf-8")
    assert "Soft budget of about 15 minutes" in old_gen
    assert "Soft budget of about 15 minutes" in old_edit
    assert 'import_cad_file("input.step"' in old_edit
    assert "by timeout" in old_edit
