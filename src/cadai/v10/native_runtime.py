"""Installed native provenance, captured inside the process which loaded OCP.

The receipt hashes backing files tied to mapped identities. It does not hash
relocated resident code or attest arbitrary native interposition. CAD imports
are deliberately absent; the owner imports OCP before calling capture().
"""
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import re
import stat
import sys


EXPECTED_SCHEMA = "cadai.v10.native-expected.v1"
RUNTIME_SCHEMA = "cadai.v10.native-runtime.v1"
SCOPE = "backing-file bytes tied to mapped file identities; not resident code"
_OWNERS = {"cadquery-ocp", "cadquery-ocp-novtk"}
_LOADER_OVERRIDES = ("LD_PRELOAD", "LD_AUDIT", "DYLD_INSERT_LIBRARIES", "DYLD_ROOT_PATH")
_IDENTITY_KEYS = {"device", "inode", "size", "mtime_ns", "ctime_ns"}


class NativeRuntimeError(RuntimeError):
    """Native provenance is unavailable, changed or outside the declaration."""


def fingerprint(value):
    try:
        raw = json.dumps(value, sort_keys=True, separators=(",", ":"),
                         ensure_ascii=True, allow_nan=False).encode("utf-8")
    except (TypeError, ValueError, UnicodeError) as exc:
        raise NativeRuntimeError("native provenance is not canonical JSON") from exc
    return hashlib.sha256(raw).hexdigest()


def _path(value):
    if (not isinstance(value, str) or not value or "\0" in value
            or not os.path.isabs(value) or os.path.normpath(value) != value):
        raise NativeRuntimeError("native file path must be canonical and absolute")
    return value


def _digest(value):
    if not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{64}", value) is None:
        raise NativeRuntimeError("native file SHA-256 is invalid")


def _file_record(value):
    if not isinstance(value, dict) or set(value) != {"path", "sha256"}:
        raise NativeRuntimeError("invalid declared native file")
    _path(value["path"])
    _digest(value["sha256"])


def _extension(path):
    name = Path(path).name
    return name.startswith("OCP.") and (".so" in name or name.endswith(".pyd"))


def validate_expected(value):
    """Validate declaration structure without importing CAD or reading files."""
    keys = {"schema", "selection", "distribution", "executable", "OCP_wrapper", "native_files"}
    if not isinstance(value, dict) or set(value) != keys \
            or value.get("schema") != EXPECTED_SCHEMA or value.get("selection") != "installed":
        raise NativeRuntimeError("invalid installed native declaration")
    owner = value["distribution"]
    if (not isinstance(owner, dict) or set(owner) != {"name", "version"}
            or owner.get("name") not in _OWNERS or not isinstance(owner.get("version"), str)
            or not owner["version"].strip()):
        raise NativeRuntimeError("invalid installed OCP distribution owner")
    for key in ("executable", "OCP_wrapper"):
        _file_record(value[key])
    wrapper = Path(value["OCP_wrapper"]["path"])
    if wrapper.name != "__init__.py" or wrapper.parent.name != "OCP":
        raise NativeRuntimeError("invalid OCP wrapper declaration")
    files = value["native_files"]
    if not isinstance(files, list) or not files:
        raise NativeRuntimeError("native declaration has no binaries")
    for item in files:
        _file_record(item)
    paths = [item["path"] for item in files]
    if paths != sorted(set(paths)) or value["executable"]["path"] in paths:
        raise NativeRuntimeError("native declaration has duplicate or unsorted binaries")
    extensions = [path for path in paths if _extension(path) and Path(path).parent == wrapper.parent]
    if len(extensions) != 1:
        raise NativeRuntimeError("installed OCP extension is absent or ambiguous")
    fingerprint(value)
    return value


def _identity(info):
    device = int(info.st_dev)
    if sys.platform == "darwin":
        device &= 0xffffffff
    return {"device": device, "inode": int(info.st_ino), "size": int(info.st_size),
            "mtime_ns": int(info.st_mtime_ns), "ctime_ns": int(info.st_ctime_ns)}


def _canonical(path):
    try:
        return str(Path(path).resolve(strict=True))
    except (OSError, ValueError, RuntimeError) as exc:
        raise NativeRuntimeError(f"native backing file cannot be resolved: {path}") from exc


def _hash_stable(path, mapped=None):
    _path(path)
    if _canonical(path) != path:
        raise NativeRuntimeError(f"native backing path contains a symlink: {path}")
    descriptor = None
    try:
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_CLOEXEC", 0)
                             | getattr(os, "O_NOFOLLOW", 0))
        before = os.fstat(descriptor)
        if not stat.S_ISREG(before.st_mode):
            raise NativeRuntimeError(f"native backing file is not regular: {path}")
        identity = _identity(before)
        if mapped is not None and any(identity[key] != mapped[key] for key in ("device", "inode")):
            raise NativeRuntimeError(f"mapped native file identity differs from its path: {path}")
        digest = hashlib.sha256()
        while True:
            chunk = os.read(descriptor, 1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
        if _identity(os.fstat(descriptor)) != identity or _identity(os.stat(path, follow_symlinks=False)) != identity:
            raise NativeRuntimeError(f"native backing file changed while hashing: {path}")
        return digest.hexdigest(), identity
    except (OSError, ValueError) as exc:
        raise NativeRuntimeError(f"native backing file cannot be hashed: {path}: {exc}") from exc
    finally:
        if descriptor is not None:
            os.close(descriptor)


def hash_file(path):
    """Hash one stable regular file; refuse symlink paths and changing files."""
    return _hash_stable(str(path))[0]


def _native_name(name):
    return (".so" in name or name.endswith((".dylib", ".dll", ".pyd", ".bundle")))


def installed_inventory():
    """Declare native files from all installed metadata, never loaded modules.

    OCP wrapper/extension ownership remains tied to its one binary distribution.
    Other installed wheels can load separate libraries with the same basename.
    Their exact paths and hashes are declared before any runtime imports.
    """
    try:
        distributions = list(importlib.metadata.distributions())
        owners = [dist for dist in distributions
                  if re.sub(r"[-_.]+", "-", dist.metadata.get("Name", "")).lower() in _OWNERS]
        if len(owners) != 1:
            raise NativeRuntimeError("installed OCP binary distribution is absent or ambiguous")
        owner = owners[0]
        if not owner.files:
            raise NativeRuntimeError("installed OCP distribution has no file inventory")
        base = Path(owner.locate_file("")).resolve(strict=True)
        wrappers, binaries = [], {}
        # Magic detection also includes binaries without a native suffix.
        magic = {b"\x7fELF", b"\xfe\xed\xfa\xce", b"\xce\xfa\xed\xfe",
                 b"\xfe\xed\xfa\xcf", b"\xcf\xfa\xed\xfe",
                 b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca",
                 b"\xca\xfe\xba\xbf", b"\xbf\xba\xfe\xca"}
        for distribution in distributions:
            for item in distribution.files or []:
                nominal = Path(distribution.locate_file(item)).absolute()
                wrapper = distribution is owner and str(item).replace("\\", "/") == "OCP/__init__.py"
                native = _native_name(nominal.name)
                if not nominal.is_file():
                    if wrapper or native:
                        raise NativeRuntimeError(f"declared native distribution file is missing: {nominal}")
                    continue
                if not native:
                    with nominal.open("rb") as stream:
                        header = stream.read(4)
                    native = header in magic or header.startswith(b"MZ")
                if not wrapper and not native:
                    continue
                path = _canonical(nominal)
                if (path != os.path.normpath(str(nominal))
                        or distribution is owner and not Path(path).is_relative_to(base)):
                    raise NativeRuntimeError(f"installed native file escapes its recorded path or uses a symlink: {nominal}")
                record = {"path": path, "sha256": hash_file(path)}
                if wrapper:
                    wrappers.append(record)
                else:
                    if path in binaries and binaries[path] != record:
                        raise NativeRuntimeError(f"installed native owners disagree on backing file bytes: {path}")
                    binaries[path] = record
        if len(wrappers) != 1:
            raise NativeRuntimeError("installed OCP wrapper is absent or ambiguous")
        executable = _canonical(sys.executable)
        value = {"schema": EXPECTED_SCHEMA, "selection": "installed",
                 "distribution": {"name": re.sub(r"[-_.]+", "-", owner.metadata["Name"]).lower(),
                                  "version": owner.version},
                 "executable": {"path": executable, "sha256": hash_file(executable)},
                 "OCP_wrapper": wrappers[0], "native_files": sorted(binaries.values(), key=lambda item: item["path"])}
        return validate_expected(value)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise NativeRuntimeError(f"installed native inventory is unavailable: {exc}") from exc


def _candidate(path, declared, platform):
    base = Path(path).name.rsplit(":", 1)[-1]
    kernel = _native_name(base) and (base.startswith(("libTK", "TK", "OCP."))
                                    or "OCP" in Path(path).parts)
    # A system image can share a bundled dependency basename (e.g. liblzma).
    # TK/OCP images are never exempted; macOS shared-cache system files need
    # not exist on disk and do not represent the wheel's bundled copy.
    system = platform == "darwin" and path.startswith(
        ("/usr/lib/", "/usr/lib64/", "/lib/", "/lib64/", "/System/Library/"))
    return (path in declared or kernel
            or not system and base in {Path(item).name for item in declared})


def _parse_linux_maps(text, declared):
    images = {}
    for line in text.splitlines():
        fields = line.split(None, 5)
        try:
            if len(fields) < 5:
                raise ValueError("missing fields")
            address, permissions, offset, device, inode = fields[:5]
            start, end = (int(part, 16) for part in address.split("-"))
            major, minor = (int(part, 16) for part in device.split(":"))
            number, position = int(inode), int(offset, 16)
            encoded_device = os.makedev(major, minor)
            if (start >= end or start < 0 or position < 0 or number < 0
                    or re.fullmatch(r"[r-][w-][x-][ps]", permissions) is None):
                raise ValueError("invalid mapping")
        except (ValueError, TypeError, OverflowError) as exc:
            raise NativeRuntimeError("Linux native mapping inventory is malformed") from exc
        raw = fields[5] if len(fields) == 6 else ""
        clean = raw.removesuffix(" (deleted)")
        if not _candidate(clean, declared, "linux"):
            continue
        if raw != clean or "\\012" in raw or number == 0 or not os.path.isabs(raw):
            raise NativeRuntimeError(f"Linux native mapping has no unambiguous backing file: {raw}")
        path = _canonical(raw)
        if path not in declared:
            raise NativeRuntimeError(f"loaded native image is outside installed declaration: {path}")
        mapped = {"device": encoded_device, "inode": number}
        if path in images and images[path]["mapped_identity"] != mapped:
            raise NativeRuntimeError(f"Linux native path maps different file identities: {path}")
        image = images.setdefault(path, {"path": path, "mapped_identity": mapped, "segments": []})
        image["segments"].append([start, end, position, permissions])
    return sorted(images.values(), key=lambda image: image["path"])


def _linux_snapshot(declared):
    try:
        text = Path("/proc/self/maps").read_text(encoding="utf-8", errors="surrogateescape")
    except OSError as exc:
        raise NativeRuntimeError("Linux native mappings cannot be read") from exc
    return _parse_linux_maps(text, declared)


def _mac_snapshot(declared):
    # SDK: mach-o/dyld.h, sys/proc_info.h and libproc.h. Kept lazy so schema
    # registration neither imports CAD nor loads libproc.
    import ctypes as C

    class Region(C.Structure):
        _fields_ = [(name, C.c_uint32) for name in ("protection", "max_protection", "inheritance", "flags")] + [
            ("offset", C.c_uint64)] + [(name, C.c_uint32) for name in (
                "behavior", "wired", "tag", "resident", "shared_private", "swapped", "dirtied", "ref_count",
                "shadow_depth", "share_mode", "private_resident", "shared_resident", "obj_id", "depth")] + [
            ("address", C.c_uint64), ("size", C.c_uint64)]

    class VStat(C.Structure):
        _fields_ = [("device", C.c_uint32), ("mode", C.c_uint16), ("nlink", C.c_uint16),
            ("inode", C.c_uint64), ("uid", C.c_uint32), ("gid", C.c_uint32)] + [
            (name, C.c_int64) for name in ("atime", "atime_ns", "mtime", "mtime_ns", "ctime", "ctime_ns",
                "birthtime", "birthtime_ns", "size", "blocks")] + [
            ("blocksize", C.c_int32)] + [
            (name, C.c_uint32) for name in ("flags", "generation", "rdev")] + [
            ("spare", C.c_int64 * 2)]

    class VNode(C.Structure):
        _fields_ = [("info", VStat), ("kind", C.c_int32), ("pad", C.c_int32), ("fsid", C.c_int32 * 2)]

    class VPath(C.Structure):
        _fields_ = [("vnode", VNode), ("path", C.c_char * 1024)]

    class RegionPath(C.Structure):
        _fields_ = [("region", Region), ("vpath", VPath)]

    try:
        system, proc = C.CDLL(None), C.CDLL("/usr/lib/libproc.dylib", use_errno=True)
        count, name, header = system._dyld_image_count, system._dyld_get_image_name, system._dyld_get_image_header
        count.argtypes, count.restype = [], C.c_uint32
        name.argtypes, name.restype = [C.c_uint32], C.c_char_p
        header.argtypes, header.restype = [C.c_uint32], C.c_void_p
        query = proc.proc_pidinfo
        query.argtypes, query.restype = [C.c_int, C.c_int, C.c_uint64, C.c_void_p, C.c_int], C.c_int
        total, images = count(), {}
        for index in range(total):
            raw, address = name(index), header(index)
            if not raw or not address:
                raise NativeRuntimeError("macOS dyld image inventory changed or is incomplete")
            raw = os.fsdecode(raw)
            if not _candidate(raw, declared, "darwin"):
                continue
            path = _canonical(raw)
            if path not in declared:
                raise NativeRuntimeError(f"loaded native image is outside installed declaration: {path}")
            info = RegionPath()
            returned = query(os.getpid(), 8, address, C.byref(info), C.sizeof(info))
            vnode, region = info.vpath.vnode.info, info.region
            if (returned != C.sizeof(info) or not region.address <= address < region.address + region.size
                    or vnode.inode == 0 or not stat.S_ISREG(vnode.mode)):
                raise NativeRuntimeError(f"macOS native mapped vnode identity is unavailable: {path}")
            identity = {"device": int(vnode.device), "inode": int(vnode.inode)}
            if path in images:
                raise NativeRuntimeError(f"macOS native image is loaded more than once: {path}")
            images[path] = {"path": path, "mapped_identity": identity, "header": address}
        if count() != total:
            raise NativeRuntimeError("macOS dyld image inventory changed during capture")
        return sorted(images.values(), key=lambda image: image["path"])
    except (OSError, AttributeError, ValueError) as exc:
        raise NativeRuntimeError(f"macOS native mapping APIs are unavailable: {exc}") from exc


def _snapshot(declared):
    if sys.platform.startswith("linux"):
        return _linux_snapshot(declared)
    if sys.platform == "darwin":
        return _mac_snapshot(declared)
    raise NativeRuntimeError(f"native mapped-file provenance is unsupported on {sys.platform}")


def _module_origin(name):
    module = sys.modules.get(name)
    if module is None:
        raise NativeRuntimeError(f"{name} was not loaded in the CAD worker")
    origin = getattr(getattr(module, "__spec__", None), "origin", None)
    filename = getattr(module, "__file__", None)
    if not origin or not filename or _canonical(origin) != _canonical(filename):
        raise NativeRuntimeError(f"{name} module origin is unavailable or inconsistent")
    return _canonical(origin)


def _positive(value, label):
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise NativeRuntimeError(f"invalid native {label}")


def _check_identity(value):
    if not isinstance(value, dict) or set(value) != _IDENTITY_KEYS:
        raise NativeRuntimeError("invalid stable native file identity")
    if any(isinstance(item, bool) or not isinstance(item, int) for item in value.values()) \
            or value["device"] < 0 or value["inode"] <= 0 or value["size"] < 0:
        raise NativeRuntimeError("invalid stable native file identity values")


def validate_receipt(value, expected, generation, pid):
    """Check saved receipt semantics without opening files or native APIs."""
    validate_expected(expected)
    _positive(generation, "generation")
    _positive(pid, "pid")
    keys = {"schema", "generation", "pid", "platform", "scope", "expected_sha256",
            "executable", "OCP_wrapper", "OCP_module", "loaded_images"}
    if (not isinstance(value, dict) or set(value) != keys or value.get("schema") != RUNTIME_SCHEMA
            or value.get("generation") != generation or value.get("pid") != pid
            or type(value.get("generation")) is not int or type(value.get("pid")) is not int
            or value.get("platform") not in ("linux", "darwin") or value.get("scope") != SCOPE
            or value.get("expected_sha256") != fingerprint(expected)):
        raise NativeRuntimeError("native runtime receipt does not match this worker declaration")
    for key in ("executable", "OCP_wrapper"):
        record = value[key]
        if not isinstance(record, dict) or set(record) != {"path", "sha256", "stable_file_identity"} \
                or {item: record[item] for item in ("path", "sha256")} != expected[key]:
            raise NativeRuntimeError(f"native runtime {key} differs from declaration")
        _check_identity(record["stable_file_identity"])
    declared = {item["path"]: item["sha256"] for item in expected["native_files"]}
    declared[expected["executable"]["path"]] = expected["executable"]["sha256"]
    module = value["OCP_module"]
    _file_record(module)
    if (module["path"] not in declared or module["sha256"] != declared[module["path"]]
            or not _extension(module["path"])
            or Path(module["path"]).parent != Path(expected["OCP_wrapper"]["path"]).parent):
        raise NativeRuntimeError("native OCP extension differs from declaration")
    images = value["loaded_images"]
    if not isinstance(images, list) or not images:
        raise NativeRuntimeError("native runtime receipt has no loaded images")
    paths = []
    for image in images:
        if not isinstance(image, dict) or set(image) != {"path", "sha256", "mapped_identity", "stable_file_identity"}:
            raise NativeRuntimeError("invalid loaded native image receipt")
        _path(image["path"])
        if image["path"] not in declared or image["sha256"] != declared[image["path"]]:
            raise NativeRuntimeError("loaded native image differs from declaration")
        stable, mapped = image["stable_file_identity"], image["mapped_identity"]
        _check_identity(stable)
        if (not isinstance(mapped, dict) or set(mapped) != {"device", "inode"}
                or any(isinstance(item, bool) or not isinstance(item, int) for item in mapped.values())
                or mapped != {key: stable[key] for key in ("device", "inode")}):
            raise NativeRuntimeError("mapped native identity differs from stable file identity")
        paths.append(image["path"])
    if paths != sorted(set(paths)) or module["path"] not in paths or expected["executable"]["path"] not in paths:
        raise NativeRuntimeError("loaded native image inventory is duplicated or incomplete")
    executable_image = next(image for image in images if image["path"] == expected["executable"]["path"])
    if executable_image["stable_file_identity"] != value["executable"]["stable_file_identity"]:
        raise NativeRuntimeError("native executable identity is inconsistent")
    fingerprint(value)
    return value


def capture(expected, generation):
    """Capture loaded installed native files, or fail without a partial receipt."""
    validate_expected(expected)
    _positive(generation, "generation")
    if sys.platform not in ("darwin", "linux"):
        raise NativeRuntimeError(f"native mapped-file provenance is unsupported on {sys.platform}")
    overrides = [name for name in _LOADER_OVERRIDES if os.environ.get(name)]
    if overrides:
        raise NativeRuntimeError("installed native runtime has undeclared loader overrides: " + ", ".join(overrides))
    wrapper, module = _module_origin("OCP"), _module_origin("OCP.OCP")
    if wrapper != expected["OCP_wrapper"]["path"] or _canonical(sys.executable) != expected["executable"]["path"]:
        raise NativeRuntimeError("loaded OCP wrapper or Python executable is outside declaration")
    declared = {item["path"]: item["sha256"] for item in expected["native_files"]}
    if module not in declared:
        raise NativeRuntimeError("loaded OCP extension is outside installed declaration")
    declared[expected["executable"]["path"]] = expected["executable"]["sha256"]
    before = _snapshot(declared)
    images = []
    for image in before:
        digest, identity = _hash_stable(image["path"], image["mapped_identity"])
        if digest != declared[image["path"]]:
            raise NativeRuntimeError(f"loaded native image hash differs from declaration: {image['path']}")
        images.append({"path": image["path"], "sha256": digest,
                       "mapped_identity": image["mapped_identity"], "stable_file_identity": identity})
    wrapper_digest, wrapper_identity = _hash_stable(wrapper)
    if wrapper_digest != expected["OCP_wrapper"]["sha256"]:
        raise NativeRuntimeError("loaded OCP wrapper hash differs from declaration")
    if _snapshot(declared) != before:
        raise NativeRuntimeError("loaded native mapping snapshot changed during capture")
    for record in images + [{"path": wrapper, "stable_file_identity": wrapper_identity}]:
        try:
            if _canonical(record["path"]) != record["path"] \
                    or _identity(os.stat(record["path"], follow_symlinks=False)) != record["stable_file_identity"]:
                raise NativeRuntimeError("native backing file changed before receipt completion")
        except OSError as exc:
            raise NativeRuntimeError("native backing file vanished before receipt completion") from exc
    executable = next((image for image in images if image["path"] == expected["executable"]["path"]), None)
    if executable is None:
        raise NativeRuntimeError("Python executable mapped identity is unavailable")
    value = {"schema": RUNTIME_SCHEMA, "generation": generation, "pid": os.getpid(),
             "platform": sys.platform, "scope": SCOPE, "expected_sha256": fingerprint(expected),
             "executable": {key: executable[key] for key in ("path", "sha256", "stable_file_identity")},
             "OCP_wrapper": {"path": wrapper, "sha256": wrapper_digest, "stable_file_identity": wrapper_identity},
             "OCP_module": {"path": module, "sha256": declared[module]}, "loaded_images": images}
    return validate_receipt(value, expected, generation, os.getpid())
