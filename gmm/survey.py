"""Read-only survey of media folders.

Walks the media roots, parses every video folder and file name, and writes
a CSV plus a summary into the data folder. It only reads directory listings
and file sizes: nothing on the media drives is opened, renamed or changed.

Usage (from the project folder)::

    python -m gmm.survey                      # roots from config.json
    python -m gmm.survey --root "X:\\Movies" --root "Y:\\TV"
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import os
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

from .config import data_dir, load_config
from .naming import DVD_STRUCTURE_RE, VIDEO_EXTENSIONS, format_name, parse_path
from .jellyfin_db import iter_items, resolution_from_size

SUBTITLE_EXTENSIONS = {".srt", ".sub", ".idx", ".ass", ".ssa", ".vtt", ".sup", ".smi"}
IMAGE_NAMES = {"poster", "folder", "cover", "fanart", "backdrop", "banner", "clearlogo", "landscape", "thumb"}
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".tbn"}
SKIP_DIRS = {"$recycle.bin", "system volume information", "recycler", ".trash", "@eadir", "#recycle"}
SAMPLE_MIN_BYTES = 150 * 1024 * 1024  # files smaller than this called "sample" are skipped

CSV_FIELDS = [
    "root", "folder", "file", "size_gb", "kind", "title", "year", "series", "series_number",
    "year_end", "subtitle", "order_prefix", "edition", "edition_key", "resolution", "is_3d", "three_d_format",
    "imdb_id", "tmdb_id", "season", "episode", "episode_end", "episode_title", "source",
    "video_codec", "hdr", "audio", "tags", "warnings", "subtitle_files", "has_nfo", "images",
    "matches_template", "suggested_name",
]

JF_FIELDS = [
    "jf_kind", "jf_extra_type", "jf_name", "jf_original_title", "jf_year", "jf_runtime_min",
    "jf_imdb_id", "jf_tmdb_id", "jf_tmdb_collection", "jf_genres", "jf_locked",
    "jf_resolution", "identified", "year_check", "imdb_check", "resolution_check", "in_current_library",
    "review_reasons",
]

_WIN_SPLIT = __import__("re").compile(r"[\\/]")


def _split_win_path(path: str):
    parts = [x for x in _WIN_SPLIT.split(path) if x]
    root = parts[0] + "\\" if parts and parts[0].endswith(":") else ""
    file = parts[-1] if parts else ""
    folder_parts = parts[1:-1] if root else parts[:-1]
    return root, "\\".join(folder_parts), (folder_parts[-1] if folder_parts else None), file


def survey_jellyfin_db(db_path: str, movie_template: str, series_template: str,
                       library_roots: list[str] | None = None):
    """Survey from a copy of Jellyfin's database: no access to the media drives needed."""
    items = [it for it in iter_items(db_path)
             if Path(_split_win_path(it.path)[3]).suffix.lower() in VIDEO_EXTENSIONS]
    per_folder = Counter(_split_win_path(it.path)[1].lower() for it in items if not it.extra_type)
    lib = tuple(r.lower().rstrip("\\") + "\\" for r in (library_roots or []))
    rows = []
    for it in items:
        root, folder, last_folder, file = _split_win_path(it.path)
        in_lib = (not lib) or it.path.lower().startswith(lib)
        shared = per_folder[folder.lower()] > 1 and not DVD_STRUCTURE_RE.match(file)
        p = parse_path(last_folder, file, shared_folder=shared)
        tmpl = series_template if p.kind == "episode" else movie_template
        suggested = format_name(p, tmpl) if p.title else ""
        jf_res = resolution_from_size(it.width, it.height)

        reasons = [] if in_lib else ["not in any current library folder (likely a leftover entry)"]
        if it.extra_type:
            year_check = imdb_check = res_check = "extra"
        else:
            if p.year and it.year:
                d = abs(p.year - it.year)
                year_check = "match" if d == 0 else ("off by 1" if d == 1 else f"differs by {d}")
                if d > 1:
                    reasons.append(f"year {p.year} in name, Jellyfin matched {it.year}")
            elif p.year:
                year_check = "jellyfin has no year"
            elif it.year:
                year_check = "no year in name"
            else:
                year_check = "no year either"
            if p.imdb_id and it.imdb_id:
                imdb_check = "match" if p.imdb_id == it.imdb_id else "differs"
                if imdb_check == "differs":
                    reasons.append(f"IMDb {p.imdb_id} in name, Jellyfin matched {it.imdb_id}")
            elif p.imdb_id:
                imdb_check = "only in name"
            elif it.imdb_id:
                imdb_check = "only in jellyfin"
            else:
                imdb_check = "none"
            low = it.path.lower()
            if "\\game\\" in low or "\\images\\" in low or "\\renpy\\" in low:
                reasons.append("looks like a game or app asset, not a film")
            elif it.runtime_min is not None and it.runtime_min < 5 and p.kind != "episode":
                reasons.append(f"very short ({it.runtime_min} min)")
            if p.kind != "episode" and not it.identified:
                reasons.append("not identified")
            if p.resolution and jf_res:
                res_check = "match" if p.resolution == jf_res else f"name {p.resolution}, file {jf_res}"
            else:
                res_check = ""
            reasons.extend(p.warnings)

        row = p.to_dict()
        row.update({
            "root": root, "folder": folder, "file": file,
            "size_gb": round((it.size or 0) / 1024 ** 3, 2),
            "audio": " ".join(p.audio), "tags": " ".join(p.tags), "warnings": "; ".join(p.warnings),
            "subtitle_files": "", "has_nfo": "", "images": "",
            "matches_template": Path(file).stem == suggested, "suggested_name": suggested,
            "jf_kind": it.kind, "jf_extra_type": it.extra_type or "", "jf_name": it.name,
            "jf_original_title": it.original_title or "", "jf_year": it.year or "",
            "jf_runtime_min": it.runtime_min or "", "jf_imdb_id": it.imdb_id or "",
            "jf_tmdb_id": it.tmdb_id or "", "jf_tmdb_collection": it.tmdb_collection or "",
            "jf_genres": it.genres or "", "jf_locked": it.locked, "jf_resolution": jf_res or "",
            "identified": it.identified, "year_check": year_check, "imdb_check": imdb_check,
            "resolution_check": res_check, "in_current_library": in_lib,
            "review_reasons": "; ".join(reasons),
        })
        rows.append({k: row.get(k, "") for k in CSV_FIELDS + JF_FIELDS})
    return rows


def _walk(root: Path):
    """Yield (dirpath, dirnames, filenames) without following links."""
    stack = [root]
    while stack:
        d = stack.pop()
        try:
            with os.scandir(d) as it:
                entries = list(it)
        except (PermissionError, FileNotFoundError, OSError) as e:
            print(f"  skipped (cannot read): {d} ({e.__class__.__name__})", file=sys.stderr)
            continue
        dirs, files = [], []
        for e in entries:
            try:
                if e.is_dir(follow_symlinks=False):
                    if e.name.lower() not in SKIP_DIRS and not e.name.startswith("."):
                        dirs.append(e)
                elif e.is_file(follow_symlinks=False):
                    files.append(e)
            except OSError:
                continue
        yield d, dirs, files
        stack.extend(Path(x.path) for x in sorted(dirs, key=lambda x: x.name.lower(), reverse=True))


def survey(roots: list[str], movie_template: str, series_template: str):
    rows = []
    for root in roots:
        rp = Path(root)
        if not rp.exists():
            print(f"  root not found, skipped: {root}", file=sys.stderr)
            continue
        print(f"Scanning {root} ...", file=sys.stderr)
        for d, _dirs, files in _walk(rp):
            videos = [f for f in files if Path(f.name).suffix.lower() in VIDEO_EXTENSIONS]
            if not videos:
                continue
            others = [f.name for f in files if f not in videos]
            subs = [n for n in others if Path(n).suffix.lower() in SUBTITLE_EXTENSIONS]
            has_nfo = any(n.lower().endswith(".nfo") for n in others)
            images = sorted({Path(n).stem.lower().split("-")[-1] for n in others
                             if Path(n).suffix.lower() in IMAGE_EXTENSIONS
                             and Path(n).stem.lower().split("-")[-1] in IMAGE_NAMES})
            folder = d.name if d != rp else ""
            for f in videos:
                try:
                    size = f.stat(follow_symlinks=False).st_size
                except OSError:
                    size = 0
                if "sample" in f.name.lower() and size < SAMPLE_MIN_BYTES:
                    continue
                p = parse_path(folder or None, f.name, shared_folder=len(videos) > 1)
                tmpl = series_template if p.kind == "episode" else movie_template
                suggested = format_name(p, tmpl) if p.title else ""
                stem = Path(f.name).stem
                row = p.to_dict()
                row.update({
                    "root": root,
                    "folder": str(d.relative_to(rp)) if d != rp else "",
                    "file": f.name,
                    "size_gb": round(size / 1024 ** 3, 2),
                    "audio": " ".join(p.audio),
                    "tags": " ".join(p.tags),
                    "warnings": "; ".join(p.warnings),
                    "subtitle_files": len(subs),
                    "has_nfo": has_nfo,
                    "images": " ".join(images),
                    "matches_template": stem == suggested,
                    "suggested_name": suggested,
                })
                rows.append({k: row.get(k, "") for k in CSV_FIELDS})
    return rows


def summarise(rows: list[dict]) -> dict:
    rows_all = rows
    rows = [r for r in rows if r.get("in_current_library", True) is not False and not r.get("jf_extra_type")]
    kinds = Counter(r["kind"] for r in rows)
    movies = [r for r in rows if r["kind"] == "movie"]
    eps = [r for r in rows if r["kind"] == "episode"]
    dup = defaultdict(list)
    for r in movies:
        if r["title"] and r["year"] and "disc structure" not in r["warnings"]:
            dup[(r["title"].lower(), r["year"], (r["edition_key"] or "").lower(), r["resolution"] or "")].append(r)
    # same title + year + edition + resolution in more than one folder
    dups = {k: v for k, v in dup.items() if len({(r["root"], r["folder"]) for r in v}) > 1}
    jf = {}
    if rows_all and "jf_kind" in rows_all[0]:
        stale = [r for r in rows_all if r["in_current_library"] is False]
        main = rows
        jf = {
            "entries_outside_current_libraries": len(stale),
            "of_which_zero_size": sum(1 for r in stale if not r["size_gb"]),
            "extras_skipped": sum(1 for r in rows_all if r["jf_extra_type"]),
            "identified": sum(1 for r in main if r["identified"]),
            "not_identified": sum(1 for r in main if not r["identified"]),
            "not_identified_movies": sum(1 for r in main if not r["identified"] and r["kind"] != "episode"),
            "not_identified_episode_files": sum(1 for r in main if not r["identified"] and r["kind"] == "episode"),
            "year_check": dict(Counter(r["year_check"] for r in main).most_common()),
            "imdb_check": dict(Counter(r["imdb_check"] for r in main).most_common()),
            "resolution_label_wrong": sum(1 for r in main if r["resolution_check"].startswith("name")),
            "files_needing_review": sum(1 for r in main if r["review_reasons"]),
            "by_drive": dict(sorted(Counter(r["root"] for r in main).items())),
        }
    return {
        "jellyfin": jf,
        "generated": dt.datetime.now().isoformat(timespec="seconds"),
        "video_files": len(rows),
        "by_kind": dict(kinds),
        "total_size_tb": round(sum(r["size_gb"] for r in rows) / 1024, 2),
        "movies": {
            "with_year": sum(1 for r in movies if r["year"]),
            "without_year": sum(1 for r in movies if not r["year"]),
            "with_imdb_id_in_name": sum(1 for r in movies if r["imdb_id"]),
            "with_edition": sum(1 for r in movies if r["edition"]),
            "with_watch_order_prefix": sum(1 for r in movies if r["order_prefix"]),
            "in_numbered_series": sum(1 for r in movies if r["series"]),
            "3d": sum(1 for r in movies if r["is_3d"]),
            "with_nfo": sum(1 for r in movies if r["has_nfo"]),
            "matching_template": sum(1 for r in movies if r["matches_template"]),
            "possible_duplicates": sum(len(v) for v in dups.values()),
        },
        "episodes": {
            "shows": len({(r["title"].lower(), r["year"]) for r in eps}),
            "without_year": sum(1 for r in eps if not r["year"]),
        },
        "resolutions": dict(Counter(r["resolution"] or "unknown" for r in rows).most_common()),
        "editions": dict(Counter(r["edition_key"] or r["edition"] for r in movies if r["edition"]).most_common()),
        "flagged": sum(1 for r in rows if r.get("review_reasons", r["warnings"])),
        "warning_types": dict(Counter(w.split(" ")[0] + " " + w.split(" ")[1] if " " in w else w
                                      for r in rows for w in (r["warnings"].split("; ") if r["warnings"] else [])).most_common()),
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Read-only survey of media folder and file names.")
    ap.add_argument("--root", action="append", help="media folder to scan (repeatable)")
    ap.add_argument("--config", help="path to config.json")
    ap.add_argument("--out", help="output folder (default: the data folder)")
    ap.add_argument("--jellyfin-db", help="survey from a COPY of Jellyfin's library.db instead of the drives")
    args = ap.parse_args(argv)

    cfg = load_config(args.config)
    roots = args.root or cfg.get("media_roots") or []
    if not roots and not args.jellyfin_db:
        print("No media folders given. Use --root or set media_roots in config.json.", file=sys.stderr)
        return 2
    naming = cfg.get("naming", {})
    mt = naming.get("movie_template", "{title} ({year}){ edition}{ [resolution]}")
    st = naming.get("series_template", "{title} ({year}) S{season:02}E{episode:02}{ [resolution]}")

    t0 = time.time()
    rows = (survey_jellyfin_db(args.jellyfin_db, mt, st, cfg.get("media_roots"))
            if args.jellyfin_db else survey(roots, mt, st))
    fields = CSV_FIELDS + (JF_FIELDS if args.jellyfin_db else [])
    out = Path(args.out) if args.out else data_dir(cfg)
    out.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M")
    csv_path = out / f"survey-{stamp}.csv"
    with open(csv_path, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    if args.jellyfin_db:
        review = [r for r in rows if r["review_reasons"] and r["in_current_library"] is not False
                  and not r["jf_extra_type"]]
        order = {"year": 0, "IMDb": 1, "not": 2}
        review.sort(key=lambda r: (order.get(r["review_reasons"].split(" ")[0], 3),
                                   r["root"], r["folder"].lower(), r["file"].lower()))
        cols = ["review_reasons", "root", "folder", "file", "title", "year", "jf_name", "jf_year",
                "jf_imdb_id", "jf_runtime_min", "resolution", "jf_resolution", "size_gb"]
        rpath = out / f"review-{stamp}.csv"
        with open(rpath, "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
            w.writeheader()
            w.writerows(review)
    summary = summarise(rows)
    summary["seconds"] = round(time.time() - t0, 1)
    json_path = out / f"survey-{stamp}.json"
    json_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))
    print(f"\nWrote {csv_path}\n      {json_path}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
