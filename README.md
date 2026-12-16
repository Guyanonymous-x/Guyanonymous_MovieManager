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

Phases 1–3 are working: the catalog, sync, the search screen, movie sets, TV shows and the identify workbench.

| Piece | What it does |
| --- | --- |
| `Movie Manager.cmd` | Double-click to start. Opens the search screen at `http://localhost:8765`. |
| `Stop Movie Manager.cmd` | Stops every running copy (use it before starting a new version) |
| `Sync with Jellyfin.cmd` | Brings the catalog up to date (only what changed). The screen also has a Sync button (green dot, top right) that shows each step, how many items are done, time elapsed and time left, with a **Stop** button; a thin bar along the top shows a sync is running. Stopping keeps everything read so far, and the next sync carries on from there. |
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

### Fixing wrong matches (identify workbench)

Open any title and press **Fix match** (or right-click → *Fix match…*). From a *Needs a look* list, the workbench steps through the list with **Previous / Next**.

- **Your file** on the left: five still frames from the video (using Jellyfin's ffmpeg), the file and folder name, what the name says (title, year, edition, IMDb ID), the real length, picture and size, what Jellyfin currently thinks it is, and why it was flagged.
- **Candidates** on the right, best first: poster, year, length, director, cast, language, countries, collection and plot, each marked against your file (*Same year*, *matches the file's length*, or how far off). The search box takes a title and year, or an IMDb / TMDB link or ID.
- **This is it** tells Jellyfin which film it is, using Jellyfin's own Identify, so Jellyfin downloads the right details and artwork itself. The catalog updates straight away and the next flagged title opens.
- **Jellyfin is right:** on Jellyfin's current match, **This is it** (or *Jellyfin is right · clear the flag*) keeps the match and hides the warning for that file. It comes back only if something about the file or match changes.
- **Many at once:** in any *Needs a look* list, tick titles (Shift-click selects a range, or *Select all shown*) and press **Mark selected as correct**. **Undo** appears for a few seconds afterwards.
- **Undo** puts the previous match back. Every change is written to `data/changes.jsonl`.
- Safety: changes need a Jellyfin backup from the last two weeks (or your confirmation), and by default can only be made from the main PC. To allow them from other devices on your network, set `"allow_network_edits": true` under `"server"` in `config.json`.

Candidates come from TMDB when a TMDB key is in `config.json`, otherwise from Jellyfin's own search.

### Renaming files and folders (optional)

After **This is it**, the workbench offers **Rename the files too?**; it's also under **Rename…** in a title's details and in the right-click menu.

- Suggested names come from your template (`naming.movie_template` in `config.json`, default `{title} ({year}){ edition}{ [resolution]}`), using the corrected title and year, the real picture size, and keeping your watch-order prefixes (`05 Iron Man`) and series numbering (`Star Wars 01 - A New Hope`). Both names can be edited before renaming.
- Subtitles, `.nfo` files and posters named after the movie are renamed with it.
- **Split films** (`cd1`/`cd2`, `part 1`, `disc 2`, `(1-2)`, `1of2` …) are renamed together as `Name (Year) - part1`, `- part2`, the form Jellyfin joins back into one film. Two different films that just happen to be called "Part 1" and "Part 2" are left alone when Jellyfin has them as different films.
- The folder is renamed only when it's the movie's own folder; in a collection folder or a folder of several films only the files are renamed.
- Optionally the IMDb ID is added to the folder name (`[imdbid-tt1013752]`) so Jellyfin always identifies it correctly.
- Jellyfin is told about the old and new paths; once it has picked up the new path, the app re-applies the same match to it and carries over your own fields. If Jellyfin is slow, this finishes in the background or at the next sync.
- **History file:** each renamed folder gets `Movie Manager rename history.txt`, listing the original folder and file names first and then every rename with its date and the film it was matched to. **Use the original names** in the rename screen puts the original names back.
- Never on a drive that's off, never overwrites, and undoes itself if Windows refuses part-way (for example if the movie is playing).

### Duplicates

The **Duplicates** tab lists every film you have more than one copy of: the same IMDb/TMDB ID, or (when unidentified) the same name and year in the file names. The parts of one split film count as one copy. Sorted by how much space could be freed.

- **Names differ · check matches** shows groups whose file names suggest *different* films that Jellyfin matched to the same title: fix those matches rather than removing anything.
- Click a film to compare its copies side by side: Jellyfin's match, file, folder, drive, resolution and size, codec and HDR, source (REMUX, BluRay, WEB…), bitrate, file size, length, audio channels and languages, subtitles, edition, date added, watched, flags. The best value in each row is highlighted and one copy is suggested to keep.
- Mark each copy **Keep** or **Remove**, then **Set aside**. Nothing is deleted: set-aside copies are moved to `!Removed by Movie Manager` at the top of the same drive (instant, no extra space; the movie's own folder goes as a whole, otherwise just its files), listed in `Removed by Movie Manager.txt` there, and Jellyfin is told they're gone. **Restore** puts a copy back. Empty that folder yourself when you're sure.
- **Not duplicates · keep all** hides a group (show it again with *Include "not duplicates"*).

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

## License

Free for non-commercial use, under the [PolyForm Noncommercial License 1.0.0](LICENSE.md). Your library, catalogue and backups are yours; film details and posters from TMDB or Jellyfin stay under those services' terms. For any other commercial use of the software, open an issue titled "Commercial license request" to ask for permission.

Not affiliated with or endorsed by Jellyfin. Metadata will come from [TMDB](https://www.themoviedb.org); this product will use the TMDB API but is not endorsed or certified by TMDB.
