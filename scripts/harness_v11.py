"""V11 native MCP entrypoint; implementation lives in cadai.v11."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
from cadai.v11 import common
from cadai.v11.common import *
from cadai.v11.server import Server


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--warm-tools", action="store_true",
                    help="prepare the schema cache and import the runtime before model launch")
    ap.add_argument("--kernel-worker", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--recover-session", action="store_true", help=argparse.SUPPRESS)
    args = ap.parse_args()
    if args.recover_session and not args.kernel_worker:
        ap.error("--recover-session is an internal CAD worker flag")
    if not args.kernel_worker and not args.warm_tools:
        from cadai.v11.mcp_supervisor import serve
        work = Path(os.environ.get("HARNESS_WORK") or ROOT / "results" / "v11").resolve()
        return serve([sys.executable, str(Path(__file__).resolve()), "--kernel-worker"], work, work)
    # DIE ALONE, NOT WITH WINDOWS. OCCT runs in this process by design, so a
    # runaway build used to grow until the machine fell over: python.exe at
    # 52-62 GB of commit, then bugcheck 0xEF, six times in nine days. The job
    # object makes the kernel refuse the next allocation instead; the
    # MemoryError path in handle() and the die_if_wedged watchdog turn that
    # refusal into a clean solo death whatever shape it arrives in.
    # Proof: scripts/check_memcap.py. HARNESS_MEM_CAP_GB=0 disables.
    common.CAP_BYTES, capmsg = cap_default()
    log(capmsg)
    if args.warm_tools:
        with tempfile.TemporaryDirectory(prefix="cadai-tools-") as work:
            os.environ.update(HARNESS_WORK=work, HARNESS_DRAWINGS="[]", HARNESS_MODE="gen",
                              HARNESS_PNG="", HARNESS_INPUT_STEP="", HARNESS_OUT="",
                              HARNESS_FIXTURE="_warm")
            os.environ.pop("HARNESS_DIMS", None)
            srv = Server()
            registered = set(srv._bd_tools())
            required = {"execute", "bank_candidate", "find_candidates", "interface_features"}
            if not required.issubset(registered) or not srv._cache_ready:
                raise RuntimeError("MCP runtime or warm tool cache is incomplete")
            print(json.dumps({"ready": True, "tools": len(srv.tools),
                              "cache": str(tool_cache_path())}))
        return
    srv = Server(recover_session=args.recover_session)
    try:
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except Exception:
                continue
            result = srv.handle(msg)
            if msg.get("id") is None:
                continue
            out = {"jsonrpc": "2.0", "id": msg["id"]}
            if result is None:
                out["error"] = {"code": -32601, "message": f"unknown {msg.get('method')}"}
            else:
                out["result"] = result
            sys.stdout.write(json.dumps(out) + "\n")
            sys.stdout.flush()
    except MemoryError:
        # Outside any tool call — serialising a huge result, reading a huge
        # line. Same cap, same answer.
        log("MemoryError outside a tool call — dying so Windows does not")
        os._exit(70)


if __name__ == "__main__":
    main()
