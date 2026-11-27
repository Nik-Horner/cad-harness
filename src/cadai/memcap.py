"""Hard memory ceiling for the CURRENT process.

The harness runs OCCT in-process by design (STATE.md trap #2: the CLI sandbox
blocks worker subprocesses), so a runaway build grows until the machine falls
over: python.exe held 52-62 GB of commit minutes before each of six 0xEF
bugchecks between 2026-08-04 and 2026-08-12. The cap makes the kernel refuse
the next allocation instead — the runaway gets MemoryError and dies alone.

Two implementations, one contract (allocation past the cap raises):

  Windows   a Job Object with JOB_OBJECT_LIMIT_PROCESS_MEMORY +
            JOB_OBJECT_LIMIT_JOB_MEMORY, so the cap covers the process TREE.
  POSIX     setrlimit(RLIMIT_AS). Address space, not commit, so it is the
            STRICTER of the two: reserved-but-untouched pages count. The cap
            therefore has to leave room for what VTK and OCCT map without
            ever faulting in — 12 GB was sized against Windows commit and is
            not automatically the right number here, which is why the default
            scales with physical RAM on POSIX. rlimits are inherited by
            children, so capping an orchestrator still covers every python it
            launches; unlike a job object the children get INDIVIDUAL caps,
            not a shared pool.

ctypes only, no pywin32. Runnable proof: scripts/check_memcap.py.
"""
import ctypes
import sys

JOB_OBJECT_LIMIT_PROCESS_MEMORY = 0x00000100
JOB_OBJECT_LIMIT_JOB_MEMORY = 0x00000200
JobObjectExtendedLimitInformation = 9

_job = None  # keeps the job handle alive for the life of the process


def _structs():
    from ctypes import wintypes

    class IO_COUNTERS(ctypes.Structure):
        _fields_ = [(n, ctypes.c_ulonglong) for n in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
            "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

    class BASIC(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", wintypes.LARGE_INTEGER),
                    ("PerJobUserTimeLimit", wintypes.LARGE_INTEGER),
                    ("LimitFlags", wintypes.DWORD),
                    ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t),
                    ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t),
                    ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD)]

    class EXTENDED(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", BASIC),
                    ("IoInfo", IO_COUNTERS),
                    ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t)]

    return EXTENDED


# ru_maxrss is BYTES on Darwin and KiB on Linux. Getting this backwards
# either never fires or fires instantly, and both look like a working cap.
_MAXRSS_UNIT = 1 if sys.platform == "darwin" else 1024

_rlimit = None      # bytes the POSIX cap is set to, or None
_watchdog = None    # the macOS poller thread, kept alive for the process


def _cap_posix(limit_bytes):
    """The POSIX half of cap_process_memory(). Two mechanisms, one contract:
    a run past the cap dies alone rather than taking the machine with it.

    Linux: setrlimit(RLIMIT_AS). The kernel refuses the allocation, exactly
    like the Windows job object, and CPython raises MemoryError.

    macOS: Darwin accepts no finite RLIMIT_AS — setrlimit returns EINVAL for
    every value but infinity, on RLIMIT_AS, RLIMIT_DATA and RLIMIT_RSS alike
    (measured on 26.x/arm64, hard limit unlimited, running as the user). So
    there is no kernel-side ceiling to install and the fallback is a poller:
    a daemon thread watches peak RSS and _exit(70)s the moment it crosses the
    cap. Weaker than the kernel — the allocation SUCCEEDS and the death lands
    up to one poll interval later — but it is the same outcome the job object
    exists for, and it is strictly better than starting uncapped.
    """
    global _rlimit
    import resource
    limit = int(limit_bytes)
    soft, hard = resource.getrlimit(resource.RLIMIT_AS)
    if hard != resource.RLIM_INFINITY and limit > hard:
        limit = hard
    try:
        resource.setrlimit(resource.RLIMIT_AS, (limit, hard))
    except (ValueError, OSError):
        ok, why = _start_watchdog(limit)
        if not ok:
            return False, why
        _rlimit = limit
        return True, None
    _rlimit = limit
    return True, None


def _start_watchdog(limit_bytes, interval=0.1):
    """Poll peak RSS; _exit(70) past the cap. Returns (ok, reason_if_not).

    ru_maxrss, not current RSS: it is free (no fork, no ctypes into mach) and
    it is the right question. The cap is a ceiling — touching it at all is the
    failure the Windows job object would have turned into MemoryError, so a
    build that spiked there and came back down has already earned the exit.

    _exit, not sys.exit: this is a thread, and an exception here would be
    swallowed while the runaway kept growing in the main thread.
    """
    global _watchdog
    if _watchdog is not None:
        return True, None
    import os
    import resource
    import threading

    def poll():
        while True:
            if resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * _MAXRSS_UNIT >= limit_bytes:
                sys.stderr.write(
                    f"[memcap] peak RSS crossed the "
                    f"{limit_bytes / (1 << 30):.3g} GB cap — "
                    f"dying so the machine does not\n")
                sys.stderr.flush()
                os._exit(70)
            _sleep(interval)

    try:
        t = threading.Thread(target=poll, name="memcap-watchdog", daemon=True)
        t.start()
    except RuntimeError as e:
        return False, f"watchdog thread: {e}"
    _watchdog = t
    return True, None


def _sleep(seconds):
    import time
    time.sleep(seconds)


def _physical_ram_bytes():
    """Total RAM, or 0 when it cannot be read."""
    import os
    try:
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (ValueError, OSError, AttributeError):
        pass
    try:                                    # macOS has no SC_PHYS_PAGES
        import subprocess
        out = subprocess.run(["sysctl", "-n", "hw.memsize"],
                             capture_output=True, text=True, timeout=5)
        return int(out.stdout.strip())
    except Exception:
        return 0


def cap_process_memory(limit_bytes):
    """Cap this process's committed memory. Returns (ok, reason_if_not)."""
    global _job
    if sys.platform != "win32":
        return _cap_posix(limit_bytes)
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateJobObjectW.restype = wintypes.HANDLE
    k32.CreateJobObjectW.argtypes = (wintypes.LPVOID, wintypes.LPCWSTR)
    k32.SetInformationJobObject.restype = wintypes.BOOL
    k32.SetInformationJobObject.argtypes = (
        wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD)
    k32.AssignProcessToJobObject.restype = wintypes.BOOL
    k32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    k32.GetCurrentProcess.restype = wintypes.HANDLE

    job = k32.CreateJobObjectW(None, None)
    if not job:
        return False, f"CreateJobObjectW: winerror {ctypes.get_last_error()}"
    info = _structs()()
    # Both limits, same value: no single process past the cap, and no TREE of
    # children past it either — 16 GB of RAM does not care which processes
    # the commit is spread across.
    info.BasicLimitInformation.LimitFlags = (JOB_OBJECT_LIMIT_PROCESS_MEMORY
                                             | JOB_OBJECT_LIMIT_JOB_MEMORY)
    info.ProcessMemoryLimit = int(limit_bytes)
    info.JobMemoryLimit = int(limit_bytes)
    if not k32.SetInformationJobObject(job, JobObjectExtendedLimitInformation,
                                       ctypes.byref(info), ctypes.sizeof(info)):
        return False, f"SetInformationJobObject: winerror {ctypes.get_last_error()}"
    if not k32.AssignProcessToJobObject(job, k32.GetCurrentProcess()):
        # Win8+ nests jobs; failing here means an enclosing job forbids it.
        return False, f"AssignProcessToJobObject: winerror {ctypes.get_last_error()}"
    _job = job
    return True, None


def cap_default(required=False):
    """Apply the standard cap: HARNESS_MEM_CAP_GB, default 12, 0 disables.

    Idempotent — the .venv sitecustomize backstop may have capped the process
    already at interpreter start; calling again just reports that. Children
    spawned after this inherit the job, so capping an orchestrator covers
    every python it launches. Returns (cap_bytes_or_None, message); callers
    log the message however they log.

    required=True refuses to start uncapped: for unattended runs, dying at
    launch with a message beats bugchecking Windows at 3 am. Leave it False
    where an enclosing sandbox job might forbid nesting (harness_c under the
    Claude CLI) and a warning is the right degradation.
    """
    import os
    default = _default_cap_gb()
    raw = os.environ.get("HARNESS_MEM_CAP_GB", str(default))
    try:
        gb, note = float(raw), ""
    except ValueError:
        # A typo must not leave the process uncapped (sitecustomize swallows
        # exceptions) or crash a required=True caller with a bare ValueError.
        gb = default
        note = f" (HARNESS_MEM_CAP_GB={raw!r} unparseable; default used)"
    if gb <= 0:
        return None, "memory cap disabled (HARNESS_MEM_CAP_GB=0)"
    limit = int(gb * (1 << 30))
    if _job is not None or _rlimit is not None:
        return limit, f"memory cap {gb:g} GB (already applied){note}"
    ok, why = cap_process_memory(limit)
    if ok:
        applied = _rlimit if _rlimit is not None else limit
        extra = "" if applied == limit else \
            f" (clamped to {applied / (1 << 30):g} GB by an inherited hard limit)"
        return applied, f"memory cap {gb:g} GB{extra}{note}"
    msg = f"MEMORY CAP FAILED ({why}) — a runaway run can starve the machine"
    if required:
        raise SystemExit(msg + " — refusing to start uncapped "
                         "(HARNESS_MEM_CAP_GB=0 to accept the risk)")
    return None, msg


def _default_cap_gb():
    """12 GB on Windows, where the number was measured against commit.

    On POSIX the cap meters ADDRESS SPACE, which counts reservations the
    process never touches, so the same 12 would fire on a build that is
    nowhere near the machine's limit. Take 2/3 of physical RAM instead —
    still low enough that the runaway dies before the machine starts
    thrashing, high enough that VTK and OCCT can map what they like.
    """
    if sys.platform == "win32":
        return 12.0
    ram = _physical_ram_bytes()
    if not ram:
        return 12.0
    return max(8.0, round(2 * ram / 3 / (1 << 30)))


_SITECUSTOMIZE = '''"""Machine-local memory backstop for the cad-ai venv. NOT pip-managed.

Every python started from this venv gets a memory cap (Windows job object /
Linux RLIMIT_AS / macOS RSS watchdog; default 12 GB on Windows, 2/3 of RAM
elsewhere, HARNESS_MEM_CAP_GB overrides, 0 disables) so a runaway OCCT build
dies alone instead of taking the machine with it. That includes pytest and
the console-script exes (cadgenbench, cgb, build123d-mcp). On macOS the cap
is NOT inherited by children, which is exactly why it is installed here, per
interpreter, rather than once on an orchestrator. Vanishes on a venv
rebuild — regenerate with:
    python -c "from cadai.memcap import install_backstop; install_backstop()"
Written by src/cadai/memcap.py.
"""
try:
    from cadai.memcap import cap_default
    _cap, _msg = cap_default()
    if _cap is None and "disabled" not in _msg:
        import sys
        print(f"[memcap backstop] {_msg}", file=sys.stderr)
except Exception:
    pass  # the backstop must never break interpreter startup
'''


def install_backstop():
    """Write sitecustomize.py into this venv's site-packages so EVERY python
    it starts is capped at interpreter start — including pytest and console
    scripts. PyInstaller builds never import sitecustomize; the frozen entry
    points (cadai.app, cadai._runner) call cap_default() themselves."""
    import sysconfig
    from pathlib import Path
    target = Path(sysconfig.get_paths()["purelib"]) / "sitecustomize.py"
    target.write_text(_SITECUSTOMIZE, encoding="utf-8")
    return target


def process_commit_bytes():
    """Committed private bytes of this process — the number the job limit
    meters and the number Windows died of. 0 where it cannot be read.

    Exists for the wedge case: native OCCT code can turn a refused allocation
    into something other than MemoryError, leaving a process alive and pinned
    at the cap. Callers poll this after heavy work and die on their own terms.
    """
    if sys.platform != "win32":
        return _rss_posix()
    from ctypes import wintypes

    class PMC_EX(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD),
                    ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                    ("PrivateUsage", ctypes.c_size_t)]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    fn = k32.K32GetProcessMemoryInfo   # in kernel32 since Win7; no psapi dance
    fn.restype = wintypes.BOOL
    fn.argtypes = (wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD)
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    pmc = PMC_EX()
    pmc.cb = ctypes.sizeof(PMC_EX)
    if not fn(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb):
        return 0
    return int(pmc.PrivateUsage)


def _rss_posix():
    """Current resident set size in bytes, or 0 when it cannot be read.

    CURRENT, not peak: die_if_wedged asks "is this process pinned at the cap
    right now". ru_maxrss is a high-water mark that never falls, so one heavy
    build that recovered would make every later tool call look wedged.

    RSS undercounts against an RLIMIT_AS cap — address space includes mapped
    pages never faulted in — so the watchdog is conservative here, firing only
    on a process that has really touched the memory. The cap itself is still
    the hard stop.
    """
    try:
        import subprocess
        out = subprocess.run(["ps", "-o", "rss=", "-p", str(__import__("os").getpid())],
                             capture_output=True, text=True, timeout=5)
        return int(out.stdout.strip()) * 1024      # ps reports KiB
    except Exception:
        return 0
