# Backup and restore

Back up Jellyfin before turning on any feature that writes to it.

## Setup

In `config.json` set:

- `jellyfin.data_dir` — Jellyfin's data folder (the one shown as "Program data path" at the top of Jellyfin's log)
- `jellyfin.url` and `jellyfin.api_key` — lets the script stop Jellyfin cleanly (Dashboard → API Keys → +)
- `jellyfin.start_command` — the program you normally start Jellyfin with, so it can be restarted
- `backup.destination` — a folder on a different drive from Jellyfin if possible
- `backup.keep_last` — how many backups to keep (default 10)
- `backup.include_metadata_images` — also copy Jellyfin's image folder (can be many GB; images can be re-downloaded)

## Back up

```
powershell -ExecutionPolicy Bypass -File scripts\Backup-Jellyfin.ps1 -DryRun
powershell -ExecutionPolicy Bypass -File scripts\Backup-Jellyfin.ps1
```

`-DryRun` lists what would be copied and changes nothing. The real run stops Jellyfin, copies `config`, `data`, `plugins` and `root`, checks each database copy, restarts Jellyfin and removes backups beyond `keep_last`.

## Restore

```
powershell -ExecutionPolicy Bypass -File scripts\Restore-Jellyfin.ps1 -DryRun
powershell -ExecutionPolicy Bypass -File scripts\Restore-Jellyfin.ps1
```

You pick a backup from a list and type `RESTORE` to confirm. The script first makes a `pre-restore` backup of the current state, so a restore can itself be undone.

Practise a restore once while nothing is at stake, so it's familiar when it matters.
