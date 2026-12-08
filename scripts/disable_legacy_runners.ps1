# The OLD scripts main.py and force_trade.py can still place demo orders without the new safety checks.
# This moves them into legacy_disabled\ so nothing can trade by accident. Nothing is deleted.
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")
New-Item -ItemType Directory -Force "legacy_disabled" | Out-Null
foreach ($f in "main.py", "force_trade.py") {
    if (Test-Path $f) { Move-Item $f "legacy_disabled\" -Force; Write-Host "Moved $f to legacy_disabled\" }
}
"These old scripts could place demo orders. They were moved here so that nothing can trade by accident. Move them back only if you decide to." | Set-Content "legacy_disabled\README.txt"
