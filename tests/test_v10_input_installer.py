"""Pinned input installation with independent tiny payloads and no network."""
import ast
import copy
import hashlib
import importlib.util
import io
import json
from pathlib import Path
from urllib.request import Request

import pytest


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("owned_input_installer", ROOT / "scripts/install_inputs_v10.py")
installer = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(installer)
REAL_DOWNLOAD = installer._download


def git_blob(payload):
    return hashlib.sha1(f"blob {len(payload)}\0".encode() + payload).hexdigest()


@pytest.fixture
def small(tmp_path, monkeypatch):
    root = tmp_path / "source"
    (root / "infra").mkdir(parents=True)
    destination = tmp_path / "installed"
    monkeypatch.setattr(installer, "ROOT", root)
    monkeypatch.setattr(installer, "GENERATION_FIXTURES", ("901",))
    monkeypatch.setattr(installer, "EDITING_FIXTURES", ("902",))
    monkeypatch.setattr(installer, "OFFICIAL_FIXTURES", ("901", "902"))
    monkeypatch.setattr(installer, "DRAWING_COUNT", 1)
    monkeypatch.setattr(installer, "FILE_COUNT", 4)
    payloads = {"901/description.yaml": b"description: synthetic\ninput_files: [input.png]\n",
                "901/input.png": b"independently authored image placeholder\x00\xff",
                "902/description.yaml": b"description: synthetic edit\ninput_files: [input.step]\ntask_type: editing\n",
                "902/input.step": b"independently authored STEP placeholder"}
    manifest = {"schema_version": 1, "repository": installer.REPOSITORY,
                "revision": installer.REVISION,
                "fixtures": [{"id": "901", "task_type": "generation", "input_files": ["input.png"]},
                             {"id": "902", "task_type": "editing", "input_files": ["input.step"]}],
                "files": [{"path": name, "size": len(payload),
                           **({"git_blob_sha1": git_blob(payload)} if name.endswith(".yaml")
                              else {"sha256": hashlib.sha256(payload).hexdigest()})}
                          for name, payload in payloads.items()]}
    path = root / "infra/cadgenbench_inputs_v10.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    calls = []

    def download(item, output):
        calls.append(item["path"])
        output.write(payloads[item["path"]])

    monkeypatch.setattr(installer, "_download", download)
    return root, destination, manifest, payloads, calls


def write_lock(root, manifest):
    (root / "infra/cadgenbench_inputs_v10.json").write_text(json.dumps(manifest), encoding="utf-8")


def existing(destination, payloads):
    for name, payload in payloads.items():
        path = destination / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)


def tree(destination):
    return {str(path.relative_to(destination)): path.read_bytes()
            for path in destination.rglob("*") if path.is_file()}


def test_canonical_ids_match_the_existing_board_without_importing_its_runtime():
    module = ast.parse((ROOT / "scripts/run_manifest_v10.py").read_text())
    assignment = next(node for node in module.body if isinstance(node, ast.Assign)
                      and any(isinstance(target, ast.Name) and target.id == "OFFICIAL_FIXTURES"
                              for target in node.targets))
    namespace = {}
    exec(compile(ast.Module(body=[assignment], type_ignores=[]), "board IDs", "exec"), namespace)
    assert installer.OFFICIAL_FIXTURES == namespace["OFFICIAL_FIXTURES"]
    assert len(installer.OFFICIAL_FIXTURES) == 81
    assert len(installer.GENERATION_FIXTURES) == 49 and len(installer.EDITING_FIXTURES) == 32


def test_install_verifies_git_blob_and_lfs_hashes_then_returns_path_free_identity(small):
    root, destination, manifest, payloads, calls = small
    lock = installer.read_lock(root)
    detached = lock.manifest
    detached["revision"] = "mutable caller copy"
    assert lock.manifest == manifest
    result = installer.install(destination, root=root)
    assert calls == list(payloads)
    assert tree(destination) == payloads
    assert set(result) == {"schema_version", "repository", "revision", "lock_sha256", "fixtures", "files"}
    assert result["schema_version"] == 1 and result["revision"] == installer.REVISION
    assert result["lock_sha256"] == hashlib.sha256((root / "infra/cadgenbench_inputs_v10.json").read_bytes()).hexdigest()
    assert result["files"] == {name: hashlib.sha256(value).hexdigest() for name, value in payloads.items()}
    assert installer.identity(destination, lock=lock) == result
    assert not list(destination.rglob(".input-install-*"))


def test_resume_downloads_only_missing_files_and_never_replaces_existing_inodes(small):
    root, destination, _, payloads, calls = small
    first = next(iter(payloads))
    existing(destination, {first: payloads[first]})
    inode = (destination / first).stat().st_ino
    installer.install(destination, root=root)
    assert calls == [name for name in payloads if name != first]
    assert (destination / first).stat().st_ino == inode
    calls.clear()
    assert installer.install(destination, root=root)["files"]
    assert calls == []


def test_late_existing_mismatch_blocks_all_writes_and_network_before_preflight_finishes(small):
    root, destination, _, _, calls = small
    existing(destination, {"902/input.step": b"user data that must not be overwritten"})
    before = tree(destination)
    with pytest.raises(ValueError, match="mismatch"):
        installer.install(destination, root=root)
    assert tree(destination) == before and calls == []
    assert not (destination / "901").exists()


@pytest.mark.parametrize("mutation", [
    lambda m: m.update(schema_version=True),
    lambda m: m.update(repository="foreign/repository"),
    lambda m: m.update(revision="main"),
    lambda m: m.update(extra="foreign field"),
    lambda m: m["fixtures"].reverse(),
    lambda m: m["fixtures"][1].update(id="901"),
    lambda m: m["fixtures"][0].update(task_type="editing"),
    lambda m: m["fixtures"][0].update(input_files=["../target.step"]),
    lambda m: m["fixtures"][0].update(input_files=["input2.png", "input.png"]),
    lambda m: m["fixtures"][1].update(input_files=["input.step", "input2.step"]),
    lambda m: m["files"].reverse(),
    lambda m: m["files"].pop(),
    lambda m: m["files"][0].update(path="902/target.step"),
    lambda m: m["files"][0].update(path="/901/description.yaml"),
    lambda m: m["files"][0].update(size=True),
    lambda m: m["files"][0].update(size=0),
    lambda m: m["files"][0].update(size=-1),
    lambda m: m["files"][0].update(git_blob_sha1="Z" * 40),
    lambda m: m["files"][0].update(sha256="0" * 64),
    lambda m: m["files"][1].update(sha256="0" * 40),
    lambda m: m["files"][1].update(url="https://foreign.invalid/target.step"),
])
def test_malformed_or_foreign_lock_is_refused_before_writes(small, mutation):
    root, destination, original, _, calls = small
    manifest = copy.deepcopy(original)
    mutation(manifest)
    write_lock(root, manifest)
    with pytest.raises(ValueError):
        installer.install(destination, root=root)
    assert calls == [] and not destination.exists()


def test_duplicate_json_keys_are_refused(small):
    root, destination, _, _, calls = small
    path = root / "infra/cadgenbench_inputs_v10.json"
    path.write_text(path.read_text().replace('"schema_version": 1', '"schema_version": 1, "schema_version": 1'))
    with pytest.raises(ValueError, match="duplicate JSON key"):
        installer.install(destination, root=root)
    assert not destination.exists() and calls == []


@pytest.mark.parametrize("which", ["lock", "lock_ancestor", "destination", "destination_ancestor", "fixture", "file"])
def test_symlink_paths_and_ancestors_are_refused_without_fetching(small, tmp_path, which):
    root, destination, _, payloads, calls = small
    foreign = tmp_path / "foreign"
    foreign.mkdir()
    if which == "lock":
        lock = root / "infra/cadgenbench_inputs_v10.json"
        moved = foreign / "lock.json"
        lock.rename(moved)
        lock.symlink_to(moved)
    elif which == "lock_ancestor":
        (root / "infra").rename(foreign / "infra")
        (root / "infra").symlink_to(foreign / "infra", target_is_directory=True)
    elif which == "destination":
        destination.symlink_to(foreign, target_is_directory=True)
    elif which == "destination_ancestor":
        ancestor = tmp_path / "linked"
        ancestor.symlink_to(foreign, target_is_directory=True)
        destination = ancestor / "inputs"
    elif which == "fixture":
        destination.mkdir()
        (destination / "901").symlink_to(foreign, target_is_directory=True)
    else:
        (destination / "901").mkdir(parents=True)
        (foreign / "drawing.png").write_bytes(payloads["901/input.png"])
        (destination / "901/input.png").symlink_to(foreign / "drawing.png")
    with pytest.raises(ValueError, match="symlink|unsafe"):
        installer.install(destination, root=root)
    assert calls == []


@pytest.mark.parametrize("path", ["target.step", "901/target.step", "901/output.step", "901/scorer.py", "999/input.png"])
def test_undeclared_existing_paths_are_not_silently_accepted_or_deleted(small, path):
    root, destination, _, _, calls = small
    existing(destination, {path: b"user-owned foreign artifact"})
    before = tree(destination)
    with pytest.raises(ValueError, match="undeclared"):
        installer.install(destination, root=root)
    assert tree(destination) == before and calls == []


def test_standard_public_sidecars_are_preserved_but_not_fetched_or_receipted(small):
    root, destination, _, payloads, calls = small
    sidecars = {"README.md": b"public dataset readme", ".gitattributes": b"public attributes",
                ".cache/huggingface/download/902/input.step.metadata": b"cache metadata",
                "902/edit_description.txt": b"legacy instruction", "902/input.mesh.npz": b"starting mesh",
                **{f"902/renders/{view}.png": b"starting view" for view in ("front", "top", "right", "iso")}}
    existing(destination, sidecars)
    result = installer.install(destination, root=root)
    assert calls == list(payloads) and tree(destination) == {**sidecars, **payloads}
    assert set(result["files"]) == set(payloads)
    before = tree(destination)
    assert installer.identity(destination, root=root) == result
    assert tree(destination) == before


@pytest.mark.parametrize("name", ["README.md", ".gitattributes", ".cache", ".cache/huggingface/download/902/input.step.metadata",
                                "902/edit_description.txt", "902/input.mesh.npz", "902/renders", "902/renders/front.png"])
def test_standard_sidecar_symlinks_are_refused_before_writes_or_fetch(small, tmp_path, name):
    root, destination, _, _, calls = small
    target = tmp_path / "unowned"
    target.write_bytes(b"untouched")
    link = destination / name
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(target)
    with pytest.raises(ValueError, match="unsafe|symlink"):
        installer.install(destination, root=root)
    assert link.is_symlink() and target.read_bytes() == b"untouched" and calls == []


@pytest.mark.parametrize("name", ["901/edit_description.txt", "901/input.mesh.npz", "901/renders/front.png",
                                "902/renders/target.png", "902/renders/output.step", "902/renders/scorer.py",
                                ".cache/target.step", ".cache/scorer.py", ".cache/huggingface/download/999/input.png.metadata",
                                ".cache/huggingface/download/902/target.step.metadata"])
def test_sidecar_exceptions_do_not_accept_foreign_generation_or_target_paths(small, name):
    root, destination, _, _, calls = small
    existing(destination, {name: b"unowned foreign content"})
    before = tree(destination)
    with pytest.raises(ValueError, match="undeclared"):
        installer.install(destination, root=root)
    assert tree(destination) == before and calls == []


def test_abrupt_kill_staging_leftover_is_preserved_and_requires_explicit_cleanup(small):
    root, destination, _, _, calls = small
    leftover = "901/.input-install-" + "a" * 32
    existing(destination, {leftover: b"partial content of unknown ownership"})
    before = tree(destination)
    with pytest.raises(ValueError, match="undeclared"):
        installer.install(destination, root=root)
    assert tree(destination) == before and calls == []


def test_network_failure_cleans_partial_bytes_and_verified_files_resume(small, monkeypatch):
    root, destination, _, payloads, calls = small

    def interrupted(item, output):
        calls.append(item["path"])
        if item["path"] == "901/input.png":
            output.write(b"partial")
            raise OSError("connection interrupted")
        output.write(payloads[item["path"]])

    monkeypatch.setattr(installer, "_download", interrupted)
    with pytest.raises(OSError, match="interrupted"):
        installer.install(destination, root=root)
    assert tree(destination) == {"901/description.yaml": payloads["901/description.yaml"]}
    assert not list(destination.rglob(".input-install-*"))
    calls.clear()
    monkeypatch.setattr(installer, "_download", lambda item, output: (calls.append(item["path"]), output.write(payloads[item["path"]])))
    installer.install(destination, root=root)
    assert calls == [name for name in payloads if name != "901/description.yaml"]


@pytest.mark.parametrize("corruption", ["same_size", "truncated", "oversized"])
def test_unverified_download_is_never_published(small, monkeypatch, corruption):
    root, destination, _, payloads, _ = small
    payload = payloads["901/description.yaml"]
    bad = b"x" * len(payload) if corruption == "same_size" else payload[:-1] if corruption == "truncated" else payload + b"x"
    monkeypatch.setattr(installer, "_download", lambda item, output: output.write(bad))
    with pytest.raises(ValueError, match="mismatch"):
        installer.install(destination, root=root)
    assert tree(destination) == {} and not list(destination.rglob(".input-install-*"))


def test_atomic_install_refuses_a_racing_existing_file_without_overwrite(small, monkeypatch):
    root, destination, _, payloads, _ = small

    def racing(item, output):
        output.write(payloads[item["path"]])
        (destination / item["path"]).write_bytes(b"racing user file")

    monkeypatch.setattr(installer, "_download", racing)
    with pytest.raises(ValueError, match="mismatch"):
        installer.install(destination, root=root)
    assert (destination / "901/description.yaml").read_bytes() == b"racing user file"
    assert not list(destination.rglob(".input-install-*"))


def test_offline_cli_check_has_no_network_or_filesystem_writes(small, monkeypatch, capsys):
    root, destination, _, payloads, calls = small
    existing(destination, payloads)
    before = tree(destination)
    monkeypatch.setattr(installer, "build_opener", lambda *args: pytest.fail("offline check attempted network"))
    assert installer.main(["--check", "--destination", str(destination)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "complete" and result["fixtures"] == ["901", "902"]
    assert calls == [] and tree(destination) == before
    absent = destination.parent / "absent"
    assert installer.main(["--check", "--destination", str(absent)]) == 1
    assert json.loads(capsys.readouterr().out)["status"] == "incomplete"
    assert not absent.exists() and calls == []


def test_subset_identity_is_offline_and_keeps_canonical_order(small):
    root, destination, _, payloads, calls = small
    existing(destination, {name: payload for name, payload in payloads.items() if name.startswith("902/")})
    receipt = installer.identity(destination, root=root, fixtures=["902"])
    assert receipt["fixtures"] == ["902"] and set(receipt["files"]) == {"902/description.yaml", "902/input.step"}
    assert calls == []
    with pytest.raises(ValueError, match="incomplete"):
        installer.identity(destination, root=root)
    for selection in ([], ["902", "902"], ["foreign"], [902]):
        with pytest.raises(ValueError):
            installer.identity(destination, root=root, fixtures=selection)


def test_redirects_preserve_the_pin_or_official_hash_verified_lfs_storage(small):
    _, _, manifest, _, _ = small
    plain, lfs = manifest["files"][:2]
    for item in (plain, lfs):
        installer._source_url(installer._url(item), item)
        installer._source_url(f"https://huggingface.co/api/resolve-cache/datasets/{installer.REPOSITORY}/{installer.REVISION}/{item['path']}", item)
        encoded = item["path"].replace("/", "%2F")
        url = f"https://huggingface.co/api/resolve-cache/datasets/{installer.REPOSITORY}/{installer.REVISION}/{encoded}"
        request = installer._PinnedRedirect(item).redirect_request(Request(installer._url(item)), None, 302, "redirect", {}, url)
        assert request.full_url == url
        with pytest.raises(ValueError, match="immutable pin"):
            installer._source_url(url.replace(encoded, encoded.replace("%2F", "%2Ftarget%2F")), item)
        for host in ("cdn-lfs-us-1.hf.co", "cas-bridge.xethub.hf.co", "us.aws.cdn.hf.co"):
            if item is lfs:
                installer._source_url(f"https://{host}/opaque-signed-storage?token=synthetic", item)
            else:
                with pytest.raises(ValueError):
                    installer._source_url(f"https://{host}/opaque", item)
        for url in (installer._url(item).replace(installer.REVISION, "main"),
                    "https://foreign.invalid/payload", "http://huggingface.co/payload",
                    "https://user:password@huggingface.co/payload", "https://huggingface.co:444/payload",
                    "http://us.aws.cdn.hf.co/opaque", "https://us.aws.cdn.hf.co.foreign.invalid/opaque",
                    "https://foreign-us.aws.cdn.hf.co/opaque", "https://us.aws.cdn.hf.co:444/opaque"):
            with pytest.raises(ValueError):
                installer._PinnedRedirect(item).redirect_request(Request(installer._url(item)), None, 302, "redirect", {}, url)


def test_download_checks_final_source_and_bounds_the_response(small, monkeypatch):
    _, _, manifest, payloads, _ = small
    item = manifest["files"][0]

    class Response(io.BytesIO):
        status = 200

        def geturl(self):
            return installer._url(item)

    class Opener:
        def open(self, request, timeout):
            assert request.full_url == installer._url(item) and timeout == installer.NETWORK_TIMEOUT
            return Response(payloads[item["path"]] + b"excess")

    monkeypatch.setattr(installer, "build_opener", lambda *args: Opener())
    with pytest.raises(ValueError, match="locked size"):
        REAL_DOWNLOAD(item, io.BytesIO())
    monkeypatch.setattr(Response, "geturl", lambda self: installer._url(item).replace(installer.REVISION, "main"))
    with pytest.raises(ValueError, match="immutable pin"):
        REAL_DOWNLOAD(item, io.BytesIO())
