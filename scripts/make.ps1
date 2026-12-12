param(
    [Parameter(Position = 0)]
    [ValidateSet("dev", "test", "lint", "api", "web", "spikes")]
    [string]$Task = "test"
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$ApiDir = Join-Path $RepoRoot "apps\api"
$WebDir = Join-Path $RepoRoot "apps\web"
$VenvPy = Join-Path $ApiDir ".venv\Scripts\python.exe"

if (-not (Test-Path $VenvPy)) {
    throw "Missing virtualenv at $VenvPy. Create it with python -m venv apps/api/.venv and install requirements."
}

switch ($Task) {
    "api" {
        Push-Location $ApiDir
        try { & $VenvPy -m uvicorn app.main:app --reload --port 8000 } finally { Pop-Location }
    }
    "web" {
        Push-Location $WebDir
        try { npm run dev } finally { Pop-Location }
    }
    "dev" {
        Write-Host "Run in two terminals:"
        Write-Host "  .\scripts\make.ps1 api"
        Write-Host "  .\scripts\make.ps1 web"
    }
    "lint" {
        Push-Location $ApiDir
        try {
            & $VenvPy -m ruff check app tests scripts
            if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
            & $VenvPy -m mypy app
            if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        } finally { Pop-Location }

        Push-Location $WebDir
        try {
            npm run lint
            if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
            npx tsc --noEmit
            if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        } finally { Pop-Location }
    }
    "test" {
        Push-Location $ApiDir
        try {
            & $VenvPy -m pytest -q
            if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        } finally { Pop-Location }

        Push-Location $WebDir
        try {
            npm test
            if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        } finally { Pop-Location }
    }
    "spikes" {
        Push-Location $ApiDir
        try { & $VenvPy scripts/run_spikes.py } finally { Pop-Location }
    }
}
