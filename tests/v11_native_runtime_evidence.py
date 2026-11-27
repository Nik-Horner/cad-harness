"""Synthetic mapped-file records; never import or execute a CAD library."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sys


SCOPE = "backing-file bytes tied to mapped file identities; not resident code"


def fingerprint(value):
    payload = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(payload).hexdigest()


def _file(path):
    path = Path(path).resolve()
    return {"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def _identity(path):
    info = Path(path).stat()
    return {"device": int(info.st_dev), "inode": int(info.st_ino),
            "size": int(info.st_size), "mtime_ns": int(info.st_mtime_ns),
            "ctime_ns": int(info.st_ctime_ns)}


def synthetic_expected(root):
    """Use fake OCP files and the real interpreter's backing-file identity."""
    package = Path(root).resolve() / "synthetic-runtime" / "OCP"
    package.mkdir(parents=True, exist_ok=True)
    contents = {"__init__.py": b"# synthetic wrapper; never imported\n",
                "OCP.synthetic.so": b"synthetic native extension; never loaded\n",
                "libTKGeomBase.synthetic.so": b"synthetic toolkit; never loaded\n"}
    for name, payload in contents.items():
        path = package / name
        if not path.exists():
            path.write_bytes(payload)
    return {"schema": "cadai.v11.native-expected.v1", "selection": "installed",
            "distribution": {"name": "cadquery-ocp", "version": "synthetic-7.9.3"},
            "executable": _file(sys.executable), "OCP_wrapper": _file(package / "__init__.py"),
            "native_files": sorted((_file(package / name) for name in contents
                                    if name != "__init__.py"), key=lambda item: item["path"])}


def write_native_evidence(work, expected, output, *, tool="bank_candidate",
                          generation=1, pid=4312):
    """Write one valid synthetic session and a completed scored bank request."""
    work, output = Path(work), Path(output).resolve()
    output_sha256 = hashlib.sha256(output.read_bytes()).hexdigest()
    declared = [expected["executable"], *expected["native_files"]]
    images = []
    for item in sorted(declared, key=lambda record: record["path"]):
        stable = _identity(item["path"])
        images.append({**item, "stable_file_identity": stable,
                       "mapped_identity": {key: stable[key] for key in ("device", "inode")}})
    extension = next(item for item in expected["native_files"]
                     if Path(item["path"]).name.startswith("OCP."))
    base = {"schema": "cadai.v11.native-runtime.v1", "generation": generation,
            "pid": pid, "platform": "linux", "scope": SCOPE,
            "expected_sha256": fingerprint(expected),
            "executable": {**expected["executable"],
                           "stable_file_identity": _identity(expected["executable"]["path"])},
            "OCP_wrapper": {**expected["OCP_wrapper"],
                            "stable_file_identity": _identity(expected["OCP_wrapper"]["path"])},
            "OCP_module": dict(extension), "loaded_images": images}
    receipts = []
    for phase, stamp in (("session", 1500), ("before", 4000), ("bank", 5000), ("after", 6000)):
        receipt = dict(deepcopy(base), phase=phase, time_ns=stamp, request_id=1, tool=tool)
        if phase == "bank":
            receipt["output_sha256"] = output_sha256
        receipts.append(receipt)
    bank = next(item for item in receipts if item["phase"] == "bank")
    events = [{"kind": "worker_started", "generation": generation, "pid": pid,
               "time_ns": 1000, "resume_session": generation > 1,
               "command": [expected["executable"]["path"], "synthetic-harness", "--kernel-worker"]},
              {"kind": "request", "generation": generation, "time_ns": 2000,
               "method": "tools/call", "id": 1,
               "params": {"name": tool, "arguments": {"filename": str(output)}}},
              {"kind": "response", "generation": generation, "time_ns": 7000,
               "method": "tools/call", "id": 1, "elapsed_s": 0.001}]
    report = {"banked": True, "status": "Exported", "filename": str(output)}
    tools = [{"time_ns": "6500", "name": tool, "arguments": {"filename": str(output)},
              "request_id": 1, "generation": generation, "pid": pid,
              "elapsed_s": 0.001,
              "response": {"content": [{"type": "text", "text": json.dumps(report)}]}}]
    for name, value in (("native-runtime-expected.json", expected),
                        ("bank-receipt.json", {"output_path": str(output), "sha256": output_sha256,
                         "native_runtime": {"generation": generation, "pid": pid,
                          "expected_sha256": fingerprint(expected), "receipt_sha256": fingerprint(bank)}})):
        (work / name).write_text(json.dumps(value), encoding="utf-8")
    for name, values in (("native-runtime.jsonl", receipts), ("kernel-events.jsonl", events),
                         ("tools.jsonl", tools)):
        (work / name).write_text("".join(json.dumps(item) + "\n" for item in values), encoding="utf-8")
    return receipts
