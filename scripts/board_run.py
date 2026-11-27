"""Run ONE harness over ALL 82 fixtures. The whole submission, reproducibly.

    python scripts/board_run.py --lanes 7
    python scripts/board_run.py --lanes 7 --tag w1 --fixtures 101 102

WHY THIS EXISTS AND scripts/contest.py DOES NOT ANYMORE. A submission that
ships eighty archived parts from a harness version that no longer exists is
not a validated submission — the methodology review cannot check a process it
cannot re-run, and "keep the incumbent unless beaten" quietly means "we could
not reproduce our own score". Every part here comes from one harness, one
config, one night.

THE HARNESS IS run_v7.py BY DEFAULT — commit 5991812, the configuration that
scored 0.6581, plus five macOS portability fixes. The working tree (run_cli.py)
had drifted about a thousand unmeasured lines past that commit and measures
WORSE per draw. Historical note follows.

THE HARNESS WAS run_cli.py, not run_clean.py. run_clean was built as the
CONTROL — the measurement of whether our own additions help, which is why it
hardcodes HARNESS_NO_GATES=1 — and five versions were spent tuning it before
that was noticed. run_cli.py with --prompt merged is the configuration that
produced the 0.6581 board, and it carries this session's fixes because they
live in the shared server.

A run that exports nothing is a zero on that fixture, so the driver reports
exports separately from returncodes and never treats a missing part as done.
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BENCH = ROOT / "data" / "bench" / "cadgenbench"


def fixtures():
    return sorted((d.name for d in BENCH.iterdir()
                   if d.is_dir() and d.name.isdigit()), key=int)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", default="w1",
                    help="results/<tag>_<fixture>/ holds each run")
    ap.add_argument("--lanes", type=int, default=7)
    ap.add_argument("--prompt", default="merged", choices=("ours", "his", "merged"))
    ap.add_argument("--effort", default="xhigh")
    ap.add_argument("--timeout", type=int, default=3600)
    ap.add_argument("--max-turns", type=int, default=0,
                    help="0 = no cap; the leader imposes none")
    ap.add_argument("--draws", type=int, default=1,
                    help="candidates per fixture. THE HARNESS'S OWN "
                         "best-of-N: each draw goes to results/<tag>_<fx>, "
                         "<tag>2_<fx>, ... and scripts/assemble.py picks the "
                         "winner with the built-in grader. This is one "
                         "harness, not several — the selection rule is part "
                         "of it and a reviewer re-running it lands in the "
                         "same place. Measured on the first four fixtures of "
                         "a single-draw board: -0.18 a fixture against v3, "
                         "whose parts were themselves selected over many "
                         "attempts. One draw does not reproduce a maximum.")
    # WHICH HARNESS. run_v7.py is commit 5991812 — the configuration that
    # actually scored 0.6581 — plus five macOS portability fixes and nothing
    # else. run_cli.py is the working tree that had drifted ~1000 unmeasured
    # lines past it and measures WORSE per draw: on fixture 130, 0.32 against
    # v7's 0.58 and 0.75.
    ap.add_argument("--runner", default="run_v7.py",
                    choices=("run_v7.py", "run_v8.py", "run_v9.py", "run_cli.py"))
    ap.add_argument("--model", default="",
                    help="passed to run_v9/run_v8 (default: runner's own default)")
    ap.add_argument("--stagger-sec", type=int, default=0,
                    help="sleep this many seconds after claiming a lane, before "
                         "starting the CLI — stretches wall clock vs a 5-hour "
                         "usage window when lanes=1")
    ap.add_argument("--fixtures", nargs="*")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--approve-full-board", action="store_true",
                    help="required to run the full board; only after sample "
                         "fixtures are visually signed off")
    a = ap.parse_args()

    todo = []
    for f in (a.fixtures or fixtures()):
        for d in range(a.draws):
            tag = a.tag if d == 0 else f"{a.tag}{d + 1}"
            if not (ROOT / "results" / f"{tag}_{f}").is_dir():
                todo.append((f, tag))
    print(f"{len(todo)} runs queued under '{a.tag}' ({a.draws} draw(s) per "
          f"fixture), {a.lanes} lanes, "
          f"prompt={a.prompt} effort={a.effort} "
          f"turns={a.max_turns or 'unlimited'} timeout={a.timeout}s"
          f"{(' model=' + a.model) if a.model else ''}"
          f"{(f' stagger={a.stagger_sec}s') if a.stagger_sec else ''}")
    if a.dry_run:
        print(" ".join(f"{f}:{t}" for f, t in todo))
        return
    if not a.approve_full_board:
        sys.exit("refusing: full board run needs --approve-full-board. "
                 "Sample-sign-off first (149/103/139); then one pure tag.")

    sem = threading.Semaphore(a.lanes)
    lock = threading.Lock()
    done, wins = [], []
    # CIRCUIT BREAKER. A usage limit makes the CLI return in ~2 seconds with
    # is_error and zero input tokens, and the driver cheerfully marked 57
    # fixtures NO PART in under two minutes — a whole night's queue destroyed
    # by something that had nothing to do with the harness. A run that fails
    # that fast did not fail for a reason this driver can fix, so stop and
    # keep the queue instead of grinding it into empty directories.
    abort = threading.Event()

    def work(fx, tag):
        with sem:
            dest = ROOT / "results" / f"{tag}_{fx}"
            dest.mkdir(parents=True, exist_ok=True)
            log = ROOT / "results" / "selfgrade" / f"{tag}_{fx}.log"
            cmd = [sys.executable, str(ROOT / "scripts" / a.runner),
                   "--fixture", fx, "--prompt", a.prompt,
                   "--effort", a.effort, "--out", str(dest),
                   "--timeout", str(a.timeout)]
            # Validated path: never --brief, never --dims. Missing parts
            # are re-run, not coached or preloaded from another tag.
            if a.runner in ("run_v8.py", "run_v9.py"):
                cmd.append("--cli")
            if a.model:
                cmd += ["--model", a.model]
            if a.max_turns:
                cmd += ["--max-turns", str(a.max_turns)]
            if abort.is_set():
                dest.rmdir() if not any(dest.iterdir()) else None
                return
            if a.stagger_sec > 0:
                time.sleep(a.stagger_sec)
            if abort.is_set():
                return
            t0 = time.time()
            with open(log, "w", encoding="utf-8") as fh:
                p = subprocess.run(cmd, cwd=str(ROOT), stdout=fh,
                                   stderr=subprocess.STDOUT)
            secs = time.time() - t0
            ok = (dest / "output.step").exists()
            if not ok and secs < 15:
                with lock:
                    fast.append(fx)
                    if len(fast) >= 3 and not abort.is_set():
                        abort.set()
                        print(f"\nABORTING: {len(fast)} runs failed in under "
                              f"15s ({' '.join(fast[:5])}). That is the API "
                              f"refusing, not the harness — a usage limit or "
                              f"an auth failure. The remaining queue is left "
                              f"UNSTARTED so it can be resumed:\n"
                              f"    python scripts/board_run.py --tag {a.tag} "
                              f"--lanes {a.lanes} --approve-full-board "
                              f"--runner {a.runner}\n", flush=True)
                try:
                    dest.rmdir()          # leave nothing that claims the slot
                except OSError:
                    pass
                return
            with lock:
                done.append(fx)
                if ok:
                    wins.append(fx)
                print(f"[{len(done)}/{len(todo)}] {fx} {tag}: "
                      f"{'exported' if ok else 'NO PART'} rc={p.returncode} "
                      f"{secs:.0f}s  ({len(wins)} parts so far)",
                      flush=True)

    fast = []
    ts = [threading.Thread(target=work, args=(f, tag)) for f, tag in todo]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    miss = [f for f, _ in todo if f not in wins]
    print(f"\n{len(wins)}/{len(todo)} exported.")
    if miss:
        print(f"NO PART on {len(miss)}: " + " ".join(miss)
              + "\nEach of those is a zero. Re-run them before packaging.")


if __name__ == "__main__":
    main()
