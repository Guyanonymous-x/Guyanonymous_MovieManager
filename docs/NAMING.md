# Naming rules

The parser (`gmm/naming.py`) reads folder and file names; it never touches the disk.

## Recognised parts

| Part | Examples | Notes |
| --- | --- | --- |
| Title | `Star Wars 01 - A New Hope` | Everything before the year |
| Year | `(1977)`, `1977` | A bracketed year wins; a number at the very start is treated as title (`1917 (2019)`, `2001 A Space Odyssey 1968`) |
| Series number | `Star Wars 01 - A New Hope`, `Star Wars 02: …` | Series, number and subtitle are stored separately |
| Watch-order prefix | `05 Iron Man`, `12b Thor` | Certain when zero-padded or lettered; `12 Angry Men` is kept as a title but both readings are tried when matching |
| Edition | `Theatre Release`, `Director's Cut`, `Extended`, `The Final Cut`, `{edition-…}` | Stored as written plus a canonical key |
| Resolution | `[1080p]`, `2160p`, `4K`, `UHD` | `4K`/`UHD` → `2160p` |
| 3D | `3D`, `SBS`, `HSBS`, `OU`, `MVC` | |
| IDs | `tt0076759`, `[imdbid-tt…]`, `{imdb-tt…}`, `[tmdbid-…]` | An IMDb ID in the name is trusted over everything else |
| Episode | `S01E03`, `S02E05E06`, `S01E01-02`, `1x03` | Words straight after it become the episode title |
| Technical tags | `BluRay`, `REMUX`, `WEB-DL`, `x265`, `HEVC`, `HDR10`, `DTS-HD MA`, `5.1` | Stored, otherwise ignored |

Anything else is kept as leftover tags.

When folder and file disagree (different year or IMDb ID), the title is flagged for review rather than guessed.

## Templates

Templates in `config.json` control suggested names. Braces with extra characters only appear when the value exists:

| Template piece | Renders as |
| --- | --- |
| `{title} ({year})` | `Alien (1979)` |
| `{ edition}` | ` Director's Cut`, or nothing |
| `{ [resolution]}` | ` [1080p]`, or nothing |
| `S{season:02}E{episode:02}` | `S01E03` |

Characters Windows forbids in names are removed, and `:` becomes ` -`.
