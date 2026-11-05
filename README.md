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

Phase 1 is working: the catalog, sync and the search screen.

| Piece | What it does |
| --- | --- |
| `Movie Manager.cmd` | Double-click to start. Opens the search screen at `http://localhost:8765`. |
| `Sync with Jellyfin.cmd` | Brings the catalog up to date (only what changed). The screen also has a Sync button. |
| `gmm/sync.py` | Copies Jellyfin's library into the local catalog: titles, cast and crew, genres, studios, keywords, countries, audio and subtitle languages, picture details |
| `gmm/server.py`, `gmm/web/` | The search screen, for browsers on the main PC and the home network (phones too) |
| `gmm/naming.py` | Parses names like `Star Wars 01 - A New Hope (1977) Theatre Release [1080p]` |
| `python -m gmm.survey` | Read-only survey of folder and file names |
| `scripts/Backup-Jellyfin.ps1`, `Restore-Jellyfin.ps1` | Back up and restore Jellyfin's database and settings |
| `python -m gmm.release` | Copies the last commit into `!releases\V1`, `V2`, … |

### The search screen

- Type anything: title, original title, cast or crew name, keyword, studio, or part of a file name.
- Combine filters: years and decades, people (any role, actor, director, writer), genres (include or exclude), resolution, 3D, HDR, special editions, audio and subtitle language, not English, country, keyword, drive, watched.
- **Needs a look** lists likely wrong matches (year or IMDb ID in the file name differs from Jellyfin's match), unidentified titles, very short files and wrong resolution labels.
- Click a title for details: cast and crew (click a name to see everything with them), collection, other copies, full file information.
- Right-click (or the ⋯ button) for **Open folder in Explorer**, **Play in default player**, copy paths, IMDb and web search. Open and Play work in a browser on the main PC; other devices can copy the path.
- **Switched-off drives:** titles stay in the catalog, marked "drive off", and are never removed.

### Phones and other PCs

The app listens on your home network. On a phone, open `http://<main PC's address>:8765` (shown when the app starts) and use the browser's *Add to Home screen*. The first time, Windows may ask whether Python may use the network: allow it on private networks.

## Requirements

- Windows 10 or 11
- Python 3.10 or newer (no extra packages)
- Jellyfin 10.9 or newer, and an API key (Dashboard → API Keys)

## Getting started

1. Copy `config.example.json` to `config.json` and fill in your own paths and Jellyfin API key. `config.json` is ignored by git, so your paths and key never leave your PC.
2. Back up Jellyfin (see [docs/BACKUP.md](docs/BACKUP.md)).
3. Double-click `Movie Manager.cmd`. The first run reads your whole library from Jellyfin.
4. Run the tests: `python -m unittest`

## Documentation

- [Architecture](docs/ARCHITECTURE.md)
- [Naming rules](docs/NAMING.md)
- [Backup and restore](docs/BACKUP.md)

## Licence

[PolyForm Noncommercial 1.0.0](LICENSE.md): free to use, change and share for any noncommercial purpose. Commercial use is not permitted.

Not affiliated with or endorsed by Jellyfin. Metadata will come from [TMDB](https://www.themoviedb.org); this product will use the TMDB API but is not endorsed or certified by TMDB.
