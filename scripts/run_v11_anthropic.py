"""Compatibility entry point for the shared v11 anthropic API runner."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from scripts.run_v11_api import StdioMCP, main  # noqa: E402
from cadai.v11.providers import mcp_tools_to_anthropic, mcp_result_to_output  # noqa: E402,F401

if __name__ == "__main__":
    main(default_provider="anthropic")
