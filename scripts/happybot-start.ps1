# One command to bring everything up: WhatsApp bridge + Happy AI agent + dashboard (Shadow Mode: nothing is ever sent).
# Both programs run in the background (no window to keep open) and keep running after this terminal closes.
#   .\scripts\happybot-start.ps1             start everything and open the dashboard
#   .\scripts\happybot-start.ps1 -NoBrowser  same, without opening the browser
param([switch]$Live, [switch]$NoBrowser)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$bridgeDir = "$root\whatsapp-bridge"
$agentDir = "$root\whatsapp-mcp-server"
$logs = "$root\logs"
New-Item -ItemType Directory -Force $logs | Out-Null

function Start-Detached($cmdline) {
    # Win32_Process.Create starts the process outside this terminal's job, so closing the terminal does not kill it.
    $r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{ CommandLine = $cmdline }
    if ($r.ReturnValue -ne 0) { throw "could not start: $cmdline (code $($r.ReturnValue))" }
}
function Wait-Url($url, $seconds) {
    $end = (Get-Date).AddSeconds($seconds)
    while ((Get-Date) -lt $end) {
        try { return (Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 $url).Content } catch { Start-Sleep -Milliseconds 700 }
    }
    return $null
}

# 1. Bridge ------------------------------------------------------------------------------------------------
if (Wait-Url "http://127.0.0.1:8080/api/health" 1) {
    Write-Output "Bridge already running."
} else {
    $env:PATH += ";C:\msys64\ucrt64\bin"
    $exe = "$bridgeDir\whatsapp-bridge.exe"
    $newest = Get-ChildItem $bridgeDir -File | Where-Object { $_.Extension -eq ".go" -or $_.Name -in "go.mod", "go.sum" } |
        Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if (-not (Test-Path $exe) -or $newest.LastWriteTime -gt (Get-Item $exe).LastWriteTime) {
        Write-Output "Building bridge (first time or after an update)..."
        if (Test-Path $exe) { Copy-Item $exe "$bridgeDir\whatsapp-bridge.prev.exe" -Force }  # rollback: run this one if the new build misbehaves
        Push-Location $bridgeDir; $env:CGO_ENABLED = "1"; go build -o whatsapp-bridge.exe .; $code = $LASTEXITCODE; Pop-Location
        if ($code -ne 0) { throw "bridge build failed" }
    }
    Start-Detached "cmd.exe /c cd /d `"$bridgeDir`" && set PATH=%PATH%;C:\msys64\ucrt64\bin && whatsapp-bridge.exe > `"$logs\bridge.log`" 2>&1"
    Write-Output "Starting bridge..."
    if (-not (Wait-Url "http://127.0.0.1:8080/api/health" 40)) { throw "Bridge did not come up. See $logs\bridge.log (you may need to scan a QR code: run whatsapp-bridge.exe in a terminal once)." }
}

# 2. Agent + dashboard -------------------------------------------------------------------------------------------
$port = 18765
$uv = (Get-Command uv).Source
if (-not (Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue)) {
    if (Test-Path "$bridgeDir\store\agent_state.db") {  # an existing database must be migrated (with a backup) first
        Push-Location $agentDir; $out = & $uv run python -X utf8 -m happyai status | Out-String; $code = $LASTEXITCODE; Pop-Location
        if ($code -ne 0) { throw "Cannot read the agent database: $out" }
        if (@(($out | ConvertFrom-Json).agent_state.pending).Count -gt 0) {
            throw "The agent database needs migration first. Run:  cd whatsapp-mcp-server; uv run python -m happyai migrate"
        }
    }
    Start-Detached "cmd.exe /c cd /d `"$agentDir`" && `"$uv`" run python -X utf8 run_agent.py > `"$logs\agent.log`" 2>&1"
    Write-Output "Starting agent (loading the AI model takes up to a minute the first time)..."
    $end = (Get-Date).AddSeconds(90)
    while (-not (Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue) -and (Get-Date) -lt $end) { Start-Sleep 1 }
    if (-not (Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue)) { throw "Agent did not start. See $logs\agent.log" }
} else { Write-Output "Agent already running." }

if ($Live) { Write-Output "Shadow Mode: -Live is not available in this release; nothing will be sent." }
$tok = (Get-Content "$bridgeDir\store\agent_token.txt").Trim()
$st = Invoke-RestMethod -Uri "http://127.0.0.1:$port/api/status" -Headers @{ "X-Agent-Token" = $tok }
Write-Output ("Bridge: {0} | Mode: {1} | Service: {2} | Model: {3}" -f $st.bridge, $st.mode, $st.service, $st.model)
Write-Output "Dashboard: http://127.0.0.1:$port/"
if (-not $NoBrowser) { Start-Process "http://127.0.0.1:$port/" }
