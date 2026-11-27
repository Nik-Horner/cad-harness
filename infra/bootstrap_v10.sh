#!/usr/bin/env bash
# Separate v10 runtime. Leaves the legacy .venv/ and vendor/ untouched.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

TAG="${BUILD123D_MCP_TAG:-v0.3.90}"
if [[ "$TAG" != "v0.3.90" ]]; then
  echo "BUILD123D_MCP_TAG must be v0.3.90 to match build123d-mcp==0.3.90 in infra/requirements_v10.txt." >&2
  exit 2
fi

if ! command -v uv >/dev/null 2>&1; then
  echo "Install uv first: https://docs.astral.sh/uv/"
  exit 1
fi

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

# uv pip does not inherit the upstream project's uv resolver constraints.
cat > "$TMP/constraints.txt" <<'EOF'
cadquery-ocp-novtk!=7.9.3.1.1
EOF
uv venv .venv_v10 --python 3.12
uv pip install --python .venv_v10/bin/python --constraint "$TMP/constraints.txt" --no-deps -e .
uv pip install --python .venv_v10/bin/python --constraint "$TMP/constraints.txt" -r infra/requirements_v10.txt

echo "Vendoring build123d-mcp ${TAG} (Apache 2.0, pzfreo/build123d-mcp)..."
git clone --depth 1 --branch "$TAG" https://github.com/pzfreo/build123d-mcp.git "$TMP/b123d-mcp" 2>/dev/null \
  || { git clone https://github.com/pzfreo/build123d-mcp.git "$TMP/b123d-mcp" && git -C "$TMP/b123d-mcp" checkout "$TAG"; }

mkdir -p vendor_v10
rm -rf vendor_v10/build123d_mcp
cp -R "$TMP/b123d-mcp/src/build123d_mcp" vendor_v10/
cp "$TMP/b123d-mcp/LICENSE" vendor_v10/build123d_mcp/LICENSE
.venv_v10/bin/python scripts/patch_mcp_v10.py vendor_v10/build123d_mcp
cp third_party/build123d-mcp-v10-NOTICE.md vendor_v10/build123d_mcp/NOTICE.md
.venv_v10/bin/python scripts/install_validity_v10.py

echo "Optional: pinned CADGenBench inputs (not required for harness dev):"
echo "  .venv_v10/bin/python scripts/install_inputs_v10.py"
echo "  .venv_v10/bin/python scripts/install_inputs_v10.py --check"

echo "Done. Activate: source .venv_v10/bin/activate"
echo "Smoke: .venv_v10/bin/python scripts/run_v10_openai.py --fixture 149 --dry-run"
