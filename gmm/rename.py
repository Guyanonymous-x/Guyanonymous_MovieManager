"""Rename a movie's folder and files to match its (corrected) identity.

Safe by design:
- previews first; nothing is renamed on a drive that's off;
- never overwrites; if any step fails, the steps already done are undone;
- the folder is renamed only when it belongs to this one movie; in a
  shared folder (a collection, several films) only the files are renamed;
- files that belong to the movie (subtitles, its .nfo, its poster) follow it;
- a history file in the folder keeps the original names and every rename.

Jellyfin is then told about the new path, and once it has picked it up the
same match is applied to the new item (see ``process_pending``).
"""

from __future__ import annotations

import datetime as dt
import difflib
import json
import os
import re
import time
from pathlib import Path

from .naming import VIDEO_EXTENSIONS, ParsedName, format_name, parse_name

HISTORY_NAME = "Movie Manager rename history.txt"
DEFAULT_TEMPLATE = "{title} ({year}){ edition}{ [resolution]}"
MAX_PATH = 250
COLLECTION_RE = re.compile(r"\((?:[\w ]+ )?Collection\)|\(Series\)", re.I)


class RenameError(Exception):
    pass


# Split films: "Movie cd1", "Movie - part 2", "Movie.pt1", "Movie disc2", "Movie (1-2)", "Movie 1of2"
PART_RES = [
    re.compile(r"[\s._-]*[\(\[]?(?:cd|dvd|part|pt|dis[ck])[\s._-]*(\d{1,2})[\)\]]?$", re.I),
    re.compile(r"[\s._-]*\((\d{1,2})\s*-\s*\d{1,2}\)$"),
    re.compile(r"[\s._-]*\(?(\d{1,2})\s*of\s*\d{1,2}\)?$", re.I),
]


def split_part(stem: str) -> tuple[str, int | None]:
    """'Dead Again (1991) (2-2)' -> ('Dead Again (1991)', 2)."""
    for rx in PART_RES:
        m = rx.search(stem)
        if m and m.start() > 0:
            return stem[: m.start()].rstrip(" ._-"), int(m.group(1))
    return stem, None


def parts_of(folder: str, fname: str, ids_by_file: dict | None = None) -> list[tuple[int, str]]:
    """The other pieces of a split film in the same folder, as [(part number, file name)], or []."""
    base, n = split_part(os.path.splitext(fname)[0])
    if n is None:
        return []
    group = []
    for v in videos_in(folder):
        b, k = split_part(os.path.splitext(v)[0])
        if k is not None and b.lower() == base.lower():
            group.append((k, v))
    group.sort()
    ids = {(ids_by_file or {}).get(v) for _, v in group} - {None}
    if len(ids) > 1:                 # different films that happen to be "Part 1" and "Part 2"
        return []
    return group if len(group) >= 2 and len({k for k, _ in group}) == len(group) else []


# ------------------------------------------------------------------ proposing names
def clean_component(name: str) -> str:
    name = name.replace(":", " -").replace("?", "").replace("*", "")
    name = re.sub(r'[<>"/\\|]', " ", name)
    name = re.sub(r"[\x00-\x1f]", "", name)
    name = re.sub(r"\s{2,}", " ", name).strip()
    return name.rstrip(" .")


def base_name(t: dict, template: str = DEFAULT_TEMPLATE) -> str:
    """The new name (without extension) for a title row from the catalog."""
    title = t.get("name") or t.get("p_title") or ""
    if t.get("p_series") and t.get("p_series_number") is not None and t.get("p_title"):
        title = t["p_title"]                         # keep "Star Wars 01 - A New Hope"
    elif t.get("p_order_prefix") and not title.startswith(t["p_order_prefix"] + " "):
        title = f"{t['p_order_prefix']} {title}"     # keep "05 Iron Man"
    p = ParsedName(raw="", title=title, year=t.get("year") or t.get("p_year"),
                   edition=t.get("p_edition"), resolution=t.get("resolution") or t.get("p_resolution"))
    return clean_component(format_name(p, template))


def videos_in(folder: str) -> list[str]:
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    out = []
    for n in names:
        if os.path.splitext(n)[1].lower() in VIDEO_EXTENSIONS and os.path.isfile(os.path.join(folder, n)):
            low = n.lower()
            if "sample" in low or "trailer" in low:
                continue
            out.append(n)
    return out


def folder_is_dedicated(folder: str, t: dict, library_roots: list[str], parts: int = 1) -> tuple[bool, str | None]:
    """Is this folder the movie's own folder (safe to rename)?"""
    norm = os.path.normcase(os.path.normpath(folder))
    if os.path.dirname(norm) == norm:
        return False, "the file sits at the top of a drive"
    for r in library_roots or []:
        if norm == os.path.normcase(os.path.normpath(r)):
            return False, "the folder is one of your library folders"
    name = os.path.basename(norm)
    if COLLECTION_RE.search(os.path.basename(folder)):
        return False, "the folder is a collection folder"
    vids = videos_in(folder)
    if len(vids) > max(parts, 1):
        return False, f"the folder holds {len(vids)} videos"
    p = parse_name(os.path.basename(folder))
    want = [t.get("p_title") or "", t.get("name") or ""]
    sim = max(difflib.SequenceMatcher(None, (p.title or "").lower(), w.lower()).ratio() for w in want)
    if sim < 0.5 and not (p.year and p.year in (t.get("p_year"), t.get("year"))):
        return False, "the folder name doesn't look like this movie's own folder"
    return True, None


def sidecars(folder: str, old_stem: str, video: str = "") -> list[str]:
    """Other files in the folder named after the video (Movie.en.srt, Movie-poster.jpg, Movie.nfo)."""
    out = []
    try:
        names = os.listdir(folder)
    except OSError:
        return out
    low = old_stem.lower()
    for n in names:
        nl = n.lower()
        if n == video or os.path.splitext(n)[1].lower() in VIDEO_EXTENSIONS:
            continue
        if nl.startswith(low) and len(n) > len(old_stem) and n[len(old_stem)] in ".-_ [" and \
                os.path.isfile(os.path.join(folder, n)):
            out.append(n)
    return out


def preview(t: dict, cfg: dict, add_ids: bool = False, folder_new: str | None = None,
            file_new_stem: str | None = None, ids_by_file: dict | None = None) -> dict:
    path = t["path"]
    folder, fname = os.path.dirname(path), os.path.basename(path)
    stem, ext = os.path.splitext(fname)
    problems = []
    if not os.path.isfile(path):
        problems.append("The drive is off or the file isn't there." if not os.path.isdir(os.path.splitdrive(path)[0] + os.sep)
                        else "The file isn't where Jellyfin says it is.")
    template = (cfg.get("naming") or {}).get("movie_template") or DEFAULT_TEMPLATE
    base = base_name(t, template)
    new_stem = clean_component(file_new_stem) if file_new_stem else base
    group = parts_of(folder, fname, ids_by_file) if not problems else []
    dedicated, why_not = folder_is_dedicated(folder, t, cfg.get("media_roots") or [], len(group) or 1) \
        if not problems else (False, None)
    new_folder_name = None
    if dedicated:
        new_folder_name = clean_component(folder_new) if folder_new else base
        if add_ids and t.get("imdb_id") and "imdbid-" not in new_folder_name:
            new_folder_name += f" [imdbid-{t['imdb_id']}]"
    parent = os.path.dirname(folder)
    new_folder = os.path.join(parent, new_folder_name) if new_folder_name else folder
    # every file to rename: the video (or every part of a split film) and its own sidecars
    videos = [(fname, new_stem + ext)]
    if group:
        videos = [(v, f"{new_stem} - part{k}{os.path.splitext(v)[1]}") for k, v in group]
    side = []
    if not problems:
        for old_v, new_v in videos:
            ost, nst = os.path.splitext(old_v)[0], os.path.splitext(new_v)[0]
            side += [(n, nst + n[len(ost):]) for n in sidecars(folder, ost, old_v)]
    this_new = dict(videos)[fname]
    new_path = os.path.join(new_folder, this_new)
    changed = (new_folder != folder) or any(o != n for o, n in videos)
    if not new_stem:
        problems.append("The new file name is empty.")
    if len(new_path) > MAX_PATH:
        problems.append(f"The new path would be {len(new_path)} characters; Windows allows about {MAX_PATH}.")
    if not problems and changed:
        if os.path.normcase(new_folder) != os.path.normcase(folder) and os.path.exists(new_folder):
            problems.append(f"A folder called “{new_folder_name}” already exists there.")
        for old, new in videos + side:
            if os.path.normcase(old) != os.path.normcase(new) and os.path.exists(os.path.join(folder, new)):
                problems.append(f"“{new}” already exists in the folder.")
    return {
        "folder": folder, "folder_name": os.path.basename(folder),
        "new_folder_name": new_folder_name or os.path.basename(folder),
        "rename_folder": bool(new_folder_name) and new_folder != folder,
        "folder_note": None if dedicated else why_not,
        "file_name": fname, "new_file_name": this_new, "suggested_stem": base, "edit_stem": new_stem,
        "parts": [{"old": o, "new": n} for o, n in videos] if group else [],
        "sidecars": [{"old": o, "new": n} for o, n in side if o != n],
        "new_path": new_path, "changed": changed, "problems": problems,
        "history": read_history(folder),
    }


# ------------------------------------------------------------------ doing it
def apply(plan: dict, match_note: str, log=None) -> str:
    """Rename as planned. Returns the new video path. Undoes everything on failure."""
    if plan["problems"]:
        raise RenameError("; ".join(plan["problems"]))
    if not plan["changed"]:
        raise RenameError("The names are already like that.")
    folder = plan["folder"]
    done: list[tuple[str, str]] = []

    def move(a, b):
        if os.path.normcase(a) != os.path.normcase(b) and os.path.exists(b):
            raise RenameError(f"“{os.path.basename(b)}” already exists.")
        os.rename(a, b)
        done.append((a, b))

    try:
        for v in plan.get("parts") or [{"old": plan["file_name"], "new": plan["new_file_name"]}]:
            move(os.path.join(folder, v["old"]), os.path.join(folder, v["new"]))
        for s in plan["sidecars"]:
            move(os.path.join(folder, s["old"]), os.path.join(folder, s["new"]))
        final_folder = folder
        if plan["rename_folder"]:
            final_folder = os.path.join(os.path.dirname(folder), plan["new_folder_name"])
            move(folder, final_folder)
    except OSError as e:
        for a, b in reversed(done):
            try:
                os.rename(b, a)
            except OSError:
                pass
        raise RenameError(f"Windows refused the rename ({e.strerror or e}). Nothing was changed. "
                          "If the movie is playing somewhere, stop it and try again.") from e
    write_history(final_folder, plan, match_note)
    return os.path.join(final_folder, plan["new_file_name"])


def new_paths(plan: dict, new_video_path: str) -> list[tuple[str, str]]:
    """(old path, new path) for every video renamed (all parts of a split film)."""
    nf = os.path.dirname(new_video_path)
    vids = plan.get("parts") or [{"old": plan["file_name"], "new": plan["new_file_name"]}]
    return [(os.path.join(plan["folder"], v["old"]), os.path.join(nf, v["new"])) for v in vids]


def write_history(folder: str, plan: dict, match_note: str) -> None:
    f = os.path.join(folder, HISTORY_NAME)
    lines = []
    if not os.path.exists(f):
        lines += ["Rename history, written by Guyanonymous Movie Manager.",
                  "The first entry is how the names were originally; later entries are each rename.", "",
                  "Original",
                  f"  Folder: {plan['folder_name']}"]
        lines += [f"  File:   {v['old']}" for v in (plan.get("parts") or [{"old": plan["file_name"]}])]
        lines += [f"  Also:   {s['old']}" for s in plan["sidecars"]]
        lines.append("")
    stamp = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    lines.append(f"{stamp}  Renamed{(' (' + match_note + ')') if match_note else ''}")
    if plan["rename_folder"]:
        lines.append(f"  Folder: {plan['folder_name']}  ->  {plan['new_folder_name']}")
    else:
        lines.append(f"  Folder: {plan['folder_name']}  (not renamed)")
    for v in plan.get("parts") or [{"old": plan["file_name"], "new": plan["new_file_name"]}]:
        lines.append(f"  File:   {v['old']}  ->  {v['new']}")
    lines += [f"  Also:   {s['old']}  ->  {s['new']}" for s in plan["sidecars"]]
    lines.append("")
    with open(f, "a", encoding="utf-8", newline="\r\n") as fh:
        fh.write("\n".join(lines) + "\n")


def read_history(folder: str) -> dict | None:
    """The original folder and file names from the history file, if there is one."""
    f = os.path.join(folder, HISTORY_NAME)
    try:
        with open(f, encoding="utf-8") as fh:      # closed at once: an open file blocks renaming its folder
            text = fh.read()
    except OSError:
        return None
    m = re.search(r"^Original\s*\n\s*Folder: (.+?)\s*\n\s*File:\s+(.+?)\s*$", text, re.M)
    renames = len(re.findall(r"^\d{4}-\d\d-\d\d \d\d:\d\d  Renamed", text, re.M))
    return {"original_folder": m.group(1), "original_file": m.group(2), "renames": renames} if m else {"renames": renames}


# ------------------------------------------------------------------ Jellyfin
def pending_path(data_dir: Path) -> Path:
    return Path(data_dir) / "pending-renames.json"


def load_pending(data_dir: Path) -> list[dict]:
    try:
        return json.loads(pending_path(data_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def save_pending(data_dir: Path, items: list[dict]) -> None:
    pending_path(data_dir).write_text(json.dumps(items, indent=1), encoding="utf-8")


def notify_jellyfin(client, old_path, new_path, old_folder: str, new_folder: str) -> None:
    pairs = list(zip(old_path, new_path)) if isinstance(old_path, list) else [(old_path, new_path)]
    ups = []
    for o, n in pairs:
        ups += [{"Path": n, "UpdateType": "Created"}, {"Path": o, "UpdateType": "Deleted"}]
    if os.path.normcase(old_folder) != os.path.normcase(new_folder):
        ups += [{"Path": new_folder, "UpdateType": "Created"}, {"Path": old_folder, "UpdateType": "Deleted"}]
    client.post("/Library/Media/Updated", {"Updates": ups}, expect_json=False)


def find_item_by_path(client, path: str) -> str | None:
    want = os.path.normcase(os.path.normpath(path)).replace("/", "\\").lower()
    page = client.get("/Items", Recursive="true", IncludeItemTypes="Movie,Video", SortBy="DateCreated",
                      SortOrder="Descending", Limit=200, Fields="Path", EnableImages="false")
    for it in page.get("Items") or []:
        p = (it.get("Path") or "").replace("/", "\\").lower()
        if p == want or os.path.normcase(os.path.normpath(it.get("Path") or "")).lower() == os.path.normcase(os.path.normpath(path)).lower():
            return it["Id"]
    return None


def process_pending(con, client, cfg: dict, data_dir: Path, log=print) -> int:
    """Finish renames: find each new item in Jellyfin, re-apply the match, move the catalog row."""
    from . import identify
    from .sources.jellyfin_api import read_one
    from .sync import refresh_one
    items = load_pending(data_dir)
    if not items:
        return 0
    left, done = [], 0
    for p in items:
        try:
            new_id = find_item_by_path(client, p["new_path"])
        except Exception as e:      # noqa: BLE001
            log(f"  couldn't ask Jellyfin about {p['new_path']}: {e}")
            left.append(p)
            continue
        if not new_id:
            age = time.time() - p.get("created", time.time())
            if age < 14 * 86400:
                left.append(p)
            continue
        rec = read_one(client, new_id)
        want = p.get("match") or {}
        if rec and want and (rec.tmdb_id, rec.imdb_id) != (want.get("tmdb_id"), want.get("imdb_id")):
            identify.apply_match(client, new_id, want)
            for _ in range(8):
                time.sleep(1.5)
                rec = read_one(client, new_id)
                if rec and (rec.tmdb_id == want.get("tmdb_id") or rec.imdb_id == want.get("imdb_id")):
                    break
        if rec:
            old = p["old_jf_id"]
            if old != new_id:
                con.execute("UPDATE OR REPLACE custom_values SET jf_id = ? WHERE jf_id = ?", (new_id, old))
                con.execute("DELETE FROM titles WHERE jf_id = ?", (old,))
            for other in p.get("other_jf_ids") or []:      # the other parts of a split film, now one item
                if other != new_id:
                    con.execute("DELETE FROM titles WHERE jf_id = ?", (other,))
            refresh_one(con, cfg, rec)
            done += 1
            log(f"  Jellyfin now has {p['new_path']}")
    save_pending(data_dir, left)
    con.commit()
    return done
