"""Parse movie and TV file/folder names into structured fields.

Handles names such as::

    Star Wars 01 - A New Hope (1977) Theatre Release [1080p]
    05 Iron Man (2008) [2160p]
    Scream 2 (1997) 1080p BluRay x264
    Some.Movie.2004.1080p.BluRay.x264-GROUP
    Movie Title (1999) tt0123456
    Showname (2005) S01E03 [1080p]

Nothing here touches the disk; it works on strings only.
"""

from __future__ import annotations

import datetime as _dt
import re
from dataclasses import asdict, dataclass, field

VIDEO_EXTENSIONS = {
    ".mkv", ".mp4", ".m4v", ".avi", ".mov", ".wmv", ".mpg", ".mpeg", ".m2ts",
    ".ts", ".vob", ".iso", ".divx", ".flv", ".webm", ".ogm", ".3gp",
}

MAX_YEAR = _dt.date.today().year + 1
MIN_YEAR = 1880

# ---------------------------------------------------------------- patterns

_IMDB_RE = re.compile(r"(?:\[imdbid-|\{imdb-|\bimdb[\s_-]?)?\b(tt\d{7,9})\b[\]\}]?", re.I)
_TMDB_RE = re.compile(r"[\[\{]tmdb(?:id)?-(\d+)[\]\}]", re.I)
_PLEX_EDITION_RE = re.compile(r"\{edition-([^}]+)\}", re.I)

_SXXEYY_RE = re.compile(
    r"\bS(?P<season>\d{1,2})[\s._-]?E(?P<episode>\d{1,3})"
    r"(?:(?:[\s._-]?E|-E?)(?P<episode_end>\d{1,3}))?\b",
    re.I,
)
_NXNN_RE = re.compile(r"\b(?P<season>\d{1,2})x(?P<episode>\d{2,3})\b", re.I)

_PAREN_YEAR_RE = re.compile(r"[\(\[]((?:18|19|20)\d{2})[\)\]]")
# "(1938-2004)", "(1967 - 69)", "(1937, 15 chapters)", "[1960][...]"
_YEAR_RANGE_RE = re.compile(
    r"[\(\[]((?:18|19|20)\d{2})\s*(?:[-–]\s*((?:18|19|20)?\d{2})?|,[^\)\]]*)[\)\]]")
_PLACEHOLDER_RE = re.compile(r"\(\s*t{2,}\s*\)|\[\s*t{2,}\s*\]", re.I)
# Loose episode styles; only used when no release year follows them.
_LOOSE_EP_RES = [
    re.compile(r"\bSeason\s*(?P<season>\d{1,2})\s*[-,.]?\s*Ep(?:isode)?\.?\s*(?P<episode>\d{1,3})\b", re.I),
    re.compile(r"\bS(?P<season>\d{1,2})X(?P<episode>\d{1,3})\b", re.I),
    re.compile(r"\b(?:Ep(?:isode)?\.?|Epi|Chapter|Chap\.?|Part)\s*(?P<episode>\d{1,3})\b", re.I),
    re.compile(r"\bE(?P<episode>\d{2,3})\b"),
]
DVD_STRUCTURE_RE = re.compile(r"(?i)^(VTS_\d+_\d+\.VOB|VIDEO_TS\.VOB|\d{5}\.m2ts)$")
_BARE_YEAR_RE = re.compile(r"(?<![\w])((?:18|19|20)\d{2})(?![\w])")

_RESOLUTION_RE = re.compile(
    r"(?<![\w])(4320p|2160p|1440p|1080[pi]|720p|576[pi]|540p|480[pi]|360p|8K|4K|UHD)(?![\w])",
    re.I,
)
_RES_CANON = {"8k": "4320p", "4k": "2160p", "uhd": "2160p"}

# Editions: (canonical key, regex). Order matters: longer phrases first.
_EDITIONS = [
    ("directors_cut", r"director'?s?['’]?s?\s+cut"),
    ("extended", r"extended(?:\s+(?:edition|cut|version))?"),
    ("theatrical", r"theat(?:re|er|rical)(?:\s+(?:release|cut|version|edition))?"),
    ("special", r"special\s+edition"),
    ("ultimate", r"ultimate\s+(?:edition|cut|collector'?s?\s+edition)"),
    ("collectors", r"collector'?s?\s+edition"),
    ("anniversary", r"\d{2,3}(?:th|st|nd|rd)\s+anniversary(?:\s+edition)?|anniversary\s+edition"),
    ("final_cut", r"final\s+cut"),
    ("remastered", r"(?:digitally\s+)?remastered"),
    ("despecialized", r"despecialized(?:\s+edition)?"),
    ("unrated", r"unrated(?:\s+(?:edition|cut|version))?"),
    ("uncut", r"uncut"),
    ("criterion", r"criterion(?:\s+collection)?"),
    ("imax", r"imax(?:\s+edition)?"),
    ("open_matte", r"open\s+matte"),
    ("redux", r"redux"),
    ("black_and_white", r"black\s+(?:and|&)\s+(?:white|chrome)|noir\s+edition"),
    ("international", r"international\s+(?:cut|version)"),
    ("rough_cut", r"rough\s+cut|workprint"),
]
_EDITION_RES = [(k, re.compile(r"(?<![\w])(" + p + r")(?![\w])", re.I)) for k, p in _EDITIONS]

_3D_RE = re.compile(r"(?<![\w])(3D|H[\s.-]?SBS|SBS|H[\s.-]?OU|OU|MVC|half[\s.-]?sbs|full[\s.-]?sbs)(?![\w])", re.I)

_TECH_TAGS = {
    "source": r"remux|blu-?ray|bdrip|brrip|bd25|bd50|web-?dl|webrip|web|hdtv|dvdrip|dvd(?:9|5)?|dvdscr|hdrip|vhsrip|vhs|laserdisc|ld",
    "video_codec": r"x\.?26[45]|h\.?26[45]|hevc|avc|xvid|divx|av1|vc-?1|mpeg-?2|vp9",
    "hdr": r"hdr10\+?|hdr|dolby[\s.-]?vision|dovi|dv|hlg|sdr",
    "audio": r"truehd|atmos|dts-?hd(?:[\s.-]?ma)?|dts-?x|dts|e?ac-?3|ac3|dd\+?(?:[\s.]?[257]\.[01])?|aac(?:[\s.]?[257]\.[01])?|flac|lpcm|pcm|mp3|opus|[257]\.[01](?:ch)?|stereo|mono",
}
_TECH_RES = {k: re.compile(r"(?<![\w])(" + p + r")(?![\w])", re.I) for k, p in _TECH_TAGS.items()}

# "Star Wars 01 - A New Hope", "Star Wars 01: A New Hope", "Star Wars 01 A New Hope"
_SERIES_NUM_RE = re.compile(r"^(?P<series>.+?)\s+(?P<num>0\d|\d{1,2})\s*(?:[-:–]\s*|\s+)(?P<sub>\S.*)$")
# "05 Iron Man", "05b Iron Man", "12a Thor"
_ORDER_PREFIX_RE = re.compile(r"^(?P<order>\d{1,3})(?P<letter>[a-z])?[\s._-]+(?P<rest>\S.*)$", re.I)

_SEP_RE = re.compile(r"[\s._]+")


# ---------------------------------------------------------------- result

@dataclass
class ParsedName:
    raw: str
    kind: str = "unknown"            # movie | episode | unknown
    title: str = ""                  # full title as written, e.g. "Star Wars 01 - A New Hope"
    year: int | None = None
    year_end: int | None = None      # for ranges like (1938-2004)
    series: str | None = None        # "Star Wars"
    series_number: int | None = None # 1
    subtitle: str | None = None      # "A New Hope"
    order_prefix: str | None = None  # "05" or "05b" (watch-order number at start)
    order_prefix_certain: bool = False
    edition: str | None = None       # as written, e.g. "Theatre Release"
    edition_key: str | None = None   # canonical, e.g. "theatrical"
    resolution: str | None = None    # canonical, e.g. "1080p"
    is_3d: bool = False
    three_d_format: str | None = None
    imdb_id: str | None = None
    tmdb_id: int | None = None
    season: int | None = None
    episode: int | None = None
    episode_end: int | None = None
    episode_title: str | None = None
    source: str | None = None
    video_codec: str | None = None
    hdr: str | None = None
    audio: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)   # leftovers
    warnings: list[str] = field(default_factory=list)

    @property
    def title_variants(self) -> list[str]:
        """Titles to try when matching against TMDB, most likely first."""
        out: list[str] = []
        t = self.title
        if self.order_prefix:
            stripped = _ORDER_PREFIX_RE.match(t)
            if stripped:
                base = stripped.group("rest").strip()
                out.append(base) if self.order_prefix_certain else None
                out.append(t)
                if not self.order_prefix_certain:
                    out.append(base)
        else:
            out.append(t)
        if self.subtitle:
            out.append(self.subtitle)
            if self.series:
                out.append(f"{self.series} {self.subtitle}")
                out.append(f"{self.series}: {self.subtitle}")
        seen, uniq = set(), []
        for v in out:
            if v and v.lower() not in seen:
                seen.add(v.lower())
                uniq.append(v)
        return uniq

    def to_dict(self) -> dict:
        d = asdict(self)
        d["title_variants"] = self.title_variants
        return d


# ---------------------------------------------------------------- helpers

def _strip_ext(name: str) -> str:
    dot = name.rfind(".")
    if dot > 0 and name[dot:].lower() in VIDEO_EXTENSIONS:
        return name[:dot]
    return name


def _normalise_separators(name: str) -> str:
    """Turn 'Some.Movie.2004.1080p' into 'Some Movie 2004 1080p'.

    Only when dots/underscores are clearly being used instead of spaces, so
    titles like 'Mr. Smith Goes to Washington' keep their dots.
    """
    if " " not in name and (name.count(".") >= 2 or "_" in name):
        name = re.sub(r"(?<=\d)\.(?=\d\b)", "․", name)  # keep 5.1 / 7.1 together
        name = name.replace("_", " ").replace(".", " ").replace("․", ".")
    elif name.count("_") >= 2 and name.count(" ") < name.count("_"):
        name = name.replace("_", " ")
    return re.sub(r"\s{2,}", " ", name).strip()


def _clean_title(t: str) -> str:
    t = t.strip(" -_.,[](){}")
    return re.sub(r"\s{2,}", " ", t).strip()


def _take(pattern: re.Pattern, text: str) -> tuple[re.Match | None, str]:
    m = pattern.search(text)
    if not m:
        return None, text
    return m, (text[: m.start()] + " " + text[m.end():])


def _choose_year(text: str) -> tuple[int | None, int, int]:
    """Return (year, start, end) of the most plausible release year in text."""
    paren = [m for m in _PAREN_YEAR_RE.finditer(text) if MIN_YEAR <= int(m.group(1)) <= MAX_YEAR]
    if paren:
        m = paren[-1]
        # a parenthesised year at the very start is the title, e.g. "(500) Days"
        if m.start() > 0 or len(paren) == 1 and text[m.end():].strip() == "":
            return int(m.group(1)), m.start(), m.end()
    bare = [m for m in _BARE_YEAR_RE.finditer(text) if MIN_YEAR <= int(m.group(1)) <= MAX_YEAR]
    bare = [m for m in bare if m.start() > 0]  # "1917", "2001 A Space Odyssey" start with a number
    if bare:
        m = bare[-1]
        return int(m.group(1)), m.start(), m.end()
    return None, -1, -1


def _extract_tail(p: ParsedName, tail: str, text_before: str = "") -> str:
    """Pull edition, resolution, 3D and technical tags out of the tail."""
    # Plex-style {edition-...}
    m, tail = _take(_PLEX_EDITION_RE, tail)
    if m:
        p.edition = m.group(1).strip()
    if not p.edition:
        for key, rx in _EDITION_RES:
            m, tail = _take(rx, tail)
            if m:
                p.edition, p.edition_key = m.group(1).strip(), key
                break
    elif not p.edition_key:
        for key, rx in _EDITION_RES:
            if rx.search(p.edition):
                p.edition_key = key
                break

    m, tail = _take(_RESOLUTION_RE, tail)
    if m:
        r = m.group(1).lower()
        p.resolution = _RES_CANON.get(r, r)

    m, tail = _take(_3D_RE, tail)
    if m:
        p.is_3d = True
        fmt = re.sub(r"[\s.-]", "", m.group(1)).upper()
        p.three_d_format = None if fmt == "3D" else fmt
        m2, tail2 = _take(_3D_RE, tail)  # "3D HSBS"
        if m2:
            tail = tail2
            fmt2 = re.sub(r"[\s.-]", "", m2.group(1)).upper()
            if fmt2 != "3D":
                p.three_d_format = fmt2

    for key in ("source", "video_codec", "hdr"):
        m, tail = _take(_TECH_RES[key], tail)
        if m:
            setattr(p, key, m.group(1))
    while True:
        m, tail = _take(_TECH_RES["audio"], tail)
        if not m:
            break
        p.audio.append(m.group(1))
    return tail


def _leftover_tokens(text: str) -> list[str]:
    text = re.sub(r"[\[\]\(\)\{\}]", " ", text)
    toks = [t.strip(" -_.,+") for t in re.split(r"\s+", text)]
    return [t for t in toks if t and not re.fullmatch(r"[-_.]+", t)]


def _split_series(p: ParsedName) -> None:
    title = p.title
    om = _ORDER_PREFIX_RE.match(title)
    if om:
        order = om.group("order") + (om.group("letter") or "")
        padded = om.group("order").startswith("0") and len(om.group("order")) >= 2
        lettered = bool(om.group("letter"))
        # "12 Angry Men" looks the same as watch-order "12 Thor"; only a leading
        # zero or a letter makes it certain. Otherwise keep both readings.
        if padded or lettered:
            p.order_prefix, p.order_prefix_certain = order, True
        elif len(om.group("order")) <= 2:
            p.order_prefix, p.order_prefix_certain = order, False
        rest = om.group("rest")
    else:
        rest = title
    if p.order_prefix_certain:
        title = rest
    sm = _SERIES_NUM_RE.match(title)
    if sm and (sm.group("num").startswith("0") or re.search(r"\s[-:–]\s*", title)):
        p.series = _clean_title(sm.group("series"))
        p.series_number = int(sm.group("num"))
        p.subtitle = _clean_title(sm.group("sub"))


# ---------------------------------------------------------------- public API

def parse_name(name: str) -> ParsedName:
    """Parse one file or folder name (no directory part)."""
    p = ParsedName(raw=name)
    text = _normalise_separators(_strip_ext(name))

    m, text = _take(_IMDB_RE, text)
    if m:
        p.imdb_id = m.group(1).lower()
    m, text = _take(_TMDB_RE, text)
    if m:
        p.tmdb_id = int(m.group(1))
    text = _PLACEHOLDER_RE.sub(" ", text)
    rm = _YEAR_RANGE_RE.search(text)
    if rm and rm.start() > 0:
        start = int(rm.group(1))
        end = rm.group(2)
        if end:
            end = int(end) if len(end) == 4 else int(str(start)[:2] + end)
        p.year_end = end if end and end >= start else None
        text = text[: rm.start()] + f" ({start}) " + text[rm.end():]
    text = re.sub(r"\s{2,}", " ", text).strip()

    ep = _SXXEYY_RE.search(text) or _NXNN_RE.search(text)
    if ep:
        p.kind = "episode"
        p.season = int(ep.group("season"))
        p.episode = int(ep.group("episode"))
        end = ep.groupdict().get("episode_end")
        p.episode_end = int(end) if end else None
        before, tail = text[: ep.start()], text[ep.end():]
        year, ys, ye = _choose_year(before)
        if year:
            p.year = year
            before = before[:ys] + before[ye:]
        p.title = _clean_title(before)
        tail = _extract_tail(p, tail)
        left = _leftover_tokens(tail)
        # words straight after SxxEyy, before any bracket, are the episode title
        head = re.split(r"[\[\(\{]", tail, maxsplit=1)[0]
        head_words = [w for w in _leftover_tokens(head)]
        if head_words and not all(re.fullmatch(r"[A-Z0-9]{2,}", w) for w in head_words):
            p.episode_title = " ".join(head_words).strip(" -")
            left = left[len(head_words):]
        p.tags = left
        if not p.title:
            p.warnings.append("no show name before episode number")
        return p

    year, ys, ye = _choose_year(text)
    for rx in _LOOSE_EP_RES:
        lm = rx.search(text)
        if lm and lm.start() > 0 and not (year and ys > lm.start()):
            p.kind = "episode"
            gd = lm.groupdict()
            p.season = int(gd["season"]) if gd.get("season") else None
            p.episode = int(gd["episode"])
            before, tail = text[: lm.start()], text[lm.end():]
            if year and ye <= lm.start():
                p.year = year
                before = before[:ys] + before[ye:]
            p.title = _clean_title(re.sub(r"(?i)[\s-]*\bseason\s*\d+\s*$", "", before))
            tail = _extract_tail(p, tail)
            words = _leftover_tokens(re.split(r"[\[\{]", tail, maxsplit=1)[0])
            if words:
                p.episode_title = " ".join(words).strip(" -()")
            p.tags = _leftover_tokens(tail)[len(words):]
            return p
    if year:
        p.kind = "movie"
        p.year = year
        before, tail = text[:ys], text[ye:]
    else:
        # no year: cut at the first technical tag we recognise
        cut = len(text)
        for rx in [_RESOLUTION_RE, *_TECH_RES.values(), _3D_RE]:
            mm = rx.search(text)
            if mm and mm.start() > 0:
                cut = min(cut, mm.start())
        before, tail = text[:cut], text[cut:]
        p.kind = "movie" if before.strip() else "unknown"
        p.warnings.append("no year found")

    # an edition written before the year, e.g. "Blade Runner The Final Cut (1982)"
    for key, rx in _EDITION_RES:
        em = rx.search(before)
        if em and before[em.end():].strip(" -_.,[](){}") == "" and em.start() > 0:
            start = em.start()
            the = re.search(r"(?i)\bthe\s+$", before[:start])
            if the and the.start() > 0:   # "Blade Runner The Final Cut"
                start = the.start()
            p.edition, p.edition_key = before[start:em.end()].strip(), key
            before = before[:start]
            break

    p.title = _clean_title(before)
    tail = _extract_tail(p, tail)
    p.tags = _leftover_tokens(tail)
    if p.title:
        _split_series(p)
    else:
        p.warnings.append("no title found")
    return p


def parse_path(folder_name: str | None, file_name: str | None,
               shared_folder: bool = False) -> ParsedName:
    """Combine what a movie's folder and file names say.

    The file usually carries the most detail; the folder fills gaps. If they
    disagree on year or IMDb ID, a warning is recorded for the review queue.

    ``shared_folder`` means the folder holds several separate videos (a box of
    shorts, a TV collection): then the folder's title, year and IDs describe
    the collection, not this file, and are not copied onto it.
    """
    f = parse_name(file_name) if file_name else None
    d = parse_name(folder_name) if folder_name else None
    if f is None and d is None:
        return ParsedName(raw="", warnings=["nothing to parse"])
    if f is None:
        return d  # type: ignore[return-value]
    if d is None or re.fullmatch(r"(?i)season\s*\d+|specials|extras|featurettes", folder_name or ""):
        return f

    p = f
    if DVD_STRUCTURE_RE.match(file_name or ""):
        d.warnings.append("DVD/Blu-ray disc structure file")
        d.kind = "movie" if d.kind == "unknown" else d.kind
        return d
    if shared_folder:
        for attr in ("resolution", "source", "video_codec", "hdr", "three_d_format"):
            if getattr(p, attr) in (None, "") and getattr(d, attr) not in (None, ""):
                setattr(p, attr, getattr(d, attr))
        p.is_3d = p.is_3d or d.is_3d
        if p.kind == "unknown":
            p.kind = d.kind
        return p
    for attr in ("year", "imdb_id", "tmdb_id", "edition", "edition_key", "resolution",
                 "series", "series_number", "subtitle", "order_prefix", "three_d_format",
                 "source", "video_codec", "hdr"):
        if getattr(p, attr) in (None, "") and getattr(d, attr) not in (None, ""):
            setattr(p, attr, getattr(d, attr))
    if d.order_prefix_certain and not p.order_prefix_certain and p.order_prefix is None:
        p.order_prefix_certain = True
    if not p.title or ("no year found" in p.warnings and d.year):
        p.title = d.title or p.title
        p.series, p.series_number, p.subtitle = d.series, d.series_number, d.subtitle
    p.is_3d = p.is_3d or d.is_3d
    if p.year and "no year found" in p.warnings:
        p.warnings.remove("no year found")
    if f.year and d.year and f.year != d.year:
        p.warnings.append(f"folder year {d.year} differs from file year {f.year}")
    if f.imdb_id and d.imdb_id and f.imdb_id != d.imdb_id:
        p.warnings.append(f"folder IMDb ID {d.imdb_id} differs from file IMDb ID {f.imdb_id}")
    if p.kind == "unknown":
        p.kind = d.kind
    return p


# ---------------------------------------------------------------- formatting

_TEMPLATE_RE = re.compile(r"\{([^{}A-Za-z_]*)([A-Za-z_]+)(?::([0-9]+))?([^{}A-Za-z_]*)\}")


def format_name(p: ParsedName, template: str) -> str:
    """Render a name from a template.

    ``{ edition}`` adds a leading space only when an edition exists;
    ``{ [resolution]}`` renders as `` [1080p]`` or nothing; ``{season:02}``
    zero-pads. Characters Windows forbids in names are replaced.
    """
    values = asdict(p)

    def repl(m: re.Match) -> str:
        pre, key, width, post = m.groups()
        v = values.get(key)
        if v in (None, "", []):
            return ""
        if width and isinstance(v, int):
            v = str(v).zfill(int(width))
        return f"{pre}{v}{post}"

    out = _TEMPLATE_RE.sub(repl, template)
    out = out.replace(":", " -")
    out = re.sub(r'[<>"/\\|?*]', "", out)
    return re.sub(r"\s{2,}", " ", out).strip().rstrip(".")
