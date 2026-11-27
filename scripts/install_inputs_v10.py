"""Install only pinned, declared benchmark inputs; --check is entirely offline."""
import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
import uuid


ROOT = Path(os.path.abspath(__file__)).parents[1]
REPOSITORY = "HuggingAI4Engineering/cadgenbench-data"
REVISION = "f76f965585817c621d6ea0d150d745adf670e66e"
GENERATION_FIXTURES = tuple(str(n) for n in range(101, 151) if n != 144)
EDITING_FIXTURES = ("201", "202", "203", "204", "205", "206", "207", "208", "209",
                    "211", "212", "214", "215", "217", "218", "224", "225", "229",
                    "230", "231", "238", "240", "241", "242", "243", "244", "245",
                    "246", "247", "248", "249", "250")
OFFICIAL_FIXTURES = GENERATION_FIXTURES + EDITING_FIXTURES
DRAWING_COUNT = 52
FILE_COUNT = 165
NETWORK_TIMEOUT = 60
BLOCK = 1024 * 1024


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _validate(manifest):
    if (not isinstance(manifest, dict)
            or set(manifest) != {"schema_version", "repository", "revision", "fixtures", "files"}
            or type(manifest["schema_version"]) is not int or manifest["schema_version"] != 1
            or manifest["repository"] != REPOSITORY or manifest["revision"] != REVISION):
        raise ValueError("input lock must use schema 1 and the official immutable repository pin")
    fixtures, files = manifest["fixtures"], manifest["files"]
    if not isinstance(fixtures, list) or len(fixtures) != len(OFFICIAL_FIXTURES):
        raise ValueError("input lock must declare every canonical fixture exactly once")
    expected, drawings = [], 0
    for fixture, identifier in zip(fixtures, OFFICIAL_FIXTURES):
        if not isinstance(fixture, dict) or set(fixture) != {"id", "task_type", "input_files"}:
            raise ValueError("malformed fixture declaration")
        task = "generation" if identifier in GENERATION_FIXTURES else "editing"
        names = fixture["input_files"]
        if fixture["id"] != identifier or fixture["task_type"] != task or not isinstance(names, list):
            raise ValueError("fixture IDs, task types and canonical order must match the official board")
        if task == "generation":
            ordered = [f"input{number if number > 1 else ''}.png" for number in range(1, len(names) + 1)]
            if not names or names != ordered:
                raise ValueError("generation inputs must be ordered input.png, input2.png, ...")
            drawings += len(names)
        elif names != ["input.step"]:
            raise ValueError("editing requires exactly one declared input.step")
        expected.extend([f"{identifier}/description.yaml", *(f"{identifier}/{name}" for name in names)])
    if drawings != DRAWING_COUNT or len(expected) != FILE_COUNT:
        raise ValueError("input lock has incorrect drawing, STEP, description or total counts")
    if not isinstance(files, list) or len(files) != FILE_COUNT:
        raise ValueError("input lock must contain exactly the declared input files")
    for item, path in zip(files, expected):
        if not isinstance(item, dict):
            raise ValueError("malformed input file declaration")
        hash_key = "git_blob_sha1" if "git_blob_sha1" in item else "sha256"
        if set(item) != {"path", "size", hash_key} or item["path"] != path:
            raise ValueError("foreign, target, scorer, duplicate or unordered input path in lock")
        if type(item["size"]) is not int or not 0 < item["size"] <= 2 ** 63 - 1:
            raise ValueError(f"invalid byte size: {path}")
        length = 40 if hash_key == "git_blob_sha1" else 64
        if not isinstance(item[hash_key], str) or not re.fullmatch(f"[0-9a-f]{{{length}}}", item[hash_key]):
            raise ValueError(f"invalid {hash_key}: {path}")
    return manifest


def _absolute(path):
    return Path(os.path.abspath(os.path.expanduser(str(path))))


@contextmanager
def _directory(path, create=False):
    """Walk native directory handles without following any ancestor symlink."""
    if not hasattr(os, "O_NOFOLLOW") or not hasattr(os, "O_DIRECTORY"):
        raise ValueError("input installation requires symlink-safe native directory handles")
    path = _absolute(path)
    descriptor = os.open(path.anchor, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for name in path.parts[1:]:
            try:
                child = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=descriptor)
            except FileNotFoundError:
                if not create:
                    yield None
                    return
                try:
                    os.mkdir(name, dir_fd=descriptor)
                except FileExistsError:
                    pass
                child = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=descriptor)
            except OSError as exc:
                raise ValueError(f"directory or ancestor is unsafe, inaccessible or a symlink: {path}") from exc
            os.close(descriptor)
            descriptor = child
        yield descriptor
    finally:
        os.close(descriptor)


@contextmanager
def _fixture_directory(descriptor, name, create=False):
    try:
        child = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=descriptor)
    except FileNotFoundError:
        if not create:
            yield None
            return
        try:
            os.mkdir(name, dir_fd=descriptor)
        except FileExistsError:
            pass
        child = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=descriptor)
    except OSError as exc:
        raise ValueError(f"fixture directory is unsafe or a symlink: {name}") from exc
    try:
        yield child
    finally:
        os.close(child)


def _read_regular(descriptor, name):
    try:
        opened = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=descriptor)
    except OSError as exc:
        raise ValueError(f"file is missing, unsafe or a symlink: {name}") from exc
    if not stat.S_ISREG(os.fstat(opened).st_mode):
        os.close(opened)
        raise ValueError(f"input must be a regular file: {name}")
    return os.fdopen(opened, "rb")


class InputLock:
    """Immutable source bytes; manifest reads return detached objects."""
    __slots__ = ("_raw", "_sha256")

    def __init__(self, raw):
        _validate(json.loads(raw, object_pairs_hook=_object))
        self._raw, self._sha256 = raw, hashlib.sha256(raw).hexdigest()

    @property
    def manifest(self):
        return json.loads(self._raw, object_pairs_hook=_object)

    @property
    def sha256(self):
        return self._sha256

    @property
    def raw(self):
        return self._raw


def read_lock(root=ROOT):
    path = _absolute(root) / "infra" / "cadgenbench_inputs_v10.json"
    with _directory(path.parent) as descriptor:
        if descriptor is None:
            raise ValueError("official input lock is missing")
        with _read_regular(descriptor, path.name) as source:
            raw = source.read(1024 * 1024 + 1)
    if len(raw) > 1024 * 1024:
        raise ValueError("official input lock is unreasonably large")
    return InputLock(raw)


def _verify(source, item):
    size = 0
    digest = hashlib.sha256()
    git = hashlib.sha1(f"blob {item['size']}\0".encode("ascii"))
    for block in iter(lambda: source.read(BLOCK), b""):
        size += len(block)
        if size > item["size"]:
            raise ValueError(f"input byte size mismatch: {item['path']}")
        digest.update(block)
        git.update(block)
    key = "git_blob_sha1" if "git_blob_sha1" in item else "sha256"
    actual = git.hexdigest() if key == "git_blob_sha1" else digest.hexdigest()
    if size != item["size"] or actual != item[key]:
        raise ValueError(f"input size or {key} mismatch: {item['path']}; existing data is never overwritten")
    return digest.hexdigest()


def _sidecar_directory(descriptor, name, allowed):
    """Check ignored public sidecars without reading their contents."""
    with _fixture_directory(descriptor, name) as directory:
        if directory is None:
            return
        paths = {}
        for path in allowed:
            head, _, tail = path.partition("/")
            paths.setdefault(head, set()).add(tail)
        names = os.listdir(directory)
        if set(names) - set(paths):
            raise ValueError(f"destination contains undeclared sidecar/target/scorer paths: {name}")
        for child in names:
            if paths[child] != {""}:
                _sidecar_directory(directory, child, paths[child])
            else:
                with _read_regular(directory, child):
                    pass


def _scan(destination, manifest, selected):
    entries = {identifier: {} for identifier in OFFICIAL_FIXTURES}
    for item in manifest["files"]:
        identifier, name = item["path"].split("/")
        entries[identifier][name] = item
    hashes, missing = {}, []
    with _directory(destination) as descriptor:
        if descriptor is not None:
            existing = set(os.listdir(descriptor))
            if existing - set(entries) - {"README.md", ".gitattributes", ".cache"}:
                raise ValueError("destination contains undeclared foreign fixture paths")
            for name in existing & {"README.md", ".gitattributes"}:
                with _read_regular(descriptor, name):
                    pass
            if ".cache" in existing:
                public = {"README.md", ".gitattributes", *(item["path"] for item in manifest["files"])}
                for identifier in EDITING_FIXTURES:
                    public.update(f"{identifier}/{name}" for name in ("edit_description.txt", "input.mesh.npz",
                                  "renders/front.png", "renders/top.png", "renders/right.png", "renders/iso.png"))
                metadata = {f"huggingface/download/{path}.{suffix}" for path in public for suffix in ("metadata", "lock")}
                _sidecar_directory(descriptor, ".cache", metadata | {".gitignore", "huggingface/.gitignore"})
        for identifier, names in entries.items():
            if descriptor is None:
                missing.extend(item for item in names.values() if identifier in selected)
                continue
            with _fixture_directory(descriptor, identifier) as fixture:
                if fixture is not None:
                    existing = set(os.listdir(fixture))
                    sidecars = {"edit_description.txt", "input.mesh.npz", "renders"} if identifier in EDITING_FIXTURES else set()
                    if existing - set(names) - sidecars:
                        raise ValueError(f"destination contains undeclared foreign/target/scorer paths: {identifier}")
                    for name in existing & (sidecars - {"renders"}):
                        with _read_regular(fixture, name):
                            pass
                    if "renders" in existing & sidecars:
                        _sidecar_directory(fixture, "renders", {"front.png", "top.png", "right.png", "iso.png"})
                for name, item in names.items():
                    if fixture is None:
                        if identifier in selected:
                            missing.append(item)
                        continue
                    try:
                        mode = os.stat(name, dir_fd=fixture, follow_symlinks=False).st_mode
                    except FileNotFoundError:
                        if identifier in selected:
                            missing.append(item)
                        continue
                    if not stat.S_ISREG(mode):
                        raise ValueError(f"input path is not a regular file or is a symlink: {item['path']}")
                    if identifier in selected:
                        with _read_regular(fixture, name) as source:
                            hashes[item["path"]] = _verify(source, item)
    return hashes, missing


def identity(destination, lock=None, fixtures=None, root=ROOT):
    """Offline input identity, optionally restricted to canonical fixture IDs."""
    lock = read_lock(root) if lock is None else lock
    manifest = _validate(lock.manifest)
    selected = list(OFFICIAL_FIXTURES) if fixtures is None else list(fixtures)
    if not selected or any(type(value) is not str for value in selected) or len(set(selected)) != len(selected):
        raise ValueError("fixture selection must contain unique canonical string IDs")
    if set(selected) - set(OFFICIAL_FIXTURES):
        raise ValueError("fixture selection includes a foreign ID")
    selected = [identifier for identifier in OFFICIAL_FIXTURES if identifier in selected]
    hashes, missing = _scan(destination, manifest, set(selected))
    if missing:
        raise ValueError(f"official input installation is incomplete: {len(missing)} missing file(s), first {missing[0]['path']}")
    return {"schema_version": 1, "repository": REPOSITORY, "revision": REVISION,
            "lock_sha256": lock.sha256, "fixtures": selected, "files": hashes}


def _url(item):
    return f"https://huggingface.co/datasets/{REPOSITORY}/resolve/{REVISION}/{quote(item['path'])}?download=true"


def _source_url(url, item):
    parsed = urlsplit(url)
    if (parsed.scheme != "https" or parsed.username or parsed.password or parsed.fragment
            or parsed.port not in (None, 443)):
        raise ValueError("input redirect must preserve an authenticated HTTPS source")
    paths = {f"/datasets/{REPOSITORY}/resolve/{REVISION}/{item['path']}",
             f"/api/resolve-cache/datasets/{REPOSITORY}/{REVISION}/{item['path']}",
             f"/api/resolve-cache/datasets/{REPOSITORY}/{REVISION}/{quote(item['path'], safe='')}"}
    if parsed.hostname == "huggingface.co" and parsed.path in paths:
        return
    # Official LFS storage URLs carry signed opaque paths. Their exact payload
    # identity remains bound to the SHA256 obtained at the pinned repository.
    storage = (parsed.hostname in {"cas-bridge.xethub.hf.co", "us.aws.cdn.hf.co"}
               or re.fullmatch(r"cdn-lfs(?:-[a-z0-9]+)*\.(?:hf\.co|huggingface\.co)", parsed.hostname or ""))
    if "sha256" in item and storage:
        return
    raise ValueError("input redirect changed the immutable pin or left official verified storage")


class _PinnedRedirect(HTTPRedirectHandler):
    def __init__(self, item):
        self.item = item

    def redirect_request(self, request, response, code, message, headers, newurl):
        _source_url(newurl, self.item)
        return super().redirect_request(request, response, code, message, headers, newurl)


def _download(item, target):
    opener = build_opener(_PinnedRedirect(item))
    request = Request(_url(item), headers={"Accept-Encoding": "identity", "User-Agent": "cad-ai-input-installer-v10"})
    with opener.open(request, timeout=NETWORK_TIMEOUT) as response:
        _source_url(response.geturl(), item)
        if response.status != 200:
            raise ValueError(f"input download did not return HTTP 200: {item['path']}")
        size = 0
        for block in iter(lambda: response.read(min(BLOCK, item["size"] - size + 1)), b""):
            size += len(block)
            if size > item["size"]:
                raise ValueError(f"download exceeds locked size: {item['path']}")
            target.write(block)


def install(destination=None, root=ROOT):
    lock = read_lock(root)
    manifest = lock.manifest
    destination = _absolute(destination if destination is not None else Path(root) / "data/bench/cadgenbench")
    # Validate every declaration and every existing byte before creating files.
    _, missing = _scan(destination, manifest, set(OFFICIAL_FIXTURES))
    for item in missing:
        identifier, name = item["path"].split("/")
        with _directory(destination, create=True) as descriptor:
            with _fixture_directory(descriptor, identifier, create=True) as fixture:
                temporary = ".input-install-" + uuid.uuid4().hex
                opened = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                                 0o600, dir_fd=fixture)
                try:
                    with os.fdopen(opened, "wb") as target:
                        _download(item, target)
                        target.flush()
                        os.fsync(target.fileno())
                    with _read_regular(fixture, temporary) as source:
                        _verify(source, item)
                    try:
                        os.link(temporary, name, src_dir_fd=fixture, dst_dir_fd=fixture,
                                follow_symlinks=False)
                    except FileExistsError:
                        with _read_regular(fixture, name) as source:
                            _verify(source, item)
                finally:
                    os.unlink(temporary, dir_fd=fixture)
    return identity(destination, lock=lock)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="verify all inputs without network or writes")
    parser.add_argument("--destination", help="input directory (default: data/bench/cadgenbench)")
    args = parser.parse_args(argv)
    destination = args.destination or ROOT / "data/bench/cadgenbench"
    try:
        result = identity(destination, root=ROOT) if args.check else install(destination, root=ROOT)
    except Exception as exc:
        print(json.dumps({"status": "incomplete", "repository": REPOSITORY,
                          "revision": REVISION, "error": str(exc)}))
        return 1
    print(json.dumps({"status": "complete", **result}, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
