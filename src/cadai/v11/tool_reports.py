"""Small model-facing report views with complete, immutable evidence paging.

Full tool responses remain in tools.jsonl. These additional receipts are
historical data; reading a receipt never refreshes or approves verification.
"""
import hashlib
import json
import re
import uuid
from pathlib import Path

TOOLS = frozenset(("record_dimensions", "record_requirements", "reconcile_requirements", "publish_verification", "completion_status",
                   "bank_candidate", "verify_features", "verify_banked_features",
                   "verify_sections", "verify_banked_sections", "compare_edit_material",
                   "record_features", "record_sections", "verification_issues"))
THRESHOLD = 12000
BRANCH_LIMIT = 2500
PREVIEW = 4
ROW_KEYS = ("id", "status", "kind", "reason", "source", "v", "labels", "verification", "summary", "identifiers")


def _encoded(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _token(value):
    return str(value).replace("~", "~0").replace("/", "~1")


def _view(value, pointer, omitted, *, root=False):
    if not root and len(_encoded(value)) <= BRANCH_LIMIT:
        return value
    if isinstance(value, dict):
        return {key: _view(item, pointer + "/" + _token(key), omitted)
                for key, item in value.items()}
    if isinstance(value, list):
        omitted.append(pointer)
        # Preview failures first, but retain original indexes for exact retrieval.
        def priority(pair):
            row = pair[1]
            status = row.get("status", "") if isinstance(row, dict) else ""
            return (0 if status == "contradicted" else 1 if status in ("unknown", "blocked", "stale") else 2, pair[0])
        preview = []
        for index, item in sorted(enumerate(value), key=priority)[:PREVIEW]:
            selected = {key: item[key] for key in ROW_KEYS if key in item} if isinstance(item, dict) else item
            preview.append({"index": index, "value": _view(selected, pointer + "/" + str(index), omitted)})
        return {"details_omitted": True, "total_items": len(value), "pointer": pointer,
                "preview": preview, "note": "Preview is partial; omitted rows are not successful checks."}
    omitted.append(pointer)
    return {"details_omitted": True, "pointer": pointer, "json_chars": len(_encoded(value))}


def compact(work, name, response):
    if name in ("record_dimensions", "record_requirements", "record_features", "record_sections") \
            and response.get("isError") and len(response.get("content", [])) == 1:
        block = response["content"][0]
        text = block.get("text", "")
        marker = "\nTraceback (most recent call last):"
        if block.get("type") == "text" and text.startswith("ValueError:") and marker in text:
            return {**response, "content": [{"type": "text", "text": text.split(marker, 1)[0]
                    + "\nFull traceback retained in tools.jsonl; the source validation message above is complete."}]}
    if name not in TOOLS or response.get("isError") or len(response.get("content", [])) != 1:
        return response
    block = response["content"][0]
    if block.get("type") != "text" or len(block.get("text", "")) <= 1024:
        return response
    try:
        data = json.loads(block["text"])
        if not isinstance(data, dict):
            return response
        encoded = _encoded(data).encode("utf-8")
        if len(block["text"]) <= THRESHOLD:
            return {**response, "content": [{"type": "text", "text": encoded.decode("utf-8")}]}
        omitted = []
        view = _view(data, "", omitted, root=True)
        if not omitted:
            return response
        directory = Path(work) / "tool-report-evidence"
        if directory.is_symlink():
            raise ValueError("Report evidence directory must not be a symlink")
        directory.mkdir(exist_ok=True)
        identity = uuid.uuid4().hex
        with (directory / (identity + ".json")).open("xb") as fh:
            fh.write(encoded)
        view["full_report"] = {"evidence_id": identity, "sha256": hashlib.sha256(encoded).hexdigest(),
                               "tool": name, "json_chars": len(encoded.decode("utf-8")),
                               "omitted_pointers": omitted,
                               "read_tool": "read_tool_evidence",
                               "note": "Historical complete tool reply. Use JSON pointers to read omitted details; this receipt does not refresh checks."}
        return {**response, "content": [{"type": "text", "text": _encoded(view)}]}
    except MemoryError:
        raise
    except (OSError, ValueError, TypeError, RecursionError):
        # Never lose evidence or break a completed CAD call to save context.
        return response


def read(work, args):
    identity, digest = args.get("evidence_id"), args.get("sha256")
    if not isinstance(identity, str) or not re.fullmatch(r"[0-9a-f]{32}", identity):
        raise ValueError("evidence_id must be a report receipt id")
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("sha256 must match the report receipt")
    pointer = args.get("pointer", "")
    offset, limit = args.get("offset", 0), args.get("limit", 8000)
    if not isinstance(pointer, str) or len(pointer) > 4096 or pointer and not pointer.startswith("/"):
        raise ValueError("pointer must be an empty root or RFC 6901 JSON pointer")
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 16000:
        raise ValueError("offset must be nonnegative and limit from 1 to 16000 characters")
    directory = Path(work) / "tool-report-evidence"
    path = directory / (identity + ".json")
    if directory.is_symlink() or path.is_symlink() or not path.is_file():
        raise ValueError("Report evidence is missing or linked; preserve the original receipt")
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError("Report evidence changed; its receipt is invalid")
    value = json.loads(raw)
    if pointer:
        for component in pointer[1:].split("/"):
            if re.search(r"~(?![01])", component):
                raise ValueError("Invalid JSON pointer escape")
            key = component.replace("~1", "/").replace("~0", "~")
            try:
                if isinstance(value, list):
                    if not re.fullmatch(r"0|[1-9][0-9]*", key):
                        raise ValueError("List pointers require a nonnegative index")
                    value = value[int(key)]
                elif isinstance(value, dict):
                    value = value[key]
                else:
                    raise ValueError("JSON pointer does not name a report value")
            except (KeyError, IndexError):
                raise ValueError("JSON pointer does not name a report value") from None
    text = _encoded(value)
    if offset > len(text):
        raise ValueError("offset exceeds selected evidence length")
    end = min(len(text), offset + limit)
    return {"evidence_id": identity, "sha256": digest, "pointer": pointer,
            "offset": offset, "next_offset": end if end < len(text) else None,
            "json_chars": len(text), "json_text": text[offset:end],
            "scope": "Historical tool reply only; not a current verification or completion approval."}
