# Start the API and frontend (Windows PowerShell):  .\scripts\run.ps1   then open http://127.0.0.1:8000
Set-Location (Split-Path -Parent $PSScriptRoot)
$port = if ($env:RINGFENCE_PORT) { $env:RINGFENCE_PORT } else { "8000" }
uv run uvicorn ringfence.app:app --app-dir backend --host 127.0.0.1 --port $port --reload --reload-dir backend
