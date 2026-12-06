# One-command setup (Windows PowerShell):  .\scripts\setup.ps1
$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Host "uv not found. Install it with:  python -m pip install uv   (or see https://docs.astral.sh/uv/)"
    exit 1
}
if (-not (Test-Path .env)) { Copy-Item .env.example .env; Write-Host "Created .env from .env.example (all keys optional)" }
New-Item -ItemType Directory -Force data | Out-Null

uv sync --frozen
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
uv run pre-commit install
uv run python scripts/healthcheck.py --skip-api
Write-Host "`nSetup done. Start the app with:  .\scripts\run.ps1"
