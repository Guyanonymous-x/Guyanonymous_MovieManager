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

- Python 3.10+, standard library only, so it runs on any Windows PC without installing packages.
- Catalog: `data/catalog.db` (SQLite with FTS5 full-text search). Tables: `titles` (one per Jellyfin item, with parsed-name fields, file details, status and review notes), `people` + `credits`, `terms` + `title_terms` (genre, studio, keyword, country), `custom_values` (the user's own fields, never touched by sync).
- Sets and shows: `gmm/library.py` rebuilds `sets` + `set_members` (TMDB collections and the user's "(Collection)" folders) and `shows` (episodes grouped by show folder and parsed name) after every sync. TMDB parts fetched by `gmm/tmdb.py` survive rebuilds and are refreshed after 180 days, as TMDB's terms ask.
- Identify: `gmm/identify.py` finds candidates (TMDB search and details, or Jellyfin's `/Items/RemoteSearch/Movie`), scores them on year, runtime and title, and applies the chosen one through Jellyfin's `/Items/RemoteSearch/Apply/{id}`. The item is then re-read from Jellyfin and only that title is re-processed in the catalog. Frames come from `gmm/frames.py` (ffmpeg, cached in `data/frames`).
- Rename: `gmm/rename.py` plans and performs renames (with rollback and the in-folder history file), then posts `/Library/Media/Updated` to Jellyfin and queues the new path in `data/pending-renames.json`; a background worker (and every sync) finds the new Jellyfin item, re-applies the match and moves the catalog row and custom fields to it.
- Duplicates: `gmm/dupes.py` groups copies (union of shared IMDb/TMDB IDs and name+year for unidentified files; split-film parts collapse to one copy), compares them, and sets copies aside by moving them to `!Removed by Movie Manager` on the same drive. Set-aside titles get status `removed`; syncs never change that.
- Sync: `gmm/sync.py` reads Jellyfin's REST API (`gmm/sources/jellyfin_api.py`) or a backup copy of its database (`gmm/sources/jellyfin_dbcopy.py`). After the first full read, only items saved since the last sync are fetched; `--full` re-reads everything and is the only run that can mark titles as gone from Jellyfin.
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
