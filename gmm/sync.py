"""Copy what Jellyfin knows into the local catalog.

    python -m gmm.sync                 # from Jellyfin's API (normal use, on the main PC)
    python -m gmm.sync --full          # re-read everything, not just changes
    python -m gmm.sync --from-db PATH  # from a backup copy of library.db instead

Rules:
- Nothing is ever deleted. A title whose drive is switched off is marked
  ``offline``; one that Jellyfin no longer lists while its drive is on is
  marked ``not_in_jellyfin`` for the user to decide about.
- The user's own fields live in a separate table and are never touched here.
"""

from __future__ import annotations

import argparse
import sqlite3
import datetime as dt
import os
import re
import sys
import time
from collections import Counter
from pathlib import Path, PureWindowsPath

from . import catalog
from .config import data_dir, load_config
from .naming import DVD_STRUCTURE_RE, VIDEO_EXTENSIONS, parse_path
from .jellyfin_db import resolution_from_size

TITLE_COLS = [
    "jf_id", "kind", "extra_type", "name", "sort_name", "original_title", "year", "premiere_date",
    "runtime_min", "overview", "official_rating", "community_rating", "critic_rating", "imdb_id",
    "tmdb_id", "tmdb_collection", "played", "date_added", "date_saved", "image_path", "path", "drive",
    "folder", "file_name", "size_bytes", "width", "height", "resolution", "video_codec", "hdr",
    "audio_channels", "audio_langs", "sub_langs", "has_subtitles", "status", "last_seen", "in_library",
    "synced_at",
]


def now() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


def drive_of(path: str) -> str:
    p = PureWindowsPath(path)
    return p.anchor or ""


class DriveCheck:
    """Is a drive reachable right now? Cached per sync."""

    def __init__(self, assume_online: bool = False):
        self.assume = assume_online
        self.cache: dict[str, bool] = {}

    def __call__(self, drive: str) -> bool:
        if self.assume:
            return True
        if drive not in self.cache:
            try:
                self.cache[drive] = bool(drive) and os.path.isdir(drive)
            except OSError:
                self.cache[drive] = False
        return self.cache[drive]


class Syncer:
    def __init__(self, con, library_roots=None, drive_check=None):
        self.con = con
        self.roots = tuple(r.lower().rstrip("\\") + "\\" for r in (library_roots or []))
        self.online = drive_check or DriveCheck()
        self.people = {n.lower(): i for i, n in con.execute("SELECT id, name FROM people")}
        self.terms = {(k, v.lower()): i for i, k, v in con.execute("SELECT id, kind, value FROM terms")}
        self.seen: set[str] = set()
        self.stamp = now()
        self.count = 0

    def _person(self, name: str) -> int:
        k = name.lower()
        if k not in self.people:
            cur = self.con.execute("INSERT INTO people(name) VALUES (?)", (name,))
            self.people[k] = cur.lastrowid
        return self.people[k]

    def _term(self, kind: str, value: str) -> int:
        k = (kind, value.lower())
        if k not in self.terms:
            cur = self.con.execute("INSERT INTO terms(kind, value) VALUES (?, ?)", (kind, value))
            self.terms[k] = cur.lastrowid
        return self.terms[k]

    def add(self, rec) -> None:
        win = PureWindowsPath(rec.path)
        drive = win.anchor
        ext = win.suffix.lower()
        kind = "extra" if rec.extra_type or rec.jf_type == "Trailer" else (
            "movie" if ext in VIDEO_EXTENSIONS else "other")
        online = self.online(drive)
        in_lib = (not self.roots) or rec.path.lower().startswith(self.roots)
        wrap = lambda xs: (" " + " ".join(xs) + " ") if xs else None
        row = {
            **{k: getattr(rec, k, None) for k in TITLE_COLS if hasattr(rec, k)},
            "kind": kind, "drive": drive, "folder": str(win.parent), "file_name": win.name,
            "resolution": resolution_from_size(rec.width, rec.height),
            "audio_langs": wrap(rec.audio_langs), "sub_langs": wrap(rec.sub_langs),
            "has_subtitles": int(rec.has_subtitles),
            "played": None if rec.played is None else int(rec.played),
            "status": "online" if online else "offline",
            "last_seen": self.stamp if online else None,
            "in_library": int(in_lib), "synced_at": self.stamp,
        }
        cols = [c for c in TITLE_COLS if c in row]
        upd = ", ".join(f"{c}=excluded.{c}" for c in cols if c not in ("jf_id",))
        # keep the previous last_seen when the drive is offline now
        upd = upd.replace("last_seen=excluded.last_seen", "last_seen=COALESCE(excluded.last_seen, titles.last_seen)")
        upd = upd.replace("played=excluded.played", "played=COALESCE(excluded.played, titles.played)")
        # a copy the user set aside stays set aside, even if Jellyfin still lists it for a while
        upd = upd.replace("status=excluded.status",
                          "status=CASE WHEN titles.status='removed' THEN 'removed' ELSE excluded.status END")
        upd = upd.replace("in_library=excluded.in_library",
                          "in_library=CASE WHEN titles.status='removed' THEN 0 ELSE excluded.in_library END")
        self.con.execute(
            f"INSERT INTO titles ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))}) "
            f"ON CONFLICT(jf_id) DO UPDATE SET {upd}", [row[c] for c in cols])
        tid = self.con.execute("SELECT id FROM titles WHERE jf_id = ?", (rec.jf_id,)).fetchone()[0]
        self.con.execute("DELETE FROM credits WHERE title_id = ?", (tid,))
        self.con.execute("DELETE FROM title_terms WHERE title_id = ?", (tid,))
        self.con.executemany("INSERT INTO credits VALUES (?, ?, ?, ?, ?)",
                             [(tid, self._person(n), t, r, o) for n, t, r, o in rec.people if n])
        tids = {self._term(k, v) for k, vals in (("genre", rec.genres), ("studio", rec.studios),
                                                  ("tag", rec.tags), ("country", rec.countries))
                for v in vals if v}
        self.con.executemany("INSERT OR IGNORE INTO title_terms VALUES (?, ?)", [(tid, t) for t in tids])
        self.seen.add(rec.jf_id)
        self.count += 1

    def finish_full(self) -> dict:
        """After a full read: mark titles Jellyfin no longer lists. Never deletes."""
        missing = offline = 0
        rows = self.con.execute("SELECT id, jf_id, drive FROM titles WHERE status NOT IN ('not_in_jellyfin', 'removed')").fetchall()
        for tid, jf, drive in rows:
            if jf in self.seen:
                continue
            if self.online(drive):
                self.con.execute("UPDATE titles SET status='not_in_jellyfin' WHERE id=?", (tid,))
                missing += 1
            else:
                self.con.execute("UPDATE titles SET status='offline' WHERE id=?", (tid,))
                offline += 1
        return {"not_in_jellyfin": missing, "kept_offline": offline}

    def refresh_drive_status(self) -> None:
        """Re-check drives for titles not touched in this sync (incremental runs)."""
        for (drive,) in self.con.execute("SELECT DISTINCT drive FROM titles").fetchall():
            on = self.online(drive)
            if on:
                self.con.execute("UPDATE titles SET status='online', last_seen=? WHERE drive=? AND status='offline'",
                                 (self.stamp, drive))
            else:
                self.con.execute("UPDATE titles SET status='offline' WHERE drive=? AND status='online'", (drive,))


def post_process(con, ids: list[int] | None = None, progress=None, check=None) -> None:
    """Parse names, flag titles that need a look, rebuild the search index.

    With ``ids``, only those titles are redone (after fixing one match).
    """
    per_folder = Counter(f.lower() for (f,) in con.execute(
        "SELECT folder FROM titles WHERE kind IN ('movie','other')"))
    dismissed = dict(con.execute("SELECT jf_id, value FROM custom_values WHERE field = 'review_ok'").fetchall())
    only = f" WHERE id IN ({','.join(str(int(i)) for i in ids)})" if ids else ""
    rows = con.execute(f"""SELECT id, folder, file_name, kind, year, imdb_id, tmdb_id, runtime_min,
                                 resolution, in_library, path, jf_id FROM titles{only}""").fetchall()
    out = []
    P = progress or (lambda **k: None)
    check = check or (lambda: None)
    P(stage="Checking names", done=0, total=len(rows))
    for n, (tid, folder, fname, kind, year, imdb, tmdb, runtime, res, in_lib, path, jf_id) in enumerate(rows):
        if n % 2000 == 0 and n:
            P(stage="Checking names", done=n, total=len(rows))
            check()
        last = PureWindowsPath(folder).name or None
        shared = per_folder[(folder or "").lower()] > 1 and not DVD_STRUCTURE_RE.match(fname or "")
        p = parse_path(last, fname, shared_folder=shared)
        k = kind
        if kind == "movie" and p.kind == "episode":
            k = "episode"
        reasons = []
        if k in ("movie", "episode"):
            if not in_lib:
                reasons.append("not in a current library folder")
            low = (path or "").lower()
            if "\\game\\" in low or "\\images\\" in low or "\\renpy\\" in low:
                reasons.append("game or app asset, not a film")
            elif runtime is not None and runtime < 5 and k == "movie":
                reasons.append(f"very short ({runtime} min)")
            if p.imdb_id and imdb and p.imdb_id != imdb:
                reasons.append(f"IMDb {p.imdb_id} in name, Jellyfin matched {imdb}")
            if p.year and year and abs(p.year - year) > 1:
                reasons.append(f"year {p.year} in name, Jellyfin matched {year}")
            if k == "movie" and not (imdb or tmdb):
                reasons.append("not identified")
            if p.resolution and res and p.resolution != res:
                reasons.append(f"name says {p.resolution}, picture is {res}")
            reasons.extend(w for w in p.warnings if w != "no year found" or k == "movie")
            if reasons and dismissed.get(jf_id) == "; ".join(reasons):
                reasons = []          # the user said this one is fine
        out.append((k, p.title or None, p.year, p.series, p.series_number,
                    p.order_prefix if p.order_prefix_certain else None, p.edition, p.edition_key,
                    p.resolution, p.imdb_id, p.season, p.episode, p.episode_end, p.episode_title, int(p.is_3d),
                    "; ".join(reasons) or None, tid))
    con.executemany("""UPDATE titles SET kind=?, p_title=?, p_year=?, p_series=?, p_series_number=?,
                       p_order_prefix=?, p_edition=?, p_edition_key=?, p_resolution=?, p_imdb_id=?,
                       p_season=?, p_episode=?, p_episode_end=?, p_episode_title=?, is_3d=?, review=?
                       WHERE id=?""", out)
    P(stage="Building the search index", done=None, total=None)
    check()
    if ids:
        con.execute(f"DELETE FROM titles_fts WHERE rowid IN ({','.join(str(int(i)) for i in ids)})")
    else:
        con.execute("DELETE FROM titles_fts")
    con.execute(f"""
        INSERT INTO titles_fts(rowid, name, original_title, people, terms, file)
        SELECT t.id, t.name, COALESCE(t.original_title, '') || ' ' || COALESCE(t.p_title, ''),
               COALESCE((SELECT group_concat(p.name, ' | ') FROM credits c JOIN people p ON p.id = c.person_id
                         WHERE c.title_id = t.id), ''),
               COALESCE((SELECT group_concat(tm.value, ' | ') FROM title_terms tt JOIN terms tm ON tm.id = tt.term_id
                         WHERE tt.title_id = t.id), ''),
               t.folder || ' ' || t.file_name
        FROM titles t{only.replace('id IN', 't.id IN')}""")
    if ids:
        return
    con.execute("INSERT INTO titles_fts(titles_fts) VALUES ('optimize')")
    check()
    P(stage="Building sets and TV shows", done=None, total=None)
    from .library import build_sets, build_shows
    build_sets(con)
    build_shows(con)


class SyncBusy(Exception):
    pass


class _OneAtATime:
    """Only one sync at a time, across every window and program (a lock on data/sync.lock)."""

    def __init__(self, folder: Path):
        self.f = open(folder / "sync.lock", "a+")

    def __enter__(self):
        try:
            if sys.platform == "win32":
                import msvcrt
                self.f.seek(0)
                msvcrt.locking(self.f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.f.close()
            raise SyncBusy("A sync is already running (in this window or another one). Let it finish first.")
        return self

    def __exit__(self, *exc):
        try:
            if sys.platform == "win32":
                import msvcrt
                self.f.seek(0)
                msvcrt.locking(self.f.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
        self.f.close()


class SyncCancelled(Exception):
    pass


STAGES = ["Reading from Jellyfin", "Checking drives", "Collection names", "Watched status",
          "Finishing renames", "Checking names", "Building the search index", "Building sets and TV shows"]


def run(cfg: dict, from_db: str | None = None, full: bool = False, assume_online: bool = False,
        catalog_path: str | None = None, log=print, progress=None, should_stop=None, on_connection=None) -> dict:
    """Sync. ``progress(stage=, done=, total=)`` reports how far along it is;
    ``should_stop()`` returning True stops it safely (what was read is kept,
    and the next sync starts again from the same point)."""
    path = Path(catalog_path) if catalog_path else data_dir(cfg) / "catalog.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    with _OneAtATime(path.parent):
        return _run(cfg, from_db, full, assume_online, path, log, progress, should_stop, on_connection)


def _run(cfg: dict, from_db, full, assume_online, path: Path, log, progress=None, should_stop=None,
         on_connection=None) -> dict:
    t0 = time.time()
    P = progress or (lambda **k: None)
    stop = should_stop or (lambda: False)

    def check():
        if stop():
            raise SyncCancelled()

    con = catalog.connect(path)
    if on_connection:
        on_connection(con)
    try:
        return _run_inner(cfg, from_db, full, assume_online, path, log, P, check, con, t0)
    except (SyncCancelled, sqlite3.OperationalError) as e:
        if isinstance(e, sqlite3.OperationalError) and "interrupt" not in str(e).lower():
            raise
        try:
            con.rollback()
        except sqlite3.Error:
            pass
        log("Stopped. Everything read so far is kept; the next sync carries on from there.")
        raise SyncCancelled() from None
    finally:
        if on_connection:
            on_connection(None)
        con.close()


def _run_inner(cfg, from_db, full, assume_online, path, log, P, check, con, t0) -> dict:
    since = None if full else catalog.get_meta(con, "last_date_saved")
    is_full = since is None
    sy = Syncer(con, cfg.get("media_roots"), DriveCheck(assume_online))
    jf = cfg.get("jellyfin", {})
    uid = None
    total = [None]
    P(stage=STAGES[0], done=0, total=None)
    if from_db:
        from .sources import jellyfin_dbcopy
        meta_dir = str(PureWindowsPath(jf.get("data_dir", "")) / "metadata") if jf.get("data_dir") else None
        records = jellyfin_dbcopy.read(from_db, meta_dir, since)
        boxsets = lambda: jellyfin_dbcopy.read_boxsets(from_db)
        source = f"database copy {Path(from_db).name}"
    else:
        from .sources.jellyfin_api import JellyfinClient, read

        def page_done(n, t):
            total[0] = t
            log(f"  read {n:,} of {t:,}")
            check()
        client = JellyfinClient(jf["url"], jf["api_key"])
        uid = client.main_user_id(jf.get("user"))
        records = read(client, uid, since, progress=page_done)
        from .sources.jellyfin_api import read_boxsets
        boxsets = lambda: read_boxsets(client)
        source = f"Jellyfin at {jf['url']}"
    log(f"{'Full' if is_full else 'Incremental'} sync from {source} ...")
    latest = since or ""
    for rec in records:
        sy.add(rec)
        latest = max(latest, rec.date_saved or "")
        if sy.count % 100 == 0:
            P(stage=STAGES[0], done=sy.count, total=total[0])
            check()
        if sy.count % 300 == 0:
            con.commit()                               # let other writers in between pages
        if sy.count % 5000 == 0:
            log(f"  {sy.count:,} items")
    P(stage=STAGES[0], done=sy.count, total=total[0] or sy.count)
    con.commit()
    check()
    result = {"items": sy.count}
    P(stage=STAGES[1], done=None, total=None)
    if is_full:
        result.update(sy.finish_full())
    sy.refresh_drive_status()
    con.commit()
    check()
    P(stage=STAGES[2], done=None, total=None)
    log("Reading collection names ...")
    try:
        bs = list(boxsets())
        con.executemany("INSERT OR REPLACE INTO collection_names VALUES (?, ?, ?, ?)", bs)
        con.commit()
    except Exception as e:      # noqa: BLE001  names are nice to have
        log(f"  couldn't read collection names: {e}")
    check()
    if not from_db and uid:
        P(stage=STAGES[3], done=None, total=None)
        try:
            from .sources.jellyfin_api import read_played
            watched = read_played(client, uid)
            con.execute("CREATE TEMP TABLE IF NOT EXISTS watched(jf_id TEXT PRIMARY KEY)")
            con.execute("DELETE FROM watched")
            con.executemany("INSERT OR IGNORE INTO watched VALUES (?)", [(i,) for i in watched])
            con.execute("UPDATE titles SET played = (jf_id IN (SELECT jf_id FROM watched))")
            con.commit()
            log(f"  {len(watched):,} watched")
        except Exception as e:      # noqa: BLE001
            log(f"  couldn't read watched status: {e}")
        check()
    if not from_db:
        P(stage=STAGES[4], done=None, total=None)
        from .rename import process_pending
        try:
            n = process_pending(con, client, cfg, path.parent, log)
            if n:
                log(f"Finished {n} rename(s) in Jellyfin")
        except Exception as e:      # noqa: BLE001
            log(f"  couldn't finish pending renames: {e}")
        check()
    log("Parsing names, building sets, TV shows and the search index ...")
    post_process(con, progress=P, check=check)
    if latest:
        catalog.set_meta(con, "last_date_saved", latest)
    catalog.set_meta(con, "last_sync", sy.stamp)
    con.commit()
    counts = dict(con.execute("SELECT status, count(*) FROM titles GROUP BY status").fetchall())
    result.update({"status": counts, "seconds": round(time.time() - t0, 1), "catalog": str(path)})
    return result


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Sync Jellyfin into the local catalog.")
    ap.add_argument("--from-db", help="read a backup COPY of Jellyfin's library.db instead of the API")
    ap.add_argument("--full", action="store_true", help="re-read everything")
    ap.add_argument("--catalog", help="catalog file (default: data/catalog.db)")
    ap.add_argument("--assume-online", action="store_true", help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    cfg = load_config()
    try:
        res = run(cfg, args.from_db, args.full, args.assume_online, args.catalog)
    except SyncBusy as e:
        print(e)
        return 1
    except (SyncCancelled, KeyboardInterrupt):
        print("Stopped. Everything read so far is kept; the next sync carries on from there.")
        return 1
    print(res)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


def refresh_one(con, cfg: dict, rec) -> int:
    """Store one freshly read Jellyfin item and redo its parsing, flags and search entry."""
    sy = Syncer(con, cfg.get("media_roots"))
    sy.add(rec)
    tid = con.execute("SELECT id FROM titles WHERE jf_id = ?", (rec.jf_id,)).fetchone()[0]
    post_process(con, [tid])
    con.commit()
    return tid
