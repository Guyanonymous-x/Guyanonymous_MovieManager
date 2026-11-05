"""Optional: complete movie sets from TMDB (The Movie Database).

With a free personal TMDB API key in config.json ("tmdb": {"api_key": ...}),
the app can learn every film in each TMDB collection, so a set shows
"3 of 5" and lists the two you don't have.

    python -m gmm.tmdb          # fetch sets not fetched in the last 180 days

TMDB's terms ask that its data isn't kept longer than six months, so sets
are refreshed after 180 days. This product uses the TMDB API but is not
endorsed or certified by TMDB.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import time
import urllib.error
import urllib.request

from . import catalog
from .config import data_dir, load_config

API = "https://api.themoviedb.org/3"
IMG = "https://image.tmdb.org/t/p/"
REFRESH_DAYS = 180


TMDB_BASE = API


def _get(path: str, key: str):
    headers = {"Accept": "application/json"}
    url = f"{API}{path}"
    if len(key) > 40:                      # a v4 "read access token"
        headers["Authorization"] = f"Bearer {key}"
    else:
        url += ("&" if "?" in url else "?") + "api_key=" + key
    req = urllib.request.Request(url, headers=headers)
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code == 429:
                time.sleep(2 + attempt * 2)
                continue
            if e.code == 404:
                return None
            raise
    return None


def parts_from_collection(data: dict) -> list[dict]:
    out = []
    for p in data.get("parts") or []:
        rd = p.get("release_date") or ""
        out.append({"tmdb_id": str(p.get("id")), "title": p.get("title"),
                    "year": int(rd[:4]) if rd[:4].isdigit() else None,
                    "poster": p.get("poster_path"), "released": bool(rd) and rd <= dt.date.today().isoformat()})
    out.sort(key=lambda p: (p["year"] or 9999, p["title"] or ""))
    return out


def fetch_sets(con, key: str, log=print, limit: int | None = None) -> int:
    cutoff = (dt.datetime.now() - dt.timedelta(days=REFRESH_DAYS)).isoformat(timespec="seconds")
    todo = con.execute("""SELECT id, key FROM sets WHERE source = 'tmdb'
                          AND (fetched_at IS NULL OR fetched_at < ?) ORDER BY owned DESC""", (cutoff,)).fetchall()
    if limit:
        todo = todo[:limit]
    log(f"{len(todo):,} sets to look up on TMDB")
    n = 0
    con.commit()
    for sid, coll in todo:
        data = _get(f"/collection/{coll}", key)      # network first, outside any write
        stamp = dt.datetime.now().isoformat(timespec="seconds")
        if data:
            parts = [p for p in parts_from_collection(data) if p["released"]]
            con.execute("UPDATE sets SET parts_json = ?, total = ?, fetched_at = ?, overview = COALESCE(overview, ?), "
                        "name = CASE WHEN name LIKE 'TMDB collection %' OR name LIKE '% (collection)' THEN ? ELSE name END "
                        "WHERE id = ?", (json.dumps(parts), len(parts), stamp, data.get("overview"),
                                         data.get("name"), sid))
        else:
            con.execute("UPDATE sets SET fetched_at = ? WHERE id = ?", (stamp, sid))
        con.commit()                                   # hold the write lock only for an instant
        n += 1
        if n % 100 == 0:
            log(f"  {n:,} / {len(todo):,}")
        time.sleep(0.03)
    con.commit()
    return n


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Complete movie sets from TMDB.")
    ap.add_argument("--limit", type=int)
    args = ap.parse_args(argv)
    cfg = load_config()
    key = (cfg.get("tmdb") or {}).get("api_key")
    if not key or "PASTE" in key:
        print('Add your TMDB API key to config.json: "tmdb": {"api_key": "..."}')
        return 1
    con = catalog.connect(data_dir(cfg) / "catalog.db")
    fetch_sets(con, key, limit=args.limit)
    con.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
