# Copies the whole project folder next to itself with a timestamp. Run it before any change.
$ErrorActionPreference = "Stop"
$root = Resolve-Path (Join-Path $PSScriptRoot "..")
$stamp = Get-Date -Format "yyyyMMdd_HHmmss"
Copy-Item -Recurse $root "$root`_backup_$stamp"
Write-Host "Backup created: $root`_backup_$stamp"
