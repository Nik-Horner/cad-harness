"""Dispatch and provider menus share a reviewed, fail-closed tool catalog."""
from copy import deepcopy

import pytest

from cadai.v11.tool_policy import (
    PHASES, RULES, REPAIRS, catalog_filter, is_exposed, offered_tools, permission,
)


@pytest.mark.parametrize("phase", sorted(PHASES))
@pytest.mark.parametrize("variant", ["plain", "source_ambiguity", "bank_failure", "both"])
def test_every_offered_tool_is_native_permitted(phase, variant):
    workflow = {"phase": phase}
    if variant in ("source_ambiguity", "both"):
        workflow["source_ambiguities"] = ["source-callout"]
    if variant in ("bank_failure", "both"):
        workflow["bank_failure"] = "Native saved gate rejected the candidate"
    before = deepcopy(workflow)
    names = list(RULES) + ["unclassified_future_mutation"]
    menu = offered_tools(workflow, names)
    assert menu == sorted(set(menu))
    assert all(permission(workflow, name) for name in menu)
    assert set(menu) == {name for name in names if permission(workflow, name)
                         and phase not in RULES[name].hidden_phases}
    assert workflow == before


@pytest.mark.parametrize("phase", sorted(PHASES))
def test_unknown_and_session_replacement_tools_never_bypass_policy(phase):
    workflow = {"phase": phase, "source_ambiguities": ["own-source"], "bank_failure": "Native error"}
    for name in ("future_mutation", "reset", "restore_snapshot", "import_cad_file", "load_part",
                 "destroy_session", "close_session", "install_skill", "resolve", "part_recipe"):
        assert not permission(workflow, name)
        assert name not in offered_tools(workflow, [name])


@pytest.mark.parametrize("phase", ["plan", "publish"])
def test_model_render_withholding_is_explicit_without_granting_a_mutation(phase):
    workflow = {"phase": phase}
    assert permission(workflow, "render_view")
    assert "render_view" not in offered_tools(workflow, RULES)
    assert not permission(workflow, "execute")
    assert {"analyze", "publish_verification", "record_requirements"} <= set(offered_tools(workflow, RULES))


def test_named_ambiguity_only_enables_read_only_source_diagnostics():
    workflow = {"phase": "publish", "source_ambiguities": ["unclear-owned-callout"]}
    assert permission(workflow, "see_drawing")
    assert "see_drawing" in offered_tools(workflow, RULES)
    assert all(not permission(workflow, name) for name in REPAIRS)
    for invalid in (True, "unclear-owned-callout", [None], [""]):
        assert not permission(dict(workflow, source_ambiguities=invalid), "see_drawing")


def test_native_bank_failure_exception_is_identical_for_dispatch_and_menu():
    workflow = {"phase": "bank_repair"}
    assert permission(workflow, "project_diff") and permission(workflow, "bank_candidate")
    assert not permission(workflow, "execute")
    workflow["bank_failure"] = "Native gate failure"
    assert permission(workflow, "execute") and "execute" in offered_tools(workflow, RULES)
    assert not permission(dict(workflow, phase="publish"), "execute")


def test_recovery_and_owned_input_have_distinct_permissions():
    assert permission({"phase": "recover"}, "recover_candidate")
    assert not permission({"phase": "recover"}, "bank_candidate")
    assert not permission({"phase": "recover"}, "execute")
    assert permission({"phase": "plan"}, "load_input")
    assert permission({"phase": "draft"}, "load_input")
    assert not permission({"phase": "publish"}, "load_input")


def test_static_catalog_audits_unknowns_before_excluding_denied_schemas():
    names = ["execute", "destroy_session", "record_requirements", "load_part"]
    assert catalog_filter(names) == ["execute", "record_requirements"]
    assert is_exposed("execute") and not is_exposed("destroy_session")
    with pytest.raises(ValueError, match="new_upstream_tool"):
        catalog_filter(names + ["new_upstream_tool"])


@pytest.mark.parametrize("workflow", [None, [], {}, {"phase": "future"}, {"phase": []}])
def test_unknown_native_phase_never_grants_permissions(workflow):
    assert not permission(workflow, "execute")
    assert not permission(workflow, "completion_status")
