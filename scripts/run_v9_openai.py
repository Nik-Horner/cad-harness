"""Run the v9 harness with an OpenAI model as the driver — GPT-6 Astra by default.

    python scripts/run_v9_openai.py --fixture 149 --prompt his --effort high
    python scripts/run_v9_openai.py --fixture 149 --dry-run     # no API key needed

SAME HARNESS, DIFFERENT DRIVER. scripts/harness_v9.py is untouched: it is a
stdio JSON-RPC MCP server (initialize / tools/list / tools/call) that never
knew which model was on the other end. run_v9.py reaches it through the claude
CLI; this file reaches it through the OpenAI Responses API with a sixty-line
JSON-RPC client. The prompt assembly, the mcp env block, the deadline, the
resume/accounting loop and the summary lines are ported from run_v9.py so the
two runners are the same experiment with one variable changed.

WHY THE MODEL IS THE VARIABLE WORTH CHANGING. Leaderboard 2026-09-10: every
submission ahead of our 0.6581 runs GPT-6 Astra — 0.7922, 0.7160, 0.7149,
0.7107 — and the one with public code (pzfreo, 0.7149) is a thin driver over
the same build123d-mcp family we already wrap, with the generation prompt we
already vendor as prompts/gen_base.txt. His edge is not harness cleverness.

WHY HAND-ROLLED AND NOT THE AGENTS SDK. The harness delivers vision THROUGH
tool results — see_drawing, grid, depth_map, render_view return
{"type":"image","data":<b64>} blocks — and the Responses API accepts that
shape only as a `function_call_output` whose `output` is an array of
`input_text` / `input_image` parts. Owning the loop means owning that
conversion, the spawned server's env, the process-group kill, and the
transcript. One dependency: `openai`.
"""

import argparse
import base64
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

BENCH = ROOT / "data" / "bench" / "cadgenbench"


# --------------------------------------------------------------------------
# stdio JSON-RPC client for harness_v9.py
# --------------------------------------------------------------------------
class StdioMCP:
    """The smallest client that speaks harness_v9.py's protocol.

    The server writes exactly one JSON object per line on stdout for every
    request that carries an id, and logs everything else to stderr. A reader
    thread drains stdout into a queue so a per-call timeout can fire without
    losing a late reply; a call that outlives its deadline is the same
    "one stuck boolean for 609 minutes" failure run_v9.py documents, and the
    only cure is the wall-clock reaper — but naming the call helps.
    """

    def __init__(self, cmd, env, err_path, cwd):
        self.p = subprocess.Popen(
            cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=open(err_path, "w", encoding="utf-8"),
            text=True, encoding="utf-8", errors="replace", cwd=cwd, env=env,
            **({} if os.name == "nt" else {"start_new_session": True}))
        self._id = 0
        self._q = queue.Queue()
        self._pending = {}
        t = threading.Thread(target=self._reader, daemon=True)
        t.start()

    def _reader(self):
        for line in self.p.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except Exception:
                continue
            self._q.put(msg)
        self._q.put(None)   # EOF

    def request(self, method, params=None, timeout=None):
        self._id += 1
        rid = self._id
        req = {"jsonrpc": "2.0", "id": rid, "method": method,
               "params": params or {}}
        self.p.stdin.write(json.dumps(req) + "\n")
        self.p.stdin.flush()
        deadline = None if timeout is None else time.time() + timeout
        while True:
            if rid in self._pending:
                return self._pending.pop(rid)
            wait = None if deadline is None else max(0.0, deadline - time.time())
            try:
                msg = self._q.get(timeout=wait)
            except queue.Empty:
                raise TimeoutError(f"{method} exceeded {timeout}s")
            if msg is None:
                raise RuntimeError(f"harness exited during {method} "
                                   f"(rc={self.p.poll()})")
            if msg.get("id") == rid:
                if "error" in msg:
                    raise RuntimeError(f"{method}: {msg['error']}")
                return msg.get("result")
            if msg.get("id") is not None:
                self._pending[msg["id"]] = msg.get("result")

    def close(self):
        try:
            self.p.stdin.close()
        except Exception:
            pass
        try:
            if os.name == "nt":
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(self.p.pid)],
                               capture_output=True, timeout=60)
            else:
                os.killpg(os.getpgid(self.p.pid), signal.SIGKILL)
        except Exception:
            pass
        try:
            self.p.kill()
        except Exception:
            pass


def mcp_tools_to_openai(tools):
    """MCP {name, description, inputSchema} -> Responses API function tools.

    Non-strict on purpose: the harness schemas were written for Claude and
    are not guaranteed to satisfy strict-mode's additionalProperties/required
    rules; strict=false takes them as they are.
    """
    out = []
    for t in tools:
        schema = t.get("inputSchema") or {"type": "object", "properties": {}}
        out.append({"type": "function", "name": t["name"],
                    "description": (t.get("description") or "")[:4000],
                    "parameters": schema, "strict": False})
    return out


def mcp_result_to_output(result, detail):
    """tools/call result -> the `output` array of a function_call_output.

    Text blocks become input_text. Image blocks become input_image data URLs
    at `detail` — high by default, because the thing being read off these
    images is millimetre dimension text and "auto" downsamples it away.
    Returns (output_parts, text_only_for_log, n_images).
    """
    parts, log_text, n_img = [], [], 0
    for b in result.get("content") or []:
        if b.get("type") == "image" and b.get("data"):
            mime = b.get("mimeType") or "image/png"
            parts.append({"type": "input_image",
                          "image_url": f"data:{mime};base64,{b['data']}",
                          "detail": detail})
            n_img += 1
            log_text.append(f"[image {mime} {len(b['data'])//1024}kB]")
        else:
            txt = b.get("text") if isinstance(b, dict) else str(b)
            txt = "" if txt is None else str(txt)
            parts.append({"type": "input_text", "text": txt})
            log_text.append(txt)
    if not parts:
        parts = [{"type": "input_text", "text": "(no output)"}]
        log_text = ["(no output)"]
    if result.get("isError"):
        parts.insert(0, {"type": "input_text", "text": "TOOL ERROR:"})
    return parts, "\n".join(log_text), n_img


# --------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fixture",
                    help="CADGenBench fixture id (required unless --input-png)")
    ap.add_argument(
        "--input-png",
        help="Web/Proto only — not for CADGenBench runs",
    )
    ap.add_argument(
        "--hobby-brief",
        default="",
        help="Proto: plain-language design brief injected into the task",
    )
    ap.add_argument("--out", help="defaults to results/v9o<fixture>/")
    ap.add_argument("--dims", help="preload a previous run's dims.json")
    ap.add_argument("--model", default="gpt-6-astra")
    ap.add_argument("--cli", action="store_true",
                    help="accepted for argv compatibility with run_v9.py "
                         "(rnd.py / board_run.py pass it); no effect here")
    # pzfreo's 0.7149 ran gpt-6-astra at HIGH. Start there; xhigh/max are the
    # experiment, and they cost wall clock the 2400s deadline has to absorb.
    ap.add_argument("--effort", default="high",
                    choices=("low", "medium", "high", "xhigh", "max"))
    ap.add_argument("--max-turns", type=int, default=120,
                    help="API round-trips; each may carry several tool calls")
    ap.add_argument("--timeout", type=int, default=2400,
                    help="hard wall-clock kill for one fixture")
    ap.add_argument("--tool-timeout", type=int, default=900,
                    help="per tool call; the harness's own execute timeout "
                         "is shorter, this only catches a wedged server")
    ap.add_argument("--resume-rounds", type=int, default=0,
                    help="after the run stops, hand back an accounting prompt "
                         "and let it continue. 0 = off.")
    ap.add_argument("--prompt", default="ours",
                    choices=("ours", "his", "merged"),
                    help="which prompt drives the run")
    ap.add_argument("--attach-png", action="store_true",
                    help="ALSO send input.png (and editing renders) as direct "
                         "image input on the first turn, the way pzfreo's "
                         "driver does with `codex -i`. Default off so the "
                         "first Astra run is the same experiment as run_v9 "
                         "with only the model changed.")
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
    if not a.fixture and not a.input_png:
        ap.error("pass --fixture or --input-png")

    from cadai.memcap import cap_default
    print(cap_default()[1], flush=True)

    from scripts.toolloop import SYSTEM, EDITING

    # Verbatim from run_v9.py so "his"/"ours"/"merged" mean the same thing
    # under both drivers.
    def load_prompt(kind):
        if a.prompt == "ours":
            text = SYSTEM + (EDITING if kind == "edit" else "")
            tools = ROOT / "prompts" / "TOOLS.md"
            if kind == "gen" and tools.exists():
                text += "\n\n" + tools.read_text(encoding="utf-8")
            return text
        base = ROOT / "prompts" / ("edit_base.txt" if kind == "edit"
                                   else "gen_base.txt")
        text = base.read_text(encoding="utf-8")
        if a.prompt == "merged":
            tools = ROOT / "prompts" / "TOOLS.md"
            if tools.exists():
                text += "\n\n" + tools.read_text(encoding="utf-8")
            extra = ROOT / "prompts" / "OURS.md"
            if extra.exists():
                import re
                doctrine = extra.read_text(encoding="utf-8")
                if kind == "edit":
                    doctrine = re.sub(
                        r"<!--\s*gen-only\s*-->.*?<!--\s*/gen-only\s*-->",
                        "", doctrine, flags=re.S)
                text += "\n\n" + doctrine
        return text

    hobby = bool(a.input_png)
    if hobby:
        png = Path(a.input_png).resolve()
        if not png.is_file():
            sys.exit(f"missing --input-png {png}")
        fixture_label = "hobby"
        step_in = Path("/nonexistent")
        instr = Path("/nonexistent")
        work = Path(a.out or ROOT / "results" / "hobby")
        is_edit = False
    else:
        d = BENCH / a.fixture
        png = d / "input.png"
        step_in = d / "input.step"
        instr = d / "edit_description.txt"
        if not png.exists() and not step_in.exists():
            sys.exit(f"fixture {a.fixture} has no input.png or input.step")
        fixture_label = a.fixture
        work = Path(a.out or ROOT / "results" / f"v9o{a.fixture}")
        is_edit = step_in.exists() and instr.exists()

    work.mkdir(parents=True, exist_ok=True)
    out_step = work / "output.step"
    # IDENTICAL env block to run_v9.py's mcp.json. The server inherits nothing
    # from us except what is listed here; two experiments once fired zero times
    # because a flag was set on the wrong process.
    srv_env = {**({"HARNESS_PNG": str(png)} if png.exists() else {}),
               "HARNESS_OUT": str(out_step),
               "HARNESS_WORK": str(work),
               "HARNESS_MODE": "edit" if is_edit else "gen",
               "HARNESS_FIXTURE": fixture_label,
               "BUILD123D_IN_PROCESS": "1",
               "PYTHONPATH": str(ROOT / "vendor"),
               **{k: v for k, v in os.environ.items() if k.startswith("V7_")},
               **({"HARNESS_DIMS": str(Path(a.dims).resolve())}
                  if a.dims else {})}
    cfg = {"mcpServers": {"cad": {"command": sys.executable,
                                  "args": [str(ROOT / "scripts" / "harness_v9.py")],
                                  "env": srv_env}}}
    (work / "mcp.json").write_text(json.dumps(cfg, indent=1), encoding="utf-8")

    if is_edit:
        task = ("EDIT the loaded part.\n\nINSTRUCTION:\n"
                + instr.read_text(encoding="utf-8").strip())
        rend = d / "renders"
        if rend.is_dir():
            names = sorted(q.name for q in rend.glob("*.png"))
            if names:
                task += ("\n\nReference renders of the STARTING solid are in "
                         f"{rend} ({', '.join(names)}). Use them to find the "
                         "feature the instruction names before you change "
                         "anything. +X is to the right in the right and front "
                         "views.")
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
    task += (f"\n\nThe drawing is already loaded into the harness tools; call "
             f"them, do not open the PNG yourself. When finished, export() to:\n"
             f"{out_step}")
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

    # ---- spawn the harness and read its tools -------------------------------
    server_env = dict(os.environ, **srv_env)
    mcp = StdioMCP([sys.executable, str(ROOT / "scripts" / "harness_v9.py")],
                   server_env, work / "server.err", str(ROOT))
    try:
        mcp.request("initialize", {"protocolVersion": "2024-11-05",
                                   "capabilities": {},
                                   "clientInfo": {"name": "run_v9_openai",
                                                  "version": "1"}},
                    timeout=180)
        raw_tools = (mcp.request("tools/list", timeout=60) or {}).get("tools", [])
    except Exception as e:
        mcp.close()
        tail = (work / "server.err").read_text(encoding="utf-8",
                                               errors="replace")[-1500:]
        sys.exit(f"harness failed to start: {e}\nserver.err tail:\n{tail}")
    tools = mcp_tools_to_openai(raw_tools)

    print(f"fixture {fixture_label} -> {out_step}")
    print(f"model={a.model} effort={a.effort} prompt={a.prompt} "
          f"{len(prompt)} chars, attach_png={a.attach_png}, detail={a.detail}, "
          f"resume_rounds={a.resume_rounds}, "
          f"V7 flags={ {k: v for k, v in os.environ.items() if k.startswith('V7_')} or 'none'}")
    print(f"{len(tools)} harness tools, max {a.max_turns} turns, "
          f"deadline {a.timeout}s\n", flush=True)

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
                            timeout=120)
            parts, txt, n_img = mcp_result_to_output(r, a.detail)
            print(f"\nprobe {probe}: {len(parts)} part(s), {n_img} image(s), "
                  f"isError={bool(r.get('isError'))}\n  {txt[:300]!r}")
        mcp.close()
        print("\ndry run ok")
        return

    # ---- the loop ---------------------------------------------------------
    try:
        from openai import OpenAI
    except ImportError:
        mcp.close()
        sys.exit("pip install openai  (the driver needs the OpenAI SDK)")
    if not os.environ.get("OPENAI_API_KEY"):
        mcp.close()
        sys.exit("OPENAI_API_KEY is not set")
    client = OpenAI(timeout=1800.0, max_retries=2)

    first = [{"type": "input_text", "text": task}]
    if a.attach_png:
        imgs = []
        if not hobby and is_edit and (d / "renders").is_dir():
            imgs = sorted((d / "renders").glob("*.png"))
        elif png.exists():
            imgs = [png]
        for p in imgs:
            b64 = base64.b64encode(p.read_bytes()).decode("ascii")
            first.append({"type": "input_image",
                          "image_url": f"data:image/png;base64,{b64}",
                          "detail": a.detail})
    pending_input = [{"role": "user", "content": first}]
    prev_id = None

    log = work / "cli.jsonl"
    calls, turns, n_calls = {}, 0, 0
    dead = threading.Event()
    t0 = time.time()

    def _reaper():
        if not dead.is_set():
            print(f"\nDEADLINE {a.timeout}s reached - killing", flush=True)
            dead.set()
            mcp.close()

    watchdog = threading.Timer(a.timeout, _reaper)
    watchdog.daemon = True
    watchdog.start()

    def record(fh, ev):
        fh.write(json.dumps(ev, default=str) + "\n")
        fh.flush()

    def run_loop(fh, max_turns, tag=""):
        """One agentic episode: send pending_input, execute tool calls, repeat
        until the model stops calling tools or the turn cap hits.
        Returns the final assistant text (may be '')."""
        nonlocal pending_input, prev_id, turns, n_calls
        final_text = ""
        for _ in range(max_turns):
            if dead.is_set():
                break
            kw = dict(model=a.model, instructions=prompt, input=pending_input,
                      tools=tools, reasoning={"effort": a.effort},
                      parallel_tool_calls=True)
            if prev_id:
                kw["previous_response_id"] = prev_id
            try:
                resp = client.responses.create(**kw)
            except Exception as e:
                record(fh, {"type": "api_error", "error": repr(e)[:2000]})
                print(f"\nAPI error: {repr(e)[:400]}", flush=True)
                break
            prev_id = resp.id
            turns += 1
            record(fh, {"type": "response", "id": resp.id,
                        "usage": getattr(resp, "usage", None).model_dump()
                        if getattr(resp, "usage", None) else None})
            fn_calls, texts = [], []
            for item in resp.output:
                if item.type == "function_call":
                    fn_calls.append(item)
                elif item.type == "message":
                    for c in getattr(item, "content", []) or []:
                        if getattr(c, "type", "") == "output_text":
                            texts.append(c.text)
            if texts:
                final_text = "\n".join(texts)
                # mirror claude stream-json enough for existing readers
                record(fh, {"type": "assistant", "message": {"content": [
                    {"type": "text", "text": final_text}]}})
            if not fn_calls:
                break
            outputs = []
            for fc in fn_calls:
                if dead.is_set():
                    break
                try:
                    args = json.loads(fc.arguments or "{}")
                except Exception:
                    args = {}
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
                try:
                    r = mcp.request("tools/call",
                                    {"name": fc.name, "arguments": args},
                                    timeout=a.tool_timeout)
                except Exception as e:
                    harness_dead = "harness exited" in str(e)
                    r = {"content": [{"type": "text",
                                      "text": f"HARNESS FAILURE: {e}"}],
                         "isError": True}
                parts, txt, n_img = mcp_result_to_output(r, a.detail)
                record(fh, {"type": "user", "message": {"content": [
                    {"type": "tool_result", "tool_use_id": fc.call_id,
                     "is_error": bool(r.get("isError")),
                     "content": [{"type": "text", "text": txt[:20000]}]
                                + [{"type": "image", "note": "omitted"}] * n_img}]}})
                if harness_dead:
                    # os._exit(70) at the memory cap, or a wedge. Nothing
                    # after this can succeed; say so and stop, do not respawn.
                    print(f"\nHARNESS DIED during {full}: {txt[:200]}",
                          flush=True)
                    record(fh, {"type": "harness_died", "tool": full})
                    dead.set()
                    break
                outputs.append({"type": "function_call_output",
                                "call_id": fc.call_id, "output": parts})
            pending_input = outputs
        return final_text

    with open(log, "w", encoding="utf-8") as fh:
        record(fh, {"type": "system", "driver": "run_v9_openai",
                    "model": a.model, "effort": a.effort, "prompt": a.prompt,
                    "fixture": fixture_label, "tools": [t["name"] for t in tools]})
        final = run_loop(fh, a.max_turns)
        record(fh, {"type": "result", "result": final[:4000],
                    "turns": turns, "tool_calls": n_calls,
                    "seconds": round(time.time() - t0)})
        print(f"\nresult: {final[:400]}")

        # ---- resume rounds: the accounting prompt, with full context ----------
        # Under the claude CLI this needed --resume <session_id>. Here the
        # conversation is a response chain, so continuing is one more user turn.
        from scripts.run_v9 import _stop_check
        for rnd in range(a.resume_rounds):
            if dead.is_set() or not out_step.exists():
                break
            note = _stop_check(out_step, work)
            if not note:
                print(f"resume {rnd + 1}: nothing to raise; the run stands")
                break
            print(f"\nRESUME {rnd + 1}/{a.resume_rounds} — "
                  f"{note.splitlines()[0]}", flush=True)
            record(fh, {"type": "user", "message": {"content": [
                {"type": "text", "text": note}]}, "resume": rnd + 1})
            before = n_calls
            pending_input = [{"role": "user",
                              "content": [{"type": "input_text", "text": note}]}]
            run_loop(fh, a.max_turns, tag=f"r{rnd + 1}:")
            print(f"resume {rnd + 1}: {n_calls - before} further tool calls",
                  flush=True)

    watchdog.cancel()
    mcp.close()

    print(f"\ntool calls: {dict(sorted(calls.items(), key=lambda k: -k[1]))}")
    print(f"exported: {out_step.exists()}  log: {log}")
    if not calls:
        tail = (work / "server.err").read_text(encoding="utf-8",
                                               errors="replace")[-1500:]
        print("\nNO TOOL CALLS. server.err tail:\n" + tail)
    if out_step.exists():
        from scripts.toolloop import _gate_step
        ok, why = _gate_step(str(out_step))
        print(f"benchmark gate: {'PASS' if ok else 'FAIL'} {why}")


if __name__ == "__main__":
    main()
