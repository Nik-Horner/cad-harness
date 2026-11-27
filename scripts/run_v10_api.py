"""Run the v10 CAD harness through either provider's native API.

Both providers share task assembly, MCP transport and verification continuation.
Use --provider openai or --provider anthropic; provider wrappers are aliases.
"""

import argparse
import atexit
import base64
import hashlib
import json
import os
import queue
import signal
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

BENCH = ROOT / "data" / "bench" / "cadgenbench"


# --------------------------------------------------------------------------
# stdio JSON-RPC client for harness_v10.py
# --------------------------------------------------------------------------
class MCPConnectionLost(RuntimeError):
    pass


class MCPRequestUnresolved(RuntimeError):
    pass


class StdioMCP:
    """The smallest client that speaks harness_v10.py's protocol.

    The server writes exactly one JSON object per line on stdout for every
    request that carries an id, and logs everything else to stderr. A reader
    thread drains stdout into a queue. CAD calls wait for their own terminal
    response or connection EOF; progress intervals never cancel or replay them.
    Only startup requests may use an explicit transport deadline.
    """

    def __init__(self, cmd, env, err_path, cwd):
        self.p = subprocess.Popen(
            cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=open(err_path, "w", encoding="utf-8"),
            text=True, encoding="utf-8", errors="replace", cwd=cwd, env=env,
            **({} if os.name == "nt" else {"start_new_session": True}))
        self._id = 0
        self._q = queue.Queue()
        self._inflight = None
        self._closed = False
        t = threading.Thread(target=self._reader, daemon=True)
        t.start()

    def _reader(self):
        try:
            for line in self.p.stdout:
                line = line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except Exception:
                    continue
                if isinstance(msg, dict):
                    self._q.put(msg)
        finally:
            self._q.put(None)   # EOF or reader failure

    def request(self, method, params=None, timeout=None, *, wait_interval=None, on_wait=None):
        if self._closed:
            raise MCPConnectionLost("harness connection is closed")
        if self._inflight is not None:
            raise MCPRequestUnresolved(f"MCP request {self._inflight} remains unresolved; no new request was sent")
        if method == "tools/call" and timeout is not None:
            raise ValueError("CAD calls do not accept a transport deadline; use wait_interval for observation")
        if wait_interval is not None and wait_interval <= 0:
            raise ValueError("wait_interval must be positive or None")
        self._id += 1
        rid = self._id
        req = {"jsonrpc": "2.0", "id": rid, "method": method,
               "params": params or {}}
        self._inflight = rid
        try:
            self.p.stdin.write(json.dumps(req) + "\n")
            self.p.stdin.flush()
        except (OSError, ValueError) as exc:
            self._closed = True
            raise MCPConnectionLost(f"harness transport failed during {method}: {exc}") from exc
        started = time.monotonic()
        deadline = None if timeout is None else started + timeout
        while True:
            wait = wait_interval if deadline is None else max(0.0, deadline - time.monotonic())
            try:
                msg = self._q.get(timeout=wait)
            except queue.Empty:
                if deadline is not None:
                    raise MCPRequestUnresolved(f"startup request {rid} ({method}) exceeded {timeout}s; its effect remains unresolved")
                if on_wait:
                    try:
                        on_wait({"request_id": rid, "method": method,
                                 "elapsed_s": round(time.monotonic() - started, 4),
                                 "process_returncode": self.p.poll(), "replayed": False})
                    except Exception as exc:
                        raise MCPRequestUnresolved(f"could not record waiting for request {rid}; no replay") from exc
                continue
            if msg is None:
                self._closed = True
                raise MCPConnectionLost(f"harness exited during {method} (rc={self.p.poll()})")
            if msg.get("id") == rid:
                self._inflight = None
                if "error" in msg:
                    raise RuntimeError(f"{method}: {msg['error']}")
                return msg.get("result")
            # Serialized requests have no other outstanding response to cache.

    def close(self):
        self._closed = True
        try:
            self.p.stdin.close()
        except Exception:
            pass
        try:
            if os.name == "nt":
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(self.p.pid)],
                               capture_output=True, timeout=60)
            else:
                # start_new_session fixes the group id to the original PID.
                # The leader may have exited while a CAD descendant remains.
                os.killpg(self.p.pid, signal.SIGKILL)
        except Exception:
            pass
        try:
            self.p.kill()
        except Exception:
            pass


from cadai.v10.providers import (  # noqa: E402
    ProviderResponseError, decode_arguments, make_adapter, mcp_result_to_output,
    mcp_tools_to_openai,
)
from cadai.v10.provider_protocol import (  # noqa: E402
    ProtocolError, TurnIdentityGuard, structured_refusal,
)

# --------------------------------------------------------------------------
def main(default_provider=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--provider", choices=("openai", "anthropic"),
                    default=default_provider, required=default_provider is None)
    ap.add_argument("--fixture",
                    help="CADGenBench fixture id (required unless --input-png)")
    ap.add_argument("--bench", help="declared fixture root; defaults to data/bench/cadgenbench under this source")
    ap.add_argument("--tool-cache", help="shared harness tool-schema cache file")
    ap.add_argument(
        "--input-png",
        help="Web/Proto only — not for CADGenBench runs",
    )
    ap.add_argument(
        "--hobby-brief",
        default="",
        help="Proto: plain-language design brief injected into the task",
    )
    ap.add_argument("--out", help="defaults to results/v10_<provider>_<fixture>/")
    ap.add_argument("--dims", help="preload a previous run's dims.json")
    ap.add_argument("--model", help="explicit model ID; defaults to gpt-6-astra or claude-opus-5-5")
    ap.add_argument("--cli", action="store_true",
                    help="accepted for argv compatibility with run_v10.py "
                         "(older sweep scripts pass it); no effect here")
    ap.add_argument("--effort", default="high",
                    choices=("low", "medium", "high", "xhigh", "max"))
    ap.add_argument("--max-turns", type=int, default=120,
                    help="API turns per continuation episode, not a total run cap")
    ap.add_argument("--max-output-tokens", type=int, default=65536,
                    help="output allowance per API request, including reasoning")
    ap.add_argument("--max-cost-usd", type=float,
                    help="opt-in Opus 5.5 draw reservation ceiling, including compaction; incomplete stays incomplete")
    ap.add_argument("--timeout", type=int, default=0,
                    help="optional fixture wall-clock deadline; 0 disables it")
    ap.add_argument("--tool-timeout", type=int, default=0,
                    help="legacy flag name: optional wait-report interval in seconds, "
                         "not a CAD deadline; 0 waits for the same call without periodic reports")
    ap.add_argument("--resume-rounds", type=int, default=0,
                    help="after the run stops, hand back an accounting prompt "
                         "and let it continue. 0 = off.")
    ap.add_argument("--verification-loop", action=argparse.BooleanOptionalAction, default=True,
                    help="continue the same response chain until the verification bar passes")
    ap.add_argument("--prompt", default="ours",
                    choices=("ours", "his", "merged"),
                    help="which prompt drives the run")
    ap.add_argument("--attach-png", action="store_true",
                    help="ALSO send every declared drawing sheet (or hobby "
                         "concept image) as direct image input on the first "
                         "turn. Default off so the "
                         "same task starts through MCP for either provider.")
    ap.add_argument("--detail", default="high",
                    choices=("low", "high", "auto", "original"),
                    help="image detail for tool-returned images")
    ap.add_argument("--brief", default="",
                    help="R&D only (HARNESS_ALLOW_BRIEF=1). Refused on a "
                         "validated board — notes from a prior part.")
    ap.add_argument("--dry-run", action="store_true",
                    help="spawn the harness, list and convert its tools, "
                         "print the assembled prompts, exit. No API key needed.")
    a = ap.parse_args()
    bench = Path(a.bench).resolve() if a.bench else BENCH
    tool_cache = Path(a.tool_cache).resolve() if a.tool_cache else None
    if a.bench and not bench.is_dir():
        ap.error("--bench must name an existing fixture root directory")
    a.model = a.model or ("gpt-6-astra" if a.provider == "openai" else "claude-opus-5-5")
    if a.max_cost_usd is not None:
        import math
        if (not math.isfinite(a.max_cost_usd) or a.max_cost_usd <= 0
                or a.provider != "anthropic" or a.model != "claude-opus-5-5"):
            ap.error("--max-cost-usd requires a positive finite ceiling and Anthropic claude-opus-5-5")
    if a.max_turns < 1 or a.max_output_tokens < 1 or a.timeout < 0 or a.tool_timeout < 0:
        ap.error("turns and output tokens must be positive; fixture timeout and wait-report interval may be zero")
    if not a.fixture and not a.input_png:
        ap.error("pass --fixture or --input-png")

    from cadai.memcap import cap_default
    print(cap_default()[1], flush=True)

    from scripts.toolloop_v10 import SYSTEM, EDITING

    # Verbatim from run_v10.py so "his"/"ours"/"merged" mean the same thing
    # under both drivers.
    def load_prompt(kind):
        policy = (ROOT / "prompts" / "v10" / "OPERATIONS.md").read_text(encoding="utf-8")
        if a.prompt == "ours":
            text = SYSTEM + (EDITING if kind == "edit" else "")
            tools = ROOT / "prompts" / "v10" / "TOOLS.md"
            if kind == "gen" and tools.exists():
                text += "\n\n" + tools.read_text(encoding="utf-8")
            return text + "\n\n" + policy
        base = ROOT / "prompts" / "v10" / ("edit_base.txt" if kind == "edit"
                                   else "gen_base.txt")
        text = base.read_text(encoding="utf-8")
        if a.prompt == "merged":
            tools = ROOT / "prompts" / "v10" / "TOOLS.md"
            if tools.exists():
                text += "\n\n" + tools.read_text(encoding="utf-8")
            extra = ROOT / "prompts" / "v10" / "OURS.md"
            if extra.exists():
                import re
                doctrine = extra.read_text(encoding="utf-8")
                if kind == "edit":
                    doctrine = re.sub(
                        r"<!--\s*gen-only\s*-->.*?<!--\s*/gen-only\s*-->",
                        "", doctrine, flags=re.S)
                text += "\n\n" + doctrine
        return text + "\n\n" + policy

    hobby = bool(a.input_png)
    if hobby:
        png = Path(a.input_png).resolve()
        if not png.is_file():
            sys.exit(f"missing --input-png {png}")
        fixture_label = "hobby"
        step_in = Path("/nonexistent")
        instr = Path("/nonexistent")
        work = Path(a.out or ROOT / "results" / f"v10_{a.provider}_hobby").resolve()
        is_edit = False
        drawings = [png]
    else:
        d = bench / a.fixture
        from scripts.fixture_inputs_v10 import fixture_inputs
        try:
            drawings, step_in, instruction, is_edit = fixture_inputs(d)
        except ValueError as e:
            sys.exit(f"fixture {a.fixture}: {e}")
        png = drawings[0] if drawings else None
        fixture_label = a.fixture
        work = Path(a.out or ROOT / "results" / f"v10_{a.provider}_{a.fixture}").resolve()

    from scripts.fixture_inputs_v10 import check_official_inputs
    try:
        check_official_inputs(bench, fixture_label, ROOT, os.environ.get("V10_OFFICIAL_INPUT_IDENTITY"))
    except ValueError as exc:
        sys.exit(f"official input identity failed before API launch: {exc}")
    work.mkdir(parents=True, exist_ok=True)
    if a.max_cost_usd is not None and not a.dry_run:
        from cadai.v10.spend import claim_draw
        try:
            claim_draw(work, a.max_cost_usd)
        except (OSError, ValueError) as exc:
            sys.exit(str(exc))
    out_step = work / "output.step"
    from cadai.v10.completion_evidence import declare_inputs
    try:
        input_declaration = declare_inputs(drawings, step_in if is_edit else None,
            hashlib.sha256(instruction.encode("utf-8")).hexdigest() if is_edit else "")
    except (OSError, ValueError) as e:
        sys.exit(f"input identity failed before API launch: {e}")
    from cadai.v10.runtime_evidence import prepare_expected
    prepare_expected(work)
    # Same explicit harness configuration as run_v10.py; parent env is inherited.
    srv_env = {**({"HARNESS_PNG": str(png)} if png is not None else {}),
               "HARNESS_DRAWINGS": json.dumps([str(p) for p in drawings]),
               **({"V10_OFFICIAL_INPUT_IDENTITY": os.environ["V10_OFFICIAL_INPUT_IDENTITY"]}
                  if "V10_OFFICIAL_INPUT_IDENTITY" in os.environ else {}),
               "HARNESS_INPUT_STEP": str(step_in) if is_edit else "",
               "HARNESS_INSTRUCTION_SHA256": hashlib.sha256(instruction.encode("utf-8")).hexdigest() if is_edit else "",
               "HARNESS_OUT": str(out_step),
               "HARNESS_WORK": str(work),
               "HARNESS_MODE": "edit" if is_edit else "gen",
               "HARNESS_FIXTURE": fixture_label,
               "HARNESS_NATIVE_EXPECTED": str(work / "native-runtime-expected.json"),
               "BUILD123D_IN_PROCESS": "1",
               "PYTHONPATH": os.pathsep.join([str(ROOT / "src"), str(ROOT / "vendor_v10")]),
               **({"HARNESS_TOOL_CACHE": str(tool_cache)} if tool_cache is not None else {}),
               **({"HARNESS_TOOL_CACHE_SHA256": os.environ["HARNESS_TOOL_CACHE_SHA256"]}
                  if tool_cache is not None and "HARNESS_TOOL_CACHE_SHA256" in os.environ else {}),
               **({"PYTHONDONTWRITEBYTECODE": os.environ["PYTHONDONTWRITEBYTECODE"]}
                  if "PYTHONDONTWRITEBYTECODE" in os.environ else {}),
               **{k: v for k, v in os.environ.items() if k.startswith("V7_")},
               **({"HARNESS_DIMS": str(Path(a.dims).resolve())}
                  if a.dims else {})}
    cfg = {"mcpServers": {"cad": {"command": sys.executable,
                                  "args": [str(ROOT / "scripts" / "harness_v10.py")],
                                  "env": srv_env}}}
    (work / "mcp.json").write_text(json.dumps(cfg, indent=1), encoding="utf-8")

    if is_edit:
        task = ("EDIT the loaded part.\n\nINSTRUCTION:\n"
                + instruction)
        task += ("\n\nCall load_input() to load the declared starting STEP "
                 "and register original. Bank its valid unchanged export "
                 "before editing. Do not import any other file.")
    elif hobby:
        brief = (a.hobby_brief or "").strip() or "(no brief provided)"
        sys.path.insert(0, str(ROOT / "src"))
        from cadai.doc.model import schema_for_prompt
        from cadai.doc.rules import rules_for_prompt
        task = (
            "Build a single watertight part for 3D printing AS A FREECAD "
            "FEATURE TREE the maker can edit later.\n\n"
            f"DESIGN BRIEF:\n{brief}\n\n"
            "The harness loaded a CONCEPT RENDER (not a dimensioned engineering "
            "drawing). Match overall shape, proportions, and character. Where "
            "millimetre sizes are not printed on the image, choose reasonable "
            "printable dimensions consistent with the brief.\n\n"
            "HOW TO BUILD: write a recipe and call part_recipe(recipe). FreeCAD "
            "turns it into constrained sketches + pads/pockets/holes/fillets "
            "and loads the solid here; check it with the usual tools, revise "
            "the recipe, call part_recipe again. Use parameters for sizes the "
            "maker will want to change (wall, overall width, hole size). Give "
            "every feature a short friendly name. execute is for scratch only; "
            "export must follow part_recipe.\n\n"
            + schema_for_prompt() + "\n\n" + rules_for_prompt()
        )
    else:
        task = ("Build this part from the drawing. Reproduce every printed "
                "dimension exactly, in millimetres.")
    if not hobby:
        from scripts.fixture_inputs_v10 import drawing_task
        task += drawing_task(drawings)
    if hobby:
        task += ("\n\nUse the loaded drawing through the harness tools. "
                 f"When finished, export() to:\n{out_step}")
    else:
        task += ("\n\nUse the declared inputs through the harness tools. When "
                 "finished, bank_candidate(filename=...) to the path below and "
                 "confirm banked=true. A failed candidate must preserve the "
                 f"previous valid STEP.\n{out_step}")
    if a.brief:
        if os.environ.get("HARNESS_ALLOW_BRIEF") != "1":
            sys.exit("refusing --brief: fixture notes from a prior part are "
                     "coaching. A validated board does not pass them. "
                     "HARNESS_ALLOW_BRIEF=1 is R&D only.")
        task += "\n\nFIXTURE NOTES (from prior measurement of this part):\n" \
                + Path(a.brief).read_text(encoding="utf-8").strip()

    prompt = load_prompt("edit" if is_edit else "gen").replace("{OUTPUT}",
                                                               str(out_step))
    (work / "system.txt").write_text(prompt, encoding="utf-8")
    (work / "task.txt").write_text(task, encoding="utf-8")

    from cadai.v10.validity_gate import preflight as validity_preflight
    try:
        validity_metadata = validity_preflight(ROOT)
    except (OSError, ValueError) as e:
        sys.exit(f"validity preflight failed before provider launch: {e}")

    # ---- spawn the harness and read its tools -------------------------------
    server_env = dict(os.environ, **srv_env)
    for key in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY"):
        server_env.pop(key, None)
    mcp = StdioMCP([sys.executable, str(ROOT / "scripts" / "harness_v10.py")],
                   server_env, work / "server.err", str(ROOT))
    atexit.register(mcp.close)
    try:
        mcp.request("initialize", {"protocolVersion": "2024-11-05",
                                   "capabilities": {},
                                   "clientInfo": {"name": "run_v10_api",
                                                  "version": "1"}},
                    wait_interval=30)
        raw_tools = (mcp.request("tools/list", wait_interval=30) or {}).get("tools", [])
    except Exception as e:
        mcp.close()
        tail = (work / "server.err").read_text(encoding="utf-8",
                                               errors="replace")[-1500:]
        sys.exit(f"harness failed to start: {e}\nserver.err tail:\n{tail}")
    from cadai.v10.providers import mcp_tools_to_anthropic
    tools = (mcp_tools_to_openai(raw_tools) if a.provider == "openai"
             else mcp_tools_to_anthropic(raw_tools))

    print(f"fixture {fixture_label} -> {out_step}")
    print(f"provider={a.provider} model={a.model} effort={a.effort} prompt={a.prompt} "
          f"{len(prompt)} chars, attach_png={a.attach_png}, detail={a.detail}, "
          f"resume_rounds={a.resume_rounds}, "
          f"V7 flags={ {k: v for k, v in os.environ.items() if k.startswith('V7_')} or 'none'}")
    print(f"{len(tools)} harness tools, max {a.max_turns} turns, "
          + (f"deadline {a.timeout}s\n" if a.timeout > 0 else "no fixture deadline\n"), flush=True)

    if a.dry_run:
        print("DRY RUN — tools exposed to the model:")
        for t in tools:
            print(f"  {t['name']:<22} {t['description'][:70]!r}")
        # one real round-trip through a cheap tool proves tools/call works
        probe = next((t["name"] for t in tools
                      if t["name"] in ("measure", "validate", "see_drawing")),
                     None)
        if probe:
            r = mcp.request("tools/call", {"name": probe, "arguments": {}},
                            wait_interval=a.tool_timeout or None)
            parts, txt, n_img = mcp_result_to_output(r, a.detail)
            print(f"\nprobe {probe}: {len(parts)} part(s), {n_img} image(s), "
                  f"isError={bool(r.get('isError'))}\n  {txt[:300]!r}")
        mcp.close()
        print("\ndry run ok")
        return

    # ---- the loop ---------------------------------------------------------
    try:
        check_official_inputs(bench, fixture_label, ROOT, os.environ.get("V10_OFFICIAL_INPUT_IDENTITY"))
    except ValueError as exc:
        mcp.close()
        sys.exit(f"official input identity failed before API launch: {exc}")
    key_name = "OPENAI_API_KEY" if a.provider == "openai" else "ANTHROPIC_API_KEY"
    if not os.environ.get(key_name):
        mcp.close()
        sys.exit(f"{key_name} is not set")
    try:
        adapter = make_adapter(a.provider, a.model, a.effort, a.max_output_tokens)
        from cadai.v10.request_journal import RequestJournal
        adapter.request_journal = RequestJournal(work, a.provider)
        if a.max_cost_usd is not None:
            from cadai.v10.spend import SpendGuard
            def record_spend(event):
                with (work / "spend.jsonl").open("a", encoding="utf-8") as spend_fh:
                    spend_fh.write(json.dumps(dict(event, time_ns=time.time_ns())) + "\n")
                    spend_fh.flush()
                    os.fsync(spend_fh.fileno())
            adapter.spend_guard = SpendGuard(a.max_cost_usd, a.model, record_spend)
    except Exception as e:
        mcp.close()
        sys.exit(f"could not initialize {a.provider} SDK: {e}")

    first = [{"type": "input_text", "text": task}]
    if a.attach_png:
        for p in drawings:
            b64 = base64.b64encode(p.read_bytes()).decode("ascii")
            mime = "image/jpeg" if p.suffix.lower() in (".jpg", ".jpeg") else "image/png"
            first.append({"type": "input_image",
                          "image_url": f"data:{mime};base64,{b64}",
                          "detail": a.detail})
    pending_input = [{"role": "user", "content": first}]

    log = work / "cli.jsonl"
    calls, turns, n_calls = {}, 0, 0
    observed_models = set()
    model_identity_failure = None
    provider_protocol_failure = None
    provider_refusal = None
    identity_guard = TurnIdentityGuard()
    dead = threading.Event()
    deadline_reached = threading.Event()
    t0 = time.time()
    from cadai.v10.infrastructure_failure import reason as infrastructure_failure
    from scripts.run_manifest_v10 import model_matches

    def _reaper():
        if not dead.is_set():
            print(f"\nDEADLINE {a.timeout}s reached - killing", flush=True)
            deadline_reached.set()
            dead.set()
            mcp.close()

    watchdog = threading.Timer(a.timeout, _reaper) if a.timeout > 0 else None
    if watchdog:
        watchdog.daemon = True
        watchdog.start()

    from cadai.v10.observability import EventWriter, PendingRequest, provider_error
    from cadai.v10.verification_workflow import progress_context, provider_workflow
    writer = EventWriter()

    def record(fh, event):
        # Attribute request/usage/error and maintenance events to the current
        # native phase, without sending extra messages or changing the model.
        writer(fh, {"workflow_context": progress_context(work), **event})

    def run_loop(fh, max_turns, tag=""):
        """One agentic episode: send pending_input, execute tool calls, repeat
        until the model stops calling tools or the turn cap hits.
        Returns the final assistant text (may be '')."""
        nonlocal pending_input, turns, n_calls, model_identity_failure
        nonlocal provider_protocol_failure, provider_refusal
        final_text = ""
        for _ in range(max_turns):
            if dead.is_set() or infrastructure_failure(work):
                break
            observation = PendingRequest(lambda event: record(fh, event), a.provider, turns + 1)
            try:
                with observation:
                    adapter.workflow = provider_workflow(work)
                    record(fh, {"type": "provider_workflow", "workflow": adapter.workflow})
                    resp = adapter.respond(prompt, pending_input, tools)
            except Exception as e:
                failure = provider_error(e, getattr(adapter, "last_request", None))
                spend_guard = getattr(adapter, "spend_guard", None)
                if (spend_guard is not None and getattr(adapter, "last_request", None) is not None
                        and not getattr(adapter, "last_request_completed", False)
                        and getattr(e, "status_code", None) in (400, 401, 403, 404, 422, 429)):
                    spend_guard.rejected(e.status_code)
                with (work / "provider-errors.jsonl").open("a", encoding="utf-8") as error_fh:
                    record(error_fh, {"provider": a.provider, "elapsed_s": observation.elapsed,
                                      **failure})
                if isinstance(e, ProviderResponseError):
                    turns += 1
                    record(native_fh, {"provider": a.provider, "turn": turns, "response": e.raw,
                                       "elapsed_s": observation.elapsed,
                                       "request": getattr(adapter, "last_request", None)})
                    observed_model = e.raw.get("model") if isinstance(e.raw, dict) else None
                    if isinstance(observed_model, str) and observed_model.strip():
                        observed_models.add(observed_model)
                    provider_protocol_failure = str(e)
                    record(fh, {"type": "provider_protocol_failure", "provider": a.provider,
                                "reason": provider_protocol_failure})
                record(fh, {"type": "api_error", "provider": a.provider, "error": failure["error"][:2000],
                            "elapsed_s": observation.elapsed,
                            "request": getattr(adapter, "last_request", None),
                            "request_kind": getattr(adapter, "last_request_kind", "turn"),
                            "outcome_unknown": getattr(adapter, "last_request", None) is not None
                                               and not isinstance(e, ProviderResponseError)
                                               and not getattr(adapter, "last_request_completed", False)
                                               and getattr(e, "status_code", None) not in
                                                   (400, 401, 403, 404, 422, 429),
                            "status_code": getattr(e, "status_code", None),
                            "provider_request_id": getattr(e, "request_id", None),
                            "progress_log_error": observation.failure})
                print(f"\nAPI error: {failure['error'][:400]}", flush=True)
                dead.set()
                break
            turns += 1
            record(fh, {"type": "response", "provider": a.provider, "id": resp.id,
                        "model": resp.model, "usage": resp.usage, "status": resp.status,
                        "request": turns, "elapsed_s": observation.elapsed,
                        "progress_log_error": observation.failure})
            # Complete native responses retain reasoning and tool-call evidence.
            record(native_fh, {"provider": a.provider, "turn": turns, "response": resp.raw,
                               "elapsed_s": observation.elapsed,
                               "request": getattr(adapter, "last_request", None)})
            if isinstance(resp.model, str):
                observed_models.add(resp.model)
            if not model_matches([resp.model], a.model):
                model_identity_failure = (f"Requested model {a.model!r}, but the provider "
                                          f"returned {resp.model!r}; no tools dispatched from this response.")
                record(fh, {"type": "model_identity_failure", "provider": a.provider,
                            "model_requested": a.model, "model_observed": resp.model,
                            "reason": model_identity_failure})
                print(f"\nMODEL IDENTITY FAILURE: {model_identity_failure}", flush=True)
                dead.set()
                break
            provider_refusal = structured_refusal(resp, a.provider)
            if provider_refusal is not None:
                record(fh, {"type": "provider_refusal", "provider": a.provider,
                            "response_id": resp.id, "reason": provider_refusal})
                print(f"\nPROVIDER REFUSAL: {provider_refusal}", flush=True)
                dead.set()
                break
            try:
                identity_guard.validate(resp, a.provider)
            except ProtocolError as exc:
                provider_protocol_failure = str(exc)
                record(fh, {"type": "provider_protocol_failure", "provider": a.provider,
                            "response_id": resp.id, "reason": provider_protocol_failure})
                print(f"\nPROVIDER PROTOCOL FAILURE: {provider_protocol_failure}", flush=True)
                dead.set()
                break
            fn_calls, texts = resp.calls, resp.texts
            if texts:
                final_text = "\n".join(texts)
                # mirror claude stream-json enough for existing readers
                record(fh, {"type": "assistant", "message": {"content": [
                    {"type": "text", "text": final_text}]}})
            if not fn_calls:
                pending_input = []
                if resp.status == "incomplete":
                    from scripts.verification_loop_v10 import verification_feedback
                    remaining = verification_feedback(work, out_step, input_declaration)
                    pending_input = [{"role": "user", "content": [{"type": "input_text",
                        "text": "Your response reached its output limit before a completed action. "
                        "Take the smallest concrete next verification or repair step on the same candidate. "
                        "Use analyze for algebra/read-only calculations and publish source-derived "
                        "requirements and measurement bindings. Inspect more source only for an identified "
                        "unresolved reading. Do not repeat the general drawing survey or replay completed tools.\n"
                        + (remaining or "The saved verification bar passes; report completion.")}]}]
                    continue
                break
            outputs = []
            for fc in fn_calls:
                if dead.is_set() or infrastructure_failure(work):
                    break
                argument_error = None
                try:
                    args = decode_arguments(fc.arguments)
                except (ValueError, TypeError) as e:
                    args = fc.arguments
                    argument_error = f"Invalid tool arguments: {e}"
                n_calls += 1
                calls[fc.name] = calls.get(fc.name, 0) + 1
                # KEEP THE mcp__cad__ PREFIX. rnd.py matches
                # r'^  \[\s*\d+\] mcp__cad__export' and run_features.py does
                # name.split('__')[-1]; a bare name breaks both.
                full = f"mcp__cad__{fc.name}"
                print(f"  [{tag}{n_calls:3d}] {full}", flush=True)
                record(fh, {"type": "assistant", "message": {"content": [
                    {"type": "tool_use", "name": full, "input": args,
                     "id": fc.call_id}]}})
                harness_dead = False
                tool_started = time.monotonic()
                record(fh, {"type": "tool_dispatch", "tool": full, "call_id": fc.call_id,
                            "response_id": resp.id, "turn": turns})
                try:
                    if argument_error:
                        raise ValueError(argument_error)
                    if fc.name not in {t["name"] for t in raw_tools}:
                        raise ValueError(f"Unknown tool: {fc.name}")
                    r = mcp.request("tools/call",
                                    {"name": fc.name, "arguments": args},
                                    wait_interval=a.tool_timeout or None,
                                    on_wait=lambda event: record(fh, {"type": "tool_wait", "tool": full, **event}))
                except Exception as e:
                    harness_dead = isinstance(e, (MCPConnectionLost, MCPRequestUnresolved))
                    r = {"content": [{"type": "text",
                                      "text": f"HARNESS FAILURE: {e}"}],
                         "isError": True}
                parts, txt, n_img = mcp_result_to_output(r, a.detail)
                record(fh, {"type": "tool_completed", "tool": full, "call_id": fc.call_id,
                            "turn": turns, "elapsed_s": round(time.monotonic() - tool_started, 4),
                            "is_error": bool(r.get("isError")), "model_text_chars": len(txt),
                            "images": n_img, "connection_lost": harness_dead})
                record(fh, {"type": "user", "message": {"content": [
                    {"type": "tool_result", "tool_use_id": fc.call_id,
                     "is_error": bool(r.get("isError")),
                     "content": [{"type": "text", "text": txt[:20000]}]
                                + [{"type": "image", "note": "omitted"}] * n_img}]}})
                if harness_dead:
                    # A lost connection or unresolved dispatch is incomplete.
                    # Do not send another CAD operation or respawn this run.
                    print(f"\nHARNESS DIED during {full}: {txt[:200]}",
                          flush=True)
                    record(fh, {"type": "harness_died", "tool": full})
                    dead.set()
                    break
                outputs.append({"type": "function_call_output",
                                "call_id": fc.call_id, "output": parts,
                                "is_error": bool(r.get("isError"))})
            pending_input = outputs
            if a.verification_loop and any(call.name == "completion_status" for call in fn_calls) \
                    and not dead.is_set() and not infrastructure_failure(work):
                from scripts.verification_loop_v10 import verification_feedback
                if verification_feedback(work, out_step, input_declaration) is None:
                    record(fh, {"type": "verified_completion", "request": turns,
                                "reason": "Explicit completion_status passed current saved-output verification"})
                    break
        return final_text

    with open(log, "w", encoding="utf-8") as fh, \
            open(work / "api.jsonl", "w", encoding="utf-8") as native_fh:
        def record_compaction(raw, request, elapsed):
            record(native_fh, {"provider": a.provider, "kind": "compaction",
                               "response": raw, "request": request, "elapsed_s": elapsed})
            record(fh, {"type": "response", "request_kind": "compaction", "provider": a.provider,
                        "id": raw.get("id"), "model": raw.get("model"), "usage": raw.get("usage", {}),
                        "status": raw.get("stop_reason"), "request": request, "elapsed_s": elapsed})
            observed_model = raw.get("model")
            if isinstance(observed_model, str):
                observed_models.add(observed_model)
            if not model_matches([observed_model], a.model):
                raise RuntimeError("Compaction model identity mismatch; no CAD execution")
            identity_guard.validate_native(raw, a.provider)

        if a.provider == "anthropic":
            adapter.on_compaction_response = record_compaction
            adapter.on_compaction_fallback = lambda decision: record(native_fh, {
                "provider": a.provider, "kind": "compaction_kept_history", **decision})
        record(fh, {"type": "system", "driver": "run_v10_api", "provider": a.provider,
                    "model": a.model, "effort": a.effort, "prompt": a.prompt,
                    "max_output_tokens": a.max_output_tokens,
                    "max_cost_usd": a.max_cost_usd,
                    "context_compaction_tokens": getattr(adapter, "compact_at_tokens", None),
                    "prompt_cache": ({"automatic_ttl": "1h", "static_tools_ttl": "1h"}
                                     if a.provider == "anthropic" else "provider default"),
                    "fixture": fixture_label, "tools": [t["name"] for t in tools]})
        final = run_loop(fh, a.max_turns)
        record(fh, {"type": "result", "result": final[:4000],
                    "turns": turns, "tool_calls": n_calls,
                    "seconds": round(time.time() - t0)})
        print(f"\nresult: {final[:400]}")

        # Continue the same candidate and response chain, not another draw.
        from scripts.run_v10 import _stop_check
        from scripts.verification_loop_v10 import verification_feedback
        rnd = 0
        while not dead.is_set():
            if infrastructure_failure(work):
                break
            if a.verification_loop:
                note = verification_feedback(work, out_step, input_declaration)
            elif rnd < a.resume_rounds and out_step.exists():
                note = _stop_check(out_step, work)
            else:
                break
            if not note:
                break
            rnd += 1
            print(f"\nVERIFY LOOP {rnd} — "
                  f"{note.splitlines()[0]}", flush=True)
            record(fh, {"type": "user", "message": {"content": [
                {"type": "text", "text": note}]}, "resume": rnd})
            before = n_calls
            # At an episode cap, tool outputs still await the next response.
            # Keep them ahead of feedback; dropping them breaks the call chain.
            pending_input = [item for item in pending_input
                             if item.get("type") == "function_call_output"] + [{"role": "user",
                              "content": [{"type": "input_text", "text": note}]}]
            final = run_loop(fh, a.max_turns, tag=f"r{rnd}:")
            record(fh, {"type": "result", "result": final[:4000],
                        "turns": turns, "tool_calls": n_calls,
                        "seconds": round(time.time() - t0)})
            print(f"verify loop {rnd}: {n_calls - before} further tool calls",
                  flush=True)

    if watchdog:
        watchdog.cancel()
    mcp.close()

    print(f"\ntool calls: {dict(sorted(calls.items(), key=lambda k: -k[1]))}")
    print(f"exported: {out_step.exists()}  log: {log}")
    if not calls:
        tail = (work / "server.err").read_text(encoding="utf-8",
                                               errors="replace")[-1500:]
        print("\nNO TOOL CALLS. server.err tail:\n" + tail)
    ok, why = False, "no output STEP"
    if out_step.exists():
        from scripts.toolloop_v10 import _gate_step
        ok, why = _gate_step(str(out_step))
        print(f"benchmark gate: {'PASS' if ok else 'FAIL'} {why}")


    bar_passed = verification_feedback(work, out_step, input_declaration) is None
    from scripts.run_manifest_v10 import hash_file
    terminal_failure = infrastructure_failure(work)
    complete = ok and bar_passed and not dead.is_set() and not terminal_failure
    status = {"schema": "cadai.v10.api-driver-status.v1", "schema_version": 1,
              "fixture": fixture_label, "model": a.model, "provider": a.provider,
              "model_requested": a.model, "models_observed": sorted(observed_models),
              "effort": a.effort, "max_turns": a.max_turns,
              "max_output_tokens": a.max_output_tokens, "detail": a.detail,
              "max_cost_usd": a.max_cost_usd,
              "logged_estimated_cost_usd": float(adapter.spend_guard.spent)
                  if getattr(adapter, "spend_guard", None) is not None else None,
              "unresolved_reserved_cost_usd": float(adapter.spend_guard.reserved)
                  if getattr(adapter, "spend_guard", None) is not None else None,
              "tool_wait_interval": a.tool_timeout, "attach_png": a.attach_png,
              "timeout_seconds": a.timeout, "deadline_reached": deadline_reached.is_set(),
              "verification_loop": a.verification_loop, "driver_completed": True,
              "driver_returncode": 0 if complete else 1,
              "output_path": str(out_step.resolve()),
              "output_sha256": hash_file(out_step) if out_step.is_file() else None,
              "turns": turns, "tool_calls": n_calls, "continuations": rnd,
              "verification_bar_passed": bar_passed,
              "gate_passed": ok, "gate_reason": why,
              "interrupted": dead.is_set(),
              "model_identity_failure": model_identity_failure,
              "provider_protocol_failure": provider_protocol_failure,
              "provider_refusal": provider_refusal,
              "terminal_infrastructure_failure": terminal_failure,
              "validity_gate": validity_metadata,
              "complete": complete}
    (work / "driver-status.json").write_text(json.dumps(status, indent=2), encoding="utf-8")
    # Bind the completed driver to the full response transcript after gating.
    with open(work / "api.jsonl", "a", encoding="utf-8") as native_fh:
        record(native_fh, {"kind": "driver_completed", "provider": a.provider, "status": status})
    if not status["complete"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
