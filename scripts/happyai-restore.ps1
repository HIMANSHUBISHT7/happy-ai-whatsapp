# Restore databases from a verified backup. Stop the bridge and the agent first (the restore refuses otherwise).
#   .\scripts\happyai-restore.ps1                          list backups
#   .\scripts\happyai-restore.ps1 -Backup <folder> -Yes    restore agent_state.db and messages.db
#   add -IncludeSession to also restore whatsapp.db (the WhatsApp login). An old login can stop working:
#   you may have to scan the QR code again, so only do this if the login itself is damaged.
# A safety backup of the current files is always taken first, and a failed restore is rolled back automatically.
param([string]$Backup, [switch]$IncludeSession, [switch]$Yes)
$ErrorActionPreference = "Stop"
if (-not $Backup) {
    $backups = Join-Path $env:LOCALAPPDATA "HappyAI\backups"
    Write-Output "Backups in $backups (newest last):"
    Get-ChildItem $backups -Directory -ErrorAction SilentlyContinue | Sort-Object Name | ForEach-Object { "  " + $_.FullName }
    Write-Output "Restore one with:  .\scripts\happyai-restore.ps1 -Backup <folder> -Yes"
    exit 0
}
if (-not $Yes) { Write-Output "Add -Yes to confirm: the current databases will be replaced (after a safety backup)."; exit 2 }
$only = "agent_state.db,messages.db"
if ($IncludeSession) { $only += ",whatsapp.db" }
Push-Location (Join-Path (Split-Path -Parent $PSScriptRoot) "whatsapp-mcp-server")
try {
    & uv run python -X utf8 -m happyai restore $Backup --only $only --yes
    if ($LASTEXITCODE -ne 0) { throw "restore failed (nothing was changed, or it was rolled back)" }
    Write-Output "Restored. Start everything again with .\scripts\happybot-start.ps1"
} finally { Pop-Location }
