#!/usr/bin/env bash
# Only installs this checkout's isolated backend environment.
set -euo pipefail
COLLUSION_REPO="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
COLLUSION_UV="${UV_BIN:-uv}"
cd "$COLLUSION_REPO/backend"
"$COLLUSION_UV" sync --frozen --group dev --python 3.12
"$COLLUSION_UV" pip install --python "$COLLUSION_REPO/backend/.venv/bin/python" \
  -r "$COLLUSION_REPO/collusion_audit/requirements-extra.txt" \
  -e "$COLLUSION_REPO/vendor/bid_audit_tools"
"$COLLUSION_REPO/backend/.venv/bin/python" "$COLLUSION_REPO/collusion_audit/run_audit.py" --help
