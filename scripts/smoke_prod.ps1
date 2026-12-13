$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$VenvPy = Join-Path $RepoRoot "apps\api\.venv\Scripts\python.exe"
$Py = if (Test-Path $VenvPy) { $VenvPy } else { "python" }

& $Py (Join-Path $PSScriptRoot "smoke_prod.py") @args
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
