# Uninstall LinguaLive

LinguaLive is installed per user from source. There is no MSI installer and no system-wide service.

## Default uninstall preserving data

1. Close LinguaLive from the tray icon.
2. Remove the `LinguaLive` shortcuts from the Desktop and Start Menu if present.
3. Delete the source checkout directory.

This leaves `%LOCALAPPDATA%\LinguaLive` and Windows Credential Manager entries intact so a reinstall can recover sessions and quota state.

## Complete local data removal

After closing the application, optionally delete:

- `%LOCALAPPDATA%\LinguaLive` — configuration, SQLite database, sessions, exports, logs, models, quota ledger, and diagnostics;
- Windows Credential Manager entries whose service names start with `LinguaLive` — Azure keys.

Deleting these items is irreversible. Transcripts and translations are not recoverable afterward. The quota ledger is intentionally preserved during normal reinstall and is removed only by explicit deletion of the data directory.
