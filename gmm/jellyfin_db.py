"""Read-only access to a *copy* of Jellyfin's library.db (10.9.x schema).

Never point this at the live database while Jellyfin is running: use a
backup made by scripts/Backup-Jellyfin.ps1. The file is opened read-only.
Phase 1 will use Jellyfin's REST API instead; this exists so the folder
survey can compare file names with what Jellyfin matched, without touching
the media drives.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path

MOVIE = "MediaBrowser.Controller.Entities.Movies.Movie"
VIDEO = "MediaBrowser.Controller.Entities.Video"
TRAILER = "MediaBrowser.Controller.Entities.Trailer"
TICKS_PER_MINUTE = 600_000_000


@dataclass
class JellyfinItem:
    path: str
    kind: str
    name: str
    original_title: str | None
    year: int | None
    runtime_min: float | None
    imdb_id: str | None
    tmdb_id: str | None
    tmdb_collection: str | None
    extra_type: str | None
    width: int | None
    height: int | None
    size: int | None
    genres: str | None
    locked: bool

    @property
    def identified(self) -> bool:
        return bool(self.imdb_id or self.tmdb_id)


def _provider_ids(raw: str | None) -> dict[str, str]:
    out = {}
    for part in (raw or "").split("|"):
        if "=" in part:
            k, v = part.split("=", 1)
            out[k.strip().lower()] = v.strip()
    return out


def iter_items(db_path: str | Path):
    """Yield every movie, video and trailer item with a file path."""
    uri = Path(db_path).resolve().as_uri() + "?mode=ro"
    con = sqlite3.connect(uri, uri=True)
    try:
        q = """select type, Path, Name, OriginalTitle, ProductionYear, RunTimeTicks, ProviderIds,
                      ExtraType, Width, Height, Size, Genres, IsLocked
               from TypedBaseItems
               where type in (?, ?, ?) and Path is not null and IsVirtualItem = 0"""
        for t, path, name, orig, year, ticks, pids, extra, w, h, size, genres, locked in con.execute(q, (MOVIE, VIDEO, TRAILER)):
            ids = _provider_ids(pids)
            imdb = ids.get("imdb")
            yield JellyfinItem(
                path=path,
                kind=t.rsplit(".", 1)[-1].lower(),
                name=name or "",
                original_title=orig if orig and orig != name else None,
                year=year,
                runtime_min=round(ticks / TICKS_PER_MINUTE, 1) if ticks else None,
                imdb_id=imdb.lower() if imdb else None,
                tmdb_id=ids.get("tmdb"),
                tmdb_collection=ids.get("tmdbcollection"),
                extra_type=extra,
                width=w or None,
                height=h or None,
                size=size or None,
                genres=genres,
                locked=bool(locked),
            )
    finally:
        con.close()


def resolution_from_size(width: int | None, height: int | None) -> str | None:
    """Map real pixel dimensions to a resolution label (handles letterboxing)."""
    if not width and not height:
        return None
    w, h = width or 0, height or 0
    if w >= 3200 or h >= 1800:
        return "2160p"
    if w >= 2200 or h >= 1300:
        return "1440p"
    if w >= 1700 or h >= 900:
        return "1080p"
    if w >= 1100 or h >= 650:
        return "720p"
    if h > 500 or w > 720:
        return "576p"
    return "480p"
