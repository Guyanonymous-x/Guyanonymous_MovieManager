"""Identify workbench: find the right film for a file and fix it in Jellyfin.

Candidates come from TMDB (rich details: runtime, director, cast) when a TMDB
key is set, otherwise from Jellyfin's own remote search. Applying a match
uses Jellyfin's official API (the same "Identify" Jellyfin's web page uses),
so Jellyfin downloads the new metadata itself. Every change is logged to
data/changes.jsonl and can be undone.
"""

from __future__ import annotations

import datetime as dt
import difflib
import json
import re
import urllib.parse
from pathlib import Path

from . import tmdb as tmdb_mod

IMDB_RE = re.compile(r"\b(tt\d{7,9})\b", re.I)
TMDB_URL_RE = re.compile(r"themoviedb\.org/movie/(\d+)", re.I)
TMDB_ID_RE = re.compile(r"^\s*(?:tmdb[:\s-]*)?(\d{1,8})\s*$", re.I)


def parse_query(text: str) -> dict:
    """'tt0076759' / an IMDb or TMDB link / 'tmdb 11' / 'Star Wars 1977' -> what to look up."""
    t = (text or "").strip()
    m = IMDB_RE.search(t)
    if m:
        return {"imdb": m.group(1).lower()}
    m = TMDB_URL_RE.search(t)
    if m:
        return {"tmdb": m.group(1)}
    m = TMDB_ID_RE.match(t)
    if m and t.lower().startswith("tmdb"):
        return {"tmdb": m.group(1)}
    year = None
    ym = re.search(r"(?:^|\s|\()((?:18|19|20)\d{2})\)?\s*$", t)
    if ym and ym.start() > 0:
        year = int(ym.group(1))
        t = t[: ym.start()].strip(" ([-")
    return {"title": t, "year": year}


def _norm(s: str) -> str:
    s = re.sub(r"[^a-z0-9]+", " ", (s or "").lower())
    return " ".join(w for w in s.split() if w not in ("the", "a", "an"))


def score(c: dict, want_title: str | None, want_year: int | None, file_runtime: float | None) -> float:
    """Higher is better. Year and runtime matter most; title similarity breaks ties."""
    sc = 0.0
    if want_year and c.get("year"):
        d = abs(c["year"] - want_year)
        sc += 40 if d == 0 else 25 if d == 1 else -10 * min(d, 6)
    if file_runtime and c.get("runtime"):
        r = abs(c["runtime"] - file_runtime) / max(c["runtime"], 1)
        sc += 30 if r <= 0.04 else 18 if r <= 0.1 else 5 if r <= 0.2 else -20
    if want_title:
        names = [c.get("title") or "", c.get("original_title") or ""]
        sim = max(difflib.SequenceMatcher(None, _norm(want_title), _norm(n)).ratio() for n in names)
        sc += 30 * sim
    sc += min((c.get("votes") or 0) / 2000, 3)     # a nudge toward known films
    return round(sc, 1)


def runtime_note(cand: float | None, file: float | None) -> str | None:
    if not cand or not file:
        return None
    r = abs(cand - file) / max(cand, 1)
    return "match" if r <= 0.04 else "close" if r <= 0.1 else "far"


# ------------------------------------------------------------------ TMDB
def _tmdb_details(key: str, tmdb_id: str) -> dict | None:
    d = tmdb_mod._get(f"/movie/{tmdb_id}?append_to_response=credits", key)
    if not d:
        return None
    rd = d.get("release_date") or ""
    crew = (d.get("credits") or {}).get("crew") or []
    cast = (d.get("credits") or {}).get("cast") or []
    return {
        "tmdb_id": str(d["id"]), "imdb_id": d.get("imdb_id") or None,
        "title": d.get("title"), "original_title": d.get("original_title") if d.get("original_title") != d.get("title") else None,
        "year": int(rd[:4]) if rd[:4].isdigit() else None, "release_date": rd or None,
        "runtime": d.get("runtime") or None, "overview": d.get("overview"),
        "poster": (tmdb_mod.IMG + "w185" + d["poster_path"]) if d.get("poster_path") else None,
        "directors": [c["name"] for c in crew if c.get("job") == "Director"][:3],
        "cast": [c["name"] for c in cast[:6]],
        "countries": [c.get("iso_3166_1") for c in d.get("production_countries") or []],
        "language": d.get("original_language"), "votes": d.get("vote_count"), "rating": d.get("vote_average"),
        "collection": (d.get("belongs_to_collection") or {}).get("name"),
        "source": "TMDB",
    }


def tmdb_candidates(key: str, query: dict, limit: int = 8) -> list[dict]:
    ids: list[str] = []
    if query.get("imdb"):
        f = tmdb_mod._get(f"/find/{query['imdb']}?external_source=imdb_id", key) or {}
        ids = [str(m["id"]) for m in f.get("movie_results") or []]
    elif query.get("tmdb"):
        ids = [query["tmdb"]]
    elif query.get("title"):
        q = urllib.parse.quote(query["title"])
        seen = []
        if query.get("year"):
            r = tmdb_mod._get(f"/search/movie?query={q}&primary_release_year={query['year']}&include_adult=true", key) or {}
            seen += [str(m["id"]) for m in r.get("results") or []][:4]
            r = tmdb_mod._get(f"/search/movie?query={q}&year={query['year']}&include_adult=true", key) or {}
            seen += [str(m["id"]) for m in r.get("results") or []][:3]
        r = tmdb_mod._get(f"/search/movie?query={q}&include_adult=true", key) or {}
        seen += [str(m["id"]) for m in r.get("results") or []][:8]
        ids = list(dict.fromkeys(seen))
    out = []
    for i in ids[:limit]:
        d = _tmdb_details(key, i)
        if d:
            out.append(d)
    return out


# ------------------------------------------------------------------ Jellyfin
def jellyfin_candidates(client, jf_id: str, query: dict) -> list[dict]:
    info = {"Name": query.get("title") or "", "ProviderIds": {}}
    if query.get("year"):
        info["Year"] = query["year"]
    if query.get("imdb"):
        info["ProviderIds"]["Imdb"] = query["imdb"]
    if query.get("tmdb"):
        info["ProviderIds"]["Tmdb"] = query["tmdb"]
    res = client.post("/Items/RemoteSearch/Movie", {"SearchInfo": info, "ItemId": jf_id,
                                                   "IncludeDisabledProviders": False}) or []
    out = []
    for r in res:
        pid = {k.lower(): v for k, v in (r.get("ProviderIds") or {}).items()}
        out.append({
            "tmdb_id": pid.get("tmdb"), "imdb_id": pid.get("imdb"), "title": r.get("Name"),
            "year": r.get("ProductionYear"), "overview": r.get("Overview"), "poster": r.get("ImageUrl"),
            "source": r.get("SearchProviderName") or "Jellyfin", "_raw": r,
        })
    return out


def apply_match(client, jf_id: str, cand: dict) -> None:
    """Tell Jellyfin which film this is (Jellyfin's own Identify)."""
    pids = {}
    if cand.get("tmdb_id"):
        pids["Tmdb"] = str(cand["tmdb_id"])
    if cand.get("imdb_id"):
        pids["Imdb"] = cand["imdb_id"]
    body = cand.get("_raw") or {
        "Name": cand.get("title"), "ProductionYear": cand.get("year"), "ProviderIds": pids,
        "SearchProviderName": "TheMovieDb",
    }
    body.setdefault("ProviderIds", pids)
    client.post(f"/Items/RemoteSearch/Apply/{jf_id}?ReplaceAllImages=true", body, expect_json=False)


# ------------------------------------------------------------------ change log
def log_change(path: Path, entry: dict) -> None:
    entry = {"time": dt.datetime.now().isoformat(timespec="seconds"), **entry}
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")


def last_change(path: Path, jf_id: str) -> dict | None:
    if not path.exists():
        return None
    last = None
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get("jf_id") == jf_id and e.get("action") == "apply":
            last = e
    return last


def newest_backup(dest: str | None):
    """(name, age in days) of the newest Jellyfin backup folder, or None."""
    if not dest:
        return None
    d = Path(dest)
    if not d.is_dir():
        return None
    folders = sorted((p for p in d.iterdir() if p.is_dir() and p.name.startswith("Jellyfin-backup-")),
                     key=lambda p: p.stat().st_mtime, reverse=True)
    if not folders:
        return None
    age = (dt.datetime.now().timestamp() - folders[0].stat().st_mtime) / 86400
    return folders[0].name, round(age, 1)
