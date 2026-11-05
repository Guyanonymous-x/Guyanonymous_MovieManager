# Architecture

```
 media drives ──► Jellyfin server ◄──API──► Catalog service (this app, main PC)
                  (scan, scrape,              ├─ sync engine (incremental)
                   TV front end)              ├─ local catalog: SQLite + FTS5
                                              ├─ custom fields
                                              ├─ identify workbench ◄──► TMDB / OMDb
                                              └─ web interface ──► PC browsers, Android, later iPhone
```

## Principles

- **Jellyfin stays the source of truth for media.** The app reads it through the official REST API and writes changes back through the same API. It never edits Jellyfin's database files directly.
- **Search never waits on Jellyfin.** Everything is mirrored into a local SQLite database with full-text search, so queries over 40,000+ titles return instantly.
- **Read-only until trusted.** Every write feature can be switched off; rename and identify operations are previewed and logged so they can be undone.
- **Open formats.** SQLite for storage; ODS (not .xlsx), CSV, JSON and Kodi-style NFO for export.
- **A switched-off drive is never a deleted movie.** Drives can be powered down for long periods. When a file can't be reached, the catalog marks the title *offline* (with the drive and when it was last seen) and keeps all its data, custom fields and history. Nothing is removed automatically; removal only ever happens when the user confirms it, and only for titles whose drive is online but whose file is gone.
- **The app runs on the main PC.** It talks to Jellyfin over the local network (`http://localhost:8096` on the same PC).
- **No personal data in the repository.** Paths, server addresses and keys live in `config.json`; catalog data lives in `data/`. Both are git-ignored.

## Requirements noted so far

- **Context menu on any title** (right-click, or long-press on a phone):
  - *Open folder in Explorer* — opens the movie's folder with the file selected (`explorer /select,"<file>"`), run by the app's server on the main PC. Shown only when the browser is on the main PC itself; other devices get *Copy folder path* instead.
  - *Play in default player* — same rule.
  - Greyed out with "drive offline" when the title's drive is switched off.
- Offline drives never cause titles to be removed (see Principles).

## Technology

- Python 3.10+, standard library first, so it runs on any Windows PC without setup.
- A small local web server on the main PC; the interface is a web page usable from any browser on the home network, including phones (it can be added to the home screen).
- Media details from Jellyfin; technical details (runtime, tracks) from ffprobe/MediaInfo where needed.

## Plan

| Phase | Deliverable |
| --- | --- |
| 0 | Backup scripts, name parser, read-only folder survey |
| 1 | Jellyfin sync into the local catalog; search and browse in the web interface |
| 1b | Phone-friendly layout (Android first) |
| 2 | Movie sets and the TV tree; gap and duplicate reports |
| 3 | Identify workbench: mismatch checks, review queue, fixes written to Jellyfin |
| 4 | Custom fields, preview player, open in default player, bulk edits, adding new titles |
| 5 | Exports (ODS, CSV, JSON, NFO), printable lists, physical-disc tracking |
