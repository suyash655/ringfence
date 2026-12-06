#!/usr/bin/env sh
# Start the API and frontend:  ./scripts/run.sh   then open http://127.0.0.1:8000
cd "$(dirname "$0")/.."
exec uv run uvicorn ringfence.app:app --app-dir backend --host 127.0.0.1 --port "${RINGFENCE_PORT:-8000}" --reload --reload-dir backend
