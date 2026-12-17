# Starts the agent worker + dashboard. Does NOT start the bridge or any second WhatsApp session.
$root = Split-Path -Parent $PSScriptRoot
$bridge = Get-NetTCPConnection -LocalPort 8080 -State Listen -ErrorAction SilentlyContinue
if (-not $bridge) {
    Write-Warning "Bridge is not listening on 8080. Start it first (cd whatsapp-bridge; go run main.go). Agent can draft but not send."
}
Set-Location "$root\whatsapp-mcp-server"
uv run python run_agent.py
