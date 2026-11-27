"""Pin authored script packages without executing foreign or CAD source."""
import importlib
from importlib.machinery import ModuleSpec, PathFinder, SourceFileLoader
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from types import ModuleType

import pytest

from cadai.v10.source_imports import pin_scripts

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def isolated_scripts():
    previous = {name: module for name, module in sys.modules.items()
                if name == "scripts" or name.startswith("scripts.")}
    for name in previous:
        del sys.modules[name]
    try:
        yield
    finally:
        for name in list(sys.modules):
            if name == "scripts" or name.startswith("scripts."):
                del sys.modules[name]
        sys.modules.update(previous)


def source(tmp_path, name="own-source"):
    root = tmp_path / name
    (root / "scripts").mkdir(parents=True)
    return root


def namespace(name, paths):
    module = ModuleType(name)
    module.__package__ = name
    module.__spec__ = ModuleSpec(name, None, is_package=True)
    module.__path__ = list(map(str, paths))
    module.__spec__.submodule_search_locations = module.__path__
    return module


def loaded(name, path, *, package=False):
    module = ModuleType(name)
    module.__file__ = str(path)
    module.__spec__ = ModuleSpec(name, SourceFileLoader(name, str(path)), origin=str(path), is_package=package)
    if package:
        module.__path__ = [str(path.parent)]
        module.__spec__.submodule_search_locations = module.__path__
    return module


def test_pin_does_not_consult_a_finder_or_import_regular_foreign_package(tmp_path, monkeypatch, isolated_scripts):
    own = source(tmp_path)
    def foreign_lookup(*args, **kwargs):
        pytest.fail("Source pinning must not ask a finder to execute a scripts package")
    monkeypatch.setattr(PathFinder, "find_spec", foreign_lookup)
    pin_scripts(own)
    package = sys.modules["scripts"]
    assert package.__path__ == package.__spec__.submodule_search_locations == [str(own / "scripts")]
    assert package.__spec__.origin is None and getattr(package, "__file__", None) is None


@pytest.mark.parametrize("foreign_first", [False, True])
def test_fresh_subprocess_imports_only_declared_helpers_despite_a_regular_foreign_package(tmp_path, foreign_first):
    own, foreign = source(tmp_path), source(tmp_path, "foreign-source")
    (own / "scripts/helper.py").write_text("VALUE = 'declared own helper'\n")
    (foreign / "scripts/__init__.py").write_text("raise AssertionError('Foreign package was executed')\n")
    (foreign / "scripts/helper.py").write_text("raise AssertionError('Foreign helper was executed')\n")
    order = [str(foreign), str(own)] if foreign_first else [str(own), str(foreign)]
    code = """
import json, sys
from cadai.v10.source_imports import pin_scripts
sys.path[:0] = json.loads(sys.argv[2])
pin_scripts(sys.argv[1])
import scripts.helper
print(json.dumps({'value': scripts.helper.VALUE, 'origin': scripts.helper.__file__, 'paths': list(scripts.__path__)}))
"""
    result = subprocess.run([sys.executable, "-B", "-c", code, str(own), json.dumps(order)],
        cwd=tmp_path, env=dict(os.environ, PYTHONPATH=str(ROOT / "src"), PYTHONDONTWRITEBYTECODE="1"),
        capture_output=True, text=True, check=True)
    assert json.loads(result.stdout) == {"value": "declared own helper", "origin": str(own / "scripts/helper.py"),
                                        "paths": [str(own / "scripts")]}
    assert not list(tmp_path.rglob("*.pyc"))


def test_already_loaded_regular_foreign_package_is_refused_atomically(tmp_path, isolated_scripts):
    own, foreign = source(tmp_path), source(tmp_path, "foreign-source")
    path = foreign / "scripts/__init__.py"
    path.write_text("# Already executed foreign source\n")
    package = loaded("scripts", path, package=True)
    package.EXECUTED = "prior foreign source"
    sys.modules["scripts"] = package
    prior_paths = list(package.__path__)
    with pytest.raises(ValueError, match="outside the declared source"):
        pin_scripts(own)
    assert sys.modules["scripts"] is package and package.__path__ == prior_paths
    assert package.EXECUTED == "prior foreign source"
    assert not hasattr(package, "__cadai_scripts_root__")


@pytest.mark.parametrize("damage", ["foreign", "missing", "name_mismatch", "origin_mismatch", "spec_missing",
                                  "spec_malformed", "not_module", "relative", "symlink", "wrong_name_path"])
def test_bad_preloaded_helper_is_refused_before_package_paths_change(tmp_path, isolated_scripts, damage):
    own, foreign = source(tmp_path), source(tmp_path, "foreign-source")
    path = own / "scripts/helper.py"
    path.write_text("# Own helper source\n")
    other = foreign / "scripts/helper.py"
    other.write_text("# Foreign helper source\n")
    module = loaded("scripts.helper", path)
    if damage == "foreign":
        module = loaded("scripts.helper", other)
    elif damage == "missing":
        path.unlink()
    elif damage == "name_mismatch":
        module.__spec__.name = "scripts.other"
    elif damage == "origin_mismatch":
        alternate = own / "scripts/alternate.py"
        alternate.write_text("# Different own source\n")
        module.__file__ = str(alternate)
    elif damage == "spec_missing":
        module.__spec__ = None
    elif damage == "spec_malformed":
        module.__spec__ = {"name": "scripts.helper", "origin": str(path)}
    elif damage == "not_module":
        module = None
    elif damage == "relative":
        module.__file__ = module.__spec__.origin = "scripts/helper.py"
    elif damage == "symlink":
        target = own / "scripts/target.py"
        target.write_text("# Own symlink target\n")
        path.unlink()
        path.symlink_to(target)
    elif damage == "wrong_name_path":
        alternate = own / "scripts/alternate.py"
        alternate.write_text("# Misnamed own module\n")
        module = loaded("scripts.helper", alternate)
    package = namespace("scripts", [own / "scripts", own / "scripts"])
    sys.modules.update({"scripts": package, "scripts.helper": module})
    prior_paths = list(package.__path__)
    with pytest.raises(ValueError):
        pin_scripts(own)
    assert sys.modules["scripts"] is package and sys.modules["scripts.helper"] is module
    assert package.__path__ == prior_paths and not hasattr(package, "__cadai_scripts_root__")


@pytest.mark.parametrize("merged", [False, True])
def test_preloaded_foreign_namespace_paths_are_not_silently_rebound(tmp_path, isolated_scripts, merged):
    own, foreign = source(tmp_path), source(tmp_path, "foreign-source")
    paths = [own / "scripts", foreign / "scripts"] if merged else [foreign / "scripts"]
    package = namespace("scripts", paths)
    sys.modules["scripts"] = package
    with pytest.raises(ValueError, match="foreign or stale"):
        pin_scripts(own)
    assert sys.modules["scripts"] is package and package.__path__ == list(map(str, paths))


def test_same_source_is_idempotent_and_retains_already_loaded_helpers(tmp_path, isolated_scripts):
    own = source(tmp_path)
    path = own / "scripts/helper.py"
    path.write_text("# Already loaded own helper\n")
    package = namespace("scripts", [own / "scripts", own / "scripts"])
    helper = loaded("scripts.helper", path)
    helper.VALUE = "keep this loaded own module"
    sys.modules.update({"scripts": package, "scripts.helper": helper})
    pin_scripts(own)
    pin_scripts(own)
    assert sys.modules["scripts"] is package and sys.modules["scripts.helper"] is helper
    assert package.__path__ == package.__spec__.submodule_search_locations == [str(own / "scripts")]
    assert helper.VALUE == "keep this loaded own module"


def test_loaded_subpackage_and_its_child_are_kept_inside_declared_tree(tmp_path, isolated_scripts):
    own = source(tmp_path)
    directory = own / "scripts/package"
    directory.mkdir()
    (directory / "__init__.py").write_text("# Own regular subpackage\n")
    (directory / "child.py").write_text("# Own child\n")
    package = loaded("scripts.package", directory / "__init__.py", package=True)
    child = loaded("scripts.package.child", directory / "child.py")
    sys.modules.update({"scripts": namespace("scripts", [own / "scripts"]),
                        "scripts.package": package, "scripts.package.child": child})
    pin_scripts(own)
    assert package.__path__ == package.__spec__.submodule_search_locations == [str(directory)]
    assert sys.modules["scripts.package.child"] is child


def test_source_switch_after_pinning_requires_a_fresh_process(tmp_path, isolated_scripts):
    first, second = source(tmp_path), source(tmp_path, "second-source")
    pin_scripts(first)
    package = sys.modules["scripts"]
    with pytest.raises(ValueError, match="already bound"):
        pin_scripts(second)
    assert sys.modules["scripts"] is package and package.__path__ == [str(first / "scripts")]


@pytest.mark.parametrize("damage", ["missing_root", "missing_scripts", "scripts_file", "scripts_symlink"])
def test_unavailable_declared_tree_is_refused_before_namespace_creation(tmp_path, isolated_scripts, damage):
    own = tmp_path / "own-source"
    if damage != "missing_root":
        own.mkdir()
    if damage == "scripts_file":
        (own / "scripts").write_text("Not a source directory")
    elif damage == "scripts_symlink":
        foreign = source(tmp_path, "foreign-source")
        (own / "scripts").symlink_to(foreign / "scripts", target_is_directory=True)
    with pytest.raises(ValueError):
        pin_scripts(own)
    assert "scripts" not in sys.modules


def test_new_helpers_import_from_pinned_tree_even_after_path_changes(tmp_path, monkeypatch, isolated_scripts):
    own, foreign = source(tmp_path), source(tmp_path, "foreign-source")
    (own / "scripts/later.py").write_text("VALUE = 'own later import'\n")
    (foreign / "scripts/__init__.py").write_text("raise AssertionError('Foreign package execution')\n")
    (foreign / "scripts/later.py").write_text("raise AssertionError('Foreign helper execution')\n")
    pin_scripts(own)
    monkeypatch.syspath_prepend(str(foreign))
    later = importlib.import_module("scripts.later")
    assert later.VALUE == "own later import" and later.__file__ == str(own / "scripts/later.py")


@pytest.mark.parametrize("entrypoint", ["run_v10.py", "run_v10_api.py", "harness_v10.py",
                                       "run_manifest_v10.py", "board_run_v10.py", "package_board_v10.py"])
def test_actual_archived_entrypoint_help_refuses_foreign_regular_package_lookup(tmp_path, entrypoint):
    archive, foreign = source(tmp_path, "archived-source"), source(tmp_path, "foreign-source")
    shutil.copytree(ROOT / "src/cadai", archive / "src/cadai", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    # These are the production entrypoints and their pure import dependencies.
    for name in ("run_v10.py", "run_v10_api.py", "harness_v10.py", "run_manifest_v10.py",
                 "board_run_v10.py", "package_board_v10.py"):
        shutil.copyfile(ROOT / "scripts" / name, archive / "scripts" / name)
    (foreign / "scripts/__init__.py").write_text("raise AssertionError('Foreign scripts package was executed')\n")
    result = subprocess.run([sys.executable, "-B", str(archive / "scripts" / entrypoint), "--help"],
        cwd=foreign, env=dict(os.environ, PYTHONPATH=str(foreign), PYTHONDONTWRITEBYTECODE="1"),
        capture_output=True, text=True)
    if entrypoint == "run_manifest_v10.py":
        assert result.returncode == 1 and "internal result verifier requires --verify-result" in result.stderr
    else:
        assert result.returncode == 0, result.stderr
        assert "usage:" in result.stdout
    assert "Foreign scripts package was executed" not in result.stderr
    assert not list(archive.rglob("*.pyc")) and not (archive / "scripts/__init__.py").exists()
