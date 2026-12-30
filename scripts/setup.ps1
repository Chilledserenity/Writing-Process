<#  ISRE setup (Windows PowerShell 5.1+ / PowerShell 7). No administrator rights needed.
    Requires on PATH: Python 3.12 (or 3.11+), Node.js 22 LTS (for the one-off UI build).
    Usage:  powershell -ExecutionPolicy Bypass -File scripts\setup.ps1 [-WithAsr] [-WithE2E]
    STATUS: written for Windows but NOT executed on Windows by the build agent (see docs/PROGRESS.md). #>
param([switch]$WithAsr, [switch]$WithE2E)
$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo

function Need($cmd, $hint) { if (-not (Get-Command $cmd -ErrorAction SilentlyContinue)) { throw "$cmd not found on PATH. $hint" } }
$py = if (Get-Command py -ErrorAction SilentlyContinue) { @("py", "-3") } else { Need python "Install Python 3.12 from python.org."; @("python") }
Need node "Install Node.js 22 LTS from nodejs.org."
Need npm  "npm ships with Node.js."

if (-not (Test-Path ".venv")) { & $py[0] $py[1..9] -m venv .venv; if ($LASTEXITCODE) { throw "venv creation failed" } }
$vpy = Join-Path $repo ".venv\Scripts\python.exe"
& $vpy -m pip install --upgrade pip | Out-Null
& $vpy -m pip install -r requirements.txt; if ($LASTEXITCODE) { throw "pip install failed" }
if ($WithAsr) { & $vpy -m pip install -r requirements-asr.txt; if ($LASTEXITCODE) { throw "ASR install failed" } }

Push-Location frontend
try {
  npm ci; if ($LASTEXITCODE) { throw "npm ci failed" }
  npm run build; if ($LASTEXITCODE) { throw "UI build failed" }
  if ($WithE2E) { npx playwright install chromium; if ($LASTEXITCODE) { throw "browser install failed" } }
} finally { Pop-Location }

& $vpy -m backend.app.cli check; if ($LASTEXITCODE) { throw "database check failed" }
Write-Host "`nSetup complete. Start with:  scripts\run.ps1" -ForegroundColor Green
