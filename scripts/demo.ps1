# One command for demo day (Windows PowerShell), runnable from ANY folder:
#   & "<path to repo>\scripts\demo.ps1"            reset to the staged demo state, then serve on :8000
#   & "<path to repo>\scripts\demo.ps1" -NoReset   serve the current database as it is
# Stop it with Ctrl-C. Data is synthetic; see docs/DEMO.md for the script.
param([switch]$NoReset, [int]$Port = 8000)
$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)   # always run from the repo root

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Host "uv not found. Install it with:  python -m pip install uv"; exit 1
}
# Deep folders break Windows' 260-character path limit inside .venv, so default to a short path.
if (-not $env:UV_PROJECT_ENVIRONMENT) { $env:UV_PROJECT_ENVIRONMENT = Join-Path $env:LOCALAPPDATA "ringfence\venv" }
Write-Host "Python environment: $env:UV_PROJECT_ENVIRONMENT"
if (-not (Test-Path .env)) { Copy-Item .env.example .env; Write-Host "Created .env from .env.example (all keys optional)" }

uv sync --frozen --no-dev --quiet
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
if (-not $NoReset) {
    uv run --no-sync python scripts/demo_reset.py --stage
    if ($LASTEXITCODE -ne 0) { Write-Host "Reset failed: is another RingFence server still running? Stop it and retry."; exit $LASTEXITCODE }
}
$env:RINGFENCE_HOST = "127.0.0.1"
$env:PORT = "$Port"
Write-Host "`nOpen http://127.0.0.1:$Port/console.html  (password: ringfence-demo unless RINGFENCE_DEMO_PASSWORD is set)`n"
uv run --no-sync python scripts/start.py
