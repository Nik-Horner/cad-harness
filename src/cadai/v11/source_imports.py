"""Bind v11 script imports to one declared source tree before helpers load.

The caller establishes source bytes and snapshot permissions separately. This
binding validates origins, not the bytes of code already loaded in memory.
"""
import _imp
from importlib.machinery import ModuleSpec
from pathlib import Path
import sys
from types import ModuleType


_ROOT_MARKER = "__cadai_scripts_root__"


def _directory(root):
    try:
        base = Path(root).resolve(strict=True)
        directory = base / "scripts"
        if not base.is_dir() or directory.is_symlink() or not directory.is_dir():
            raise ValueError("Declared scripts source must be a real directory")
        return directory
    except (OSError, TypeError, RuntimeError) as exc:
        raise ValueError("Declared scripts source is unavailable") from exc


def _file_origin(value, directory):
    if not isinstance(value, str) or not value:
        raise ValueError("Loaded script has no source-file origin")
    try:
        path = Path(value)
        if not path.is_absolute() or not path.is_file():
            raise ValueError("Loaded script source is unavailable")
        resolved = path.resolve(strict=True)
        if not resolved.is_relative_to(directory):
            raise ValueError("Loaded script is outside the declared source")
        current = directory
        for part in resolved.relative_to(directory).parts:
            current /= part
            if current.is_symlink():
                raise ValueError("Loaded script source must not contain symlinks")
        if path != resolved:
            raise ValueError("Loaded script source must use its canonical path")
        return resolved
    except (OSError, RuntimeError) as exc:
        raise ValueError("Loaded script source is unavailable") from exc


def _validate(name, module, directory):
    if not isinstance(module, ModuleType):
        raise ValueError("Loaded scripts entry is not a module: " + name)
    parts = name.split(".")
    if any(not part.isidentifier() for part in parts):
        raise ValueError("Loaded script has a malformed module name: " + name)
    expected = directory.joinpath(*parts[1:])
    spec = getattr(module, "__spec__", None)
    if not isinstance(spec, ModuleSpec) or spec.name != name or getattr(module, "__name__", None) != name:
        raise ValueError("Loaded script has an inconsistent module identity: " + name)
    origin, filename = spec.origin, getattr(module, "__file__", None)
    package = spec.submodule_search_locations is not None
    if origin is None:
        if not package or filename is not None:
            raise ValueError("Loaded script has no validated source origin: " + name)
    else:
        source = _file_origin(origin, directory)
        if _file_origin(filename, directory) != source:
            raise ValueError("Loaded script file and import origins disagree: " + name)
        expected_file = expected / "__init__.py" if package else expected.with_suffix(".py")
        if source != expected_file:
            raise ValueError("Loaded script origin does not match its declared name: " + name)
    if package:
        try:
            paths = list(module.__path__)
            locations = list(spec.submodule_search_locations)
        except (AttributeError, TypeError, RuntimeError) as exc:
            raise ValueError("Loaded scripts package has malformed search paths: " + name) from exc
        if (not paths or not locations or expected.is_symlink() or not expected.is_dir()
                or any(not isinstance(path, str) or Path(path) != expected
                       for path in paths + locations)):
            raise ValueError("Loaded scripts package has foreign or stale search paths: " + name)
    return expected if package else None


def pin_scripts(root):
    """Pin scripts to root/scripts, refusing foreign modules before any mutation.

    A process that already loaded scripts from another tree must use a fresh
    process for the new source. Existing same-tree modules remain intact.
    """
    directory = _directory(root)
    _imp.acquire_lock()
    try:
        package = sys.modules.get("scripts")
        marker = getattr(package, _ROOT_MARKER, None)
        if marker is not None and marker != str(directory):
            raise ValueError("Scripts imports are already bound to another source tree")
        packages = []
        for name, module in list(sys.modules.items()):
            if isinstance(name, str) and (name == "scripts" or name.startswith("scripts.")):
                location = _validate(name, module, directory)
                if location is not None:
                    packages.append((module, location))
        if package is None:
            package = ModuleType("scripts")
            package.__package__ = "scripts"
            package.__spec__ = ModuleSpec("scripts", loader=None, is_package=True)
            package.__loader__ = None
            package.__path__ = [str(directory)]
            package.__spec__.submodule_search_locations = package.__path__
            sys.modules["scripts"] = package
        for loaded, location in packages:
            loaded.__path__ = [str(location)]
            loaded.__spec__.submodule_search_locations = loaded.__path__
        setattr(package, _ROOT_MARKER, str(directory))
    finally:
        _imp.release_lock()
