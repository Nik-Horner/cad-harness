"""Prove the memory cap kills a runaway python ALONE, on this platform.

    python scripts/check_memcap.py

The cap has two implementations and they do NOT make the same promise, so
this script asserts a different contract on each rather than one contract
that would pass vacuously somewhere:

  Windows / Linux   the kernel refuses the allocation (job object commit
                    limit; setrlimit(RLIMIT_AS)). The runaway gets
                    MemoryError, and children INHERIT the cap, which is what
                    lets one cap on an orchestrator cover every python it
                    launches.

  macOS             Darwin enforces no finite RLIMIT_AS — setrlimit returns
                    EINVAL for every finite value, on AS, DATA and RSS alike
                    — so there is nothing kernel-side to install. The
                    fallback is a poller thread that _exit(70)s past the cap.
                    The allocation SUCCEEDS and the death lands one poll
                    interval later, and it does NOT reach children: a thread
                    is not inherited across fork+exec. Every process that
                    matters therefore caps ITSELF (harness_c.main,
                    run_cli.main, the venv sitecustomize backstop) instead of
                    relying on an ancestor's cap.

Three victim subprocesses:
  control  no cap  -> must allocate the bound unhindered, proving nothing
                      else stops a runaway
  capped   capped  -> must die at the cap, by whichever mechanism this
                      platform installs
  inherit  capped, -> spawns an UNCAPPED child. On Windows/Linux that child
           allocs 0   must die at the inherited cap; on macOS it must
                      survive, and this script says so out loud rather than
                      claiming a protection that is not there.

This parent survives all three, which is the point: the cap kills the
runaway, not the machine. Exit 0 = the platform's contract holds.

ALLOCATION MUST BE INCOMPRESSIBLE. macOS compresses memory, so 2 GB of
zeroed bytearray can sit in a few hundred MB of RSS and walk straight past
an RSS-based cap. The victims allocate random bytes for that reason; a
zero-filled version of this script passes while the cap does nothing.
"""
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

CAP_MB = 512
BOUND_MB = 2048
CHUNK_MB = 64

WATCHDOG_EXIT = 70          # cadai.memcap._start_watchdog
KERNEL_REFUSES = sys.platform != "darwin"
INHERITS = KERNEL_REFUSES   # a job object and an rlimit cross exec; a thread does not


def run_victim(mode):
    return subprocess.run([sys.executable, __file__, "--victim", mode],
                          capture_output=True, text=True, timeout=180)


def incompressible(mb):
    """mb megabytes the memory compressor cannot fold away."""
    return bytearray(os.urandom(1 << 20) * mb)


def victim_alloc(capped):
    if capped:
        from cadai.memcap import cap_process_memory
        ok, why = cap_process_memory(CAP_MB << 20)
        if not ok:
            print(f"cap not applied: {why}", flush=True)
            sys.exit(2)
    chunks = []
    try:
        while len(chunks) * CHUNK_MB < BOUND_MB:
            chunks.append(incompressible(CHUNK_MB))
        # On macOS the watchdog kills the process from its own thread, so
        # reaching here at all means the cap did nothing.
        print(f"reached {BOUND_MB} MB unhindered", flush=True)
        sys.exit(3 if capped else 0)
    except MemoryError:
        from cadai.memcap import process_commit_bytes
        commit_mb = process_commit_bytes() >> 20
        print(f"MemoryError at ~{len(chunks) * CHUNK_MB} MB; "
              f"commit sensor reads {commit_mb} MB", flush=True)
        if capped and not (CAP_MB // 2 < commit_mb <= CAP_MB + 64):
            sys.exit(5)   # died at the cap but the sensor number is nonsense
        sys.exit(42 if capped else 4)


def victim_inherit():
    from cadai.memcap import cap_process_memory
    ok, why = cap_process_memory(CAP_MB << 20)
    if not ok:
        print(f"cap not applied: {why}", flush=True)
        sys.exit(2)
    child = run_victim("control")   # no self-cap; only an inherited cap can bite
    print(f"uncapped child under my cap: exit {child.returncode}: "
          f"{child.stdout.strip()}", flush=True)
    if INHERITS:
        sys.exit(42 if child.returncode == 4 else 3)
    # macOS: the child is expected to run free. Anything else means the
    # mechanism changed and this script's story about it is stale.
    sys.exit(42 if child.returncode == 0 else 3)


def died_at_cap(r):
    """Did a capped victim die the way this platform is supposed to kill it?"""
    if KERNEL_REFUSES:
        return r.returncode == 42, "MemoryError at the cap"
    return r.returncode == WATCHDOG_EXIT, f"watchdog _exit({WATCHDOG_EXIT}) at the cap"


def main():
    failures = []
    mech = ("kernel refuses the allocation" if KERNEL_REFUSES
            else "watchdog thread (Darwin enforces no finite RLIMIT_AS)")
    print(f"platform {sys.platform}: {mech}")

    control = run_victim("control")
    if control.returncode == 0:
        print(f"control ok: {control.stdout.strip()}")
    else:
        failures.append(f"control (exit {control.returncode}): "
                        f"{(control.stdout + control.stderr).strip()}")

    r = run_victim("capped")
    ok, what = died_at_cap(r)
    if ok:
        print(f"capped ok: capped victim died alone — {what} — "
              f"{(r.stdout + r.stderr).strip()}")
    else:
        failures.append(f"capped (exit {r.returncode}, wanted {what}): "
                        f"{(r.stdout + r.stderr).strip()}")

    r = run_victim("inherit")
    want = ("uncapped CHILD died at the inherited cap" if INHERITS else
            "uncapped child ran free — the cap does NOT reach children here")
    if r.returncode == 42:
        print(f"inherit ok: {want} — {r.stdout.strip()}")
    else:
        failures.append(f"inherit (exit {r.returncode}, wanted {want}): "
                        f"{(r.stdout + r.stderr).strip()}")

    if failures:
        print("CAP FAILED:\n  " + "\n  ".join(failures))
        sys.exit(1)
    print(f"CAP WORKS: the {sys.platform} contract held (cap {CAP_MB} MB, "
          f"control bound {BOUND_MB} MB); this parent survived.")
    if not INHERITS:
        print("  NOTE: no inheritance on this platform — every long-running "
              "process must call cap_default() itself.")
    sys.exit(0)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--victim":
        if sys.argv[2] == "inherit":
            victim_inherit()
        victim_alloc(sys.argv[2] == "capped")
    main()
