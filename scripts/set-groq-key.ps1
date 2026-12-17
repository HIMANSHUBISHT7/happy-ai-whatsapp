# Adds a FREE Groq cloud model in front of the local one (faster, better Hinglish). Run:  .\scripts\set-groq-key.ps1
# 1. Create a free key at https://console.groq.com/keys   2. Run this script and paste it (the input is hidden).
# The key is stored only in whatsapp-mcp-server\config.toml, which is git-ignored.
# Message text (with phone numbers/emails masked) is sent to Groq; remove the three cloud_ lines to go fully local again.
$root = Split-Path -Parent $PSScriptRoot
$cfg = "$root\whatsapp-mcp-server\config.toml"
$sec = Read-Host "Paste your Groq API key (starts with gsk_)" -AsSecureString
$key = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec)).Trim()
if ($key -notmatch '^gsk_[A-Za-z0-9]{20,}$') { Write-Error "That does not look like a Groq key."; exit 1 }
$lines = Get-Content $cfg | Where-Object { $_ -notmatch '^\s*cloud_(base_url|model|api_key)\s*=' }
$lines += 'cloud_base_url = "https://api.groq.com/openai/v1"'
$lines += 'cloud_model = "llama-3.3-70b-versatile"'
$lines += "cloud_api_key = `"$key`""
Set-Content $cfg $lines -Encoding utf8
Write-Output "Saved. Restarting the agent..."
& "$PSScriptRoot\stop-whatsapp-agent.ps1"
Start-Sleep 2
& "$PSScriptRoot\happybot-start.ps1" -Live -NoBrowser
