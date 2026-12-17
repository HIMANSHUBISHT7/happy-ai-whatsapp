# Stops the agent (not the bridge). The dashboard port is the listening socket; the lock port is only bound.
$conn = Get-NetTCPConnection -LocalPort 18765 -State Listen -ErrorAction SilentlyContinue
if (-not $conn) { Write-Output "Agent not running."; exit 0 }
Stop-Process -Id ($conn | Select-Object -First 1).OwningProcess -Force
Write-Output "Agent stopped."
