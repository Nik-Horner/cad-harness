"""Zip a submission from the parts assemble.py chose. One directory in, one zip out.

    python scripts/package.py --name nik6-harness-c-v4 --dry-run
    python scripts/package.py --name nik6-harness-c-v4 --stage-to ~/Desktop

WHY NOT package_submission.py. That one predates the grader and selects with
hand-maintained tables of directory prefixes plus a note of what the user said
about each fixture ("much much better... pretty much perfect"). It was the
right design when nothing could score a part locally. It is the wrong design
now: every entry has to be edited by hand, and a table of human grades is
exactly the input the validated tier's methodology review cannot audit.

Selection moved to scripts/assemble.py, which picks per fixture with the
validated grader and writes a manifest saying WHY each part was chosen — the
incumbent's predicted score, the challengers', and the measured error bar the
challenger had to clear. This script only packages. It re-runs the benchmark's
own validity gate on every file, because a part that fails validity scores
zero however well it graded, and it falls back to the incumbent rather than
shipping a fixture with no part at all.

meta.json keys are read off the live Submit tab, not the vendored docs:
submitter_name, submission_name, agree_to_publish, agent_url (rejected as
missing if absent, despite being listed optional), notes (<=500 chars).
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
BENCH = ROOT / "data" / "bench" / "cadgenbench"
INCUMBENT = ROOT / "results" / "v3_parts"


def fixtures():
    return sorted(d.name for d in BENCH.iterdir()
                  if d.is_dir() and d.name.isdigit())


def gate(step):
    from scripts.toolloop import _gate_step
    try:
        ok, why = _gate_step(str(step))
        return bool(ok), str(why)
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="src", default="results/submission",
                    help="directory of <fixture>/output.step from assemble.py")
    ap.add_argument("--out", default="results/package")
    ap.add_argument("--name", required=True)
    ap.add_argument("--submitter", default="Nik6")
    ap.add_argument("--agent-url", default="")
    ap.add_argument("--notes", default="")
    ap.add_argument("--stage-to")
    ap.add_argument("--allow-fallback", action="store_true",
                    help="fill a fixture from results/v3_parts when this "
                         "run produced no valid part. OFF by default: a "
                         "submission that backfills from a harness version "
                         "that no longer exists cannot be validated, because "
                         "the methodology review cannot re-run a process it "
                         "does not have. A missing fixture is a fixture to "
                         "RE-RUN, not to paper over.")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--require-all", action="store_true",
                    help="ship every fixture that has output.step, even when "
                         "the validity gate fails. Missing fixtures still "
                         "abort — the benchmark rejects incomplete zips.")
    a = ap.parse_args()

    src = ROOT / a.src
    out = ROOT / a.out
    stage = out / "submission"
    manifest = {}
    mpath = src / "manifest.json"
    if mpath.exists():
        manifest = {r["fixture"]: r for r in
                    json.loads(mpath.read_text(encoding="utf-8"))}

    if not a.dry_run:
        if stage.exists():
            shutil.rmtree(stage)
        stage.mkdir(parents=True)

    chosen, fell_back, missing, bad = {}, [], [], {}
    for fx in fixtures():
        picked, why = None, None
        cand = src / fx / "output.step"
        if cand.exists():
            ok, g = gate(cand)
            if ok:
                picked, why = cand, (manifest.get(fx, {}).get("reason")
                                     or "selected by assemble.py")
            elif a.require_all:
                picked = cand
                why = f"shipped despite validity failure: {g}"
                bad[fx] = g
            else:
                bad[fx] = g
        if picked is None and a.allow_fallback:
            inc = INCUMBENT / fx / "output.step"
            if inc.exists() and gate(inc)[0]:
                picked = inc
                why = ("incumbent — " + (f"selection failed validity: {bad[fx]}"
                                         if fx in bad else "no selection"))
                fell_back.append(fx)
        if picked is None:
            missing.append(fx)
            continue
        chosen[fx] = {"step": str(picked.relative_to(ROOT)), "reason": why}
        if not a.dry_run:
            d = stage / fx
            d.mkdir(parents=True)
            shutil.copy(picked, d / "output.step")

    print(f"{len(chosen)}/{len(fixtures())} fixtures packaged")
    if fell_back:
        print(f"  fell back to the incumbent on {len(fell_back)}: "
              + " ".join(fell_back))
    if bad and not a.require_all:
        print(f"  FAILED VALIDITY, not shipped ({len(bad)}):")
        for fx, g in bad.items():
            print(f"    {fx}: {g}")
    elif bad:
        print(f"  shipped despite validity failure ({len(bad)}):")
        for fx, g in bad.items():
            print(f"    {fx}: {g}")
    if missing:
        print(f"  NO PART AT ALL ({len(missing)}): " + " ".join(missing)
              + "\n  Each is a ZERO on the board. Re-run them:"
              + f"\n    python scripts/board_run.py --tag w1 --fixtures "
              + " ".join(missing))
        sys.exit(1)

    # notes is REQUIRED by the live Submit tab (rejected if absent), even when empty.
    meta = {"submitter_name": a.submitter, "submission_name": a.name,
            "agent_url": a.agent_url, "agree_to_publish": True,
            "notes": " ".join((a.notes or "").split())[:500]}
    if a.dry_run:
        print("\ndry run — nothing written")
        print(json.dumps(meta, indent=1))
        return
    (stage / "meta.json").write_text(json.dumps(meta, indent=1),
                                     encoding="utf-8")
    (out / "chosen.json").write_text(json.dumps(chosen, indent=1),
                                     encoding="utf-8")
    z = out / "submission.zip"
    with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(stage.rglob("*")):
            if p.is_file():
                zf.write(p, p.relative_to(stage))
    print(f"\nzip: {z.relative_to(ROOT)}  ({z.stat().st_size/1e6:.1f} MB)")
    if a.stage_to:
        dest = Path(a.stage_to).expanduser()
        dest.mkdir(parents=True, exist_ok=True)
        shutil.copy(z, dest / f"{a.name}.zip")
        print(f"staged: {dest / (a.name + '.zip')}")


if __name__ == "__main__":
    main()
