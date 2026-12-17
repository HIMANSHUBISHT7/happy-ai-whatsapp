# Backup, Restore and Recovery

All commands run from the repository folder in PowerShell. Backups go to `%LOCALAPPDATA%\HappyAI\backups\`, which is outside OneDrive. They contain private messages and the WhatsApp login, so never copy them to a cloud folder.

## Back up (safe while everything is running)
```
.\scripts\happyai-backup.ps1                  # label "manual"
.\scripts\happyai-backup.ps1 -Label before-x  # letters, digits, - and _
```
Each backup folder holds `agent_state.db`, `messages.db`, `whatsapp.db` and `manifest.json` (sizes, sha256, integrity result, row counts). The script verifies the copy after writing it. To re-check one later:
```
cd whatsapp-mcp-server; uv run python -m happyai verify <backup folder>
```

## Restore
1. Stop the agent and the bridge (the restore refuses while ports 8080, 18765 or 18766 are in use):
   `.\scripts\stop-whatsapp-agent.ps1`, then stop the process listening on 8080.
2. List backups: `.\scripts\happyai-restore.ps1`
3. Restore: `.\scripts\happyai-restore.ps1 -Backup <folder> -Yes`
   - Restores `agent_state.db` and `messages.db`.
   - Add `-IncludeSession` only if the WhatsApp login itself is damaged. An old login can stop working, so you may have to scan the QR code again.
   - A safety backup of the current files is taken first. If anything fails, the old files are put back automatically.
4. Start again: `.\scripts\happybot-start.ps1`

## Migrations
```
cd whatsapp-mcp-server
uv run python -m happyai status            # versions and journal modes
uv run python -m happyai migrate --dry-run # rehearse on a copy, change nothing
uv run python -m happyai migrate           # needs the agent stopped; takes its own backup first
```
Each migration runs in one transaction, so a crash leaves the database at the old version, never half-done. The agent refuses to start if a migration is pending, if the database is newer than the program, or if an applied migration was edited.

## After an unexpected Windows shutdown or crash
1. Run `.\scripts\happybot-start.ps1`. SQLite recovers its WAL files automatically on open.
2. If the agent does not start, read `logs\agent.log`. A pending-migration message means: run `migrate` as above.
3. To check a database: `cd whatsapp-mcp-server; uv run python -m happyai backup --label check`. The backup runs an integrity check and fails loudly on corruption.
4. If a database is corrupt, restore the newest good backup as above.
5. Nothing can send messages after a restart: the agent has no send secret, and Shadow Mode is stored in the database.

## Rollback of the Phase 1 bridge build
If the new bridge misbehaves, stop it and run `whatsapp-bridge\whatsapp-bridge.prev.exe` from the `whatsapp-bridge` folder. That is the previous build. It does **not** require the send secret, so any local program could send again: use it only until the problem is fixed.
