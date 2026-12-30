<#  Run the test suites. Everything uses SYNTHETIC fixtures, the MOCK provider and no network.
    Usage:  scripts\test.ps1 [-E2E]
      backend  : pytest (unit + integration)           -> tests\
      frontend : vitest (state machine) + type check   -> frontend\src
      -E2E     : Playwright browser tests (needs: scripts\setup.ps1 -WithE2E) #>
param([switch]$E2E)
$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo
$vpy = Join-Path $repo ".venv\Scripts\python.exe"
& $vpy -m pytest -q; if ($LASTEXITCODE) { throw "backend tests failed" }
Push-Location frontend
try {
  npm test; if ($LASTEXITCODE) { throw "frontend unit tests failed" }
  npm run typecheck; if ($LASTEXITCODE) { throw "type check failed" }
  if ($E2E) { npm run e2e; if ($LASTEXITCODE) { throw "end-to-end tests failed" } }
} finally { Pop-Location }
if (Get-Command git -ErrorAction SilentlyContinue) { git diff --check; if ($LASTEXITCODE) { throw "git diff --check reported whitespace errors" } }
Write-Host "All requested suites passed." -ForegroundColor Green
