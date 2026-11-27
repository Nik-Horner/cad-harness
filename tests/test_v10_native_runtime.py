"""Native provenance rejection cases; synthetic files, no CAD operations."""
import copy
import ctypes
import json
import os
from pathlib import Path
import stat
import sys
from types import SimpleNamespace

import pytest

from cadai.v10 import native_runtime as native


@pytest.fixture
def installed(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    package = root / "OCP"
    package.mkdir()
    payloads = {"OCP/__init__.py": b"# synthetic wrapper\n",
                "OCP/OCP.synthetic.so": b"\x7fELF synthetic extension",
                "OCP/libTKGeomBase.so": b"\x7fELF synthetic toolkit",
                "OCP/helper": b"\x7fELF native without extension"}
    for name, content in payloads.items():
        (root / name).write_bytes(content)
    executable = root / "python"
    executable.write_bytes(b"\x7fELF synthetic interpreter")
    owner = SimpleNamespace(metadata={"Name": "cadquery-ocp-novtk"}, version="7.9.3.1",
                            files=[Path(name) for name in payloads],
                            locate_file=lambda name: root / name)
    monkeypatch.setattr(native.importlib.metadata, "distributions", lambda: [owner])
    monkeypatch.setattr(sys, "executable", str(executable))
    return root, owner, native.installed_inventory()


@pytest.fixture
def loaded(installed, monkeypatch):
    root, owner, expected = installed
    wrapper = expected["OCP_wrapper"]["path"]
    extension = next(item["path"] for item in expected["native_files"] if native._extension(item["path"]))
    for name, path in (("OCP", wrapper), ("OCP.OCP", extension)):
        monkeypatch.setitem(sys.modules, name, SimpleNamespace(__file__=path,
                            __spec__=SimpleNamespace(origin=path)))
    monkeypatch.setattr(sys, "platform", "linux")
    for name in native._LOADER_OVERRIDES:
        monkeypatch.delenv(name, raising=False)
    declared = expected["native_files"] + [expected["executable"]]
    snapshot = [{"path": item["path"],
                 "mapped_identity": {key: native._identity(os.stat(item["path"]))[key]
                                     for key in ("device", "inode")},
                 "segments": [[4096 * (index + 1), 4096 * (index + 2), 0, "r-xp"]]}
                for index, item in enumerate(sorted(declared, key=lambda item: item["path"]))]
    monkeypatch.setattr(native, "_snapshot", lambda _: copy.deepcopy(snapshot))
    return root, expected, snapshot


def test_inventory_uses_record_and_includes_suffixless_binaries_without_importing_cad(installed):
    _, _, expected = installed
    before = {name: sys.modules.get(name) for name in ("OCP", "OCP.OCP", "build123d")}
    actual = native.installed_inventory()
    assert actual == expected
    assert len(actual["native_files"]) == 3
    assert any(item["path"].endswith("/helper") for item in actual["native_files"])
    assert before == {name: sys.modules.get(name) for name in before}
    assert native.fingerprint(json.loads(json.dumps(actual))) == native.fingerprint(actual)


@pytest.mark.parametrize("count", [0, 2])
def test_inventory_rejects_absent_or_ambiguous_distribution(installed, monkeypatch, count):
    _, owner, _ = installed
    monkeypatch.setattr(native.importlib.metadata, "distributions", lambda: [owner] * count)
    with pytest.raises(native.NativeRuntimeError, match="absent or ambiguous"):
        native.installed_inventory()


@pytest.mark.parametrize("missing", ["OCP/__init__.py", "OCP/OCP.synthetic.so"])
def test_inventory_rejects_missing_recorded_runtime_files(installed, missing):
    root, _, _ = installed
    (root / missing).unlink()
    with pytest.raises(native.NativeRuntimeError, match="missing"):
        native.installed_inventory()


def test_inventory_rejects_symlinked_owner_files(installed):
    root, _, _ = installed
    target = root / "foreign.so"
    path = root / "OCP" / "libTKGeomBase.so"
    path.rename(target)
    path.symlink_to(target)
    with pytest.raises(native.NativeRuntimeError, match="symlink"):
        native.installed_inventory()


def _ancillary_wheel(installed, monkeypatch, duplicate_owner=False):
    root, owner, _ = installed
    ocp_tiff = root / "OCP" / "libtiff.6.dylib"
    ocp_tiff.write_bytes(b"\xcf\xfa\xed\xfe synthetic OCP tiff")
    owner.files.append(Path("OCP/libtiff.6.dylib"))
    pillow_tiff = root / "PIL" / ".dylibs" / "libtiff.6.dylib"
    pillow_tiff.parent.mkdir(parents=True)
    pillow_tiff.write_bytes(b"\xcf\xfa\xed\xfe synthetic Pillow tiff")
    ancillary = SimpleNamespace(metadata={"Name": "pillow"}, version="12.0",
                                files=[Path("PIL/.dylibs/libtiff.6.dylib")],
                                locate_file=lambda name: root / name)
    distributions = [owner, ancillary]
    if duplicate_owner:
        distributions.append(SimpleNamespace(metadata={"Name": "shared-resources"}, version="1",
            files=list(ancillary.files), locate_file=ancillary.locate_file))
    monkeypatch.setattr(native.importlib.metadata, "distributions", lambda: distributions)
    return ocp_tiff, pillow_tiff


def test_separate_installed_wheels_with_same_basename_are_declared_and_captured(loaded, installed, monkeypatch):
    _, _, _ = loaded
    ocp_tiff, pillow_tiff = _ancillary_wheel(installed, monkeypatch)
    expected = native.installed_inventory()
    declared = expected["native_files"] + [expected["executable"]]
    text = "".join(_maps_line(item["path"], 4096 * (index + 1))
                   for index, item in enumerate(declared))
    monkeypatch.setattr(native, "_snapshot", lambda allowed: native._parse_linux_maps(text, allowed))
    receipt = native.capture(expected, 1)
    rows = [item for item in receipt["loaded_images"] if Path(item["path"]).name == "libtiff.6.dylib"]
    assert {item["path"] for item in rows} == {str(ocp_tiff), str(pillow_tiff)}
    assert len({item["sha256"] for item in rows}) == 2
    assert native.validate_receipt(receipt, expected, 1, os.getpid()) is receipt


def test_same_basename_unrecorded_override_still_fails(loaded, installed, monkeypatch):
    root, _, _ = loaded
    _ancillary_wheel(installed, monkeypatch)
    expected = native.installed_inventory()
    override = root / "external" / "libtiff.6.dylib"
    override.parent.mkdir()
    override.write_bytes(b"unrecorded third native tiff")
    monkeypatch.setattr(native, "_snapshot", lambda allowed: native._parse_linux_maps(_maps_line(override), allowed))
    with pytest.raises(native.NativeRuntimeError, match="outside installed declaration"):
        native.capture(expected, 1)


def test_identical_native_file_owned_by_two_distributions_is_deduplicated(installed, monkeypatch):
    _, pillow_tiff = _ancillary_wheel(installed, monkeypatch, duplicate_owner=True)
    expected = native.installed_inventory()
    assert [item["path"] for item in expected["native_files"]].count(str(pillow_tiff)) == 1


def test_shared_native_path_changed_between_owner_records_is_rejected(installed, monkeypatch):
    _, pillow_tiff = _ancillary_wheel(installed, monkeypatch, duplicate_owner=True)
    original_hash, changed = native.hash_file, False

    def changing_hash(path):
        nonlocal changed
        result = original_hash(path)
        if str(path) == str(pillow_tiff) and not changed:
            pillow_tiff.write_bytes(b"\xcf\xfa\xed\xfe changed shared native bytes")
            changed = True
        return result

    monkeypatch.setattr(native, "hash_file", changing_hash)
    with pytest.raises(native.NativeRuntimeError, match="owners disagree"):
        native.installed_inventory()


def test_ancillary_native_symlink_is_not_laundered_into_declaration(installed, monkeypatch):
    root, _, _ = installed
    _, pillow_tiff = _ancillary_wheel(installed, monkeypatch)
    target = root / "foreign-tiff.dylib"
    pillow_tiff.rename(target)
    pillow_tiff.symlink_to(target)
    with pytest.raises(native.NativeRuntimeError, match="symlink"):
        native.installed_inventory()


@pytest.mark.parametrize("kind", ["selection", "path", "sha", "duplicate", "order", "owner", "extension"])
def test_expected_rejects_bad_declarations(installed, kind):
    root, _, baseline = installed
    expected = copy.deepcopy(baseline)
    if kind == "selection":
        expected["selection"] = "experimental"
    elif kind == "path":
        expected["native_files"][0]["path"] = str(root / "OCP" / ".." / "elsewhere.so")
    elif kind == "sha":
        expected["executable"]["sha256"] = "unknown"
    elif kind == "duplicate":
        expected["native_files"].append(copy.deepcopy(expected["native_files"][0]))
    elif kind == "order":
        expected["native_files"].reverse()
    elif kind == "owner":
        expected["distribution"]["name"] = "cadquery-ocp-proxy"
    else:
        expected["native_files"] = [item for item in expected["native_files"]
                                    if not native._extension(item["path"])]
    with pytest.raises(native.NativeRuntimeError):
        native.validate_expected(expected)


def test_stable_hash_rejects_symlinks_nonregular_files_and_wrong_mapped_identity(installed):
    root, _, expected = installed
    path = Path(expected["executable"]["path"])
    link = root / "alias"
    link.symlink_to(path)
    with pytest.raises(native.NativeRuntimeError, match="symlink"):
        native.hash_file(link)
    with pytest.raises(native.NativeRuntimeError, match="not regular"):
        native.hash_file(root)
    identity = native._identity(path.stat())
    mapped = {"device": identity["device"], "inode": identity["inode"] + 1}
    with pytest.raises(native.NativeRuntimeError, match="identity differs"):
        native._hash_stable(str(path), mapped)


def test_hash_rejects_path_replacement_during_read(installed, monkeypatch):
    root, _, expected = installed
    path = Path(expected["executable"]["path"])
    original_read, changed = os.read, False

    def replacing_read(descriptor, size):
        nonlocal changed
        chunk = original_read(descriptor, size)
        if not changed:
            replacement = root / "replacement"
            replacement.write_bytes(b"replacement executable")
            replacement.replace(path)
            changed = True
        return chunk

    monkeypatch.setattr(os, "read", replacing_read)
    with pytest.raises(native.NativeRuntimeError, match="changed while hashing"):
        native.hash_file(path)


def test_memory_error_is_never_reclassified_as_provenance_failure(installed, monkeypatch):
    _, _, expected = installed

    def exhausted(*args):
        raise MemoryError("synthetic allocation failure")

    monkeypatch.setattr(os, "read", exhausted)
    with pytest.raises(MemoryError):
        native.hash_file(expected["executable"]["path"])


def _maps_line(path, start=4096, inode=None, suffix=""):
    info = os.stat(path)
    major, minor = os.major(info.st_dev), os.minor(info.st_dev)
    return f"{start:x}-{start + 4096:x} r-xp 00000000 {major:x}:{minor:x} {info.st_ino if inode is None else inode} {path}{suffix}\n"


def test_linux_mapping_preserves_spaces_and_groups_segments(installed):
    root, _, _ = installed
    path = root / "libTK space.so"
    path.write_bytes(b"synthetic mapping")
    text = _maps_line(path) + _maps_line(path, 8192)
    result = native._parse_linux_maps(text, {str(path): "unused"})
    assert len(result) == 1 and len(result[0]["segments"]) == 2
    assert result[0]["path"] == str(path)
    assert result[0]["mapped_identity"]["inode"] == path.stat().st_ino


@pytest.mark.parametrize("failure", ["deleted", "zero_inode", "conflicting_inode", "outside", "malformed"])
def test_linux_mapping_rejects_unknown_or_conflicting_backing_files(installed, failure):
    _, _, expected = installed
    path = expected["native_files"][0]["path"]
    declared = {item["path"]: item["sha256"] for item in expected["native_files"]}
    text = _maps_line(path)
    if failure == "deleted":
        text = _maps_line(path, suffix=" (deleted)")
    elif failure == "zero_inode":
        text = _maps_line(path, inode=0)
    elif failure == "conflicting_inode":
        text += _maps_line(path, 8192, inode=os.stat(path).st_ino + 1)
    elif failure == "outside":
        declared = {}
    else:
        text = "incomplete mapping\n"
    with pytest.raises(native.NativeRuntimeError):
        native._parse_linux_maps(text, declared)


@pytest.mark.parametrize("platform", ["linux", "darwin"])
@pytest.mark.parametrize("path", ["/usr/lib/libTKMath.so.7", "/usr/lib/TKMath.dylib",
                                  "/usr/lib/OCP.alt.so", "/tmp/override/OCP.alt.so"])
def test_external_toolkit_is_candidate_even_under_system_path(platform, path):
    assert native._candidate(path, {}, platform)


@pytest.mark.parametrize("platform", ["linux", "darwin"])
def test_linux_system_mapping_of_hashed_wheel_dependency_is_not_exempt(monkeypatch, platform):
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setattr(native, "_canonical", lambda path: path)
    name = "libpng16-1bde78cc.so.16.48.0"
    path = f"/usr/lib/{name}"
    declared = {f"/installed/cadquery_ocp.libs/{name}": "0" * 64}
    text = f"1000-2000 r-xp 00000000 08:01 12345 {path}\n"
    with pytest.raises(native.NativeRuntimeError, match="outside installed declaration"):
        native._parse_linux_maps(text, declared)


@pytest.mark.parametrize("platform", ["linux", "darwin"])
def test_macos_shared_cache_system_dependency_is_exempt(monkeypatch, platform):
    monkeypatch.setattr(sys, "platform", platform)
    path = "/usr/lib/liblzma.5.dylib"

    def unexpected_backing_file(path):
        pytest.fail("shared-cache system dependency should not need a backing file")

    def unexpected_query(*args):
        pytest.fail("shared-cache system dependency should not need a vnode query")

    system = SimpleNamespace(_dyld_image_count=lambda: 1,
                            _dyld_get_image_name=lambda index: os.fsencode(path),
                            _dyld_get_image_header=lambda index: 4096)
    proc = SimpleNamespace(proc_pidinfo=unexpected_query)
    monkeypatch.setattr(ctypes, "CDLL", lambda path, **kwargs: system if path is None else proc)
    monkeypatch.setattr(native, "_canonical", unexpected_backing_file)
    assert native._mac_snapshot({"/installed/liblzma.5.dylib": "0" * 64}) == []


def test_capture_and_saved_validation_are_bound_to_worker_and_declaration(loaded):
    _, expected, _ = loaded
    receipt = native.capture(expected, 3)
    assert native.validate_receipt(receipt, expected, 3, os.getpid()) is receipt
    assert receipt["scope"] == native.SCOPE
    assert receipt["expected_sha256"] == native.fingerprint(expected)
    assert len(receipt["loaded_images"]) == len(expected["native_files"]) + 1
    assert json.loads(json.dumps(receipt)) == receipt


def test_saved_validation_does_not_need_current_backing_files(loaded):
    _, expected, _ = loaded
    receipt = native.capture(expected, 2)
    for item in expected["native_files"] + [expected["executable"], expected["OCP_wrapper"]]:
        Path(item["path"]).unlink()
    assert native.validate_receipt(receipt, expected, 2, os.getpid()) is receipt


@pytest.mark.parametrize("changed", ["native", "wrapper"])
def test_capture_rejects_bytes_changed_since_inventory(loaded, changed):
    _, expected, _ = loaded
    path = expected["native_files"][0]["path"] if changed == "native" else expected["OCP_wrapper"]["path"]
    Path(path).write_bytes(b"changed after declaration")
    with pytest.raises(native.NativeRuntimeError, match="hash differs"):
        native.capture(expected, 1)


def test_capture_rejects_changed_mapping_snapshot(loaded, monkeypatch):
    _, expected, snapshot = loaded
    calls = 0

    def moving_snapshot(_):
        nonlocal calls
        calls += 1
        value = copy.deepcopy(snapshot)
        if calls == 2:
            value[0]["segments"][0][0] += 1
        return value

    monkeypatch.setattr(native, "_snapshot", moving_snapshot)
    with pytest.raises(native.NativeRuntimeError, match="snapshot changed"):
        native.capture(expected, 1)


@pytest.mark.parametrize("field", ["device", "inode"])
def test_capture_rejects_mapping_that_does_not_identify_opened_file(loaded, monkeypatch, field):
    _, expected, snapshot = loaded
    changed = copy.deepcopy(snapshot)
    changed[0]["mapped_identity"][field] += 1
    monkeypatch.setattr(native, "_snapshot", lambda _: changed)
    with pytest.raises(native.NativeRuntimeError, match="identity differs"):
        native.capture(expected, 1)


def test_capture_propagates_memory_error_from_mapping_api(loaded, monkeypatch):
    _, expected, _ = loaded

    def exhausted(_):
        raise MemoryError("synthetic allocation failure")

    monkeypatch.setattr(native, "_snapshot", exhausted)
    with pytest.raises(MemoryError):
        native.capture(expected, 1)


@pytest.mark.parametrize("name", native._LOADER_OVERRIDES)
def test_capture_rejects_undeclared_native_interposition(loaded, monkeypatch, name):
    _, expected, _ = loaded
    monkeypatch.setenv(name, "/tmp/unrelated-interposer.so")
    with pytest.raises(native.NativeRuntimeError, match="loader overrides"):
        native.capture(expected, 1)


def test_capture_accepts_search_path_only_if_actual_images_match(loaded, monkeypatch):
    _, expected, _ = loaded
    monkeypatch.setenv("LD_LIBRARY_PATH", "/tmp/unused-search-path")
    assert native.capture(expected, 1)["schema"] == native.RUNTIME_SCHEMA


@pytest.mark.parametrize("failure", ["unsupported", "unloaded", "origin", "outside_module", "zero_generation"])
def test_capture_rejects_unavailable_runtime_or_identity(loaded, monkeypatch, failure):
    root, expected, _ = loaded
    if failure == "unsupported":
        monkeypatch.setattr(sys, "platform", "win32")
    elif failure == "unloaded":
        monkeypatch.delitem(sys.modules, "OCP.OCP")
    elif failure == "origin":
        sys.modules["OCP.OCP"].__spec__.origin = expected["OCP_wrapper"]["path"]
    elif failure == "outside_module":
        path = root / "OCP.external.so"
        path.write_bytes(b"foreign module")
        monkeypatch.setitem(sys.modules, "OCP.OCP", SimpleNamespace(__file__=str(path),
                            __spec__=SimpleNamespace(origin=str(path))))
    with pytest.raises(native.NativeRuntimeError):
        native.capture(expected, 0 if failure == "zero_generation" else 1)


@pytest.mark.parametrize("failure", ["generation", "pid", "float_generation", "float_pid", "fingerprint", "mapped", "zero_inode",
                                    "hash", "outside", "missing_extension", "missing_executable", "duplicate", "scope"])
def test_saved_receipt_rejects_tampering_or_incomplete_evidence(loaded, failure):
    _, expected, _ = loaded
    receipt = native.capture(expected, 4)
    if failure in ("generation", "pid"):
        receipt[failure] = False
    elif failure in ("float_generation", "float_pid"):
        field = failure.removeprefix("float_")
        receipt[field] = float(receipt[field])
    elif failure == "fingerprint":
        receipt["expected_sha256"] = "0" * 64
    elif failure == "mapped":
        receipt["loaded_images"][0]["mapped_identity"]["inode"] += 1
    elif failure == "zero_inode":
        receipt["loaded_images"][0]["mapped_identity"]["inode"] = 0
        receipt["loaded_images"][0]["stable_file_identity"]["inode"] = 0
    elif failure == "hash":
        receipt["loaded_images"][0]["sha256"] = "0" * 64
    elif failure == "outside":
        receipt["loaded_images"][0]["path"] = "/outside/libTKMath.so"
    elif failure in ("missing_extension", "missing_executable"):
        path = receipt["OCP_module" if failure == "missing_extension" else "executable"]["path"]
        receipt["loaded_images"] = [item for item in receipt["loaded_images"] if item["path"] != path]
    elif failure == "duplicate":
        receipt["loaded_images"].append(copy.deepcopy(receipt["loaded_images"][0]))
    else:
        receipt["scope"] = "resident code attestation"
    with pytest.raises(native.NativeRuntimeError):
        native.validate_receipt(receipt, expected, 4, os.getpid())


@pytest.mark.parametrize("failure", ["zero_vnode", "wrong_region", "short_result", "not_regular", "image_change"])
def test_macos_api_success_alone_cannot_establish_mapped_identity(installed, monkeypatch, failure):
    _, _, expected = installed
    path = expected["executable"]["path"]
    info = os.stat(path)
    counts = iter([1, 2 if failure == "image_change" else 1])

    class Function:
        def __init__(self, implementation):
            self.implementation = implementation

        def __call__(self, *args):
            return self.implementation(*args)

    def query(pid, flavor, address, pointer, size):
        value = pointer._obj
        value.region.address, value.region.size = (address + 1 if failure == "wrong_region" else address), 4096
        value.vpath.vnode.info.device = info.st_dev & 0xffffffff
        value.vpath.vnode.info.inode = 0 if failure == "zero_vnode" else info.st_ino
        value.vpath.vnode.info.mode = stat.S_IFDIR if failure == "not_regular" else stat.S_IFREG
        return size - 1 if failure == "short_result" else size

    system = SimpleNamespace(_dyld_image_count=Function(lambda: next(counts)),
                            _dyld_get_image_name=Function(lambda index: os.fsencode(path)),
                            _dyld_get_image_header=Function(lambda index: 4096))
    proc = SimpleNamespace(proc_pidinfo=Function(query))
    monkeypatch.setattr(ctypes, "CDLL", lambda path, **kwargs: system if path is None else proc)
    with pytest.raises(native.NativeRuntimeError):
        native._mac_snapshot({path: expected["executable"]["sha256"]})
