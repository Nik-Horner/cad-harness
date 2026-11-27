"""Cursor subscription transport for harness_v8 — no claude CLI, no API key.

Start a persistent harness session, then call tools from Cursor agent chat:

    python scripts/prepare_v8.py --fixture 149
    python scripts/cursor_harness.py serve --work results/v8149 --background
    python scripts/cursor_harness.py call see_drawing --work results/v8149
    python scripts/cursor_harness.py call record_dimensions --work results/v8149 \\
        --args '[{"v":200,"labels":"width"}]'
    python scripts/cursor_harness.py stop --work results/v8149

The server keeps build123d session state across calls (same as MCP stdio).
Image tool results are written under <work>/tool_images/ and referenced in stdout.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))


def _work(path):
    return Path(path).resolve()


def _port(work):
    h = hashlib.sha256(str(_work(work)).encode()).hexdigest()
    return 48000 + int(h[:4], 16) % 2000


def _sock_ref(work):
    return _work(work) / "harness.sock"


def _addr(work):
    return ("127.0.0.1", _port(work))


def _pid(work):
    return _work(work) / "harness.pid"


def _log(work):
    return _work(work) / "harness.log"


def _load_env(work):
    p = _work(work) / "env.json"
    if not p.exists():
        raise SystemExit(f"missing {p} — run prepare_v8.py or run_v8.py first")
    return json.loads(p.read_text(encoding="utf-8"))


def _alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _read_line(conn, limit=50_000_000):
    buf = b""
    while b"\n" not in buf and len(buf) < limit:
        chunk = conn.recv(65536)
        if not chunk:
            break
        buf += chunk
    line, _, rest = buf.partition(b"\n")
    return line.decode("utf-8", errors="replace"), rest


def _rpc(work, method, params=None, timeout=600):
    host, port = _addr(work)
    ref = _sock_ref(work)
    if not ref.exists():
        raise SystemExit(f"no harness for {work} — run: "
                         f"cursor_harness.py serve --work {work}")
    conn = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    conn.settimeout(timeout)
    conn.connect((host, port))
    msg = {"jsonrpc": "2.0", "id": 1, "method": method}
    if params is not None:
        msg["params"] = params
    conn.sendall(json.dumps(msg).encode() + b"\n")
    line, _ = _read_line(conn)
    conn.close()
    if not line.strip():
        raise SystemExit("harness returned empty response")
    out = json.loads(line)
    if out.get("error"):
        raise SystemExit(out["error"].get("message", str(out["error"])))
    return out.get("result")


def _save_images(work, result, tool, seq):
    img_dir = _work(work) / "tool_images"
    img_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for i, block in enumerate((result or {}).get("content") or []):
        if block.get("type") != "image":
            continue
        data = block.get("data")
        if not data:
            continue
        import base64
        ext = "png"
        mime = block.get("mimeType") or block.get("media_type") or "image/png"
        if "jpeg" in mime or "jpg" in mime:
            ext = "jpg"
        path = img_dir / f"{seq:04d}_{tool}_{i}.{ext}"
        path.write_bytes(base64.b64decode(data))
        paths.append(str(path))
    return paths


def _print_result(work, tool, result, seq):
    paths = _save_images(work, result, tool, seq)
    text = []
    for block in (result or {}).get("content") or []:
        if block.get("type") == "text":
            text.append(block.get("text", ""))
    if tool == "project_diff" and not (result or {}).get("isError"):
        payload_text = "\n".join(text).strip()
        try:
            diff_payload = json.loads(payload_text)
        except json.JSONDecodeError:
            diff_payload = {"text": payload_text}
        if ("outer_excess" not in diff_payload
                and isinstance(diff_payload.get("excess"), (int, float))):
            diff_payload["outer_excess"] = diff_payload["excess"]
        (_work(work) / "_project_diff.json").write_text(
            json.dumps(diff_payload, indent=2) + "\n", encoding="utf-8")
    payload = {"tool": tool, "isError": result.get("isError", False),
               "text": "\n".join(text).strip()}
    if paths:
        payload["images"] = paths
    print(json.dumps(payload, indent=2))


def _serve_loop(work):
    work = _work(work)
    host, port = _addr(work)
    pid_path = _pid(work)
    log_path = _log(work)
    _sock_ref(work).write_text(f"{host}:{port}\n", encoding="utf-8")
    for k, v in _load_env(work).items():
        os.environ[k] = str(v)
    # env.json sets PYTHONPATH=vendor and would hide src/cadai — then
    # project_diff kind=invented/missed never loaded (149 kept stashing
    # untagged clusters from the old see.py).
    src = str(ROOT / "src")
    vend = str(ROOT / "vendor")
    os.environ["PYTHONPATH"] = os.pathsep.join(
        [src, vend, os.environ.get("PYTHONPATH", "")])
    # Reinsert rather than merely checking membership: env/bootstrap code can
    # leave src present but behind an installed cadai package.
    sys.path[:] = [p for p in sys.path if p != src]
    sys.path.insert(0, src)
    sys.path.insert(0, str(ROOT))
    for name in list(sys.modules):
        if name == "cadai" or name.startswith("cadai."):
            del sys.modules[name]
    mpl = work / ".mplconfig"
    mpl.mkdir(exist_ok=True)
    os.environ.setdefault("MPLCONFIGDIR", str(mpl))

    from scripts.harness_v8 import Server

    srv = Server()
    srv.handle({"method": "initialize", "id": 0})

    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind((host, port))
    server.listen(8)
    pid_path.write_text(str(os.getpid()), encoding="utf-8")
    seq = 0
    with open(log_path, "a", encoding="utf-8") as logfh:
        logfh.write(f"serve pid={os.getpid()} addr={host}:{port} work={work}\n")
        logfh.flush()
        while True:
            conn, _ = server.accept()
            with conn:
                line, _ = _read_line(conn)
                if not line.strip():
                    continue
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError as e:
                    err = {"jsonrpc": "2.0", "id": None,
                           "error": {"code": -32700, "message": str(e)}}
                    conn.sendall(json.dumps(err).encode() + b"\n")
                    continue
                result = srv.handle(msg)
                mid = msg.get("id")
                if mid is None:
                    continue
                out = {"jsonrpc": "2.0", "id": mid}
                if result is None:
                    out["error"] = {"code": -32601,
                                    "message": f"unknown {msg.get('method')}"}
                else:
                    out["result"] = result
                conn.sendall(json.dumps(out).encode() + b"\n")
                if msg.get("method") == "tools/call":
                    seq += 1
                    p = msg.get("params") or {}
                    logfh.write(json.dumps({"seq": seq, "tool": p.get("name"),
                                            "args": p.get("arguments")}) + "\n")
                    logfh.flush()


def cmd_serve(work, background):
    work = _work(work)
    work.mkdir(parents=True, exist_ok=True)
    pid_path = _pid(work)
    port = _port(work)
    if pid_path.exists():
        try:
            pid = int(pid_path.read_text(encoding="utf-8").strip())
        except ValueError:
            pid = None
        listeners = set(_listen_pids(port))
        if pid and _alive(pid) and pid in listeners:
            print(f"harness already running pid={pid} addr={_sock_ref(work).read_text().strip()}")
            return
    cmd_stop(work)
    if background:
        log = open(_log(work), "a", encoding="utf-8")
        p = subprocess.Popen(
            [sys.executable, str(ROOT / "scripts" / "cursor_harness.py"),
             "serve", "--work", str(work)],
            cwd=str(ROOT), stdout=log, stderr=log,
            start_new_session=True)
        for _ in range(50):
            if _sock_ref(work).exists():
                print(f"harness pid={p.pid} addr={_sock_ref(work).read_text().strip()}")
                return
            time.sleep(0.1)
        print(f"started pid={p.pid} (socket not ready yet — check {_log(work)})")
        return
    print(f"harness listening {_addr(work)[0]}:{_addr(work)[1]}", flush=True)
    _serve_loop(work)


def _listen_pids(port):
    """PIDs in LISTEN on this TCP port. Orphans survive deleted harness.pid."""
    try:
        out = subprocess.check_output(
            ["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-t"],
            text=True, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.CalledProcessError):
        return []
    pids = []
    for tok in out.split():
        try:
            pids.append(int(tok))
        except ValueError:
            continue
    return pids


def _die(pid):
    if not _alive(pid):
        return
    os.kill(pid, signal.SIGTERM)
    for _ in range(20):
        if not _alive(pid):
            return
        time.sleep(0.05)
    if _alive(pid):
        os.kill(pid, signal.SIGKILL)


def cmd_stop(work):
    work = _work(work)
    pid_path = _pid(work)
    if pid_path.exists():
        try:
            pid = int(pid_path.read_text(encoding="utf-8").strip())
        except ValueError:
            pid = None
        if pid is not None:
            _die(pid)
            print(f"stopped pid={pid}")
        pid_path.unlink(missing_ok=True)
    # 149: pid/sock files were gone, process 25088 still held the port,
    # so every `serve` after `stop` kept talking to pre-upgrade code.
    for pid in _listen_pids(_port(work)):
        _die(pid)
        print(f"stopped listener pid={pid} port={_port(work)}")
    _sock_ref(work).unlink(missing_ok=True)


def cmd_call(work, tool, args_raw):
    work = _work(work)
    args = json.loads(args_raw) if args_raw else {}
    if isinstance(args, list):
        args = {"dims": args}
    elif (tool == "record_dimensions" and isinstance(args, dict)
          and "dims" not in args and "v" in args):
        args = {"dims": [args]}
    result = _rpc(work, "tools/call", {"name": tool, "arguments": args})
    seq = 0
    log = _log(work)
    if log.exists():
        seq = sum(1 for _ in log.open(encoding="utf-8") if _.strip())
    _print_result(work, tool, result, seq)


def cmd_list(work):
    result = _rpc(work, "tools/list")
    for t in result.get("tools") or []:
        print(t["name"])


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("serve", help="start persistent harness (foreground)")
    sp.add_argument("--work", required=True)
    sp.add_argument("--background", action="store_true")

    sp = sub.add_parser("stop")
    sp.add_argument("--work", required=True)

    sp = sub.add_parser("call")
    sp.add_argument("tool")
    sp.add_argument("--work", required=True)
    sp.add_argument("--args", default="", help="JSON object or array")

    sp = sub.add_parser("list")
    sp.add_argument("--work", required=True)

    a = ap.parse_args()
    if a.cmd == "serve":
        cmd_serve(a.work, a.background)
    elif a.cmd == "stop":
        cmd_stop(a.work)
    elif a.cmd == "call":
        cmd_call(a.work, a.tool, a.args)
    elif a.cmd == "list":
        cmd_list(a.work)


if __name__ == "__main__":
    main()
