#!/usr/bin/env bash
# One-time setup after cloning cad-ai. Installs Python deps and vendors build123d-mcp.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

if ! command -v uv >/dev/null 2>&1; then
  echo "Install uv first: https://docs.astral.sh/uv/"
  exit 1
fi

uv venv .venv --python 3.12
uv pip install --python .venv/bin/python -e .

TAG="${BUILD123D_MCP_TAG:-v0.3.84}"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

echo "Vendoring build123d-mcp ${TAG} (Apache 2.0, pzfreo/build123d-mcp)..."
git clone --depth 1 --branch "$TAG" https://github.com/pzfreo/build123d-mcp.git "$TMP/b123d-mcp" 2>/dev/null \
  || { git clone https://github.com/pzfreo/build123d-mcp.git "$TMP/b123d-mcp" && git -C "$TMP/b123d-mcp" checkout "$TAG"; }

mkdir -p vendor
rm -rf vendor/build123d_mcp
cp -R "$TMP/b123d-mcp/src/build123d_mcp" vendor/
cp "$TMP/b123d-mcp/LICENSE" vendor/build123d_mcp/LICENSE
cp third_party/build123d-mcp-NOTICE.md vendor/build123d_mcp/NOTICE.md 2>/dev/null || true

echo "Optional: CADGenBench fixtures for local scoring (not required for harness dev):"
echo "  .venv/bin/python -c \"from huggingface_hub import snapshot_download; snapshot_download('HuggingAI4Engineering/cadgenbench-data', repo_type='dataset', local_dir='data/bench/cadgenbench')\""

echo "Done. Activate: source .venv/bin/activate"
echo "Smoke: .venv/bin/python scripts/run_v9_openai.py --fixture 149 --dry-run"
