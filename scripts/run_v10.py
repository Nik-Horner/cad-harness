"""Run the v10 CAD harness through the Claude CLI.

Verification continues the same conversation and banked candidate across turn
episodes. Fixture deadlines are disabled by default. Terminal infrastructure
or client failures preserve the candidate and finish incomplete. The shared
native API driver supports both OpenAI and Anthropic with the same CAD tools.
"""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))
from cadai.v10.source_imports import pin_scripts
pin_scripts(ROOT)

BENCH = ROOT / "data" / "bench" / "cadgenbench"


def cli_isolation_environment():
    # Keep a pending CAD call foregrounded in this serialized session.
    # MCP_TOOL_TIMEOUT=0 is NOT disabling: the CLI floors it to one second.
    return {"ENABLE_TOOL_SEARCH": "false",
            "CLAUDE_CODE_DISABLE_CLAUDE_MDS": "1",
            "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
            "CLAUDE_CODE_DISABLE_BUNDLED_SKILLS": "1",
            "CLAUDE_CODE_MCP_TOOL_IDLE_TIMEOUT": "0",
            "CLAUDE_CODE_MCP_AUTO_BACKGROUND_MS": "0"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fixture", required=True)
    ap.add_argument("--bench", help="declared fixture root; defaults to data/bench/cadgenbench under this source")
    ap.add_argument("--tool-cache", help="shared harness tool-schema cache file")
    ap.add_argument("--out", help="defaults to results/v10<fixture>/")
    ap.add_argument("--dims", help="preload a previous run's dims.json")
    ap.add_argument("--model", default="claude-fable-5-1")
    ap.add_argument("--cli", action="store_true",
                    help="this runner is always the claude CLI; flag accepted "
                         "so documented commands parse")
    # 60 WAS TRUNCATING REAL WORK, NOT CAPPING RUNAWAYS.
    #
    # Measured over 55 runs: four ended `error_max_turns` — 240, 217, 202 and
    # 102b — and 240 is the ONLY fixture in the whole edit sweep that failed
    # the validity gate. It was cut off mid-repair and shipped a solid that was
    # not watertight, so the cap manufactured the failure it looked like it was
    # preventing. Successful runs cluster under 55, so 120 costs nothing on
    # those; the wall-clock deadline stays the real backstop against a run that
    # genuinely loops.
    ap.add_argument("--max-turns", type=int, default=120)
    ap.add_argument("--timeout", type=int, default=0,
                    help="optional fixture wall-clock deadline; 0 disables it")
    # NOT PRESENT AT 5991812, so the 0.6581 runs used whatever the CLI
    # default was. Left OFF by default here so the baseline stays faithful to
    # the thing being reverted to; turning it on is an experiment with a
    # number attached, not a silent change.
    ap.add_argument("--effort", default="",
                    choices=("", "low", "medium", "high", "xhigh", "max"))
    ap.add_argument("--resume-rounds", type=int, default=0,
                    help="after the run stops, re-open the SAME session with "
                         "an accounting prompt and let it continue. 0 = off.")
    ap.add_argument("--verification-loop", action=argparse.BooleanOptionalAction, default=True,
                    help="continue the same session until its verification bar passes; max-turns is a transport episode size")
    ap.add_argument("--prompt", default="ours",
                    choices=("ours", "his", "merged"),
                    help="which prompt drives the run")
    ap.add_argument("--bd-mcp", action="store_true",
                    help="also mount build123d-mcp (36 tools) alongside ours")
    ap.add_argument("--ours", default="see_drawing,grid,depth_map,arc_at,"
                                      "compare_edit,record_dimensions",
                    help="which of OUR tools stay live when --bd-mcp is on; "
                         "his server already covers execute/validate/export")
    ap.add_argument("--critics", default="",
                    help="comma list: coverage,ordinates,depth,invented. "
                         "Empty reproduces the original loop's silence.")
    ap.add_argument("--brief", default="",
                    help="R&D only (HARNESS_ALLOW_BRIEF=1). Refused on a "
                         "validated board — notes from a prior part.")
    a = ap.parse_args()
    bench = Path(a.bench).resolve() if a.bench else BENCH
    tool_cache = Path(a.tool_cache).resolve() if a.tool_cache else None
    if a.bench and not bench.is_dir():
        ap.error("--bench must name an existing fixture root directory")

    # Cap this orchestrator: the claude CLI and every python under it join
    # this job and inherit a per-process ceiling. harness_c also caps itself;
    # this is the belt for children that do not.
    from cadai.memcap import cap_default
    print(cap_default()[1], flush=True)

    from scripts.toolloop_v10 import SYSTEM, EDITING

    # Licensed v10 bases retain their geometric guidance with current operations.
    # "his" selects that base; "merged" adds OURS.md + TOOLS.md.
    # Every mode ends with the same owned execution/completion policy.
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

    d = bench / a.fixture
    from scripts.fixture_inputs_v10 import fixture_inputs, drawing_task, check_official_inputs
    try:
        drawings, step_in, instruction, is_edit = fixture_inputs(d)
        check_official_inputs(bench, a.fixture, ROOT, os.environ.get("V10_OFFICIAL_INPUT_IDENTITY"))
    except ValueError as e:
        sys.exit(f"fixture {a.fixture}: {e}")
    png = drawings[0] if drawings else None

    work = Path(a.out or ROOT / "results" / f"v10{a.fixture}").resolve()
    work.mkdir(parents=True, exist_ok=True)
    out_step = work / "output.step"
    from cadai.v10.completion_evidence import declare_inputs
    try:
        input_declaration = declare_inputs(drawings, step_in if is_edit else None,
            hashlib.sha256(instruction.encode("utf-8")).hexdigest() if is_edit else "")
    except (OSError, ValueError) as e:
        sys.exit(f"input identity failed before CLI launch: {e}")
    from cadai.v10.validity_gate import preflight as validity_preflight
    try:
        validity_metadata = validity_preflight(ROOT)
    except (OSError, ValueError) as e:
        sys.exit(f"validity preflight failed before CLI launch: {e}")

    # ONE SERVER. a + b = c.
    #
    # harness_v10.py is v7 plus gen-only bind-then-verify (fold-first +
    # project_diff on the once-only census). harness_v7.py stays the 0.6581
    # freeze. Do not lock export. Saturday: one fixture (149), not an 81.
    # session. Running them as two servers cost a day: his worker is a
    # subprocess the CLI sandbox will not let start, so 38 tools registered and
    # every one failed on first call, while granting a subset of ours left the
    # model looking at mcp__harness__execute and being refused. A whole A/B cell
    # ran thirteen minutes against a session where neither half worked.
    # The harness needs to know gen from edit: the transcription gate and the
    # looking cap apply only when the part is BUILT from the drawing.
    from cadai.v10.runtime_evidence import prepare_expected
    prepare_expected(work)
    cfg = {"mcpServers": {"cad": {
        # THIRD PORTABILITY FIX, AND THE ONE THAT ACTUALLY KILLED IT.
        # 5991812 was authored on Windows and hardcoded
        # .venv/Scripts/python.exe. On macOS that path does not exist, the
        # MCP server never launches, and the run reports "the build123d MCP
        # tools aren't available in this session" with zero tool calls — the
        # same silent no-tools failure that wasted two earlier A/B attempts.
        # sys.executable is whatever interpreter is driving this script.
        "command": sys.executable,
        "args": [str(ROOT / "scripts" / "harness_v10.py")],
        "env": {**({"HARNESS_PNG": str(png)} if png is not None else {}),
                "HARNESS_DRAWINGS": json.dumps([str(p) for p in drawings]),
                **({"V10_OFFICIAL_INPUT_IDENTITY": os.environ["V10_OFFICIAL_INPUT_IDENTITY"]}
                   if "V10_OFFICIAL_INPUT_IDENTITY" in os.environ else {}),
                "HARNESS_INPUT_STEP": str(step_in) if is_edit else "",
                "HARNESS_INSTRUCTION_SHA256": hashlib.sha256(instruction.encode("utf-8")).hexdigest() if is_edit else "",
                "HARNESS_OUT": str(out_step),
                "HARNESS_WORK": str(work),
                "HARNESS_MODE": "edit" if is_edit else "gen",
                "HARNESS_FIXTURE": a.fixture,
                "HARNESS_NATIVE_EXPECTED": str(work / "native-runtime-expected.json"),
                "BUILD123D_IN_PROCESS": "1",
                "PYTHONPATH": os.pathsep.join([str(ROOT / "src"), str(ROOT / "vendor_v10")]),
                **({"HARNESS_TOOL_CACHE": str(tool_cache)} if tool_cache is not None else {}),
                **({"HARNESS_TOOL_CACHE_SHA256": os.environ["HARNESS_TOOL_CACHE_SHA256"]}
                   if tool_cache is not None and "HARNESS_TOOL_CACHE_SHA256" in os.environ else {}),
                **({"PYTHONDONTWRITEBYTECODE": os.environ["PYTHONDONTWRITEBYTECODE"]}
                   if "PYTHONDONTWRITEBYTECODE" in os.environ else {}),
                # FORWARD EVERY V7_* FLAG INTO THE SERVER'S OWN ENVIRONMENT.
                #
                # The MCP server is spawned by the CLI from this config, not
                # from our process, so it inherits NOTHING we set. Two
                # experiments — V7_PERSIST and V7_QTYECHO — were launched with
                # the flag set on the wrong process and fired zero times. The
                # first cost three full runs before anyone noticed; the second
                # was caught at call 28 by rnd.py --expect.
                **{k: v for k, v in os.environ.items() if k.startswith("V7_")},
                **({"HARNESS_DIMS": str(Path(a.dims).resolve())}
                   if a.dims else {})}}}}
    cfg_path = work / "mcp.json"
    cfg_path.write_text(json.dumps(cfg, indent=1), encoding="utf-8")

    if is_edit:
        task = ("EDIT the loaded part.\n\nINSTRUCTION:\n"
                + instruction)
        task += ("\n\nCall load_input() to load the declared starting STEP "
                 "and register original. Bank its valid unchanged export "
                 "before editing. Do not import any other file.")
    else:
        task = ("Build this part from the drawing. Reproduce every printed "
                "dimension exactly, in millimetres.")
    task += drawing_task(drawings)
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

    # Only the harness tools. Without this the model reaches for Read/Bash and
    # starts doing its own image processing, which is the thing being tested.
    tools = ["execute", "validate", "measure", "render_view", "cross_section",
             "silhouette", "save_snapshot", "restore_snapshot", "export",
             "see_drawing", "record_dimensions", "compare_to_drawing", "ruler",
             "grid", "depth_map", "arc_at", "compare_edit"]
    # COMMA-SEPARATED, ONE ARGUMENT EACH.
    #
    # --allowedTools is declared variadic (<tools...>), so passing the names as
    # separate argv entries let it swallow every flag that followed —
    # --append-system-prompt-file, --max-turns and --output-format all
    # disappeared. The run came back as plain conversational text saying "no
    # drawing came through", with the model reading the repo through tools that
    # were supposed to be disabled, and nothing in the output said why.
    allowed = "mcp__cad"
    blocked = ("Bash,Read,Write,Edit,Glob,Grep,Task,WebFetch,WebSearch,"
               "Skill,ToolSearch,NotebookEdit,PowerShell,Artifact,"
               "AskUserQuestion,ExitPlanMode,EnterPlanMode,TodoWrite")

    # Fable 5.1 needs Claude Code >= 2.1.255. This machine has two installs
    # (homebrew 2.1.257, ~/.local/bin 2.1.157); PATH prefers the old one, so
    # `which claude` is not enough — pick the newest binary we can find.
    import re as _re
    import shutil
    cands = []
    for p in (shutil.which("claude.cmd"), shutil.which("claude"),
              "/opt/homebrew/bin/claude",
              str(Path.home() / ".local" / "bin" / "claude")):
        if p and Path(p).exists() and p not in cands:
            cands.append(p)
    def _ver(p):
        try:
            o = subprocess.check_output([p, "--version"], text=True, timeout=10)
        except Exception:
            return (0, 0, 0), ""
        m = _re.search(r"(\d+)\.(\d+)\.(\d+)", o)
        return ((tuple(int(x) for x in m.groups()) if m else (0, 0, 0)),
                o.strip())
    ranked = sorted(((*_ver(p), p) for p in cands), reverse=True)
    if not ranked or ranked[0][0] == (0, 0, 0):
        sys.exit("claude CLI not on PATH")
    ver, ver_s, exe = ranked[0]
    print(f"claude {ver_s} at {exe}", flush=True)
    if "fable-5-1" in a.model and ver < (2, 1, 255):
        sys.exit(f"claude-fable-5-1 needs Claude Code >= 2.1.255 "
                 f"(have {ver_s} at {exe})")

    # SYSTEM goes via a FILE, not the command line.
    #
    # Passed inline it produced a silent failure: exit without a single line of
    # stdout. 16,674 characters of prompt, escaped by Windows CreateProcess
    # along with the task and the tool list, runs at the 32,767-char limit.
    # --append-system-prompt-file is undocumented in --help but works.
    sys_path = work / "system.txt"
    prompt = load_prompt("edit" if is_edit else "gen")
    prompt = prompt.replace("{OUTPUT}", str(out_step))
    sys_path.write_text(prompt, encoding="utf-8")

    # THE TASK GOES ON STDIN, NOT IN ARGV.
    #
    # As a `-p <task>` argument it silently disabled the MCP server and the
    # system prompt: the task ends with a Windows path, and CreateProcess
    # escaping of backslashes inside an already-quoted argument closed the quote
    # early, so everything after it parsed as stray positional junk. The run
    # came back as the model saying "no drawing came through" with no error
    # anywhere. Two hours went into flags that were fine.
    # A KNOWN SESSION ID, SO THE RUN CAN BE RESUMED AFTER IT STOPS.
    #
    # The one intervention point nothing in this harness can reach is the
    # moment the model decides it is finished: MCP tools only fire when
    # CALLED, so a run that exports at call 26 of 120 and stops cannot be
    # argued with. Fixture 130 did exactly that and finished 0.35 below the
    # part that scored 0.6581.
    #
    # DeepSeek's harness has a hook for this — `agent/turn-stopping`, a serial
    # terminal checkpoint where a listener can push work back into the inbox
    # and the loop continues instead of ending. We cannot host that hook, but
    # `claude --resume <id>` reaches the same seam from outside: let the run
    # end, check the part, and hand the complaint back with full context.
    import uuid as _uuid
    session_id = str(_uuid.uuid4())
    # Ignore ambient settings, instructions, memory and skill discovery.
    isolation_args = ["--setting-sources", "", "--disable-slash-commands"]
    isolation_env = cli_isolation_environment()
    (work / "driver-isolation.json").write_text(
        json.dumps({"driver": "run_v10.py", "cwd": str(ROOT),
                    "flags": isolation_args, "environment": isolation_env,
                    "client_limits": {
                        "MCP_TOOL_TIMEOUT": os.environ.get("MCP_TOOL_TIMEOUT", "100000000"),
                        "MCP_TIMEOUT": os.environ.get("MCP_TIMEOUT", "30000"),
                        "source": "inherited value or documented CLI default; runtime not verified",
                        "overall_tool_timeout_disabled": False,
                        "documentation": "https://code.claude.com/docs/en/env-vars"}}, indent=2),
        encoding="utf-8")
    cmd = [exe, "-p",
           "--session-id", session_id,
           "--model", a.model,
           "--mcp-config", str(cfg_path), "--strict-mcp-config",
           "--append-system-prompt-file", str(sys_path),
           "--max-turns", str(a.max_turns),
           "--output-format", "stream-json", "--verbose",
           "--allowedTools", allowed,
           "--disallowedTools", blocked] + isolation_args
    if a.effort:
        cmd += ["--effort", a.effort]

    print(f"fixture {a.fixture} -> {out_step}")
    # PRINT WHAT IS ACTUALLY IN FORCE. Two experiments today measured nothing
    # because a flag never reached the process that needed it, and neither log
    # said so. A run that does not state its own configuration cannot be
    # audited after the fact.
    print(f"model={a.model} prompt={a.prompt} {len(prompt)} chars, "
          f"bd_mcp={a.bd_mcp}, effort={a.effort or 'CLI default'}, "
          f"resume_rounds={a.resume_rounds}, "
          f"V7 flags={ {k: v for k, v in os.environ.items() if k.startswith('V7_')} or 'none'}")
    print(f"{len(tools)} harness tools, "
          f"max {a.max_turns} turns\n", flush=True)

    log = work / "cli.jsonl"
    calls, turns = {}, 0
    run_started = time.monotonic()
    consumed_turns = 0
    assistant_events = 0
    last_subtype = None
    cli_reported_error = False
    try:
        check_official_inputs(bench, a.fixture, ROOT, os.environ.get("V10_OFFICIAL_INPUT_IDENTITY"))
    except ValueError as exc:
        sys.exit(f"official input identity failed before CLI launch: {exc}")
    with open(log, "w", encoding="utf-8") as fh:
        # stderr to a file, never swallowed. The first version discarded it and
        # a hard launch failure looked exactly like a run that did nothing.
        err_path = work / "cli.err"
        errfh = open(err_path, "w", encoding="utf-8")
        # EAGER TOOL SCHEMAS + headless guard. Without ENABLE_TOOL_SEARCH the
        # CLI burns turns on ToolSearch for a fixed MCP toolset. Without
        # AskUserQuestion blocked a -p run stalls waiting for a human.
        env = dict(os.environ, **isolation_env)
        p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=errfh, text=True, encoding="utf-8",
                             errors="replace", cwd=str(ROOT), env=env,
                             **({} if os.name == "nt"
                                else {"start_new_session": True}))
        p.stdin.write(task)
        p.stdin.close()

        # A DEADLINE THAT ACTUALLY FIRES.
        #
        # --timeout was already an argument and never did anything: it was
        # handed to p.wait(), which is only reached AFTER the stdout loop ends,
        # and that loop blocks forever on a child that has gone quiet. Fixture
        # 205 sat in one hung boolean for 609 minutes across 60 tool calls —
        # about ten minutes a call against nine seconds on 218 — and recorded
        # nothing. The four fixtures that did finish took 71 minutes between
        # them, so one stuck call cost more than the whole rest of the sweep.
        import threading
        deadline_reached = threading.Event()

        def _reaper(announce=True):
            if p.poll() is None:
                if announce:
                    deadline_reached.set()
                    print(f"\nDEADLINE {a.timeout}s reached - killing", flush=True)
                # KILL THE TREE, NOT THE SHIM.
                #
                # `claude` on Windows is a .cmd that spawns node. p.kill() ends
                # the .cmd and leaves node running, still holding the stdout
                # pipe, so the reader loop never returns and the deadline that
                # just fired changes nothing — measured: a 45 s deadline printed
                # its message and the run still went past 300 s. taskkill /T
                # takes the children with it.
                # KILL THE TREE ON THIS PLATFORM TOO. taskkill is
                # Windows-only; on macOS it does not exist, so the tree kill
                # silently did nothing and only p.kill() below ran. The run is
                # started in its own process group so the group can be signalled.
                try:
                    if os.name == "nt":
                        subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)],
                                       capture_output=True, timeout=60)
                    else:
                        os.killpg(os.getpgid(p.pid), __import__("signal").SIGKILL)
                except Exception:
                    pass
                try:
                    p.kill()
                except Exception:
                    pass

        watchdog = threading.Timer(a.timeout, _reaper) if a.timeout > 0 else None
        if watchdog:
            watchdog.daemon = True
            watchdog.start()
        try:
            for line in p.stdout:
                fh.write(line)
                try:
                    ev = json.loads(line)
                except Exception:
                    continue
                if ev.get("type") == "assistant":
                    assistant_events += 1
                    for b in ev.get("message", {}).get("content", []):
                        if b.get("type") == "tool_use":
                            n = b["name"].replace("mcp__harness__", "")
                            calls[n] = calls.get(n, 0) + 1
                            turns += 1
                            print(f"  [{turns:3d}] {n}", flush=True)
                elif ev.get("type") == "result":
                    last_subtype = ev.get("subtype")
                    cli_reported_error = ev.get("is_error") is True
                    reported = ev.get("num_turns")
                    if type(reported) is int and reported >= 0:
                        consumed_turns = max(consumed_turns, reported)
                    print(f"\nresult: {str(ev.get('result'))[:400]}")
        except BaseException:
            _reaper(announce=False)
            raise
        finally:
            if watchdog:
                watchdog.cancel()
            p.wait()
            errfh.close()
            if not calls:
                tail = err_path.read_text(encoding="utf-8", errors="replace")[-1500:]
                print("\nNO TOOL CALLS. stderr tail:\n" + tail)

    print(f"\ntool calls: {dict(sorted(calls.items(), key=lambda k: -k[1]))}")
    print(f"exported: {out_step.exists()}  log: {log}")
    # Continue this one draw; a transport turn cap does not discard the part.
    from scripts.verification_loop_v10 import verification_feedback
    from cadai.v10.infrastructure_failure import reason as infrastructure_failure
    consumed_turns = max(consumed_turns, assistant_events)
    rnd = 0
    while (p.returncode == 0 or last_subtype == "error_max_turns") and not deadline_reached.is_set():
        if infrastructure_failure(work) or (cli_reported_error and last_subtype != "error_max_turns"):
            break
        remaining_time = a.timeout - (time.monotonic() - run_started) if a.timeout > 0 else None
        remaining_turns = a.max_turns
        if remaining_time is not None and remaining_time <= 0:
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
        print(f"\nVERIFY LOOP {rnd} — {remaining_turns} turns per episode; "
              + (f"{remaining_time:.0f}s left" if remaining_time is not None else "no fixture deadline"), flush=True)
        rcmd = [exe, "-p", "--resume", session_id,
                "--model", a.model,
                "--mcp-config", str(cfg_path), "--strict-mcp-config",
                "--max-turns", str(remaining_turns),
                "--output-format", "stream-json", "--verbose",
                "--allowedTools", allowed, "--disallowedTools", blocked] + isolation_args
        if a.effort:
            rcmd += ["--effort", a.effort]
        with open(log, "a", encoding="utf-8") as fh, \
                open(work / "cli.err", "a", encoding="utf-8") as ef:
            rp = subprocess.Popen(rcmd, stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=ef, text=True,
                                  encoding="utf-8", errors="replace",
                                  cwd=str(ROOT), env=env,
                                  **({} if os.name == "nt"
                                     else {"start_new_session": True}))
            p = rp
            watchdog = threading.Timer(remaining_time, _reaper) if remaining_time is not None else None
            if watchdog:
                watchdog.daemon = True
                watchdog.start()
            n, episode_turns, episode_messages = 0, 0, 0
            last_subtype = None
            cli_reported_error = False
            fh.write(json.dumps({"type": "verification_feedback", "round": rnd,
                                 "remaining_turns": remaining_turns, "note": note}) + "\n")
            try:
                rp.stdin.write(note)
                rp.stdin.close()
                for line in rp.stdout:
                    fh.write(line)
                    try:
                        ev = json.loads(line)
                    except Exception:
                        continue
                    if ev.get("type") == "result":
                        last_subtype = ev.get("subtype")
                        cli_reported_error = ev.get("is_error") is True
                        if type(ev.get("num_turns")) is int:
                            episode_turns = max(episode_turns, ev["num_turns"])
                    if ev.get("type") == "assistant":
                        episode_messages += 1
                        for b in ev.get("message", {}).get("content", []):
                            if b.get("type") == "tool_use":
                                n += 1
                                name = b["name"].replace("mcp__harness__", "")
                                calls[name] = calls.get(name, 0) + 1
                                print(f"  [r{rnd}:{n:3d}] {b['name']}", flush=True)
            except BaseException:
                _reaper(announce=False)
                raise
            finally:
                if watchdog:
                    watchdog.cancel()
                rp.wait()
            consumed_turns += max(1, episode_turns, episode_messages)
    gate_passed, gate_reason = False, "No output STEP was written."
    if out_step.exists():
        from scripts.toolloop_v10 import _gate_step
        gate_passed, gate_reason = _gate_step(str(out_step))
        print(f"benchmark gate: {'PASS' if gate_passed else 'FAIL'} {gate_reason}")
    terminal_failure = infrastructure_failure(work)
    bar_passed = verification_feedback(work, out_step, input_declaration) is None
    complete = (gate_passed and bar_passed and p.returncode == 0
                and not cli_reported_error and not deadline_reached.is_set() and not terminal_failure)
    status = {"schema_version": 1, "fixture": a.fixture,
              "model": a.model, "effort": a.effort,
              "timeout_seconds": a.timeout, "max_turns": a.max_turns,
              "cli_returncode": p.returncode,
              "deadline_reached": deadline_reached.is_set(),
              "gate_passed": bool(gate_passed), "gate_reason": str(gate_reason),
              "verification_loop": a.verification_loop, "continuations": rnd,
              "turns_accounted": consumed_turns,
              "verification_bar_passed": bar_passed,
              "terminal_infrastructure_failure": terminal_failure,
              "cli_reported_error": cli_reported_error, "complete": bool(complete),
              "validity_gate": validity_metadata,
              "driver_returncode": 0 if complete else 1,
              "driver_completed": True, "output_path": str(out_step.resolve()),
              "output_sha256": hashlib.sha256(out_step.read_bytes()).hexdigest()
                  if out_step.is_file() else None}
    temporary = work / "driver-status.json.tmp"
    temporary.write_text(json.dumps(status, indent=2), encoding="utf-8")
    os.replace(temporary, work / "driver-status.json")
    if not complete:
        sys.exit(1)


def _stop_check(out_step, work):
    """What to hand back when the run says it is finished, or None.

    Deliberately an ACCOUNTING PROMPT, never an assertion. A count check that
    claims a part is wrong fires on 39% of parts that conform to the drawing —
    fixture 105 scores 0.993 on the real board with 24 faces against a 2X Ø2
    callout — because a callout count does not bound a face count: a
    counterbore is two coaxial cylinders, a hole through a curved wall splits,
    a mouth fillet adds another. Asking a run to account for a difference
    cannot be a false positive; telling it the difference is an error can.
    """
    import json as _json
    dims_p = work / "dims.json"
    if not dims_p.exists():
        return None
    try:
        dims = _json.loads(dims_p.read_text(encoding="utf-8"))
        sys.path.insert(0, str(ROOT / "vendor_v10"))
        from build123d import import_step
        shape = import_step(str(out_step))
    except Exception:
        return None
    axes = {}
    for f in shape.faces():
        try:
            if f.geom_type.name != "CYLINDER":
                continue
            ax = f.axis_of_rotation
            d = round(2 * f.radius, 2)
            axes.setdefault(d, set()).add(
                (round(ax.position.X, 1), round(ax.position.Y, 1),
                 round(ax.position.Z, 1), round(ax.direction.X, 2),
                 round(ax.direction.Y, 2), round(ax.direction.Z, 2)))
        except Exception:
            continue
    import scripts.harness_v10 as _h
    rows = []
    for d in dims:
        v, lab = d.get("v"), str(d.get("labels", "") or "")
        if not isinstance(v, (int, float)) or v <= 0:
            continue
        named = _h.Server.hole_qty(lab, d.get("qty"))[0]
        if named < 2:
            continue
        built = max((len(a) for dd, a in axes.items()
                     if abs(dd - float(v)) <= max(0.05, 0.02 * float(v))),
                    default=0)
        if built and built != named:
            rows.append(f"- the sheet says {named}x Ø{v} ({lab[:60]}) and this "
                        f"solid has {built} distinct axes at that diameter")
    if not rows:
        return None
    return ("You exported and stopped, but your own transcription and your own "
            "solid do not agree:\n\n" + "\n".join(rows[:8])
            + "\n\nSome of these are legitimate — a counterbore is two "
              "coaxial cylinders, a mouth fillet adds another, and one "
              "diameter recurs across unrelated features. Account for each "
              "line: say which are explained and CUT OR REMOVE the ones that "
              "are not. Re-export when done; the file already written will be "
              "overwritten, so the fixture is safe either way.")


if __name__ == "__main__":
    main()
