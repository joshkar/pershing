#!/bin/sh
# Install the Pershing adapter + its Loom dependency into adapter/.venv/.
#
# Run once per host where Pershing runs. Idempotent: safe to re-run after
# updating the sibling Loom checkout or bumping adapter/pyproject.toml.
#
# Requirements:
#   - Python 3.12+ on PATH (or set PYTHON=/path/to/python before invoking)
#   - `uv` (https://docs.astral.sh/uv/) for the package manager
#   - a sibling Loom checkout at $LOOM_DIR (default: ../../../loom relative to
#     this script, i.e. the layout our README describes)
#
# The adapter's web calls depend on both this venv AND a real Chromium
# installed by Playwright; that step runs at the end.

set -eu

SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd)
PYTHON=${PYTHON:-python3}
LOOM_DIR=${LOOM_DIR:-$(cd "$SCRIPT_DIR/../../../loom" 2>/dev/null && pwd || true)}

echo "[adapter] using Python: $PYTHON"
echo "[adapter] adapter dir:  $SCRIPT_DIR"
echo "[adapter] Loom dir:     ${LOOM_DIR:-<not found>}"

if [ -z "${LOOM_DIR:-}" ] || [ ! -f "$LOOM_DIR/pyproject.toml" ]; then
    echo "[adapter] ERROR: Loom checkout not found." >&2
    echo "         Clone joshkar/loom as a sibling directory (../../../loom)" >&2
    echo "         or set LOOM_DIR to its path, then re-run." >&2
    exit 2
fi

if ! command -v uv >/dev/null 2>&1; then
    echo "[adapter] ERROR: 'uv' is not on PATH." >&2
    echo "         Install it from https://docs.astral.sh/uv/getting-started/" >&2
    exit 2
fi

cd "$SCRIPT_DIR"

if [ ! -d .venv ]; then
    echo "[adapter] creating .venv"
    uv venv --python "$PYTHON" .venv
fi

# shellcheck disable=SC1091
. .venv/bin/activate

echo "[adapter] installing adapter (editable) + Loom (editable)"
uv pip install -e .
uv pip install -e "$LOOM_DIR"

echo "[adapter] installing Playwright Chromium (one-time, ~500 MB)"
uv run playwright install chromium

echo "[adapter] running unit tests"
uv run pytest -q

echo "[adapter] done. The panel will auto-discover this venv at"
echo "         $SCRIPT_DIR/.venv/bin/python"
