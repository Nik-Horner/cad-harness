"""Local progress only: no deadlines, cancellation or paid request retries."""
import json
import os
import threading
import time
import traceback


def provider_error(exc, request):
    event = {"request": request, "error_type": type(exc).__name__, "error": repr(exc),
             "traceback": "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)),
             "status_code": getattr(exc, "status_code", None),
             "provider_request_id": getattr(exc, "request_id", None),
             "body": getattr(exc, "body", None)}
    # Never record HTTP headers; redact credentials if an exception echoes one.
    serialized = json.dumps(event, ensure_ascii=False, default=str)
    for name in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY"):
        key = os.environ.get(name)
        if key:
            serialized = serialized.replace(json.dumps(key, ensure_ascii=False)[1:-1], "[REDACTED PROVIDER CREDENTIAL]")
    return json.loads(serialized)


class EventWriter:
    def __init__(self):
        self.lock = threading.Lock()

    def __call__(self, fh, event):
        with self.lock:
            event = {"time_ns": time.time_ns(), "monotonic_ns": time.monotonic_ns(), **event}
            fh.write(json.dumps(event, ensure_ascii=False, default=str) + "\n")
            fh.flush()


class PendingRequest:
    def __init__(self, emit, provider, request, interval=30):
        self.emit = emit
        self.identity = {"provider": provider, "request": request}
        self.interval = interval
        self.stopped = threading.Event()
        self.failure = None

    def __enter__(self):
        self.started = time.monotonic()
        self.emit({"type": "api_request", **self.identity})
        self.thread = threading.Thread(target=self._wait, daemon=True)
        self.thread.start()
        return self

    def _wait(self):
        try:
            while not self.stopped.wait(self.interval):
                self.emit({"type": "api_wait", **self.identity, "elapsed_s": self.elapsed,
                           "note": "Request remains pending; no cancellation or retry."})
        except Exception as exc:
            # The provider's terminal response must still reach the native log.
            self.failure = repr(exc)

    @property
    def elapsed(self):
        return round(time.monotonic() - self.started, 4)

    def __exit__(self, *args):
        self.stopped.set()
        self.thread.join()
        return False
