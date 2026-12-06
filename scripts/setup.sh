#!/usr/bin/env sh
# One-command setup (macOS / Linux / Git Bash):  ./scripts/setup.sh
set -e
cd "$(dirname "$0")/.."
command -v uv >/dev/null 2>&1 || { echo "uv not found. Install: python -m pip install uv (or https://docs.astral.sh/uv/)"; exit 1; }
[ -f .env ] || { cp .env.example .env; echo "Created .env from .env.example (all keys optional)"; }
mkdir -p data
uv sync --frozen
uv run pre-commit install
uv run python scripts/healthcheck.py --skip-api
echo
echo "Setup done. Start the app with:  ./scripts/run.sh"
