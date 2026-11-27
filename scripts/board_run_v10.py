"""Run one frozen v10 configuration, once per fixture, under one tag.

    python scripts/board_run_v10.py --tag opus55max --dry-run
    python scripts/board_run_v10.py --tag opus55max --approve-full-board

The tag's manifest records inputs, source, runtime, commands, transcripts and
output hashes. Existing parts are skipped only when that evidence matches;
partial or foreign run directories are never silently overwritten or selected.
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))
from cadai.v10.source_imports import pin_scripts
pin_scripts(ROOT)
from scripts.run_manifest_v10 import (archived_check, capture_provenance, contained_path, driver_command,
                                  driver_evidence, driver_result_key, native_driver,
                                  execution_root, fingerprint, hash_file, model_matches,
                                  read_driver_status, read_manifest, save_manifest, snapshot_source,
                                  source_pythonpath, tool_cache_path, utc_now, validated_environment, verify_result,
                                  verify_snapshot, verify_tool_cache, official_input_identity,
                                  official_input_subset, OFFICIAL_FIXTURES)
from cadai.v10.native_runtime import NativeRuntimeError
from cadai.v10.runtime_evidence import verify_native_evidence

BENCH = ROOT / "data" / "bench" / "cadgenbench"


def fixtures():
    return list(OFFICIAL_FIXTURES)


def command(a, fx, dest):
    return driver_command(ROOT, sys.executable, board_config(a, [fx]), fx, dest)


def board_config(a, selected):
    config = {"tag": a.tag, "runner": a.runner, "provider": a.provider, "model": a.model,
              "effort": a.effort, "prompt": a.prompt, "draws": 1,
              "timeout_seconds": a.timeout, "max_turns": a.max_turns,
              "lanes": a.lanes, "stagger_seconds": a.stagger_sec,
              "resume_rounds": 0, "verification_loop": True,
              "native_runtime": "installed",
              "source_execution": "snapshot",
              "official_input_source": {"repository": "HuggingAI4Engineering/cadgenbench-data",
                                        "revision": "f76f965585817c621d6ea0d150d745adf670e66e"},
              "fixtures": sorted(selected, key=int),
              "selection": "one draw; no scorer, fixture notes, preloaded dimensions or backfill"}
    if native_driver(config):
        config.update(max_output_tokens=a.max_output_tokens, detail=a.detail,
                      tool_wait_interval=a.tool_wait_interval)
    return config


def warm_tools(env, root=ROOT, cache=None):
    print("Preparing validated tool schemas before board launch...", flush=True)
    cmd = [sys.executable, str(root / "scripts/harness_v10.py"), "--warm-tools"]
    prepared_env = dict(env, PYTHONDONTWRITEBYTECODE="1")
    prepared_env["PYTHONPATH"] = source_pythonpath(root)
    prepared_env.pop("HARNESS_TOOL_CACHE_SHA256", None)
    if cache is not None:
        prepared_env["HARNESS_TOOL_CACHE"] = str(cache)
    try:
        prepared = subprocess.run(cmd, cwd=str(root), env=prepared_env, capture_output=True,
                                  text=True, timeout=180)
    except subprocess.TimeoutExpired as exc:
        detail = exc.stderr or exc.stdout or "No diagnostic output."
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", errors="replace")
        raise ValueError(f"tool schema preparation exceeded 180 seconds: {detail[-2000:]}") from exc
    if prepared.returncode != 0:
        detail = (prepared.stderr or prepared.stdout or "No diagnostic output.").strip()
        raise ValueError(f"tool schema preparation failed (exit {prepared.returncode}): {detail[-2000:]}")
    if prepared.stdout.strip():
        print(prepared.stdout.strip()[-2000:], flush=True)


def preflight_archive(root, config):
    response = archived_check(root, config, {"operation": "validity_preflight"})
    if not isinstance(response, dict) or not isinstance(response.get("validity"), dict):
        raise ValueError("archived public validity preflight failed")
    return response["validity"]


def load_board_state(root, board, selected, provenance, config, *, own_lock=False):
    identity = fingerprint(provenance)
    manifest = read_manifest(contained_path(board, "manifest.json"))
    if manifest and manifest["provenance_sha256"] != identity:
        raise ValueError("tag has different source, runtime, inputs or config; use a new tag")
    if manifest and manifest.get("source_runtime_inputs_unchanged") is False:
        raise ValueError("tag recorded changed provenance; use a new tag")
    run_lock = contained_path(board, ".run.lock")
    if run_lock.exists() and not own_lock:
        raise ValueError("tag has an active or interrupted execution lock; inspect it before resuming")
    if board.exists() and not manifest:
        if not own_lock or set(board.iterdir()) != {run_lock}:
            raise ValueError("tag has an artifact directory without a manifest; use a new tag")
    if manifest and not verify_snapshot(board, provenance):
        raise ValueError("tag's frozen source snapshot is missing or changed; use a new tag")
    if manifest and not verify_tool_cache(board, manifest.get("tool_cache_sha256")):
        raise ValueError("tag's prepared tool cache is missing, writable or changed; use a new tag")
    todo, complete = [], []
    for fx in selected:
        dest = contained_path(root, f"results/{config['tag']}_{fx}")
        record = (manifest or {}).get("results", {}).get(fx)
        if dest.exists() or record:
            if not record or not verify_result(root, record, identity, config["tag"], fx, config,
                                               provenance.get("native_runtime")):
                raise ValueError(f"{fx}: incomplete, unrecorded or changed artifacts; use a new tag")
            complete.append(fx)
        else:
            todo.append(fx)
    return manifest, todo, complete


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", default="opus55max",
                    help="one immutable config in results/<tag>_<fixture>/")
    ap.add_argument("--lanes", type=int, default=1)
    ap.add_argument("--prompt", default="merged", choices=("ours", "his", "merged"))
    ap.add_argument("--effort", default="max",
                    choices=("low", "medium", "high", "xhigh", "max"))
    ap.add_argument("--timeout", type=int, default=0,
                    help="optional uniform fixture deadline; 0 means no wall-clock cutoff")
    ap.add_argument("--max-turns", type=int, default=120,
                    help="uniform transport episode size; verification continues the same candidate")
    ap.add_argument("--draws", type=int, default=1,
                    help="validated runs require exactly one draw")
    ap.add_argument("--runner", default="run_v10_api.py", choices=("run_v10.py", "run_v10_api.py"))
    ap.add_argument("--provider", default="anthropic", choices=("anthropic", "openai"))
    ap.add_argument("--model", help="defaults to claude-opus-5-5 or gpt-6-astra for the provider")
    ap.add_argument("--max-output-tokens", type=int, default=65536)
    ap.add_argument("--detail", default="high", choices=("low", "high", "auto", "original"))
    ap.add_argument("--tool-wait-interval", type=int, default=30,
                    help="native transport wait reports, never a CAD deadline; 0 disables reports")
    ap.add_argument("--stagger-sec", type=int, default=0)
    ap.add_argument("--fixtures", nargs="*")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--approve-full-board", action="store_true",
                    help="explicitly enable execution of this one-draw board")
    a = ap.parse_args()
    a.model = a.model or ("claude-opus-5-5" if a.provider == "anthropic" else "gpt-6-astra")
    if a.runner == "run_v10.py" and a.provider != "anthropic":
        ap.error("the Claude CLI runner requires --provider anthropic")
    if a.max_output_tokens < 1 or a.tool_wait_interval < 0:
        ap.error("output tokens must be positive; wait-report interval may be zero")
    if a.draws != 1:
        ap.error("validated runs require --draws 1; score-based selection is forbidden")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", a.tag):
        ap.error("--tag must contain only letters, digits, underscores and hyphens")
    if a.lanes < 1 or a.timeout < 0 or a.max_turns < 1 or a.stagger_sec < 0:
        ap.error("lanes and max-turns must be positive; timeout and stagger must be nonnegative")
    if not BENCH.is_dir():
        ap.error(f"fixture dataset missing: {BENCH}")
    selected = a.fixtures if a.fixtures is not None else fixtures()
    if not selected or len(selected) != len(set(selected)):
        ap.error("select at least one fixture, without duplicates")
    for fx in selected:
        if fx not in OFFICIAL_FIXTURES or not (BENCH / fx).is_dir():
            ap.error(f"unknown fixture: {fx}")
    # No prior dimensions or fixture notes, including inherited environment.
    try:
        env = validated_environment(os.environ)
    except ValueError as exc:
        ap.error(str(exc))
    if not a.dry_run and not a.approve_full_board:
        ap.error("execution needs --approve-full-board to prepare and launch this one-draw board")
    config = board_config(a, selected)
    try:
        board = contained_path(ROOT, f"results/boards/{a.tag}")
        manifest_path = contained_path(board, "manifest.json")
        existing = read_manifest(manifest_path)
        if existing and not verify_snapshot(board, existing["provenance"]):
            raise ValueError("tag's frozen source snapshot is missing or changed; use a new tag")
        if not a.dry_run:
            if contained_path(board, ".run.lock").exists():
                raise ValueError("tag has an active or interrupted execution lock; inspect it before resuming")
            if existing:
                preflight_archive(ROOT, config)
        provenance = capture_provenance(ROOT, BENCH, config, env,
                                        source_provenance=(existing or {}).get("provenance"))
        identity = fingerprint(provenance)
        manifest, todo, complete = load_board_state(ROOT, board, selected, provenance, config)
    except (OSError, ValueError, KeyError, NativeRuntimeError, subprocess.SubprocessError) as exc:
        ap.error(str(exc))
    print(f"{len(todo)} fixtures queued under '{a.tag}', {len(complete)} complete, "
          f"{a.lanes} lanes, runner={a.runner} provider={a.provider} model={a.model} effort={a.effort} "
          f"prompt={a.prompt} turns={a.max_turns} timeout={a.timeout}s")
    if a.dry_run:
        print(" ".join(todo))
        print(f"provenance={identity}; no fixture launched, no files written")
        return
    board.mkdir(parents=True, exist_ok=True)
    run_lock = contained_path(board, ".run.lock")
    try:
        with run_lock.open("x", encoding="utf-8") as fh:
            fh.write(f"pid={os.getpid()} started={utc_now()}\n")
    except FileExistsError:
        ap.error("another execution acquired this tag; refusing to launch")
    try:
        # State can change between preflight and acquiring the lock. Reread it
        # before any write, so a completed draw is never launched again.
        if fingerprint(capture_provenance(ROOT, BENCH, config, env,
                                          source_provenance=(manifest or {}).get("provenance"))) != identity:
            raise ValueError("source, runtime or inputs changed after preflight; prepare a new tag")
        manifest, todo, complete = load_board_state(ROOT, board, selected, provenance, config, own_lock=True)
        logs = contained_path(board, "logs")
        logs.mkdir(exist_ok=True)
        if not manifest:
            snapshot_source(ROOT, board, provenance)
            preflight_archive(ROOT, config)
            warm_tools(env, execution_root(ROOT, config), tool_cache_path(ROOT, config))
            cache = tool_cache_path(ROOT, config)
            cache_hash = hash_file(cache)
            cache.chmod(0o444)
            if not verify_snapshot(board, provenance) or not verify_tool_cache(board, cache_hash):
                raise ValueError("archived source or tool cache changed during preparation")
            manifest = {"schema_version": 1, "created_at": utc_now(),
                        "provenance": provenance, "provenance_sha256": identity,
                        "tool_cache_sha256": cache_hash,
                        "provenance_check_scope": "archived source and cache before each launch and at finish; runtime and inputs at boundaries",
                        "results": {}}
        manifest.update(status="running", started_at=utc_now(), finished_at=None)
        save_manifest(manifest_path, manifest)
    except BaseException:
        run_lock.unlink()
        raise

    sem = threading.Semaphore(a.lanes)
    lock = threading.Lock()
    abort = threading.Event()
    fast, errors = [], []
    done, exported = [], list(complete)

    def work(fx):
        with sem:
            if abort.wait(a.stagger_sec):
                return
            dest = ROOT / "results" / f"{a.tag}_{fx}"
            log = logs / f"{fx}.log"
            cmd = command(a, fx, dest)
            record = {"status": "running", "started_at": utc_now(), "command": cmd,
                      "provenance_sha256": identity,
                      "tool_cache_sha256": manifest["tool_cache_sha256"]}
            try:
                if (not verify_snapshot(board, provenance)
                        or not verify_tool_cache(board, manifest["tool_cache_sha256"])):
                    raise ValueError("archived source or prepared tool cache changed before fixture launch")
                expected_inputs = official_input_subset(provenance["official_inputs"], [fx])
                actual_inputs = official_input_identity(ROOT, BENCH, config, [fx], archived=True)
                if actual_inputs != expected_inputs:
                    raise ValueError("official inputs changed before fixture launch")
                # Never let a concurrent or manual run occupy our slot.
                contained_path(ROOT, dest.relative_to(ROOT).as_posix())
                contained_path(board, log.relative_to(board).as_posix())
                dest.mkdir(parents=True, exist_ok=False)
                with lock:
                    manifest["results"][fx] = record
                    save_manifest(manifest_path, manifest)
                t0 = time.monotonic()
                with log.open("w", encoding="utf-8") as fh:
                    driver_env = {**env, "V10_NATIVE_EXPECTED_SHA256": fingerprint(provenance["native_runtime"]),
                                  "V10_OFFICIAL_INPUT_IDENTITY": fingerprint(expected_inputs),
                                  "PYTHONPATH": source_pythonpath(execution_root(ROOT, config)),
                                  "HARNESS_TOOL_CACHE_SHA256": manifest["tool_cache_sha256"]}
                    p = subprocess.run(cmd, cwd=str(execution_root(ROOT, config)), env=driver_env, stdout=fh,
                                       stderr=subprocess.STDOUT)
                secs = time.monotonic() - t0
                output = dest / "output.step"
                transcript = dest / "cli.jsonl"
                contained_path(ROOT, transcript.relative_to(ROOT).as_posix())
                terminal, result_events, models = driver_evidence(dest, config)
                driver = read_driver_status(ROOT, a.tag, fx, config)
                passed, deadline = driver["gate_passed"], driver["deadline_reached"]
                try:
                    native_ok = verify_native_evidence(dest, provenance["native_runtime"],
                                                       hash_file(output))
                except (OSError, ValueError, KeyError, TypeError, NativeRuntimeError) as exc:
                    native_ok = False
                    record["native_runtime_error"] = str(exc)
                termination = {"kind": "deadline" if deadline else
                               "terminal_result" if terminal else "missing_terminal_evidence",
                               "deadline_seconds": a.timeout if deadline else None,
                               driver_result_key(config): result_events}
                # A valid checkpoint remains incomplete until the bar passes.
                ok = (p.returncode == 0 and output.is_file() and output.stat().st_size > 0
                      and (terminal or deadline) and passed and native_ok and model_matches(models, a.model)
                      and driver.get("verification_bar_passed") is True
                      and all((dest / name).is_file() for name in
                              ("mcp.json", "system.txt", "server.err" if native_driver(config) else "cli.err"))
                      and (not native_driver(config) or (dest / "api.jsonl").is_file())
                      and all((dest / name).is_file() and (dest / name).stat().st_size > 0
                              for name in ("tools.jsonl", "tool-definitions.json", "kernel-events.jsonl")))
                artifacts = {}
                for path in sorted(dest.rglob("*")):
                    contained_path(ROOT, path.relative_to(ROOT).as_posix())
                    if path.is_file():
                        artifacts[path.relative_to(ROOT).as_posix()] = hash_file(path)
                artifacts[log.relative_to(ROOT).as_posix()] = hash_file(log)
                record.update(status="complete" if ok else "incomplete", finished_at=utc_now(),
                              returncode=p.returncode, seconds=round(secs, 3),
                              cli_returncode=driver.get("cli_returncode"),
                              driver_returncode=driver.get("driver_returncode", driver.get("cli_returncode")),
                              driver_status=driver,
                              output_present=output.is_file(), benchmark_gate_passed=passed,
                              transcript_terminal_result=terminal, deadline_reached=deadline,
                              termination=termination, observed_models=sorted(models),
                              artifacts=artifacts)
                with lock:
                    done.append(fx)
                    if ok:
                        exported.append(fx)
                    if not ok and secs < 15:
                        fast.append(fx)
                        if len(fast) >= 3:
                            abort.set()
                            print("ABORTING: three launches failed within 15 seconds. "
                                  "Inspect preserved logs; incomplete draws require a new tag.", flush=True)
                    save_manifest(manifest_path, manifest)
                    print(f"[{len(done)}/{len(todo)}] {fx}: "
                          f"{'complete' if ok else 'INCOMPLETE'} rc={p.returncode} {secs:.0f}s", flush=True)
            except Exception as exc:
                record.update(status="incomplete", finished_at=utc_now(), error=str(exc))
                # Diagnostic only: the failed status still cannot pass packaging.
                failure_log = dest / "provider-errors.jsonl"
                if failure_log.is_file() and not failure_log.is_symlink():
                    try:
                        failure = json.loads(failure_log.read_text(encoding="utf-8").splitlines()[-1])
                        record["provider_failure"] = failure
                        record["error"] += ": " + str(failure.get("error", ""))[:2000]
                    except (OSError, ValueError, IndexError):
                        pass
                with lock:
                    errors.append(f"{fx}: {record['error']}")
                    manifest["results"][fx] = record
                    abort.set()
                    save_manifest(manifest_path, manifest)

    threads = [threading.Thread(target=work, args=(fx,)) for fx in todo]
    try:
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
    except BaseException:
        abort.set()
        errors.append("board execution interrupted")
        # Let active drivers finish cleanup before recording final hashes.
        for thread in threads:
            if thread.ident is not None:
                thread.join()
        raise
    finally:
        # Runtime and inputs remain external; code is checked in the archive.
        try:
            final_provenance = capture_provenance(ROOT, BENCH, config, env,
                                                  source_provenance=provenance)
            stable = (fingerprint(final_provenance) == identity
                      and verify_tool_cache(board, manifest["tool_cache_sha256"]))
            manifest["final_provenance_sha256"] = fingerprint(final_provenance)
            manifest["final_provenance"] = final_provenance
        except Exception as exc:
            stable = False
            errors.append(f"final provenance: {exc}")
        missing = [fx for fx in selected if fx not in exported
                   or not verify_result(ROOT, manifest["results"][fx], identity, a.tag, fx, config,
                                        provenance["native_runtime"])]
        manifest.update(finished_at=utc_now(), source_runtime_inputs_unchanged=stable,
                        status="complete" if stable and not missing and not errors else "incomplete",
                        missing_fixtures=missing, errors=errors)
        try:
            save_manifest(manifest_path, manifest)
        finally:
            run_lock.unlink()
    print(f"\n{len(selected) - len(missing)}/{len(selected)} complete; manifest: {manifest_path}")
    if manifest["status"] != "complete":
        sys.exit("run incomplete or provenance changed; inspect manifest and logs before packaging")


if __name__ == "__main__":
    main()
