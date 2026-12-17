# Stops Happy Bot replying (same as the dashboard "Stop service" button). The agent keeps running.
$root = Split-Path -Parent $PSScriptRoot
$tok = (Get-Content "$root\whatsapp-bridge\store\agent_token.txt").Trim()
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:18765/api/service -Headers @{"X-Agent-Token"=$tok} -ContentType "application/json" -Body '{"on":false}'
Write-Output "Happy Bot is STOPPED: no automatic replies."
