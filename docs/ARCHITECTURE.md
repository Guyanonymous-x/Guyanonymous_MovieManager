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
- **No personal data in the repository.** Paths, server addresses and keys live in `config.json`; catalog data lives in `data/`. Both are git-ignored.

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
