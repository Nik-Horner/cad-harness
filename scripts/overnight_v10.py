"""Prepare or explicitly start the held native board on macOS."""
from __future__ import annotations

import argparse
import fcntl
import getpass
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[1]
PYTHON = ROOT / ".venv_v10/bin/python"
CAFFEINATE = "/usr/bin/caffeinate"


def board_command(tag, *, start=False, lanes=1):
    return [str(PYTHON), "-B", str(ROOT / "scripts/board_run_v10.py"),
            "--tag", tag, "--runner", "run_v10_api.py", "--provider", "anthropic",
            "--model", "claude-opus-5-5", "--effort", "max", "--prompt", "merged",
            "--lanes", str(lanes), "--timeout", "0", "--max-turns", "120",
            "--max-output-tokens", "65536", "--detail", "high",
            "--approve-full-board" if start else "--dry-run"]


def environment():
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONUNBUFFERED="1")
    env["PYTHONPATH"] = os.pathsep.join((str(ROOT / "src"), str(ROOT / "vendor_v10"), str(ROOT)))
    return env


def credential_from_file(path):
    # Read only the explicitly selected credential; never source shell code.
    values = []
    for line in Path(path).read_text(encoding="utf-8-sig").splitlines():
        match = re.fullmatch(r"\s*(?:export\s+)?ANTHROPIC_API_KEY\s*=\s*(.*?)\s*", line)
        if not match:
            continue
        value = match.group(1)
        if value.startswith(("'", '"')):
            quoted = re.fullmatch(r"(['\"])(.*?)\1\s*(?:#.*)?", value)
            if not quoted:
                raise ValueError("Malformed quoted ANTHROPIC_API_KEY in credential file")
            value = quoted.group(2)
        else:
            value = re.split(r"\s+#", value, maxsplit=1)[0].strip()
        if not value or re.search(r"\s|\$|`", value):
            raise ValueError("Credential file requires a literal, nonempty ANTHROPIC_API_KEY")
        values.append(value)
    if not values or len(set(values)) != 1:
        raise ValueError("Credential file must contain one unambiguous ANTHROPIC_API_KEY")
    return values[0]


def preflight(tag, env, lanes=1):
    if sys.platform != "darwin" or not Path(CAFFEINATE).is_file():
        raise ValueError("This launcher requires macOS and /usr/bin/caffeinate")
    if not PYTHON.is_file():
        raise ValueError("Missing .venv_v10; install with infra/bootstrap_v10.sh")
    if shutil.disk_usage(ROOT).free < 20 * 1024**3:
        raise ValueError("Keep at least 20 GiB free for the overnight run")
    power = subprocess.check_output(["/usr/bin/pmset", "-g", "batt"], text=True)
    if "AC Power" not in power:
        raise ValueError("Connect this Mac to power before the overnight run")
    if (ROOT / "results/boards" / tag / ".run.lock").exists():
        raise ValueError("Board has an active/interrupted lock; inspect it before starting")
    subprocess.run([str(PYTHON), "-B", str(ROOT / "scripts/install_inputs_v10.py"), "--check"],
                   cwd=ROOT, env=env, check=True)
    subprocess.run(board_command(tag, lanes=lanes), cwd=ROOT, env=env, check=True)
    # Construct the installed SDK client offline. No authentication/model call.
    subprocess.run([str(PYTHON), "-B", "-c",
                    "from anthropic import Anthropic; Anthropic(api_key='offline-preflight-only').close()"],
                   cwd=ROOT, env=env, check=True)
    subprocess.run([str(PYTHON), "-B", str(ROOT / "scripts/harness_v10.py"), "--warm-tools"],
                   cwd=ROOT, env=env, check=True)
    # Check the complete warmed surface, including upstream tools, before billing.
    subprocess.run([str(PYTHON), "-B", "-c",
                    "import json; from scripts.harness_v10 import tool_cache_path; "
                    "from cadai.v10.providers import validate_mcp_tools; "
                    "tools=json.loads(tool_cache_path().read_text())['tools']; "
                    "validate_mcp_tools(tools, 'anthropic'); "
                    "print(f'Anthropic tool schema preflight passed: {len(tools)} tools')"],
                   cwd=ROOT, env=env, check=True)
    print("Local preflight passed. API entitlement, credits and rate limits remain unchecked.", flush=True)


def save_state(path, value):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, indent=2) + "\n")
    temporary.replace(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag", default="opus55max_mac")
    parser.add_argument("--lanes", type=int, default=1, help="Independent parts to build in parallel")
    parser.add_argument("--package-name", help="Package the verified full board locally after completion")
    parser.add_argument("--key-file", type=Path,
                        help="Read only ANTHROPIC_API_KEY from this external dotenv file; never copy it")
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--check", action="store_true")
    actions.add_argument("--start", action="store_true")
    actions.add_argument("--status", action="store_true")
    parser.add_argument("--worker-lock-fd", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.lanes < 1:
        parser.error("lanes must be positive")
    if args.package_name is not None and not args.package_name.strip():
        parser.error("package-name must be nonempty")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", args.tag):
        parser.error("Tag may contain only letters, digits, underscores and hyphens")
    folder = ROOT / "results/overnight" / args.tag
    state = folder / "status.json"
    if args.status:
        print(state.read_text() if state.exists() else "No overnight launch recorded.")
        print(f"Log: {folder / 'launch.log'}")
        return
    env = environment()
    if args.key_file:
        env["ANTHROPIC_API_KEY"] = credential_from_file(args.key_file)
    if args.worker_lock_fd is not None:
        # The inherited locked descriptor stays open through the entire board.
        os.fstat(args.worker_lock_fd)
        record = {"status": "running", "pid": os.getpid(), "tag": args.tag,
                  "lanes": args.lanes,
                  "started_utc": datetime.now(timezone.utc).isoformat()}
        save_state(state, record)
        try:
            result = subprocess.run([CAFFEINATE, "-is", *board_command(args.tag, start=True, lanes=args.lanes)],
                                    cwd=ROOT, env=env)
            code = result.returncode
            if code == 0 and args.package_name:
                record.update(status="packaging")
                save_state(state, record)
                package = subprocess.run([CAFFEINATE, "-is", str(PYTHON), "-B",
                    str(ROOT / "scripts/package_board_v10.py"), "--tag", args.tag,
                    "--name", args.package_name], cwd=ROOT, env=env)
                record["package_exit_code"] = package.returncode
                if package.returncode == 0:
                    record["submission_zip"] = str(ROOT / "results/packages" / f"{args.tag}.zip")
                code = package.returncode
        except Exception as exc:
            print(f"Board launch failed: {type(exc).__name__}", flush=True)
            code = 1
        record.update(status="board-exited", exit_code=code,
                      finished_utc=datetime.now(timezone.utc).isoformat())
        save_state(state, record)
        print(f"Board exited with code {code}; inspect the board manifest for fixture completion.", flush=True)
        return
    if not args.start:
        preflight(args.tag, env, args.lanes)
        print("No model calls made; use --start only after funding Anthropic API credits.")
        return
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / "launcher.lock", "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            parser.error("This overnight launcher is already running")
        preflight(args.tag, env, args.lanes)
        key = env.get("ANTHROPIC_API_KEY", "").strip()
        if not key:
            key = getpass.getpass("Anthropic API key (hidden; never saved): ").strip()
        if not key:
            parser.error("An Anthropic API key is required")
        env["ANTHROPIC_API_KEY"] = key
        worker_command = [str(PYTHON), "-B", str(Path(__file__).resolve()), "--tag", args.tag,
                          "--lanes", str(args.lanes), "--worker-lock-fd", str(lock.fileno())]
        if args.package_name:
            worker_command.extend(["--package-name", args.package_name])
        with open(folder / "launch.log", "ab") as log:
            worker = subprocess.Popen(
                worker_command, cwd=ROOT, env=env,
                stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                start_new_session=True, pass_fds=(lock.fileno(),))
        print(f"Detached overnight worker started: PID {worker.pid}\nLog: {folder / 'launch.log'}")
        print("Keep the Mac powered, online and the lid open. Display sleep is allowed.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        raise SystemExit(str(exc)) from None
