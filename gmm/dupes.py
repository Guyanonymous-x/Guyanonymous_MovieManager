"""Find copies of the same film, compare them, and set aside the ones you don't want.

"Removing" never deletes: the copy is moved to a "!Removed by Movie Manager"
folder on the same drive (instant, no extra space), Jellyfin is told it's
gone, and it can be restored. You empty that folder yourself when sure.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
from collections import Counter, defaultdict

from .rename import folder_is_dedicated, sidecars, split_part

HOLD_DIR = "!Removed by Movie Manager"
SOURCE_RE = re.compile(r"(?i)\b(remux|blu-?ray|bdrip|brrip|web-?dl|webrip|web|hdtv|dvdrip|dvd|hdrip|vhs)\b")
SOURCE_RANK = {"remux": 7, "bluray": 6, "blu-ray": 6, "bdrip": 5, "brrip": 5, "web-dl": 4, "webdl": 4,
               "webrip": 3, "web": 3, "hdrip": 2, "hdtv": 2, "dvdrip": 1, "dvd": 1, "vhs": 0}
RES_RANK = {"2160p": 6, "1440p": 5, "1080p": 4, "720p": 3, "576p": 2, "540p": 2, "480p": 1}


def _norm(s: str) -> str:
    s = re.sub(r"[^a-z0-9]+", " ", (s or "").lower())
    return " ".join(w for w in s.split() if w not in ("the", "a", "an", "and"))


# ------------------------------------------------------------------ grouping
_PLACEHOLDER = re.compile(r"^\s*(season\s*\d+\s*,\s*)?episode\s*\d+\s*$", re.I)

def find_groups(con) -> list[dict]:
    """Groups of 2+ copies. A copy is one file, or all parts of one split film."""
    rows = con.execute(
        """SELECT jf_id, name, year, imdb_id, tmdb_id, p_title, p_year, p_imdb_id, path, folder, file_name,
                  size_bytes, resolution, status, drive, p_edition
           FROM titles WHERE kind = 'movie' AND in_library = 1 AND status != 'removed'""").fetchall()
    copies: dict[tuple, dict] = {}
    for r in rows:
        base, part = split_part(os.path.splitext(r["file_name"] or "")[0])
        key = (r["folder"].lower(), base.lower()) if part is not None else ("file", r["jf_id"])
        c = copies.setdefault(key, {"ids": [], "size": 0, "row": r, "part": part})
        c["ids"].append(r["jf_id"])
        c["size"] += r["size_bytes"] or 0
        if part is not None and (c["part"] is None or part < c["part"]):
            c["row"], c["part"] = r, part        # a split film is judged by its first part
    # union-find over copies sharing an ID or a (name, year)
    parent = {k: k for k in copies}

    def find(k):
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k

    first = {}
    for k, c in copies.items():
        r = c["row"]
        keys = []
        if r["p_imdb_id"]:
            # an IMDb ID written in the file name wins: Jellyfin's match may be wrong
            keys.append("i:" + r["p_imdb_id"])
        elif not _PLACEHOLDER.match(r["name"] or ""):   # "Season 2, Episode 2" = Jellyfin guessed a TV episode
            if r["imdb_id"]:
                keys.append("i:" + r["imdb_id"])
            if r["tmdb_id"]:
                keys.append("t:" + r["tmdb_id"])
        if not keys:                         # unidentified: fall back to name + year from the file name
            title, year = r["p_title"] or r["name"], r["p_year"]   # a year from the file name, not Jellyfin's guess
            if title and year:
                keys.append(f"n:{_norm(title)}:{year}")
        for kk in keys:
            if kk in first:
                a, b = find(first[kk]), find(k)
                if a != b:
                    parent[b] = a
            else:
                first[kk] = k
    groups = defaultdict(list)
    for k in copies:
        groups[find(k)].append(copies[k])
    # Episodes of a show filed as movies all carry the show's ID. When most copies in a group have
    # different titles of their own, split it by those titles so only real repeats remain.
    for root, members in list(groups.items()):
        titles = [_norm(m["row"]["p_title"] or "") + "|" + _norm(m["row"]["name"] or "") for m in members]
        if len(members) >= 5 and len(set(titles)) >= 0.6 * len(members):
            del groups[root]
            for m, t in zip(members, titles):
                groups[(root, t)].append(m)
    out = []
    for members in groups.values():
        if len(members) < 2:
            continue
        ids = sorted(i for m in members for i in m["ids"])
        sizes = [m["size"] for m in members]
        r0 = max(members, key=lambda m: m["size"])["row"]
        common = Counter((m["row"]["name"], m["row"]["year"]) for m in members).most_common(1)[0][0]
        out.append({
            "key": hashlib.sha1(",".join(ids).encode()).hexdigest()[:16],
            "ids": ids, "jf_ids": [m["row"]["jf_id"] for m in members],
            "title": common[0], "year": common[1] or r0["p_year"],
            "copies": len(members), "size": sum(sizes), "free": sum(sizes) - max(sizes),
            "resolutions": sorted({m["row"]["resolution"] or "?" for m in members},
                                  key=lambda x: -RES_RANK.get(x, 0)),
            "drives": sorted({m["row"]["drive"] for m in members}),
            "offline": sum(1 for m in members if m["row"]["status"] != "online"),
            "by_id": any(m["row"]["imdb_id"] or m["row"]["tmdb_id"] for m in members),
            "editions": len({(m["row"]["p_edition"] or "").lower() for m in members}) > 1,
            "names_differ": _names_differ([m["row"]["p_title"] or m["row"]["name"] for m in members]),
            "poster": r0["jf_id"],
        })
    return out


def _names_differ(names: list[str]) -> bool:
    """True when the file names suggest different films (Jellyfin may have matched them wrongly)."""
    import difflib
    ns = [_norm(n) for n in names if n]
    for i in range(len(ns)):
        for j in range(i + 1, len(ns)):
            a, b = ns[i], ns[j]
            if a and b and a not in b and b not in a and difflib.SequenceMatcher(None, a, b).ratio() < 0.6:
                return True
    return False


def group_signature(ids: list[str]) -> str:
    return hashlib.sha1(",".join(sorted(ids)).encode()).hexdigest()[:16]


# ------------------------------------------------------------------ comparing
def _source(path: str) -> str | None:
    m = SOURCE_RE.search(os.path.basename(os.path.dirname(path)) + " " + os.path.basename(path))
    return m.group(1) if m else None


def compare(con, jf_ids: list[str]) -> dict:
    """Side-by-side details for each copy, the best value per row, and a suggestion."""
    copies = []
    for jf in jf_ids:
        t = con.execute("SELECT * FROM titles WHERE jf_id = ?", (jf,)).fetchone()
        if not t:
            continue
        t = dict(t)
        folder, fname = os.path.dirname(t["path"]), os.path.basename(t["path"])
        base, part = split_part(os.path.splitext(fname)[0])
        parts = []
        if part is not None:
            parts = [dict(r) for r in con.execute(
                "SELECT jf_id, file_name, size_bytes, runtime_min FROM titles WHERE folder = ? AND kind='movie'",
                (t["folder"],)) if split_part(os.path.splitext(r["file_name"])[0])[0].lower() == base.lower()]
        size = sum(p["size_bytes"] or 0 for p in parts) if parts else (t["size_bytes"] or 0)
        runtime = sum(p["runtime_min"] or 0 for p in parts) if parts else t["runtime_min"]
        src = _source(t["path"])
        removed = con.execute("SELECT value FROM custom_values WHERE jf_id = ? AND field = 'removed_to'", (jf,)).fetchone()
        copies.append({
            "jf_id": jf, "name": t["name"], "year": t["year"], "imdb_id": t["imdb_id"], "tmdb_id": t["tmdb_id"],
            "path": t["path"], "folder": t["folder"], "file_name": fname, "drive": t["drive"], "status": t["status"],
            "parts": len(parts) or 1, "size": size, "runtime": runtime,
            "resolution": t["resolution"], "width": t["width"], "height": t["height"],
            "video_codec": t["video_codec"], "hdr": t["hdr"], "audio_channels": t["audio_channels"],
            "audio_langs": (t["audio_langs"] or "").split(), "sub_langs": (t["sub_langs"] or "").split(),
            "has_subtitles": bool(t["has_subtitles"]), "edition": t["p_edition"], "is_3d": bool(t["is_3d"]),
            "source": src, "added": (t["date_added"] or "")[:10], "played": bool(t["played"]),
            "review": t["review"], "bitrate": round(size * 8 / (runtime * 60) / 1e6, 1) if size and runtime else None,
            "removed_to": removed[0] if removed else None,
        })
    best = {}

    def mark(field, key, higher=True):
        vals = [(key(c), c["jf_id"]) for c in copies if key(c) is not None]
        if len({v for v, _ in vals}) > 1:
            top = max(v for v, _ in vals) if higher else min(v for v, _ in vals)
            best[field] = [j for v, j in vals if v == top]
    mark("resolution", lambda c: RES_RANK.get(c["resolution"]))
    mark("hdr", lambda c: 1 if c["hdr"] else 0)
    mark("audio_channels", lambda c: c["audio_channels"])
    mark("bitrate", lambda c: c["bitrate"])
    mark("source", lambda c: SOURCE_RANK.get((c["source"] or "").lower().replace("-", "")) if c["source"] else None)
    mark("subtitles", lambda c: len(c["sub_langs"]) + (1 if c["has_subtitles"] else 0))
    mark("runtime", lambda c: c["runtime"])
    mark("status", lambda c: 1 if c["status"] == "online" else 0)

    def rank(c):
        return (c["status"] != "removed", RES_RANK.get(c["resolution"], 0), 1 if c["hdr"] else 0,
                SOURCE_RANK.get((c["source"] or "").lower().replace("-", ""), 2), c["audio_channels"] or 0,
                len(c["sub_langs"]), c["bitrate"] or 0)
    live = [c for c in copies if not c["removed_to"]]
    suggest = max(live, key=rank)["jf_id"] if live else None
    return {"copies": copies, "best": best, "suggest": suggest}


# ------------------------------------------------------------------ setting aside / restoring
def _unique(path: str) -> str:
    if not os.path.exists(path):
        return path
    root, ext = os.path.splitext(path)
    n = 2
    while os.path.exists(f"{root} ({n}){ext}"):
        n += 1
    return f"{root} ({n}){ext}"


def set_aside(t: dict, library_roots: list[str], part_files: list[str] | None = None,
              hold_root: str | None = None) -> dict:
    """Move a copy (its folder if it's the movie's own, else its files) to the holding folder
    at the top of the same drive (``hold_root`` overrides that, for tests)."""
    path = t["path"]
    if not os.path.isfile(path):
        raise OSError("The drive is off or the file isn't there.")
    folder = os.path.dirname(path)
    drive = hold_root or (os.path.splitdrive(path)[0] + os.sep)
    if drive in ("", os.sep) and not hold_root:
        raise OSError("Can't tell which drive this is on.")
    hold = os.path.join(drive, HOLD_DIR)
    rel = os.path.relpath(folder, drive)
    files = part_files or [os.path.basename(path)]
    dedicated, _ = folder_is_dedicated(folder, t, library_roots, len(files))
    moved = []
    if dedicated:
        dest = _unique(os.path.join(hold, rel))
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        os.rename(folder, dest)
        moved.append({"from": folder, "to": dest})
    else:
        destdir = os.path.join(hold, rel)
        os.makedirs(destdir, exist_ok=True)
        names = list(files)
        for f in files:
            names += sidecars(folder, os.path.splitext(f)[0], f)
        try:
            for n in dict.fromkeys(names):
                src, dst = os.path.join(folder, n), _unique(os.path.join(destdir, n))
                os.rename(src, dst)
                moved.append({"from": src, "to": dst})
        except OSError:
            for m in reversed(moved):
                os.rename(m["to"], m["from"])
            raise
    with open(os.path.join(hold, "Removed by Movie Manager.txt"), "a", encoding="utf-8", newline="\r\n") as fh:
        fh.write(f"{dt.datetime.now():%Y-%m-%d %H:%M}  {t.get('name')} ({t.get('year') or '?'})\n")
        for m in moved:
            fh.write(f"  {m['from']}\n    moved to {m['to']}\n")
        fh.write("\n")
    return {"moved": moved, "dedicated": dedicated}


def restore(moved: list[dict]) -> None:
    for m in reversed(moved):
        if os.path.exists(m["from"]):
            raise OSError(f"Something is already at {m['from']}.")
    for m in reversed(moved):
        os.makedirs(os.path.dirname(m["from"]), exist_ok=True)
        os.rename(m["to"], m["from"])


def dump(obj) -> str:
    return json.dumps(obj)
