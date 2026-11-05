"""Read a *copy* of Jellyfin 10.9's library.db (never the live file).

Used for testing and for building a catalog when Jellyfin isn't running.
"""

from __future__ import annotations

import sqlite3
import uuid
from pathlib import Path

from . import Record, provider_ids, summarise_streams

TYPES = {
    "MediaBrowser.Controller.Entities.Movies.Movie": "Movie",
    "MediaBrowser.Controller.Entities.Video": "Video",
    "MediaBrowser.Controller.Entities.Trailer": "Trailer",
}
TERM_TYPES = {2: "genres", 3: "studios", 4: "tags"}
BATCH = 400


def _jf_id(blob: bytes) -> str:
    return uuid.UUID(bytes_le=bytes(blob)).hex


def read(db_path: str | Path, metadata_dir: str | None = None, since: str | None = None):
    """Yield Records. ``metadata_dir`` replaces %MetadataPath% in image paths."""
    uri = Path(db_path).resolve().as_uri() + "?mode=ro"
    con = sqlite3.connect(uri, uri=True)
    q = f"""select guid, type, Path, Name, SortName, OriginalTitle, ProductionYear, PremiereDate,
                   RunTimeTicks, Overview, OfficialRating, CommunityRating, CriticRating, ProviderIds,
                   ExtraType, DateCreated, DateLastSaved, Images, Size, Width, Height,
                   ProductionLocations, UserDataKey
            from TypedBaseItems
            where type in ({",".join("?" * len(TYPES))}) and Path is not null and IsVirtualItem = 0"""
    args = list(TYPES)
    if since:
        q += " and DateLastSaved > ?"
        args.append(since)
    cur = con.execute(q, args)
    while True:
        rows = cur.fetchmany(BATCH)
        if not rows:
            break
        guids = [r[0] for r in rows]
        marks = ",".join("?" * len(guids))
        people, terms, streams = {}, {}, {}
        for iid, name, role, ptype, sort, lorder in con.execute(
                f"select ItemId, Name, Role, PersonType, SortOrder, ListOrder from People where ItemId in ({marks})", guids):
            people.setdefault(iid, []).append((name, ptype or "Actor", role or None, lorder if lorder is not None else sort))
        for iid, t, v in con.execute(
                f"select ItemId, Type, Value from ItemValues where Type in (2,3,4) and ItemId in ({marks})", guids):
            terms.setdefault(iid, {}).setdefault(TERM_TYPES[t], []).append(v)
        for iid, st, codec, lang, ch, transfer, dv, ext in con.execute(
                f"""select ItemId, StreamType, Codec, Language, Channels, ColorTransfer, DvProfile, IsExternal
                    from mediastreams where ItemId in ({marks}) order by ItemId, StreamIndex""", guids):
            streams.setdefault(iid, []).append(dict(type=st, codec=codec, language=lang, channels=ch,
                                                     transfer=transfer, dv=dv, external=ext))
        keys = [r[22] for r in rows if r[22]]
        played = {}
        if keys:
            km = ",".join("?" * len(keys))
            for k, p in con.execute(f"select key, max(played) from UserDatas where key in ({km}) group by key", keys):
                played[k] = bool(p)
        for (guid, t, path, name, sort, orig, year, prem, ticks, overview, orat, crat, critic, pids,
             extra, created, saved, images, size, w, h, locs, udk) in rows:
            ids = provider_ids(pids)
            img = None
            if images and metadata_dir:
                first = images.split("|")[0].split("*")[0]
                if "Primary" in images.split("|")[0]:
                    img = first.replace("%MetadataPath%", metadata_dir.rstrip("\\/"))
            rec = Record(
                jf_id=_jf_id(guid), jf_type=TYPES[t], name=name or "", path=path,
                sort_name=sort, original_title=orig if orig and orig != name else None,
                year=year, premiere_date=(prem or "")[:10] or None,
                runtime_min=round(ticks / 600_000_000, 1) if ticks else None,
                overview=overview, official_rating=orat, community_rating=crat, critic_rating=critic,
                imdb_id=(ids.get("imdb") or "").lower() or None, tmdb_id=ids.get("tmdb"),
                tmdb_collection=ids.get("tmdbcollection"), extra_type=extra,
                date_added=(created or "")[:19] or None, date_saved=(saved or "")[:19] or None,
                image_path=img, size_bytes=size or None, width=w or None, height=h or None,
                countries=[c for c in (locs or "").split("|") if c],
                people=people.get(guid, []), played=played.get(udk),
                **{k: v for k, v in terms.get(guid, {}).items()},
            )
            summarise_streams(rec, streams.get(guid, []))
            yield rec
    con.close()


def read_boxsets(db_path: str | Path):
    """(tmdb_collection, name, overview, jf_id) for each box set with a TMDB id."""
    uri = Path(db_path).resolve().as_uri() + "?mode=ro"
    con = sqlite3.connect(uri, uri=True)
    try:
        for guid, name, overview, pids in con.execute(
                "select guid, Name, Overview, ProviderIds from TypedBaseItems "
                "where type = 'MediaBrowser.Controller.Entities.Movies.BoxSet'"):
            tmdb = provider_ids(pids).get("tmdb")
            if tmdb:
                yield (tmdb, name, overview, _jf_id(guid))
    finally:
        con.close()
