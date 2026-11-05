# Guyanonymous Movie Manager

A fast catalog, search and organising companion for large [Jellyfin](https://jellyfin.org) movie and TV libraries — built for collections of 40,000+ titles, in the spirit of the classic cataloguers.

Jellyfin keeps doing what it does well (scanning, scraping, playing on TVs). This app adds what it lacks:

- instant search on any combination of fields: cast, crew, year, genre, edition, resolution, 3D, subtitles, language, and your own fields
- proper movie sets and a series → season → episode tree, with missing-episode and set-completeness reports
- an identification workbench that catches wrong matches (wrong year, wrong runtime, duplicates) and fixes them in Jellyfin
- your own fields: location, source disc, condition, notes and more
- a phone-friendly web interface on your home network
- open formats only: SQLite storage; ODS, CSV, JSON and Kodi-style NFO exports

## Status

Early development (phase 0). Working now:

| Piece | What it does |
| --- | --- |
| `gmm/naming.py` | Parses names like `Star Wars 01 - A New Hope (1977) Theatre Release [1080p]` into title, series, year, edition, resolution, IMDb ID, season/episode and tags |
| `python -m gmm.survey` | Read-only survey of your media folders: a CSV of every video file and a summary report |
| `python -m gmm.survey --jellyfin-db <copy of library.db>` | Same survey from a backup copy of Jellyfin's database, no drive access needed; compares each file name with what Jellyfin matched and writes a review list of likely wrong matches, unidentified titles and leftover entries |
| `scripts/Backup-Jellyfin.ps1` | Backs up Jellyfin's database and settings to a dated folder |
| `scripts/Restore-Jellyfin.ps1` | Restores one of those backups (after making a safety backup) |
| `python -m gmm.release` | Copies the last commit into `!releases\V1`, `V2`, … and tags it in git |

## Requirements

- Windows 10 or 11
- Python 3.10 or newer (no extra packages needed so far)
- Jellyfin 10.9 or newer

## Getting started

1. Copy `config.example.json` to `config.json` and fill in your own paths. `config.json` is ignored by git, so your paths and API key never leave your PC.
2. Back up Jellyfin (see [docs/BACKUP.md](docs/BACKUP.md)):
   ```
   powershell -ExecutionPolicy Bypass -File scripts\Backup-Jellyfin.ps1 -DryRun
   powershell -ExecutionPolicy Bypass -File scripts\Backup-Jellyfin.ps1
   ```
3. Survey your folders (reads names only, changes nothing):
   ```
   python -m gmm.survey
   ```
   Or, without touching the drives, from the backup made in step 2:
   ```
   python -m gmm.survey --jellyfin-db "backups\Jellyfin-backup-...\data\library.db"
   ```
   Results go to the `data` folder, which is also ignored by git.
4. Run the tests: `python -m unittest`

## Documentation

- [Architecture](docs/ARCHITECTURE.md)
- [Naming rules](docs/NAMING.md)
- [Backup and restore](docs/BACKUP.md)

## Licence

[PolyForm Noncommercial 1.0.0](LICENSE.md): free to use, change and share for any noncommercial purpose. Commercial use is not permitted.

Not affiliated with or endorsed by Jellyfin. Metadata will come from [TMDB](https://www.themoviedb.org); this product will use the TMDB API but is not endorsed or certified by TMDB.
