"""Free architecture controls for cache identity and extracted strict helpers."""
import ast
from copy import deepcopy
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from cadai.v11.catalog import CatalogMixin
from cadai.v11 import catalog
from cadai.v11.tool_policy import catalog_filter


ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "src" / "cadai" / "v11"
EXTRACTED_MODULES = ("runtime", "native_checks", "native_operations", "source_inventory", "drawing_review")
OBSOLETE_DRAWING_GATES = frozenset({"_source_complaint", "_orphan_complaint", "_hole_reconcile",
    "thru_blind_complaints", "hole_qty", "_thru_rows", "_topology_complaint", "_sheet_metal_from_dims",
    "_plan_bind_needed", "_plan_bind_complaint", "_silhouette_complaint", "_census_gate", "_face_census"})
RETAINED_DRAWING_DIAGNOSTICS = frozenset({"_drawing_image", "_overlay_mismatch", "_large_miss_clusters", "_binds_plan_miss"})


def cached_catalog(tmp_path, monkeypatch, *, hobby=False, upstream=None):
    package = tmp_path / "src" / "cadai" / "v11"
    package.mkdir(parents=True)
    (package / "server.py").write_text("SOURCE_REVISION = 1\n")
    vendor = tmp_path / "vendor_v10" / "build123d_mcp"
    vendor.mkdir(parents=True)
    (vendor / "server.py").write_text("TOOL_REVISION = 1\n")
    cache = tmp_path / "tools-cache.json"
    monkeypatch.setattr(catalog, "ROOT", tmp_path)
    monkeypatch.setattr(catalog, "tool_cache_path", lambda: cache)
    monkeypatch.setattr(catalog, "OURS", {
        "part_recipe": {"description": "Real FreeCAD tree", "schema": {"type": "object"}},
        "record_requirements": {"description": "Source requirements", "schema": {"type": "object"}},
    })
    monkeypatch.delenv("HARNESS_TOOL_CACHE_SHA256", raising=False)
    loads, native_calls = [], []
    def native_action(**args):
        native_calls.append(args)
        raise AssertionError("No CAD action may execute while preparing a catalog")
    tools = {name: SimpleNamespace(description="Authored tool", parameters={"type": "object"}, fn=native_action)
             for name in (upstream or ("execute", "destroy_session"))}
    def metadata_only():
        loads.append(True)
        return tools
    instance = CatalogMixin()
    instance.hobby = hobby
    instance._bd_tools = metadata_only
    return instance, cache, package, vendor, loads, native_calls


def test_hobby_and_benchmark_do_not_share_cached_capabilities(tmp_path, monkeypatch):
    instance, cache, _, _, loads, calls = cached_catalog(tmp_path, monkeypatch, hobby=True)
    hobby = instance._build_tools()
    assert {"execute", "part_recipe", "destroy_session"} <= {tool["name"] for tool in hobby}
    hobby_key = json.loads(cache.read_text())["ours"]
    instance.hobby = False
    benchmark = instance._build_tools()
    benchmark_key = json.loads(cache.read_text())["ours"]
    assert {tool["name"] for tool in benchmark} == {"execute", "record_requirements"}
    assert hobby_key != benchmark_key and len(loads) == 2
    instance.hobby = True
    assert instance._build_tools() == hobby
    assert len(loads) == 3 and not calls


def test_warm_cache_does_not_load_native_metadata_again(tmp_path, monkeypatch):
    instance, _, _, _, loads, calls = cached_catalog(tmp_path, monkeypatch)
    first = instance._build_tools()
    assert instance._build_tools() == first
    assert instance._cache_ready and len(loads) == 1 and not calls


@pytest.mark.parametrize("filename", sorted(path.name for path in PACKAGE.glob("*.py")))
def test_every_existing_v11_module_change_invalidates_catalog(tmp_path, monkeypatch, filename):
    instance, _, package, _, loads, calls = cached_catalog(tmp_path, monkeypatch)
    source = package / filename
    source.write_text("AUTHORED_REVISION = 1\n")
    instance._build_tools()
    source.write_text("AUTHORED_REVISION = 2\n")
    instance._build_tools()
    assert len(loads) == 2 and not calls


def test_nested_v11_implementation_changes_also_invalidate_catalog(tmp_path, monkeypatch):
    instance, _, package, _, loads, calls = cached_catalog(tmp_path, monkeypatch)
    nested = package / "implementation" / "geometry.py"
    nested.parent.mkdir()
    nested.write_text("AUTHORED_REVISION = 1\n")
    instance._build_tools()
    nested.write_text("AUTHORED_REVISION = 2\n")
    instance._build_tools()
    assert len(loads) == 2 and not calls


def test_upstream_source_change_invalidates_native_tool_definitions(tmp_path, monkeypatch):
    instance, _, _, vendor, loads, calls = cached_catalog(tmp_path, monkeypatch)
    instance._build_tools()
    (vendor / "server.py").write_text("TOOL_REVISION = 2\n")
    instance._build_tools()
    assert len(loads) == 2 and not calls


def test_unknown_installed_tool_fails_preflight_before_cad_or_paid_generation(tmp_path, monkeypatch):
    instance, cache, _, _, loads, calls = cached_catalog(tmp_path, monkeypatch,
        upstream=("execute", "future_installed_mutation"))
    with pytest.raises(ValueError, match="future_installed_mutation"):
        instance._build_tools()
    assert len(loads) == 1 and not calls and not cache.exists()


def test_cached_unclassified_tool_cannot_be_silently_accepted(tmp_path, monkeypatch):
    instance, cache, _, _, loads, calls = cached_catalog(tmp_path, monkeypatch)
    instance._build_tools()
    payload = json.loads(cache.read_text())
    payload["tools"].append({"name": "future_cached_mutation", "description": "Unclassified", "inputSchema": {"type": "object"}})
    cache.write_text(json.dumps(payload))
    try:
        result = instance._build_tools()
    except ValueError:
        pass
    else:
        assert "future_cached_mutation" not in {tool["name"] for tool in result}
        assert len(loads) == 2, "An invalid warm catalog must be rejected or rebuilt from reviewed definitions"
    assert not calls


@pytest.mark.parametrize("problem", ["denied", "duplicate", "missing_name", "nonstring_name", "nondict_registration"])
def test_cached_denied_duplicate_or_malformed_registrations_fail_preflight(tmp_path, monkeypatch, problem):
    instance, cache, _, _, loads, calls = cached_catalog(tmp_path, monkeypatch)
    instance._build_tools()
    payload = json.loads(cache.read_text())
    if problem == "denied":
        payload["tools"].append({"name": "destroy_session", "description": "Denied", "inputSchema": {"type": "object"}})
    elif problem == "duplicate":
        payload["tools"].append(deepcopy(payload["tools"][0]))
    elif problem == "missing_name":
        payload["tools"].append({"description": "Missing name", "inputSchema": {"type": "object"}})
    elif problem == "nonstring_name":
        payload["tools"].append({"name": ["execute"], "inputSchema": {"type": "object"}})
    else:
        payload["tools"].append("execute")
    cache.write_text(json.dumps(payload))
    with pytest.raises(ValueError):
        instance._build_tools()
    assert len(loads) == 1 and not calls


def test_static_catalog_filter_preserves_reviewed_registration_order():
    names = ["record_requirements", "destroy_session", "execute", "analyze", "part_recipe", "bank_candidate"]
    assert catalog_filter(names) == ["record_requirements", "execute", "analyze", "bank_candidate"]


def test_declared_cache_cannot_be_reused_for_different_profile_or_source(tmp_path, monkeypatch):
    instance, cache, package, _, loads, calls = cached_catalog(tmp_path, monkeypatch)
    instance._build_tools()
    monkeypatch.setenv("HARNESS_TOOL_CACHE_SHA256", hashlib.sha256(cache.read_bytes()).hexdigest())
    instance.hobby = True
    with pytest.raises(ValueError, match="archived harness"):
        instance._build_tools()
    instance.hobby = False
    (package / "server.py").write_text("SOURCE_REVISION = 2\n")
    with pytest.raises(ValueError, match="archived harness"):
        instance._build_tools()
    assert len(loads) == 1 and not calls


def methods(path, class_name=None):
    tree = ast.parse(path.read_text())
    return {method.name: method for node in tree.body if isinstance(node, ast.ClassDef)
            and (class_name is None or node.name == class_name)
            for method in node.body if isinstance(method, ast.FunctionDef)}


FROZEN_METHODS = methods(ROOT / "scripts" / "harness_v10.py", "Server")
# This intentional repair prevents direct publication from clearing blocked
# source readings without a sourced resolution. Dedicated blocked-source tests
# cover the changed behavior; every other extracted helper retains parity.
BEHAVIOR_REPAIRS = {("source_inventory", "_record_requirements")}
EXTRACTED_METHODS = [(module, name) for module in EXTRACTED_MODULES
                     for name in methods(PACKAGE / (module + ".py"))
                     if (module, name) not in BEHAVIOR_REPAIRS]


class ExtractionNames(ast.NodeTransformer):
    """Normalize namespaces, static references and renamed patch diagnostics."""
    def visit_ImportFrom(self, node):
        if node.module:
            node.module = node.module.replace("cadai.v11", "cadai.v10")
        return self.generic_visit(node)

    def visit_Constant(self, node):
        if isinstance(node.value, str):
            node.value = node.value.replace("v11", "v10").replace("V11", "V10")
            node.value = node.value.replace("requires the pinned no-deadline MCP patch", "requires the attributed no-deadline MCP patch")
            node.value = node.value.replace("requires the pinned countersink MCP patch", "requires the owned countersink MCP patch")
        return node

    def visit_Name(self, node):
        if node.id == "DrawingReviewMixin":
            node.id = "Server"
        return node


@pytest.mark.parametrize("module,name", EXTRACTED_METHODS)
def test_extracted_geometry_and_source_helpers_preserve_normalized_frozen_bodies(module, name):
    current = methods(PACKAGE / (module + ".py"))[name]
    expected = FROZEN_METHODS[name]
    normalized = lambda method: ast.dump(ExtractionNames().visit(deepcopy(method)), include_attributes=False)
    assert normalized(current) == normalized(expected), f"Behavior changed while extracting {module}.{name}"


def test_drawing_review_retains_diagnostics_and_removes_all_obsolete_coaching_gates():
    retained = set(methods(PACKAGE / "drawing_review.py"))
    assert retained == RETAINED_DRAWING_DIAGNOSTICS
    assert not retained & OBSOLETE_DRAWING_GATES
    for path in PACKAGE.rglob("*.py"):
        source = path.read_text()
        assert "V7_" not in source, f"Legacy experimental flag remains in {path.name}"
        nodes = ast.walk(ast.parse(source))
        references = {node.attr for node in nodes if isinstance(node, ast.Attribute)}
        assert not references & OBSOLETE_DRAWING_GATES, f"Obsolete gate still referenced in {path.name}"
