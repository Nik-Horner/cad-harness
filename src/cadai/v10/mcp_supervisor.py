"""Keep the MCP connection alive when a native CAD worker exits.

One serialized request per worker; no operation deadlines or call replays.
The worker retains the existing CAD session and sandbox. Only a closed worker
transport causes replacement, and the failed operation remains a tool error.
"""
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def atomic_json(path, value):
    path = Path(path)
    if path.is_symlink():
        raise ValueError(f"session artifact must not be a symlink: {path.name}")
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=path.stem + "-", suffix=".tmp", delete=False) as fh:
            temporary = Path(fh.name)
            json.dump(value, fh)
        os.replace(temporary, path)
    except BaseException:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
        raise


class WorkerExited(RuntimeError):
    def __init__(self, code, message="CAD worker transport closed"):
        self.code = code
        super().__init__(f"{message} (exit code {code})")


class Worker:
    def __init__(self, command, cwd, environment):
        # Share the parent's process group so driver cleanup also stops CAD.
        self.process = subprocess.Popen(command, cwd=cwd, env=environment,
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=sys.stderr, text=True, encoding="utf-8",
                                        errors="replace", bufsize=1)

    def exchange(self, message):
        if self.process.poll() is not None:
            raise WorkerExited(self.process.returncode)
        try:
            self.process.stdin.write(json.dumps(message) + "\n")
            self.process.stdin.flush()
        except (BrokenPipeError, OSError) as exc:
            raise WorkerExited(self.process.poll(), str(exc)) from exc
        if message.get("id") is None:
            return None
        while True:
            try:
                line = self.process.stdout.readline()
            except OSError as exc:
                raise WorkerExited(self.process.poll(), str(exc)) from exc
            if not line:
                raise WorkerExited(self.process.poll())
            try:
                response = json.loads(line)
            except ValueError:
                continue
            if isinstance(response, dict) and response.get("id") == message["id"]:
                return response

    def close(self):
        # These waits bound shutdown only; they do not limit any CAD operation.
        self.shutdown_signalled = False
        try:
            if self.process.poll() is None:
                self.shutdown_signalled = True
                self.process.terminate()
            self.process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=2)
        finally:
            for stream in (self.process.stdin, self.process.stdout):
                if stream is not None:
                    try:
                        stream.close()
                    except OSError:
                        pass


class Supervisor:
    def __init__(self, command, root, work, environment=None, worker_factory=Worker):
        self.command = list(command)
        self.root, self.work = Path(root), Path(work)
        self.work.mkdir(parents=True, exist_ok=True)
        self.environment = dict(os.environ if environment is None else environment)
        for key in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY"):
            self.environment.pop(key, None)
        self.worker_factory = worker_factory
        self.worker = None
        self._terminal_failure = None
        self.generation = 0
        events = self.work / "kernel-events.jsonl"
        if events.is_symlink():
            raise ValueError("kernel events must not be a symlink")
        if events.exists():
            # CLI continuation may start another supervisor in the same draw.
            # Its worker must not reuse a prior generation's evidence.
            for line in events.read_text(encoding="utf-8").splitlines():
                event = json.loads(line)
                generation = event.get("generation")
                if type(generation) is not int or generation < 1:
                    raise ValueError("kernel events have an invalid worker generation")
                self.generation = max(self.generation, generation)
        self.initialize_params = {"protocolVersion": "2024-11-05", "capabilities": {},
                                  "clientInfo": {"name": "v10-supervisor", "version": "1"}}

    def record(self, kind, **fields):
        path = self.work / "kernel-events.jsonl"
        if path.is_symlink():
            raise ValueError("kernel events must not be a symlink")
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"time_ns": time.time_ns(), "kind": kind,
                                 "generation": self.generation, **fields}) + "\n")

    def _start(self, request):
        resume = (self.generation > 0 or (self.work / "session-progress.json").exists()
                  or (self.work / "bank-receipt.json").exists())
        self.generation += 1
        command = self.command + (["--recover-session"] if resume else [])
        environment = {**self.environment, "V10_KERNEL_GENERATION": str(self.generation)}
        self.worker = self.worker_factory(command, self.root, environment)
        self.record("worker_started", command=command, cwd=str(self.root), resume_session=resume,
                    pid=getattr(getattr(self.worker, "process", None), "pid", None))
        if request.get("method") != "initialize":
            initialized = self.worker.exchange({"jsonrpc": "2.0",
                "id": f"supervisor-init-{self.generation}", "method": "initialize",
                "params": self.initialize_params})
            if initialized.get("error"):
                raise WorkerExited(None, "CAD worker initialization failed")

    def handle(self, request):
        try:
            return self._handle(request)
        except (OSError, ValueError) as exc:
            # Audit/launch failures are terminal, not evidence of a CAD crash.
            # Never return a successful call whose required record was lost.
            try:
                atomic_json(self.work / "verification-bar.json", {
                    "passed": False, "reasons": ["The MCP supervisor could not persist or dispatch a request. The run is incomplete."]})
            except (OSError, ValueError) as audit_exc:
                print(f"Cannot invalidate verification after supervisor failure: {audit_exc}",
                      file=sys.stderr, flush=True)
            finally:
                self._terminal_failure = str(exc)
                self.close()
            raise RuntimeError("MCP supervisor persistence or launch failure; stopped without replaying the request") from exc

    def _handle(self, request):
        from cadai.v10.infrastructure_failure import reason
        failure = self._terminal_failure or reason(self.work)
        if failure:
            self.close()
            raise RuntimeError(f"Terminal infrastructure failure; no further CAD dispatch: {failure}")
        started = time.monotonic()
        method = request.get("method")
        if method == "initialize":
            self.initialize_params = request.get("params") or self.initialize_params
        params = request.get("params") or {}
        try:
            if self.worker is None:
                self._start(request)
            self.record("request", method=method, id=request.get("id"),
                        params=params)
            response = self.worker.exchange(request)
            self.record("response", method=method, id=request.get("id"),
                        tool_error=bool(response and (response.get("result") or {}).get("isError")),
                        elapsed_s=round(time.monotonic() - started, 4))
            return response
        except WorkerExited as exc:
            # A failed artifact write must not strand CAD during cleanup.
            failed_worker = self.worker
            try:
                atomic_json(self.work / "verification-bar.json", {
                    "passed": False, "reasons": [
                        "The CAD worker exited. Geometry state was lost; recover the banked candidate, recheck and bank again."]})
            finally:
                self.close()
            exit_code = exc.code
            if exit_code is None:
                exit_code = getattr(getattr(failed_worker, "process", None), "returncode", None)
            uncertain = exc.code is None and (exit_code is None
                                              or getattr(failed_worker, "shutdown_signalled", False))
            self.record("worker_exited", method=method, id=request.get("id"),
                        exit_code=exit_code, reported_exit_code=exc.code, error=str(exc), replayed=False,
                        terminal=exit_code in (72, 73) or uncertain)
            if exit_code in (72, 73) or uncertain:
                from cadai.v10.infrastructure_failure import record
                self._terminal_failure = (
                    "Native runtime provenance failed and its audit could not be persisted." if exit_code == 72 else
                    "Reading publication failed before a pending receipt could be saved, and its failure report could not be persisted." if exit_code == 73 else
                    "CAD transport closed before its exit status could be established. Native failure classification is incomplete.")
                record(self.work, "reading_inventory" if exit_code == 73 else "native_runtime", self._terminal_failure)
            failure = reason(self.work)
            if failure:
                raise RuntimeError(f"Terminal infrastructure failure; worker replacement refused: {failure}") from exc
            if request.get("id") is None:
                return None
            detail = {"error": str(exc), "state": "geometry_session_lost",
                      "operation_applied": "unknown", "replayed": False,
                      "generation": self.generation,
                      "recovery": "Call recover_candidate() to restore this run's banked STEP. "
                                  "If no candidate was banked, use the declared inputs and recorded readings. "
                                  "Construction variables and prior checks must not be reused."}
            if method == "tools/call":
                result = {"isError": True, "content": [{"type": "text",
                                                       "text": json.dumps(detail)}]}
                path = self.work / "tools.jsonl"
                if path.is_symlink():
                    raise ValueError("tool transcript must not be a symlink")
                with path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps({"time_ns": str(time.time_ns()), "name": params.get("name"),
                        "arguments": params.get("arguments", {}), "response": result,
                        "elapsed_s": round(time.monotonic() - started, 4),
                        "source": "mcp_supervisor", "generation": self.generation}) + "\n")
                return {"jsonrpc": "2.0", "id": request["id"], "result": result}
            return {"jsonrpc": "2.0", "id": request["id"],
                    "error": {"code": -32603, "message": detail["error"], "data": detail}}

    def close(self):
        if self.worker is not None:
            self.worker.close()
            # Retain the handle if shutdown failed; never start a second worker.
            self.worker = None


def serve(command, root, work):
    supervisor = Supervisor(command, root, work)

    def stop(signum, frame):
        raise SystemExit(128 + signum)

    for name in ("SIGTERM", "SIGINT"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), stop)
    try:
        for line in sys.stdin:
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if not isinstance(message, dict):
                continue
            response = supervisor.handle(message)
            if response is not None:
                sys.stdout.write(json.dumps(response) + "\n")
                sys.stdout.flush()
    finally:
        supervisor.close()
