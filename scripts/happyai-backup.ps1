# Back up the three databases to %LOCALAPPDATA%\HappyAI\backups (outside OneDrive) and verify the copy.
# Safe while the bridge and agent are running (SQLite online backup).
#   .\scripts\happyai-backup.ps1                  label "manual"
#   .\scripts\happyai-backup.ps1 -Label before-x  letters, digits, - and _ only
# The backup holds private messages and the WhatsApp login: never copy it to a cloud folder.
param([string]$Label = "manual")
$ErrorActionPreference = "Stop"
Push-Location (Join-Path (Split-Path -Parent $PSScriptRoot) "whatsapp-mcp-server")
try {
    $dir = & uv run python -X utf8 -m happyai backup --label $Label | Select-Object -Last 1
    if ($LASTEXITCODE -ne 0) { throw "backup failed" }
    & uv run python -X utf8 -m happyai verify $dir
    if ($LASTEXITCODE -ne 0) { throw "backup was written but failed verification: $dir" }
    Write-Output "Backup OK: $dir"
} finally { Pop-Location }
