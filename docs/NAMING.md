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
| Year range | `(1938-2004)`, `(1967-69)`, `(1937, 15 chapters)` | First year is the year; the end year is kept separately |
| Episode | `S01E03`, `S02E05E06`, `S01E01-02`, `1x03`, `S04X01` | Words straight after it become the episode title |
| Loose episode | `Season 06 Episode 08`, `Ep. 47`, `epi 4`, `Chapter 04`, `E12` | Only when no release year follows, so `John Wick Chapter 2 (2017)` stays a movie |
| Placeholders | `(tt)`, `(tttt)` | Left by old cataloguers when no IMDb ID was known; removed |
| Technical tags | `BluRay`, `REMUX`, `WEB-DL`, `x265`, `HEVC`, `HDR10`, `DTS-HD MA`, `5.1` | Stored, otherwise ignored |

Anything else is kept as leftover tags.

When a folder holds several separate videos (a box of shorts, a serial, a TV collection), its title and year describe the collection, so they are not copied onto each file. DVD structure files (`VTS_01_1.VOB`) take the folder's name instead.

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
