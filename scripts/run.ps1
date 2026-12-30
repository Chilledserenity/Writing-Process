<#  Start ISRE on http://127.0.0.1:8765 (loopback only) and open the browser.
    Usage:  scripts\run.ps1 [-Port 8765] [-DataRoot D:\ISRE-data] [-Demo] [-NoBrowser]
    -Demo uses the offline mock interlocutor and mock dictation so the bundled synthetic sample
    can be explored without any model, key or network. Settings come from .env if present. #>
param([int]$Port = 8765, [string]$DataRoot, [switch]$Demo, [switch]$NoBrowser)
$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo
$vpy = Join-Path $repo ".venv\Scripts\python.exe"
if (-not (Test-Path $vpy)) { throw "Run scripts\setup.ps1 first." }
if (-not (Test-Path "frontend\dist\index.html")) { throw "UI not built. Run scripts\setup.ps1 first." }
if ($Demo) { $env:ISRE_PROVIDER = "mock"; $env:ISRE_TRANSCRIBER = "mock" }
$a = @("-m", "backend.app.cli", "serve", "--port", "$Port")
if ($DataRoot) { $a += @("--data-root", $DataRoot) }
if (-not $NoBrowser) { Start-Job { param($p) Start-Sleep 2; Start-Process "http://127.0.0.1:$p/" } -ArgumentList $Port | Out-Null }
& $vpy @a
