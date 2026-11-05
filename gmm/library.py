"""Build movie sets and TV shows from what's in the catalog.

Sets come from two places:
  - TMDB collections (Jellyfin stores each film's collection id);
  - the user's own folders named "Something (Collection)", in folder order,
    which is the user's chosen watch order.

TV shows are built from folders and file names, because the episodes sit in
a Movies library where Jellyfin treats each one as a film.
"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from pathlib import PureWindowsPath

FOLDER_SET_RE = re.compile(r"\((?:[\w ]+ )?Collection\)", re.I)
SEASON_DIR_RE = re.compile(
    r"^(?:season|series|staffel|saison|s)\s*\.?\s*\d{1,2}\b.*$|^specials?$|^extras?$|^dis[ck]\s*\d+$|^cd\s*\d+$", re.I)
SEASON_NUM_RE = re.compile(r"^(?:season|series|staffel|saison|s)\s*\.?\s*(\d{1,2})\b", re.I)


def clean_set_name(folder: str) -> str:
    n = FOLDER_SET_RE.sub("", folder)
    n = re.sub(r"^[!.#\s]+", "", n)                # "!!.Marvel" -> "Marvel"
    n = re.sub(r"\s{2,}", " ", n).strip(" -._")
    return n or folder


def norm_key(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def build_sets(con) -> dict:
    con.execute("DELETE FROM set_members")
    keep_tmdb_parts = {k: (p, f, t) for k, p, f, t in con.execute(
        "SELECT key, parts_json, fetched_at, total FROM sets WHERE source='tmdb'")}
    con.execute("DELETE FROM sets")
    names = {k: (n, o) for k, n, o in con.execute("SELECT tmdb_collection, name, overview FROM collection_names")}

    # TMDB collections
    groups = defaultdict(list)
    for tid, coll, year, name, imdb, status in con.execute(
            """SELECT id, tmdb_collection, COALESCE(year, p_year), name, COALESCE(imdb_id, tmdb_id, jf_id), status
               FROM titles WHERE tmdb_collection IS NOT NULL AND in_library = 1 AND kind = 'movie'"""):
        groups[coll].append((tid, year, name, imdb, status))
    for coll, members in groups.items():
        members.sort(key=lambda m: (m[1] or 9999, m[2]))
        nm, ov = names.get(coll, (None, None))
        if not nm:
            nm = common_prefix_name([m[2] for m in members]) or f"TMDB collection {coll}"
        parts, fetched, total = keep_tmdb_parts.get(coll, (None, None, None))
        cur = con.execute(
            """INSERT INTO sets(source, key, name, overview, owned, total, online, poster_jf_id, parts_json, fetched_at)
               VALUES ('tmdb', ?, ?, ?, ?, ?, ?, (SELECT jf_id FROM titles WHERE id = ?), ?, ?)""",
            (coll, nm, ov, len({m[3] for m in members}), total,
             len({m[3] for m in members if m[4] == "online"}), members[0][0], parts, fetched))
        con.executemany("INSERT OR IGNORE INTO set_members VALUES (?, ?, ?)",
                        [(cur.lastrowid, m[0], i) for i, m in enumerate(members)])

    # the user's own collection folders (deepest "(Collection)" folder wins)
    fgroups = defaultdict(list)
    fnames = {}
    for tid, folder, path, imdb, status in con.execute(
            """SELECT id, folder, path, COALESCE(imdb_id, tmdb_id, jf_id), status FROM titles
               WHERE in_library = 1 AND kind = 'movie' ORDER BY lower(path)"""):
        parts = PureWindowsPath(folder).parts
        hit = [p for p in parts if FOLDER_SET_RE.search(p)]
        if not hit:
            continue
        name = clean_set_name(hit[-1])
        key = norm_key(name)
        fnames.setdefault(key, name)
        fgroups[key].append((tid, path, imdb, status))
    for key, members in fgroups.items():
        cur = con.execute(
            """INSERT INTO sets(source, key, name, owned, online, poster_jf_id)
               VALUES ('folder', ?, ?, ?, ?, (SELECT jf_id FROM titles WHERE id = ?))""",
            (key, fnames[key], len({m[2] for m in members}), len({m[2] for m in members if m[3] == "online"}),
             members[0][0]))
        con.executemany("INSERT OR IGNORE INTO set_members VALUES (?, ?, ?)",
                        [(cur.lastrowid, m[0], i) for i, m in enumerate(members)])
    return {"tmdb_sets": len(groups), "folder_sets": len(fgroups)}


def common_prefix_name(names: list[str]) -> str | None:
    if len(names) < 2:
        return None
    words = [n.split() for n in names]
    out = []
    for ws in zip(*words):
        if len({w.lower() for w in ws}) == 1:
            out.append(ws[0])
        else:
            break
    s = " ".join(out).strip(" :-")
    return f"{s} (collection)" if len(s) >= 3 else None


def show_folder(folder: str) -> tuple[str, int | None]:
    """Strip trailing season/disc folders: returns (show folder, season from folder)."""
    p = PureWindowsPath(folder)
    season = None
    while p.name and SEASON_DIR_RE.match(p.name.strip()):
        m = SEASON_NUM_RE.match(p.name.strip())
        if m and season is None:
            season = int(m.group(1))
        p = p.parent
    return str(p), season


def build_shows(con) -> dict:
    con.execute("UPDATE titles SET show_id = NULL")
    con.execute("DELETE FROM shows")
    rows = con.execute(
        """SELECT id, folder, p_title, p_year, p_season, p_episode, p_episode_end, status, jf_id,
                  COALESCE(sort_name, lower(name))
           FROM titles WHERE kind = 'episode' AND in_library = 1""").fetchall()
    by_folder = defaultdict(list)
    for r in rows:
        sf, fseason = show_folder(r[1])
        by_folder[sf.lower()].append((r, fseason, sf))
    # name each show folder, then merge folders that name the same show
    shows = defaultdict(list)
    meta = {}
    for sf, eps in by_folder.items():
        titles = Counter((e[0][2] or "").strip() for e in eps if e[0][2])
        years = Counter(e[0][3] for e in eps if e[0][3])
        name = titles.most_common(1)[0][0] if titles else PureWindowsPath(eps[0][2]).name
        year = years.most_common(1)[0][0] if years else None
        key = norm_key(name) + (f" {year}" if year else "")
        shows[key].extend(eps)
        if key not in meta or len(eps) > meta[key][2]:
            meta[key] = (name, year, len(eps), eps[0][2])
    stats = {"shows": 0, "gaps": 0}
    for key, eps in shows.items():
        name, year, _, folder = meta[key]
        have = defaultdict(Counter)
        online = set()
        for r, fseason, _sf in eps:
            season = r[4] if r[4] is not None else (fseason if fseason is not None else 1)
            if r[5] is None:
                continue
            end = r[6] if r[6] and r[6] >= r[5] and r[6] - r[5] < 10 else r[5]
            for e in range(r[5], end + 1):
                have[season][e] += 1
                if r[7] == "online":
                    online.add((season, e))
        gaps = sum(len(set(range(1, max(c) + 1)) - set(c)) for s, c in have.items() if c and s != 0)
        dupes = sum(1 for c in have.values() for n in c.values() if n > 1)
        cur = con.execute(
            """INSERT INTO shows(key, name, year, folder, seasons, episodes, files, gaps, dupes, online, poster_jf_id)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (key, name, year, folder, len(have), sum(len(c) for c in have.values()), len(eps), gaps, dupes,
             len(online), eps[0][0][8]))
        con.executemany("UPDATE titles SET show_id = ? WHERE id = ?", [(cur.lastrowid, e[0][0]) for e in eps])
        stats["shows"] += 1
        stats["gaps"] += gaps
    return stats


def show_detail(con, show_id: int) -> dict | None:
    s = con.execute("SELECT * FROM shows WHERE id = ?", (show_id,)).fetchone()
    if not s:
        return None
    seasons = defaultdict(lambda: defaultdict(list))
    for r in con.execute(
            """SELECT jf_id, name, folder, p_season, p_episode, p_episode_end, p_episode_title, status,
                      resolution, runtime_min, path FROM titles WHERE show_id = ?
               ORDER BY p_season, p_episode, lower(path)""", (show_id,)):
        sf, fseason = show_folder(r["folder"])
        season = r["p_season"] if r["p_season"] is not None else (fseason if fseason is not None else 1)
        if r["p_episode"] is None:
            seasons[season]["unnumbered"].append(dict(r))
            continue
        end = r["p_episode_end"] if r["p_episode_end"] and r["p_episode_end"] >= r["p_episode"] else r["p_episode"]
        for e in range(r["p_episode"], end + 1):
            seasons[season][e].append(dict(r))
    out = []
    for sn in sorted(seasons):
        eps = seasons[sn]
        nums = sorted(k for k in eps if k != "unnumbered")
        top = max(nums) if nums else 0
        out.append({
            "season": sn,
            "episodes": [{"n": n, "files": eps.get(n, [])} for n in range(1, top + 1)] if sn != 0 else
                        [{"n": n, "files": eps[n]} for n in nums],
            "unnumbered": eps.get("unnumbered", []),
        })
    d = dict(s)
    d["season_list"] = out
    return d


def set_detail(con, set_id: int) -> dict | None:
    s = con.execute("SELECT * FROM sets WHERE id = ?", (set_id,)).fetchone()
    if not s:
        return None
    members = [dict(r) for r in con.execute(
        """SELECT t.jf_id, t.name, COALESCE(t.year, t.p_year) AS year, t.status, t.resolution, t.p_edition,
                  t.tmdb_id, t.imdb_id, t.drive, t.path, t.is_3d, m.ord
           FROM set_members m JOIN titles t ON t.id = m.title_id WHERE m.set_id = ? ORDER BY m.ord""", (set_id,))]
    d = dict(s)
    d["members"] = members
    missing = []
    if s["parts_json"]:
        owned = {m["tmdb_id"] for m in members if m["tmdb_id"]}
        for p in json.loads(s["parts_json"]):
            if str(p.get("tmdb_id")) not in owned:
                missing.append(p)
    d["missing"] = missing
    d.pop("parts_json", None)
    return d
