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

Phases 1 and 2 are working: the catalog, sync, the search screen, movie sets and TV shows.

| Piece | What it does |
| --- | --- |
| `Movie Manager.cmd` | Double-click to start. Opens the search screen at `http://localhost:8765`. |
| `Sync with Jellyfin.cmd` | Brings the catalog up to date (only what changed). The screen also has a Sync button. |
| `Cache posters.cmd` | Saves a copy of every poster while drives are on, so posters still show when they're off |
| `Update sets from TMDB.cmd` | Optional: with a TMDB API key, learns every film in each TMDB collection ("3 of 5") |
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

### Sets

- **TMDB collections** come from Jellyfin (each film's collection id), in release order. With a free TMDB API key in `config.json`, each set shows "3 of 5" and lists the films you don't have; without one it shows how many you own.
- **Your own folders** named `Something (Collection)` become sets in your folder order (your watch order). Leading `!`, `!!.` and `#` are ignored in the name.
- Filter by kind, show only incomplete sets, sort by size, name or most missing.

### TV

Your episodes sit in a Movies library, so Jellyfin treats each one as a film. The app rebuilds the shows from folders (`Show\Season 2\...`) and file names (`S02E05`, `Season 2 Episode 5`, `2x05`, `Ep. 5`):

- every season as a grid of episode numbers: owned, **missing** (a gap inside a season you have), **duplicate** copies and those on drives that are off;
- click an episode to see its file; lists of shows with missing or duplicate episodes.

Episodes after the last one you own, and whole seasons you don't have, can't be counted without a TV database; that may come later.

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
