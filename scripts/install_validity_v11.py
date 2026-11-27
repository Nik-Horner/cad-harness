"""Install only checksum-locked public validity helpers, without scoring/data."""
import argparse
import hashlib
import json
import shutil
import sys
import tempfile
from pathlib import Path
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from cadai.v11.validity_gate import identity, read_lock


def install(root):
    root = Path(root).resolve()
    lock = read_lock(root)
    vendor = root / "vendor_v10"
    package = vendor / "cadgenbench"
    if vendor.is_symlink() or package.is_symlink():
        raise ValueError("validator install destination must not be a symlink")
    vendor.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="validity-install-", dir=vendor) as temporary:
        stage = Path(temporary) / "cadgenbench"
        stage.mkdir()
        for name, item in lock["files"].items():
            with urlopen(item["url"], timeout=30) as response:
                payload = response.read(500001)
            if hashlib.sha256(payload).hexdigest() != item["sha256"]:
                raise ValueError(f"downloaded validator source checksum mismatch: {name}")
            path = stage / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(payload)
        shutil.copy2(root / "third_party/cadgenbench-validity-v10-NOTICE.md", stage / "NOTICE.md")
        if package.exists():
            shutil.rmtree(package)
        stage.rename(package)
    return identity(root)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="verify installed bytes without network or writes")
    args = parser.parse_args()
    print(json.dumps(identity(ROOT) if args.check else install(ROOT), indent=2))


if __name__ == "__main__":
    main()
