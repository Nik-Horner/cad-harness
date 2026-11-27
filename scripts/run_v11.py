"""V11 defaults to the shared native API runner (Anthropic)."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))
from scripts.run_v11_api import main  # noqa: E402

if __name__ == "__main__":
    main(default_provider="anthropic")
