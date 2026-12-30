<#  Back up application data (both databases, retained note audio, and a manifest of the original
    files with their hashes). Originals themselves are NOT copied. Safe while the app is running.
    Usage:  scripts\backup.ps1 [-Dest E:\ISRE-backups] [-DataRoot D:\ISRE-data]
    Restore into a NEW empty folder:
            .venv\Scripts\python.exe -m backend.app.cli restore --from <backup folder> --data-root <new folder> #>
param([string]$Dest, [string]$DataRoot)
$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo
$vpy = Join-Path $repo ".venv\Scripts\python.exe"
$a = @("-m", "backend.app.cli", "backup")
if ($Dest) { $a += @("--dest", $Dest) }
if ($DataRoot) { $a += @("--data-root", $DataRoot) }
& $vpy @a; if ($LASTEXITCODE) { throw "backup failed" }
