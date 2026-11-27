"""Exact adapter requests, shared by both providers and deduplicated on disk.

These are SDK arguments, not HTTP headers or a claim about billing. Immutable
blobs preserve images, reasoning signatures and cache settings without copying
the growing conversation into every log entry. Journal failure stops dispatch.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import time


def encoded(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False,
                      sort_keys=True, separators=(",", ":")).encode("utf-8")


class RequestJournal:
    def __init__(self, work, provider):
        self.work = Path(work)
        self.provider = provider
        self.directory = self.work / "provider-request-blobs"
        self.path = self.work / "provider-requests.jsonl"
        if self.directory.is_symlink() or self.path.is_symlink():
            raise ValueError("Provider journal must not be a symlink")
        self.directory.mkdir(exist_ok=True)
        self.known = {}
        self.sequence = 0

    def _blob(self, value):
        data = encoded(value)
        digest = hashlib.sha256(data).hexdigest()
        path = self.directory / (digest + ".json")
        if path.is_symlink() or self.directory.is_symlink():
            raise ValueError("Provider request blob must not be a symlink")
        stat = path.stat() if path.exists() else None
        signature = lambda value: (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns)
        if digest in self.known and stat is None:
            raise ValueError("Provider request blob disappeared")
        if stat is None or self.known.get(digest) != signature(stat):
            if path.exists():
                if path.read_bytes() != data:
                    raise ValueError("Provider request blob changed")
            else:
                fd, temporary = tempfile.mkstemp(dir=self.directory, prefix=".pending-")
                try:
                    with os.fdopen(fd, "wb") as fh:
                        fh.write(data)
                        fh.flush()
                        os.fsync(fh.fileno())
                    os.replace(temporary, path)
                finally:
                    if os.path.exists(temporary):
                        os.unlink(temporary)
            self.known[digest] = signature(path.stat())
        return digest

    def capture(self, kwargs):
        if self.path.is_symlink():
            raise ValueError("Provider journal must not be a symlink")
        references = {}
        for key, value in kwargs.items():
            references[key] = ({"items": [self._blob(item) for item in value]}
                               if key in ("messages", "input") else {"blob": self._blob(value)})
        payload = encoded(kwargs)
        receipt = {"schema_version": 1, "provider": self.provider,
                   "request": self.sequence + 1, "time_ns": time.time_ns(),
                   "payload_sha256": hashlib.sha256(payload).hexdigest(),
                   "payload_bytes": len(payload), "arguments": references}
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(encoded(receipt).decode("utf-8") + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        self.sequence += 1
        return receipt


def reconstruct(work, receipt):
    """Reconstruct and validate a complete request without contacting an API."""
    directory = Path(work) / "provider-request-blobs"
    if directory.is_symlink() or receipt.get("schema_version") != 1:
        raise ValueError("Invalid provider request receipt")

    def read(digest):
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError("Invalid provider request blob identity")
        path = directory / (digest + ".json")
        if path.is_symlink():
            raise ValueError("Provider request blob must not be a symlink")
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError("Provider request blob changed")
        return json.loads(data)

    request = {}
    for key, reference in receipt["arguments"].items():
        if set(reference) == {"items"}:
            request[key] = [read(digest) for digest in reference["items"]]
        elif set(reference) == {"blob"}:
            request[key] = read(reference["blob"])
        else:
            raise ValueError("Invalid provider request reference")
    data = encoded(request)
    if hashlib.sha256(data).hexdigest() != receipt["payload_sha256"] \
            or len(data) != receipt["payload_bytes"]:
        raise ValueError("Provider request receipt changed")
    return request
