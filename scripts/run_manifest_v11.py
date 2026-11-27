"""File-backed provenance for a single, unselected benchmark run."""
from __future__ import annotations

import hashlib
import importlib.metadata
import json
import os
import platform
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from cadai.v11.source_imports import pin_scripts
pin_scripts(Path(__file__).resolve().parents[1])
from cadai.v11.native_runtime import NativeRuntimeError, installed_inventory, validate_expected
from cadai.v11.runtime_evidence import verify_native_evidence

OFFICIAL_FIXTURES = tuple(str(n) for n in range(101, 151) if n != 144) + (
    "201", "202", "203", "204", "205", "206", "207", "208", "209",
    "211", "212", "214", "215", "217", "218", "224", "225", "229",
    "230", "231", "238", "240", "241", "242", "243", "244", "245",
    "246", "247", "248", "249", "250")


def validated_environment(environment):
    env = dict(environment)
    if sys.flags.optimize or env.get("PYTHONOPTIMIZE") not in (None, "", "0"):
        raise ValueError("validated runs require Python assertions; refuse PYTHONOPTIMIZE")
    if env.get("V7_HOLECHART") not in (None, "", "0"):
        raise ValueError("validated v11 runs refuse the unbound legacy V7_HOLECHART runtime")
    seed = env.setdefault("PYTHONHASHSEED", "0")
    if not seed.isdecimal() or not 0 <= int(seed) <= 4294967295:
        raise ValueError("validated runs require a fixed numeric PYTHONHASHSEED")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    coaching = {"HARNESS_DIMS", "HARNESS_BRIEF", "HARNESS_NOTES",
                "HARNESS_FIXTURE_NOTES", "HARNESS_ALLOW_BRIEF"}
    forbidden = [k for k in coaching if env.get(k)
                 and not (k == "HARNESS_ALLOW_BRIEF" and env[k] == "0")]
    if forbidden:
        raise ValueError("validated runs refuse fixture coaching: " + ", ".join(sorted(forbidden)))
    for key in coaching:
        env.pop(key, None)
    return env


def model_matches(observed, configured):
    if not observed or not isinstance(configured, str) or not configured:
        return False
    pattern = re.escape(configured) + r"(?:-\d{8})?"
    return all(isinstance(model, str) and re.fullmatch(pattern, model) for model in observed)


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def fingerprint(value):
    payload = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(payload).hexdigest()


def native_driver(config):
    if config.get("runner", "run_v11_api.py") != "run_v11_api.py":
        raise ValueError("V11 boards require the shared native API runner")
    return True


def execution_root(root, config):
    if config.get("source_execution") == "snapshot":
        return contained_path(root, f"results/boards/{config['tag']}/source")
    return Path(root)


def tool_cache_path(root, config):
    return contained_path(root, f"results/boards/{config['tag']}/tools.json")


def source_pythonpath(source):
    return os.pathsep.join((str(Path(source) / "src"), str(Path(source) / "vendor_v10")))


def fixture_reader(root, config, *, archived=False):
    if not archived:
        from scripts.fixture_inputs_v11 import fixture_inputs
        return fixture_inputs
    import runpy
    return runpy.run_path(str(execution_root(root, config) / "scripts/fixture_inputs_v11.py"))["fixture_inputs"]


def official_input_identity(root, bench, config, fixtures=None, *, archived=False):
    """Verify only explicitly board-bound inputs using that board's source pin."""
    pin = config.get("official_input_source")
    if pin is None:
        return None
    import runpy

    source = execution_root(root, config) if archived else Path(root)
    installer = runpy.run_path(str(source / "scripts/install_inputs_v11.py"))
    lock = installer["read_lock"](root=source)
    metadata = lock.manifest
    if pin != {key: metadata[key] for key in ("repository", "revision")}:
        raise ValueError("board official input source differs from its locked pin")
    selected = config["fixtures"] if fixtures is None else fixtures
    return installer["identity"](Path(bench), lock=lock, fixtures=selected, root=source)


def official_input_subset(receipt, fixtures):
    """Retain the exact path-free installer receipt shape for a fixture subset."""
    keys = {"schema_version", "repository", "revision", "lock_sha256", "fixtures", "files"}
    if (not isinstance(receipt, dict) or set(receipt) != keys
            or type(receipt.get("schema_version")) is not int or receipt["schema_version"] != 1
            or not isinstance(receipt.get("repository"), str) or not receipt["repository"]
            or not isinstance(receipt.get("revision"), str) or re.fullmatch(r"[0-9a-f]{40}", receipt["revision"]) is None
            or not isinstance(receipt.get("lock_sha256"), str) or re.fullmatch(r"[0-9a-f]{64}", receipt["lock_sha256"]) is None
            or not isinstance(receipt.get("fixtures"), list)
            or any(not isinstance(fx, str) or fx not in OFFICIAL_FIXTURES for fx in receipt["fixtures"])
            or len(set(receipt["fixtures"])) != len(receipt["fixtures"])
            or not isinstance(receipt.get("files"), dict)
            or any(not isinstance(name, str) or not isinstance(digest, str)
                   or re.fullmatch(r"[0-9a-f]{64}", digest) is None
                   for name, digest in receipt["files"].items())):
        raise ValueError("board is missing its official input receipt")
    selected = set(fixtures)
    if len(selected) != len(fixtures) or not selected or not selected <= set(receipt["fixtures"]):
        raise ValueError("official input subset is outside this board")
    return {**receipt, "fixtures": [fx for fx in receipt["fixtures"] if fx in selected],
            "files": {name: digest for name, digest in receipt["files"].items()
                      if name.split("/", 1)[0] in selected}}


def driver_command(root, executable, config, fx, dest):
    runner = config.get("runner", "run_v11_api.py")
    if runner != "run_v11_api.py":
        raise ValueError("unsupported v11 board runner")
    command = [executable, str(execution_root(root, config) / "scripts" / runner)]
    if config.get("source_execution") == "snapshot":
        command += ["--bench", str(Path(root) / "data/bench/cadgenbench"),
                    "--tool-cache", str(tool_cache_path(root, config))]
    native_driver(config)
    if config.get("provider") not in ("openai", "anthropic"):
        raise ValueError("native board needs an explicit provider")
    command += ["--provider", config["provider"],
                "--max-output-tokens", str(config["max_output_tokens"]),
                "--detail", config["detail"],
                "--tool-timeout", str(config["tool_wait_interval"])]
    return command + ["--fixture", fx, "--prompt", config["prompt"],
                      "--effort", config["effort"], "--model", config["model"],
                      "--out", str(dest), "--timeout", str(config["timeout_seconds"]),
                      "--max-turns", str(config["max_turns"])]


def driver_result_key(config):
    native_driver(config)
    return "api_results"


def hash_file(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for block in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def contained_path(base, name, *, allow_symlinks=False):
    """Accept canonical relative paths within a specific artifact boundary."""
    if (not isinstance(name, str) or not name or "\\" in name
            or ":" in name or name != PurePosixPath(name).as_posix()
            or PurePosixPath(name).is_absolute()
            or any(part in (".", "..") for part in name.split("/"))):
        raise ValueError(f"noncanonical relative path: {name!r}")
    base = Path(base).resolve()
    path = base / name
    if not path.resolve().is_relative_to(base):
        raise ValueError(f"path escapes its artifact boundary: {name}")
    if not allow_symlinks:
        current = base
        for part in PurePosixPath(name).parts:
            current /= part
            if current.is_symlink():
                raise ValueError(f"artifact path contains a symlink: {name}")
    return path


def artifact_path(root, name, tag, fx):
    prefix = f"results/{tag}_{fx}/"
    log = f"results/boards/{tag}/logs/{fx}.log"
    if not isinstance(name, str) or not (name.startswith(prefix) or name == log):
        raise ValueError(f"artifact is outside fixture {fx}: {name!r}")
    return contained_path(root, name)


def source_file_allowed(path):
    parts = path.parts
    name = path.name.lower()
    return (not any(part.startswith(".") or part in ("__pycache__", "node_modules") for part in parts)
            and path.suffix.lower() not in (".pyc", ".pyo", ".pem", ".key", ".p12", ".pfx", ".env")
            and not name.startswith(("env.", "secrets.", "credentials.", "id_rsa", "id_ed25519"))
            and not name.endswith(".env"))


def source_names(root):
    scope = ("scripts", "src", "prompts", "skills_ext", "infra", "pyproject.toml", "uv.lock")
    names = git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", *scope)
    return [name for name in names.split("\0") if name and source_file_allowed(PurePosixPath(name))]


def source_paths(root):
    # Runtime source only: never copy credentials, datasets or prior results.
    root = Path(root).resolve()
    paths = []
    for name in source_names(root):
        path = contained_path(root, name)
        if path.is_file():
            paths.append(path)
    # The ignored vendor package is inventoried explicitly, using runtime and
    # resource extensions rather than copying arbitrary ignored local files.
    suffixes = {".py", ".pyi", ".json", ".yaml", ".yml", ".toml", ".txt", ".md",
                ".rst", ".html", ".css", ".js", ".svg", ".png", ".jpg", ".jpeg",
                ".ttf", ".woff", ".woff2", ".so", ".pyd", ".dll", ".dylib"}
    for package in ("build123d_mcp", "cadgenbench"):
        vendor = contained_path(root, f"vendor_v10/{package}")
        if vendor.is_dir():
            for path in vendor.rglob("*"):
                rel = path.relative_to(vendor)
                path = contained_path(vendor, rel.as_posix())
                if source_file_allowed(rel) and (path.suffix.lower() in suffixes or path.name in ("LICENSE", "COPYING")):
                    if path.is_file():
                        paths.append(path)
    return sorted(set(paths))


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], text=True)


def source_diff(root):
    # Include deletions as well as files that still exist in the snapshot.
    names = [f":(literal){name}" for name in source_names(root)]
    if not names:
        return ""
    return git(root, "diff", "HEAD", "--", *names)


def environment_flags(env):
    prefixes = ("HARNESS_", "V7_", "V10_", "V11_", "BUILD123D_", "CADGENBENCH_", "DYLD_", "LD_")
    names = {k for k in env if k.startswith(prefixes)}
    names.update(k for k in ("PYTHONPATH", "PYTHONHOME", "PYTHONUSERBASE", "PYTHONNOUSERSITE",
                            "PYTHONOPTIMIZE", "PYTHONHASHSEED", "PYTHONDONTWRITEBYTECODE", "DISPLAY",
                            "ENABLE_TOOL_SEARCH", "MAX_THINKING_TOKENS",
                            "CLAUDE_CODE_EFFORT_LEVEL", "CLAUDE_CODE_MAX_OUTPUT_TOKENS",
                            "MCP_TOOL_TIMEOUT", "MCP_TIMEOUT",
                            "CLAUDE_CODE_MCP_TOOL_IDLE_TIMEOUT", "CLAUDE_CODE_MCP_AUTO_BACKGROUND_MS",
                            "ANTHROPIC_MODEL", "ANTHROPIC_DEFAULT_OPUS_MODEL",
                            "ANTHROPIC_DEFAULT_SONNET_MODEL", "ANTHROPIC_DEFAULT_HAIKU_MODEL") if k in env)
    flags = {}
    for name in sorted(names):
        if any(term in name.upper() for term in ("KEY", "TOKEN", "SECRET", "PASSWORD", "AUTH")) and name not in ("MAX_THINKING_TOKENS", "CLAUDE_CODE_MAX_OUTPUT_TOKENS"):
            flags[name] = {"value_sha256": hashlib.sha256(env[name].encode()).hexdigest()}
        else:
            flags[name] = env[name]
    for name in ("ANTHROPIC_BASE_URL", "OPENAI_BASE_URL", "OPENAI_ORG_ID", "OPENAI_PROJECT_ID",
                 "ANTHROPIC_CUSTOM_HEADERS", "OPENAI_CUSTOM_HEADERS", "PATH",
                 "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY",
                 "http_proxy", "https_proxy", "all_proxy", "no_proxy",
                 "SSL_CERT_FILE", "SSL_CERT_DIR"):
        if name in env:
            flags[name] = {"value_sha256": hashlib.sha256(env[name].encode()).hexdigest()}
    return flags


def dependency_hashes():
    dependencies = []
    for dist in importlib.metadata.distributions():
        files = {}
        for item in dist.files or ():
            # Skip mutable bytecode; hash installed source, metadata and binaries.
            if "__pycache__" in item.parts or item.suffix in (".pyc", ".pyo"):
                continue
            path = Path(dist.locate_file(item))
            if path.is_file():
                files[str(item)] = hash_file(path)
        dependencies.append({"name": dist.metadata["Name"], "version": dist.version,
                             "files_sha256": fingerprint(files), "files": files})
    return sorted(dependencies, key=lambda item: (item["name"].lower(), item["version"],
                                                 item["files_sha256"]))


def capture_provenance(root, bench, config, env, *, source_provenance=None):
    if source_provenance is None:
        paths = source_paths(root)
        files = {path.relative_to(root).as_posix(): hash_file(path) for path in paths}
        scope = ("scripts", "src", "prompts", "skills_ext", "infra", "pyproject.toml", "uv.lock")
        patch = source_diff(root)
        git_record = {"head": git(root, "rev-parse", "HEAD").strip(),
                      "source_status": git(root, "status", "--porcelain", "--", *scope),
                      "dirty_diff_sha256": hashlib.sha256(patch.encode()).hexdigest()}
    else:
        board = contained_path(root, f"results/boards/{config['tag']}")
        if (config.get("source_execution") != "snapshot"
                or source_provenance.get("config") != config
                or not verify_snapshot(board, source_provenance)):
            raise ValueError("execution source snapshot is missing, writable or changed")
        files = dict(source_provenance["source_files"])
        git_record = dict(source_provenance["git"])
    if not any(name.startswith("vendor_v10/build123d_mcp/") for name in files):
        raise ValueError("vendored build123d-mcp missing; bootstrap before preparing a run")
    inputs = {}
    tasks = {}
    official_inputs = official_input_identity(root, bench, config,
                                              archived=source_provenance is not None)
    fixture_inputs = fixture_reader(root, config, archived=source_provenance is not None)
    for fx in config["fixtures"]:
        directory = (bench / fx).resolve()
        drawings, step, _, is_edit = fixture_inputs(directory)
        tasks[fx] = "edit" if is_edit else "gen"
        visible = list(drawings)
        if is_edit:
            visible.append(step)
        description, legacy = directory / "description.yaml", directory / "edit_description.txt"
        if description.is_file():
            visible.append(description)
        if legacy.is_file():
            # Historical diagnostics retain their original census. Official
            # boards bind a legacy sidecar only when it supplies edit text.
            if official_inputs is None:
                visible.append(legacy)
            elif is_edit:
                import yaml
                metadata = yaml.safe_load(description.read_text(encoding="utf-8")) if description.is_file() else {}
                if not str((metadata or {}).get("description") or "").strip():
                    visible.append(legacy)
        inputs[fx] = {path.relative_to(directory).as_posix(): hash_file(path)
                      for path in sorted(set(visible))}
    if official_inputs is not None:
        consumed = {fx + "/" + name: digest for fx, files in inputs.items()
                    for name, digest in files.items()}
        if consumed != official_inputs["files"]:
            raise ValueError("declared model inputs differ from the official input lock")
    native_runtime = installed_inventory()
    validate_expected(native_runtime)
    overrides = {"BUILD123D_IN_PROCESS": "1", "PYTHONPATH": source_pythonpath(execution_root(root, config)),
                 "V11_NATIVE_EXPECTED_SHA256": fingerprint(native_runtime),
                 "HARNESS_DIMS": None, "HARNESS_BRIEF": None}
    if config.get("source_execution") == "snapshot":
        overrides.update(HARNESS_TOOL_CACHE=str(tool_cache_path(root, config)),
                         PYTHONDONTWRITEBYTECODE="1")
    return {"config": config,
            "git": git_record,
            "source_files": files,
            "vendor_source_sha256": fingerprint({k: v for k, v in files.items() if k.startswith("vendor_v10/")}),
            "python": {"executable": sys.executable, "version": sys.version,
                       "executable_sha256": hash_file(sys.executable),
                       "platform": platform.platform()},
            "dependencies": dependency_hashes(),
            "native_runtime": native_runtime,
            "claude_binaries": None,
            "environment_flags": environment_flags(env),
            "driver_overrides": overrides,
            "inputs": inputs, "input_tasks": tasks, "official_inputs": official_inputs,
            "official_fixtures": list(OFFICIAL_FIXTURES)}


def snapshot_source(root, board, provenance):
    snapshot = contained_path(board, "source")
    for name, expected in provenance["source_files"].items():
        source = contained_path(root, name)
        destination = contained_path(snapshot, name)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)
        shutil.copymode(source, destination)
        if hash_file(destination) != expected:
            raise ValueError(f"source changed while snapshotting: {name}")
    patch = source_diff(root)
    if hashlib.sha256(patch.encode()).hexdigest() != provenance["git"]["dirty_diff_sha256"]:
        raise ValueError("dirty source changed while snapshotting")
    contained_path(board, "source.patch").write_bytes(patch.encode())
    # Code is read-only; caches and fixture artifacts live outside this tree.
    for path in snapshot.rglob("*"):
        if path.is_file():
            path.chmod(0o555 if path.stat().st_mode & 0o111 else 0o444)
    for path in sorted((path for path in snapshot.rglob("*") if path.is_dir()),
                       key=lambda path: len(path.parts), reverse=True):
        path.chmod(0o555)
    snapshot.chmod(0o555)
    contained_path(board, "source.patch").chmod(0o444)


def verify_snapshot(board, provenance):
    try:
        snapshot = contained_path(board, "source")
        files = provenance["source_files"]
        directories = {"."}
        for name in files:
            directories.update(parent.as_posix() for parent in PurePosixPath(name).parents)
        actual = set()
        sealed = provenance.get("config", {}).get("source_execution") == "snapshot"
        for path in (snapshot, *snapshot.rglob("*")):
            if path.is_symlink() or sealed and path.stat().st_mode & 0o222:
                return False
            name = path.relative_to(snapshot).as_posix()
            if path.is_file():
                actual.add(name)
            elif not path.is_dir() or name not in directories:
                return False
        if actual != set(files):
            return False
        for name, expected in provenance["source_files"].items():
            path = contained_path(snapshot, name)
            if not path.is_file() or hash_file(path) != expected:
                return False
        patch = contained_path(board, "source.patch")
        return patch.is_file() and hash_file(patch) == provenance["git"]["dirty_diff_sha256"]
    except (OSError, ValueError):
        return False


def verify_tool_cache(board, expected):
    try:
        path = contained_path(board, "tools.json")
        return (isinstance(expected, str) and len(expected) == 64
                and path.is_file() and not path.stat().st_mode & 0o222
                and hash_file(path) == expected)
    except (OSError, ValueError):
        return False


def read_manifest(path):
    return read_manifest_with_hash(path)[0]


def read_manifest_with_hash(path):
    path = Path(path)
    if path.is_symlink():
        raise ValueError("run manifest must not be a symlink")
    if not path.exists():
        return None, None
    payload = path.read_bytes()
    manifest = json.loads(payload)
    if not isinstance(manifest, dict) or manifest.get("schema_version") != 1:
        raise ValueError("unsupported or unversioned run manifest")
    if fingerprint(manifest["provenance"]) != manifest["provenance_sha256"]:
        raise ValueError("run manifest provenance hash is inconsistent")
    return manifest, hashlib.sha256(payload).hexdigest()


def save_manifest(path, manifest):
    path = contained_path(path.parent, path.name)
    temporary = path.with_suffix(".json.tmp")
    contained_path(path.parent, temporary.name)
    temporary.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def api_evidence(path, provider):
    # Model identity comes from full native responses, never config/tool text.
    from cadai.v11.provider_protocol import ProtocolError, TurnIdentityGuard, native_refusal
    guard = TurnIdentityGuard()
    models, results, ids = set(), [], set()
    compactions = []
    failed_compaction = None
    preserved_history = None
    previous_raw = None
    completion = None
    if path.is_symlink():
        raise ValueError("native transcript must not be a symlink")
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            event = json.loads(line)
            if not isinstance(event, dict) or event.get("provider") != provider or completion is not None:
                raise ValueError("malformed or mixed-provider native transcript")
            if event.get("kind") == "driver_completed":
                if failed_compaction is not None or preserved_history is not None:
                    raise ValueError("unresolved compaction fallback evidence")
                completion = event.get("status")
                continue
            if event.get("kind") == "compaction_kept_history":
                if (failed_compaction is None or preserved_history is not None
                        or event.get("response_id") != failed_compaction["response"]["id"]
                        or type(event.get("input_tokens")) is not int or event["input_tokens"] < 0
                        or event.get("context_limit") != 1000000
                        or type(event.get("max_output_tokens")) is not int or event["max_output_tokens"] <= 0
                        or event["input_tokens"] + event["max_output_tokens"] + 32768 >= 1000000):
                    raise ValueError("invalid compaction fallback decision")
                preserved_history = event
                continue
            raw = event.get("response")
            if event.get("kind") == "compaction":
                from cadai.v11.context import summary_block
                if (provider != "anthropic" or not isinstance(raw, dict)
                        or failed_compaction is not None):
                    raise ValueError("unsupported compaction evidence")
                try:
                    guard.validate_native(raw, provider)
                    if (raw.get("stop_reason") == "max_tokens" and raw.get("content") == []
                            and re.fullmatch(r"claude-opus-5-5(?:-\d{8})?", raw.get("model", ""))
                            and raw.get("type") == "message" and raw.get("role") == "assistant"
                            and previous_raw is not None):
                        failed_compaction = event
                    else:
                        summary_block(raw)
                except (RuntimeError, ProtocolError) as exc:
                    raise ValueError(str(exc)) from exc
                if raw["id"] in ids:
                    raise ValueError("replayed compaction evidence")
                ids.add(raw["id"])
                models.add(raw["model"])
                compactions.append({"kind": "compaction", "id": raw["id"], "model": raw["model"],
                                    "stop_reason": raw["stop_reason"]})
                continue
            if failed_compaction is not None:
                from cadai.v11.request_journal import reconstruct, encoded
                import hashlib
                if preserved_history is None:
                    raise ValueError("missing compaction fallback decision")
                try:
                    summarized = reconstruct(path.parent, failed_compaction["request"])
                    continued = reconstruct(path.parent, event["request"])
                except (OSError, KeyError, TypeError, ValueError) as exc:
                    raise ValueError("missing or changed fallback request evidence") from exc
                messages = continued.get("messages", [])
                prefix = summarized.get("messages", [])
                boundary = len(prefix)
                from cadai.v11.providers import valid_workflow_updates
                if (any(summarized.get(key) != continued.get(key) for key in ("model", "system", "tools"))
                        or not prefix or len(messages) < boundary + 2 or messages[:boundary] != prefix
                        or messages[boundary] != {"role": "assistant", "content": previous_raw.get("content")}
                        or messages[boundary + 1].get("role") != "user"
                        or not valid_workflow_updates(messages[boundary + 2:], continued.get("tools", []))
                        or hashlib.sha256(encoded(messages)).hexdigest() != preserved_history.get("preserved_messages_sha256")
                        or continued.get("max_tokens") != preserved_history["max_output_tokens"]):
                    raise ValueError("compaction fallback changed preserved history")
                failed_compaction = preserved_history = None
            if (not isinstance(raw, dict) or type(event.get("turn")) is not int
                    or event["turn"] != len(results) + 1
                    or any(not isinstance(raw.get(key), str) or not raw[key].strip()
                           for key in ("id", "model")) or raw["id"] in ids):
                raise ValueError("native response lacks unique, sequential model evidence")
            refusal = native_refusal(raw, provider)
            if refusal is not None:
                raise ValueError(refusal)
            try:
                guard.validate_native(raw, provider)
            except ProtocolError as exc:
                raise ValueError(str(exc)) from exc
            if provider == "openai":
                blocks, status = raw.get("output"), raw.get("status")
                if raw.get("object") != "response" or status not in ("completed", "incomplete"):
                    raise ValueError("unsupported OpenAI response evidence")
                if not isinstance(blocks, list) or any(not isinstance(b, dict) for b in blocks):
                    raise ValueError("native response content is malformed")
                calls = [b for b in blocks if b.get("type") == "function_call"]
                if calls and (status != "completed" or any(b.get("status") == "incomplete" for b in calls)):
                    raise ValueError("incomplete OpenAI tool turn in native evidence")
            elif provider == "anthropic":
                blocks, status = raw.get("content"), raw.get("stop_reason")
                if (raw.get("type") != "message" or raw.get("role") != "assistant"
                        or status not in ("end_turn", "max_tokens", "stop_sequence", "tool_use")):
                    raise ValueError("unsupported Anthropic response evidence")
                if not isinstance(blocks, list) or any(not isinstance(b, dict) for b in blocks):
                    raise ValueError("native response content is malformed")
                calls = [b for b in blocks if b.get("type") == "tool_use"]
                if bool(calls) != (status == "tool_use"):
                    raise ValueError("incomplete Anthropic tool turn in native evidence")
            else:
                raise ValueError("unsupported native provider")
            ids.add(raw["id"])
            models.add(raw["model"])
            results.append({"turn": event["turn"], "id": raw["id"], "model": raw["model"], "stop_reason": status})
            previous_raw = raw
    if failed_compaction is not None or preserved_history is not None:
        raise ValueError("unresolved compaction fallback evidence")
    if (not isinstance(completion, dict) or type(completion.get("turns")) is not int
            or completion["turns"] != len(results)
            or completion.get("models_observed") != sorted(models)):
        raise ValueError("native transcript lacks matching driver completion evidence")
    for key in ("provider_protocol_failure", "provider_refusal"):
        if key not in completion or completion[key] is not None:
            raise ValueError("native transcript records missing or failed provider evidence")
    if any(completion.get(key) is not None for key in
           ("model_identity_failure", "terminal_infrastructure_failure")):
        raise ValueError("native transcript records a terminal execution failure")
    results.extend(compactions)
    results.append({"kind": "driver_completed", "status_sha256": fingerprint(completion)})
    terminal = bool(ids) and completion.get("complete") is True and completion.get("interrupted") is False
    return terminal, results, sorted(models)


def request_journal_evidence(work, config):
    """Bind every settled main/summary response to its complete SDK dispatch.

    This verifies the local archived request/response chain, not provider HTTP
    delivery, billing, or geometric approval. No provider call is made.
    """
    from cadai.v11.context import COMPACTION_EFFORT, usage_counts
    from cadai.v11.request_journal import reconstruct
    native_driver(config)
    work = Path(work)
    path = contained_path(work, "provider-requests.jsonl")
    receipts = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    events = [json.loads(line) for line in contained_path(work, "api.jsonl").read_text(encoding="utf-8").splitlines()]
    responses = [event for event in events if isinstance(event, dict) and "response" in event]
    if not receipts or len(receipts) != len(responses):
        raise ValueError("provider request journal has missing or unresolved dispatches")
    prompt = contained_path(work, "system.txt").read_text(encoding="utf-8")
    provider, declared_tools, previous = config["provider"], None, None
    blobs = set()
    for number, (receipt, event) in enumerate(zip(receipts, responses), 1):
        if (not isinstance(receipt, dict) or type(receipt.get("schema_version")) is not int
                or receipt["schema_version"] != 1 or receipt.get("provider") != provider
                or type(receipt.get("request")) is not int or receipt["request"] != number
                or type(receipt.get("time_ns")) is not int or receipt["time_ns"] <= 0
                or event.get("provider") != provider or event.get("request") != receipt):
            raise ValueError("provider response lacks its exact sequential request receipt")
        request = reconstruct(work, receipt)
        raw = event["response"]
        if (not isinstance(raw, dict) or request.get("model") != config["model"]
                or not model_matches([raw.get("model")], config["model"])):
            raise ValueError("provider request/response model differs from the draw")
        usage = raw.get("usage")
        if not isinstance(usage, dict):
            raise ValueError("settled provider response lacks token accounting")
        rows = usage.get("iterations") or [usage]
        if (not isinstance(rows, list) or any(not isinstance(row, dict)
                or any(type(value) is not int or value < 0 for key, value in row.items()
                       if key in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
                or not {"input_tokens", "output_tokens"} <= row.keys() for row in rows)):
            raise ValueError("settled provider response has invalid token accounting")
        usage_counts(usage)
        tools = request.get("tools")
        if not isinstance(tools, list):
            raise ValueError("provider request lacks its static tool schema")
        if declared_tools is not None and tools != declared_tools:
            raise ValueError("provider tool schemas changed during the draw")
        declared_tools = tools
        summary = event.get("kind") == "compaction"
        if provider == "anthropic":
            expected_effort = COMPACTION_EFFORT if summary else config["effort"]
            extra = request.get("extra_body") or {}
            if (request.get("system") != prompt or request.get("max_tokens") != config["max_output_tokens"]
                    or not isinstance(request.get("messages"), list) or not request["messages"]
                    or (extra.get("output_config") or {}).get("effort") != expected_effort
                    or summary != ("compaction" in extra)):
                raise ValueError("Anthropic dispatch changed the prompt or quality controls")
        elif provider == "openai":
            if (summary or request.get("instructions") != prompt
                    or request.get("max_output_tokens") != config["max_output_tokens"]
                    or (request.get("reasoning") or {}).get("effort") != config["effort"]
                    or not isinstance(request.get("input"), list) or not request["input"]
                    or request.get("previous_response_id") != previous):
                raise ValueError("OpenAI dispatch changed prompt, quality or response chain")
        else:
            raise ValueError("unsupported native journal provider")
        if not summary:
            previous = raw["id"]
        for reference in receipt["arguments"].values():
            blobs.update(reference.get("items", [reference.get("blob")]))
    return {"dispatches": len(receipts), "blobs": sorted("provider-request-blobs/" + digest + ".json" for digest in blobs)}


def driver_evidence(work, config):
    native_driver(config)
    return api_evidence(contained_path(work, "api.jsonl"), config["provider"])


def read_driver_status(root, tag, fx, config, expected_hash=None, *, _archived=False):
    if config.get("source_execution") == "snapshot" and not _archived:
        response = archived_check(root, config, {"operation": "driver_status", "tag": tag,
                                  "fixture": fx, "expected_hash": expected_hash})
        if not isinstance(response, dict) or not isinstance(response.get("status"), dict):
            raise ValueError("archived driver status validation failed")
        return response["status"]
    path = artifact_path(root, f"results/{tag}_{fx}/driver-status.json", tag, fx)
    payload = path.read_bytes()
    if expected_hash is not None and hashlib.sha256(payload).hexdigest() != expected_hash:
        raise ValueError("driver status changed")
    status = json.loads(payload)
    expected = {"schema_version": 1, "fixture": fx, "model": config["model"],
                "effort": config["effort"], "max_turns": config["max_turns"],
                "timeout_seconds": config["timeout_seconds"], "driver_completed": True}
    if (not isinstance(status, dict) or any(status.get(key) != value for key, value in expected.items())
            or type(status.get("schema_version")) is not int
            or status.get("driver_completed") is not True
            or type(status.get("max_turns")) is not int
            or type(status.get("timeout_seconds")) is not int
            or type(status.get("deadline_reached")) is not bool
            or type(status.get("gate_passed")) is not bool
            or not isinstance(status.get("gate_reason"), str)):
        raise ValueError("driver status has missing or mismatched execution evidence")
    if native_driver(config):
        expected_native = {"provider": config["provider"],
                           "max_output_tokens": config["max_output_tokens"],
                           "detail": config["detail"], "tool_wait_interval": config["tool_wait_interval"],
                           "verification_loop": True, "attach_png": False,
                           "interrupted": False, "complete": True, "driver_returncode": 0}
        if (any(status.get(key) != value for key, value in expected_native.items())
                or status.get("interrupted") is not False or status.get("complete") is not True
                or status.get("verification_loop") is not True or status.get("attach_png") is not False
                or status.get("model_requested") != config["model"]
                or type(status.get("max_output_tokens")) is not int
                or type(status.get("tool_wait_interval")) is not int
                or type(status.get("driver_returncode")) is not int
                or status.get("deadline_reached") is not False
                or any(key not in status or status[key] is not None for key in
                       ("provider_protocol_failure", "provider_refusal"))
                or any(status.get(key) is not None for key in
                       ("model_identity_failure", "terminal_infrastructure_failure"))):
            raise ValueError("native driver status has mismatched or incomplete execution evidence")
        terminal, results, models = driver_evidence(path.parent, config)
        request_journal_evidence(path.parent, config)
        if (not terminal or models != status.get("models_observed")
                or results[-1]["status_sha256"] != fingerprint(status)
                or not model_matches(models, config["model"])):
            raise ValueError("native driver status disagrees with full provider responses")
    output = artifact_path(root, f"results/{tag}_{fx}/output.step", tag, fx)
    if (status.get("output_path") != str(output.resolve())
            or status.get("output_sha256") != (hash_file(output) if output.is_file() else None)):
        raise ValueError("driver gate does not match the recorded output")
    if config.get("verification_loop") is True:
        from scripts.verification_loop_v11 import verification_feedback
        from cadai.v11.completion_evidence import declare_inputs
        work = output.parent
        flags = json.loads(contained_path(work, "mcp.json").read_text(encoding="utf-8")) \
            .get("mcpServers", {}).get("cad", {}).get("env", {})
        drawings = json.loads(flags.get("HARNESS_DRAWINGS", "null"))
        step, instruction = flags.get("HARNESS_INPUT_STEP"), flags.get("HARNESS_INSTRUCTION_SHA256")
        if (not isinstance(drawings, list) or any(not isinstance(item, str) for item in drawings)
                or not isinstance(step, str) or not isinstance(instruction, str)):
            raise ValueError("Driver verification has no declared input configuration")
        declaration = declare_inputs(drawings, step or None, instruction)
        if (status.get("verification_loop") is not True
                or type(status.get("verification_bar_passed")) is not bool
                or status["verification_bar_passed"] != (verification_feedback(work, output, declaration) is None)):
            raise ValueError("driver verification bar does not match the saved candidate report")
    return status


def verify_result(root, record, identity, tag, fx, config, native_expected=None, *, _archived=False):
    if config.get("source_execution") == "snapshot" and not _archived:
        return archived_result(root, record, identity, tag, fx, config, native_expected)
    if native_expected is None or config.get("native_runtime") != "installed":
        return False
    termination = record.get("termination", {})
    ended = (termination.get("kind") == "terminal_result" and record.get("transcript_terminal_result")
             or termination.get("kind") == "deadline" and record.get("deadline_reached")
             and config["timeout_seconds"] > 0
             and termination.get("deadline_seconds") == config["timeout_seconds"])
    if (record.get("status") != "complete" or record.get("provenance_sha256") != identity
            or record.get("returncode") != 0 or not record.get("benchmark_gate_passed")
            or not ended or not model_matches(record.get("observed_models"), config["model"])):
        return False
    artifacts = record.get("artifacts", {})
    required = {f"results/{tag}_{fx}/{name}" for name in
                ("output.step", "cli.jsonl", "mcp.json", "system.txt",
                 "tools.jsonl", "tool-definitions.json", "driver-status.json", "kernel-events.jsonl",
                 "native-runtime-expected.json", "native-runtime.jsonl", "bank-receipt.json", "provider-requests.jsonl")}
    required.add(f"results/{tag}_{fx}/{'server.err' if native_driver(config) else 'cli.err'}")
    if native_driver(config):
        required.add(f"results/{tag}_{fx}/api.jsonl")
    required.add(f"results/boards/{tag}/logs/{fx}.log")
    if config.get("verification_loop") is True:
        required.add(f"results/{tag}_{fx}/verification-bar.json")
        if record.get("driver_status", {}).get("verification_bar_passed") is not True:
            return False
    if not required.issubset(artifacts):
        return False
    try:
        for name, expected in artifacts.items():
            path = artifact_path(root, name, tag, fx)
            if not path.is_file() or hash_file(path) != expected:
                return False
        if any(artifact_path(root, f"results/{tag}_{fx}/{name}", tag, fx).stat().st_size == 0
               for name in ("output.step", "cli.jsonl", "tools.jsonl", "tool-definitions.json", "kernel-events.jsonl")):
            return False
        driver = read_driver_status(root, tag, fx, config,
                                    artifacts[f"results/{tag}_{fx}/driver-status.json"], _archived=_archived)
        work = root / "results" / f"{tag}_{fx}"
        journal = request_journal_evidence(work, config)
        if not {f"results/{tag}_{fx}/" + name for name in journal["blobs"]}.issubset(artifacts):
            return False
        verify_native_evidence(work, native_expected, hash_file(work / "output.step"))
        server = json.loads((work / "mcp.json").read_text(encoding="utf-8")).get("mcpServers", {}).get("cad", {})
        if (server.get("env") or {}).get("HARNESS_NATIVE_EXPECTED") != str(work / "native-runtime-expected.json"):
            return False
        if config.get("source_execution") == "snapshot":
            board = contained_path(root, f"results/boards/{tag}")
            cache_hash = record.get("tool_cache_sha256")
            flags = server.get("env") or {}
            if (not verify_tool_cache(board, cache_hash)
                    or record.get("command") != driver_command(root, sys.executable, config, fx, work)
                    or server.get("command") != sys.executable
                    or server.get("args") != [str(execution_root(root, config) / "scripts/harness_v11.py")]
                    or flags.get("PYTHONPATH") != source_pythonpath(execution_root(root, config))
                    or flags.get("HARNESS_TOOL_CACHE") != str(tool_cache_path(root, config))
                    or flags.get("HARNESS_TOOL_CACHE_SHA256") != cache_hash
                    or flags.get("PYTHONDONTWRITEBYTECODE") != "1"):
                return False
        terminal, results, models = driver_evidence(root / "results" / f"{tag}_{fx}", config)
        if (driver != record.get("driver_status") or not driver["gate_passed"]
                or driver["deadline_reached"] != record.get("deadline_reached")
                or driver.get("cli_returncode") != record.get("cli_returncode")
                or (native_driver(config) and driver["driver_returncode"] != record.get("driver_returncode"))
                or terminal != record.get("transcript_terminal_result")
                or models != record.get("observed_models")
                or results != termination.get(driver_result_key(config))):
            return False
    except (OSError, ValueError, KeyError, TypeError, NativeRuntimeError):
        return False
    return True


def archived_result(root, record, identity, tag, fx, config, native_expected):
    """Run completion callbacks from the same source as the recorded draw."""
    response = archived_check(root, config, {"operation": "result", "record": record,
                              "identity": identity, "tag": tag, "fixture": fx,
                              "native_expected": native_expected})
    return response == {"valid": True}


def archived_check(root, config, payload):
    try:
        source = execution_root(root, config)
        script = contained_path(source, "scripts/run_manifest_v11.py")
        env = validated_environment(os.environ)
        env["PYTHONPATH"] = source_pythonpath(source)
        payload = dict(payload, root=str(root), config=config)
        result = subprocess.run([sys.executable, "-B", str(script), "--verify-result"],
                                input=json.dumps(payload), text=True, capture_output=True,
                                cwd=str(source), env=env)
        return json.loads(result.stdout) if result.returncode == 0 else None
    except (OSError, ValueError, TypeError):
        return None


def verify_full_board(root, board, manifest, env):
    """Refuse anything except the complete, frozen 81-fixture board."""
    if contained_path(root, f"results/boards/{board.name}") != board:
        raise ValueError("board path is outside its artifact boundary")
    if manifest is None or manifest.get("status") != "complete":
        raise ValueError("board is not recorded complete")
    if (board / ".run.lock").exists():
        raise ValueError("board has an active or interrupted execution lock")
    provenance = manifest["provenance"]
    identity = manifest["provenance_sha256"]
    config = provenance["config"]
    tag = board.name
    expected = set(OFFICIAL_FIXTURES)
    official_inputs = provenance.get("official_inputs")
    if (not isinstance(config.get("official_input_source"), dict)
            or not isinstance(official_inputs, dict)
            or config["official_input_source"] != {key: official_inputs.get(key)
                                                   for key in ("repository", "revision")}
            or official_inputs.get("lock_sha256") != provenance.get("source_files", {}).get("infra/cadgenbench_inputs_v10.json")):
        raise ValueError("submission is missing its bound official input source")
    official_input_subset(official_inputs, OFFICIAL_FIXTURES)
    selected = config.get("fixtures", [])
    if (len(selected) != 81 or len(set(selected)) != 81 or set(selected) != expected
            or set(manifest.get("results", {})) != expected
            or provenance.get("official_fixtures") != list(OFFICIAL_FIXTURES)
            or set(provenance.get("inputs", {})) != expected):
        raise ValueError("submission must contain each of the 81 official fixtures exactly once")
    if (config.get("tag") != tag or config.get("runner") != "run_v11_api.py"
            or config.get("draws") != 1 or config.get("resume_rounds") != 0
            or config.get("native_runtime") != "installed"
            or config.get("source_execution") != "snapshot"
            or config.get("verification_loop") is not True
            or not config.get("model") or not config.get("effort")
            or not isinstance(config.get("max_turns"), int) or config["max_turns"] < 1
            or not isinstance(config.get("timeout_seconds"), int) or config["timeout_seconds"] < 0):
        raise ValueError("board does not declare one uniform v11 draw per fixture")
    if native_driver(config) and (config.get("provider") not in ("openai", "anthropic")
            or type(config.get("max_output_tokens")) is not int or config["max_output_tokens"] < 1
            or config.get("detail") not in ("low", "high", "auto", "original")
            or type(config.get("tool_wait_interval")) is not int or config["tool_wait_interval"] < 0
            or config.get("verification_loop") is not True):
        raise ValueError("native board does not declare uniform provider and verification settings")
    final = manifest.get("final_provenance")
    if (not manifest.get("finished_at") or manifest.get("errors")
            or manifest.get("missing_fixtures") or not manifest.get("source_runtime_inputs_unchanged")
            or manifest.get("final_provenance_sha256") != identity
            or fingerprint(final) != identity):
        raise ValueError("board did not finish with matching source, runtime and input provenance")
    if not verify_snapshot(board, provenance):
        raise ValueError("frozen source snapshot is missing or changed")
    if not verify_tool_cache(board, manifest.get("tool_cache_sha256")):
        raise ValueError("prepared tool cache is missing, writable or changed")
    current = capture_provenance(root, root / "data/bench/cadgenbench", config,
                                 validated_environment(env), source_provenance=provenance)
    if fingerprint(current) != identity:
        raise ValueError("source, runtime, inputs or environment changed since this board; package in its frozen environment")
    outputs = {}
    fixture_inputs = fixture_reader(root, config, archived=True)
    validate_expected(provenance.get("native_runtime"))
    for fx in OFFICIAL_FIXTURES:
        record = manifest["results"][fx]
        if record.get("tool_cache_sha256") != manifest["tool_cache_sha256"]:
            raise ValueError(f"fixture {fx} used a different prepared tool cache")
        if not verify_result(root, record, identity, tag, fx, config, provenance["native_runtime"]):
            raise ValueError(f"fixture {fx} is incomplete or its artifacts changed")
        dest = root / "results" / f"{tag}_{fx}"
        command = driver_command(root, provenance["python"]["executable"], config, fx, dest)
        if record.get("command") != command:
            raise ValueError(f"fixture {fx} used a different command or caps")
        with (dest / "mcp.json").open(encoding="utf-8") as fh:
            servers = json.load(fh).get("mcpServers", {})
        server = servers.get("cad", {})
        flags = server.get("env", {})
        drawings, input_step, instruction, is_edit = fixture_inputs(root / "data/bench/cadgenbench" / fx)
        expected_flags = {"HARNESS_OUT": str(dest / "output.step"), "HARNESS_WORK": str(dest),
                          "HARNESS_FIXTURE": fx, "HARNESS_MODE": provenance["input_tasks"][fx],
                          "HARNESS_NATIVE_EXPECTED": str(dest / "native-runtime-expected.json"),
                          "BUILD123D_IN_PROCESS": "1", "PYTHONPATH": source_pythonpath(execution_root(root, config)),
                          "HARNESS_TOOL_CACHE": str(tool_cache_path(root, config)),
                          "HARNESS_TOOL_CACHE_SHA256": manifest["tool_cache_sha256"],
                          "PYTHONDONTWRITEBYTECODE": "1",
                          "HARNESS_DRAWINGS": json.dumps([str(path) for path in drawings]),
                          "HARNESS_INPUT_STEP": str(input_step) if is_edit else "",
                          "HARNESS_INSTRUCTION_SHA256": hashlib.sha256(instruction.encode("utf-8")).hexdigest() if is_edit else ""}
        expected_flags["V11_OFFICIAL_INPUT_IDENTITY"] = fingerprint(official_input_subset(official_inputs, [fx]))
        if (set(servers) != {"cad"} or server.get("command") != provenance["python"]["executable"]
                or server.get("args") != [str(execution_root(root, config) / "scripts/harness_v11.py")]
                or any(flags.get(key) != value for key, value in expected_flags.items())
                or any(flags.get(key) for key in ("HARNESS_DIMS", "HARNESS_BRIEF", "HARNESS_NOTES", "HARNESS_FIXTURE_NOTES"))):
            raise ValueError(f"fixture {fx} used a different harness or preloaded notes/dimensions")
        outputs[fx] = dest / "output.step"
    return outputs


if __name__ == "__main__":
    if sys.argv[1:] != ["--verify-result"]:
        sys.exit("internal result verifier requires --verify-result")
    try:
        payload = json.load(sys.stdin)
        root = Path(payload["root"]).resolve()
        config = payload["config"]
        expected_script = execution_root(root, config) / "scripts/run_manifest_v11.py"
        if config.get("source_execution") != "snapshot" or Path(__file__).resolve() != expected_script:
            raise ValueError("result verifier must execute the recorded source archive")
        if payload["operation"] == "validity_preflight":
            from cadai.v11.validity_gate import preflight
            print(json.dumps({"validity": preflight(expected_script.parents[1])}))
        elif payload["operation"] == "driver_status":
            status = read_driver_status(root, payload["tag"], payload["fixture"], config,
                                        payload["expected_hash"], _archived=True)
            print(json.dumps({"status": status}))
        elif payload["operation"] == "result":
            valid = verify_result(root, payload["record"], payload["identity"], payload["tag"],
                                  payload["fixture"], config, payload["native_expected"], _archived=True)
            print(json.dumps({"valid": valid}))
        else:
            raise ValueError("unknown archived verification operation")
    except (OSError, ValueError, KeyError, TypeError, NativeRuntimeError):
        print(json.dumps({"valid": False}))
        sys.exit(1)
