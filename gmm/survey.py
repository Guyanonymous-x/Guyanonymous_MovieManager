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
from .naming import VIDEO_EXTENSIONS, format_name, parse_path

SUBTITLE_EXTENSIONS = {".srt", ".sub", ".idx", ".ass", ".ssa", ".vtt", ".sup", ".smi"}
IMAGE_NAMES = {"poster", "folder", "cover", "fanart", "backdrop", "banner", "clearlogo", "landscape", "thumb"}
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".tbn"}
SKIP_DIRS = {"$recycle.bin", "system volume information", "recycler", ".trash", "@eadir", "#recycle"}
SAMPLE_MIN_BYTES = 150 * 1024 * 1024  # files smaller than this called "sample" are skipped

CSV_FIELDS = [
    "root", "folder", "file", "size_gb", "kind", "title", "year", "series", "series_number",
    "subtitle", "order_prefix", "edition", "edition_key", "resolution", "is_3d", "three_d_format",
    "imdb_id", "tmdb_id", "season", "episode", "episode_end", "episode_title", "source",
    "video_codec", "hdr", "audio", "tags", "warnings", "subtitle_files", "has_nfo", "images",
    "matches_template", "suggested_name",
]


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
                p = parse_path(folder or None, f.name)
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
    kinds = Counter(r["kind"] for r in rows)
    movies = [r for r in rows if r["kind"] == "movie"]
    eps = [r for r in rows if r["kind"] == "episode"]
    dup = defaultdict(list)
    for r in movies:
        if r["title"]:
            dup[(r["title"].lower(), r["year"], (r["edition_key"] or "").lower(), r["resolution"] or "")].append(r)
    dups = {k: v for k, v in dup.items() if len(v) > 1}
    return {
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
        "flagged": sum(1 for r in rows if r["warnings"]),
        "warning_types": dict(Counter(w.split(" ")[0] + " " + w.split(" ")[1] if " " in w else w
                                      for r in rows for w in (r["warnings"].split("; ") if r["warnings"] else [])).most_common()),
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Read-only survey of media folder and file names.")
    ap.add_argument("--root", action="append", help="media folder to scan (repeatable)")
    ap.add_argument("--config", help="path to config.json")
    ap.add_argument("--out", help="output folder (default: the data folder)")
    args = ap.parse_args(argv)

    cfg = load_config(args.config)
    roots = args.root or cfg.get("media_roots") or []
    if not roots:
        print("No media folders given. Use --root or set media_roots in config.json.", file=sys.stderr)
        return 2
    naming = cfg.get("naming", {})
    mt = naming.get("movie_template", "{title} ({year}){ edition}{ [resolution]}")
    st = naming.get("series_template", "{title} ({year}) S{season:02}E{episode:02}{ [resolution]}")

    t0 = time.time()
    rows = survey(roots, mt, st)
    out = Path(args.out) if args.out else data_dir(cfg)
    out.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M")
    csv_path = out / f"survey-{stamp}.csv"
    with open(csv_path, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=CSV_FIELDS)
        w.writeheader()
        w.writerows(rows)
    summary = summarise(rows)
    summary["seconds"] = round(time.time() - t0, 1)
    json_path = out / f"survey-{stamp}.json"
    json_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))
    print(f"\nWrote {csv_path}\n      {json_path}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
