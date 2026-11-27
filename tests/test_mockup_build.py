"""Proto web ↔ harness wiring."""

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def test_run_v9_openai_accepts_input_png_without_fixture():
    r = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "run_v9_openai.py"),
            "--help",
        ],
        capture_output=True,
        text=True,
        cwd=str(ROOT),
    )
    assert r.returncode == 0
    assert "--input-png" in r.stdout
    assert "--hobby-brief" in r.stdout


def test_mockup_build_writes_error_without_job_dir(tmp_path):
    r = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "mockup_build.py"),
            "--job-dir",
            str(tmp_path / "missing"),
        ],
        capture_output=True,
        text=True,
        cwd=str(ROOT),
    )
    assert r.returncode == 2


def test_mockup_build_status_error_without_request(tmp_path):
    r = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "mockup_build.py"),
            "--job-dir",
            str(tmp_path),
        ],
        capture_output=True,
        text=True,
        cwd=str(ROOT),
    )
    assert r.returncode == 2
    status = json.loads((tmp_path / "status.json").read_text(encoding="utf-8"))
    assert status["state"] == "error"



def test_mockup_build_errors_without_input_png(tmp_path):
    (tmp_path / "request.json").write_text(json.dumps({"brief": "a dog"}))
    r = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "mockup_build.py"), "--job-dir", str(tmp_path)],
        capture_output=True, text=True, cwd=str(ROOT),
    )
    assert r.returncode == 2
    status = json.loads((tmp_path / "status.json").read_text(encoding="utf-8"))
    assert status["state"] == "error" and "input.png" in status["message"]
