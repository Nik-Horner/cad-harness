"""Package exactly one complete, provenance-backed 81-fixture board.

    python scripts/package_board_v11.py --tag opus55max --name nik6-v11-opus55max

No candidate scores, incumbent fallback, fixture selection or geometry runs.
The submission ZIP contains only meta.json and 81 recorded output.step files;
a separate audit JSON preserves the board manifest and packaged hashes.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
import zipfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))
from cadai.v11.source_imports import pin_scripts
pin_scripts(ROOT)
from scripts.run_manifest_v11 import (OFFICIAL_FIXTURES, contained_path, driver_result_key,
                                  hash_file, native_driver, read_manifest_with_hash,
                                  utc_now, verify_full_board)


def verify_archive(path, outputs, meta):
    expected = {"meta.json", *(f"{fx}/output.step" for fx in OFFICIAL_FIXTURES)}
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        if len(names) != 82 or set(names) != expected:
            raise ValueError("archive does not contain exactly meta.json and 81 unique outputs")
        if json.loads(archive.read("meta.json")) != meta:
            raise ValueError("archive metadata changed")
        for fx, expected_hash in outputs.items():
            digest = hashlib.sha256()
            with archive.open(f"{fx}/output.step") as fh:
                for block in iter(lambda: fh.read(1024 * 1024), b""):
                    digest.update(block)
            if digest.hexdigest() != expected_hash:
                raise ValueError(f"fixture {fx} changed during packaging")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", required=True)
    ap.add_argument("--name", required=True, help="public submission name")
    ap.add_argument("--submitter", default="Nik6")
    ap.add_argument("--agent-url", default="https://huggingface.co/Nik6")
    ap.add_argument("--out", help="ZIP path (default: results/packages/<tag>.zip)")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", a.tag):
        ap.error("--tag must contain only letters, digits, underscores and hyphens")
    if not all(value.strip() for value in (a.name, a.submitter, a.agent_url)):
        ap.error("submission name, submitter and agent URL must be nonempty")
    out = Path(a.out).expanduser() if a.out else ROOT / "results/packages" / f"{a.tag}.zip"
    if not out.is_absolute():
        out = ROOT / out
    out = out.resolve()
    audit_path = out.with_suffix(".audit.json")
    if out.suffix.lower() != ".zip" or out.exists() or audit_path.exists():
        ap.error("choose a new .zip path; existing submissions or audit files are never overwritten")
    try:
        board = contained_path(ROOT, f"results/boards/{a.tag}")
        manifest_path = contained_path(board, "manifest.json")
        manifest, manifest_hash = read_manifest_with_hash(manifest_path)
        outputs = verify_full_board(ROOT, board, manifest, os.environ)
        config = manifest["provenance"]["config"]
        identity = manifest["provenance_sha256"]
        step_hashes = {fx: manifest["results"][fx]["artifacts"]
                       [f"results/{a.tag}_{fx}/output.step"] for fx in OFFICIAL_FIXTURES}
        terminations = Counter(manifest["results"][fx]["termination"]["kind"] for fx in OFFICIAL_FIXTURES)
        result_subtypes = Counter(event.get("subtype", event.get("stop_reason", event.get("kind", "unspecified")))
                                 for record in manifest["results"].values()
                                 for event in record["termination"][driver_result_key(config)])
        transport = config["provider"] + " API" if native_driver(config) else "Claude CLI"
        endings = (f"Endings: {terminations['terminal_result']} verified API runs. "
                   if native_driver(config) else
                   f"Endings: {terminations['terminal_result']} terminal "
                   f"({result_subtypes['error_max_turns']} max-turn), {terminations['deadline']} deadline. ")
        notes = (f"harness_v11; {transport}; {config['model']} at {config['effort']}; "
                 f"81 fixtures, one draw, tag {a.tag}; "
                 f"{config['max_turns']}-turn episodes, verification continuation; "
                 + (f"{config['timeout_seconds']}-second fixture deadline. "
                    if config['timeout_seconds'] else "no fixture wall-clock cutoff. ") +
                 "No selfgrade, score selection, fixture coaching, backfill or competitor geometry. "
                 + endings +
                 f"Source {manifest['provenance']['git']['head'][:12]}; provenance {identity[:12]}.")
        if len(notes) > 500:
            raise ValueError("generated provenance notes exceed 500 characters; use a shorter tag/name")
        meta = {"submitter_name": a.submitter.strip(), "submission_name": a.name.strip(),
                "agent_url": a.agent_url.strip(), "agree_to_publish": True, "notes": notes}
        print(f"81/81 verified from '{a.tag}'; provenance={identity}")
        if a.dry_run:
            print("dry run: no files written")
            print(json.dumps(meta, indent=2))
            return
        out.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=f".{a.tag}-", dir=out.parent) as temporary:
            zip_path = Path(temporary) / "submission.zip"
            with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("meta.json", json.dumps(meta, indent=1) + "\n")
                for fx in OFFICIAL_FIXTURES:
                    archive.write(outputs[fx], f"{fx}/output.step")
            verify_archive(zip_path, step_hashes, meta)
            # Recheck evidence and runtime before publishing the completed files.
            verify_full_board(ROOT, board, manifest, os.environ)
            if read_manifest_with_hash(manifest_path)[1] != manifest_hash:
                raise ValueError("board manifest changed during packaging")
            audit = {"schema_version": 1, "packaged_at": utc_now(),
                     "submission_sha256": hash_file(zip_path), "metadata": meta,
                     "board_manifest_sha256": manifest_hash,
                     "board_manifest": manifest, "outputs": step_hashes,
                     "termination_counts": dict(terminations), "result_subtype_counts": dict(result_subtypes),
                     "selection": "every recorded completed fixture exactly once; no selection or fallback"}
            audit_file = Path(temporary) / "audit.json"
            audit_file.write_text(json.dumps(audit, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            # Exclusive hard links publish complete files without overwriting a race.
            os.link(zip_path, out)
            try:
                os.link(audit_file, audit_path)
            except BaseException:
                out.unlink()
                raise
        print(f"submission: {out} ({out.stat().st_size / 1e6:.1f} MB)")
        print(f"audit: {audit_path}")
    except (OSError, ValueError, KeyError, zipfile.BadZipFile) as exc:
        ap.error(str(exc))


if __name__ == "__main__":
    main()
