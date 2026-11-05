"""The app's local web server.

    python -m gmm.server            # then open http://localhost:8765

Serves the search screen to browsers on this PC and on the home network.
Actions that touch this PC (Open folder, Play) are only accepted from a
browser running on this PC itself.
"""

from __future__ import annotations

import argparse
import re
import time
import json
import mimetypes
import os
import socket
import sqlite3
import subprocess
import sys
import threading
import traceback
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import __version__, catalog, dupes, frames, identify, library, rename, search
from .config import data_dir, load_config

WEB = Path(__file__).resolve().parent / "web"
LOCAL_ADDRS = {"127.0.0.1", "::1", "::ffff:127.0.0.1"}


class App:
    def __init__(self, cfg: dict, catalog_path: Path):
        self.cfg = cfg
        self.catalog_path = catalog_path
        con = catalog.connect(catalog_path)       # make sure the schema exists
        try:                                      # drives may have been switched on or off since the last sync
            from .sync import DriveCheck
            check = DriveCheck()
            for (drive,) in con.execute("SELECT DISTINCT drive FROM titles").fetchall():
                if check(drive):
                    con.execute("UPDATE titles SET status='online' WHERE drive=? AND status='offline'", (drive,))
                else:
                    con.execute("UPDATE titles SET status='offline' WHERE drive=? AND status='online'", (drive,))
            con.commit()
        finally:
            con.close()
        self.local = threading.local()
        self.sync_state = {"running": False, "message": "", "result": None}
        self.poster_dir = catalog_path.parent / "posters"
        jf = cfg.get("jellyfin", {})
        self.jf = None
        if jf.get("api_key") and "PASTE" not in jf.get("api_key", ""):
            from .sources.jellyfin_api import JellyfinClient
            self.jf = JellyfinClient(jf.get("url", "http://localhost:8096"), jf["api_key"], timeout=15)

    image_errors = 0

    def note_image_error(self, e: Exception):
        self.image_errors += 1
        if self.image_errors in (1, 100, 1000):
            print(f"Couldn't get a poster from Jellyfin ({self.image_errors} so far): {e}", file=sys.stderr)

    def start_pending_worker(self):
        """Finish renames in the background: wait for Jellyfin to see the new path, then re-apply the match."""
        if getattr(self, "_pending_thread", None) and self._pending_thread.is_alive():
            return

        def work():
            data = self.catalog_path.parent
            for _ in range(80):                    # about 20 minutes
                if not rename.load_pending(data) or not self.jf:
                    return
                time.sleep(15)
                con = self.writer()
                try:
                    rename.process_pending(con, self.jf, self.cfg, data, log=lambda m: print(m))
                except Exception as e:      # noqa: BLE001
                    print(f"Couldn't finish a rename yet: {e}")
                finally:
                    con.close()
        self._pending_thread = threading.Thread(target=work, daemon=True)
        self._pending_thread.start()

    @property
    def tmdb_key(self) -> str | None:
        t = self.cfg.get("tmdb") or {}
        return t.get("api_key") or t.get("read_access_token") or None

    @property
    def changes_log(self) -> Path:
        return self.catalog_path.parent / "changes.jsonl"

    _sync_con = None
    _dupes = None            # (catalog signature, groups)

    def dupe_groups(self) -> list[dict]:
        con = self.db()
        sig = (catalog.get_meta(con, "last_sync"), catalog.get_meta(con, "changes", "0"))
        if not self._dupes or self._dupes[0] != sig:
            self._dupes = (sig, dupes.find_groups(con))
        return self._dupes[1]

    def note_change(self, con=None):
        """Something in the catalog changed that affects duplicate groups."""
        own = con is None
        con = con or self.writer()
        try:
            n = int(catalog.get_meta(con, "changes", "0")) + 1
            catalog.set_meta(con, "changes", n)
            con.commit()
        finally:
            if own:
                con.close()

    def stop_sync(self) -> bool:
        if not self.sync_state.get("running"):
            return False
        self.sync_state["cancel"] = True
        self.sync_state["message"] = "Stopping ..."
        con = self._sync_con
        if con is not None and self.sync_state.get("stage") in ("Building the search index", "Building sets and TV shows"):
            try:
                con.interrupt()                 # these steps are single long statements
            except Exception:       # noqa: BLE001
                pass
        return True

    def writer(self) -> sqlite3.Connection:
        return catalog.connect(self.catalog_path)

    def db(self) -> sqlite3.Connection:
        con = getattr(self.local, "con", None)
        if con is None:
            con = sqlite3.connect(f"file:{self.catalog_path}?mode=ro", uri=True, check_same_thread=False)
            con.row_factory = sqlite3.Row
            self.local.con = con
        return con

    _sync_guard = threading.Lock()

    def start_sync(self, full: bool = False):
        from . import sync
        with self._sync_guard:                     # a double-click must not start two syncs
            if self.sync_state["running"]:
                return False
            now = time.time()
            self.sync_state.update(running=True, message="Starting ...", result=None, cancel=False,
                                   stage="Starting", done=None, total=None, started=now, stage_started=now,
                                   stage_no=0, stages=len(sync.STAGES), stopped=False)

        def on_progress(stage, done, total):
            st = self.sync_state
            if stage != st.get("stage"):
                st.update(stage=stage, stage_started=time.time(),
                          stage_no=sync.STAGES.index(stage) if stage in sync.STAGES else st.get("stage_no", 0))
            st.update(done=done, total=total)

        def on_connection(con):
            self._sync_con = con

        def work():
            st = self.sync_state
            try:
                st["result"] = sync.run(self.cfg, full=full, catalog_path=str(self.catalog_path),
                                        log=lambda m: st.__setitem__("message", m), progress=on_progress,
                                        should_stop=lambda: st.get("cancel"), on_connection=on_connection)
                r = st["result"]
                st["message"] = f"Finished in {int(r.get('seconds', 0) // 60)} min {int(r.get('seconds', 0) % 60)} s: {r.get('items', 0):,} new or changed"
            except sync.SyncCancelled:
                st["message"] = "Stopped. Everything read so far is kept; the next sync carries on from there."
                st["stopped"] = True
            except Exception as e:      # noqa: BLE001
                st["message"] = f"Sync failed: {e}"
                traceback.print_exc()
            finally:
                st["running"] = False
                self.local = threading.local()     # reopen connections to see new data
        threading.Thread(target=work, daemon=True).start()
        return True


def title_detail(con, jf_id: str) -> dict | None:
    t = con.execute("SELECT * FROM titles WHERE jf_id = ?", (jf_id,)).fetchone()
    if not t:
        return None
    d = dict(t)
    d["credits"] = [dict(r) for r in con.execute(
        """SELECT p.name, c.type, c.role FROM credits c JOIN people p ON p.id = c.person_id
           WHERE c.title_id = ? ORDER BY CASE c.type WHEN 'Director' THEN 0 WHEN 'Writer' THEN 1
           WHEN 'Actor' THEN 2 WHEN 'GuestStar' THEN 3 ELSE 4 END, c.ord""", (t["id"],))]
    terms = {}
    for kind, value in con.execute(
            """SELECT tm.kind, tm.value FROM title_terms tt JOIN terms tm ON tm.id = tt.term_id
               WHERE tt.title_id = ? ORDER BY tm.value""", (t["id"],)):
        terms.setdefault(kind, []).append(value)
    d["terms"] = terms
    d["custom"] = dict(con.execute("SELECT field, value FROM custom_values WHERE jf_id = ?", (jf_id,)).fetchall())
    d["versions"] = [dict(r) for r in con.execute(
        """SELECT jf_id, name, year, resolution, p_edition, status, path FROM titles
           WHERE imdb_id = ? AND jf_id != ? AND kind != 'extra'""", (t["imdb_id"], jf_id))] if t["imdb_id"] else []
    d["collection"] = [dict(r) for r in con.execute(
        """SELECT jf_id, name, year, status FROM titles WHERE tmdb_collection = ? AND kind = 'movie'
           GROUP BY COALESCE(imdb_id, jf_id) ORDER BY year""", (t["tmdb_collection"],))] if t["tmdb_collection"] else []
    return d


def _q(qs, k, default=""):
    return (qs.get(k) or [default])[0]


def list_sets(con, qs) -> dict:
    where, args = ["1"], []
    if _q(qs, "q"):
        where.append("s.name LIKE ?")
        args.append(f"%{_q(qs, 'q')}%")
    if _q(qs, "source") in ("tmdb", "folder"):
        where.append("s.source = ?")
        args.append(_q(qs, "source"))
    if _q(qs, "incomplete") == "1":
        where.append("s.total IS NOT NULL AND s.owned < s.total")
    if _q(qs, "min") and _q(qs, "min").isdigit():
        where.append("s.owned >= ?")
        args.append(int(_q(qs, "min")))
    order = {"name": "lower(s.name)", "missing": "(COALESCE(s.total, s.owned) - s.owned) DESC, s.owned DESC",
             "owned": "s.owned DESC, lower(s.name)"}.get(_q(qs, "sort"), "s.owned DESC, lower(s.name)")
    page, size = int(_q(qs, "page", "0")), min(int(_q(qs, "size", "60")), 300)
    w = " AND ".join(where)
    total = con.execute(f"SELECT count(*) FROM sets s WHERE {w}", args).fetchone()[0]
    rows = con.execute(f"""SELECT s.id, s.source, s.name, s.owned, s.total, s.online, s.poster_jf_id
                           FROM sets s WHERE {w} ORDER BY {order} LIMIT ? OFFSET ?""",
                       args + [size, page * size]).fetchall()
    return {"total": total, "items": [dict(r) for r in rows]}


def list_shows(con, qs) -> dict:
    where, args = ["1"], []
    if _q(qs, "q"):
        where.append("name LIKE ?")
        args.append(f"%{_q(qs, 'q')}%")
    if _q(qs, "gaps") == "1":
        where.append("gaps > 0")
    if _q(qs, "dupes") == "1":
        where.append("dupes > 0")
    order = {"name": "lower(name)", "gaps": "gaps DESC", "dupes": "dupes DESC"}.get(
        _q(qs, "sort"), "episodes DESC")
    page, size = int(_q(qs, "page", "0")), min(int(_q(qs, "size", "60")), 300)
    w = " AND ".join(where)
    total = con.execute(f"SELECT count(*) FROM shows WHERE {w}", args).fetchone()[0]
    rows = con.execute(f"SELECT * FROM shows WHERE {w} ORDER BY {order} LIMIT ? OFFSET ?",
                       args + [size, page * size]).fetchall()
    return {"total": total, "items": [dict(r) for r in rows]}


def status(app: App, client_is_local: bool) -> dict:
    con = app.db()
    drives = [dict(r) for r in con.execute(
        """SELECT drive, count(*) AS titles, sum(status = 'online') AS online, sum(status = 'offline') AS offline,
                  max(last_seen) AS last_seen FROM titles WHERE in_library = 1 GROUP BY drive ORDER BY drive""")]
    counts = dict(con.execute("SELECT kind, count(*) FROM titles WHERE in_library = 1 GROUP BY kind").fetchall())
    return {
        "version": __version__, "local": client_is_local,
        "last_sync": catalog.get_meta(con, "last_sync"), "counts": counts, "drives": drives,
        "sync": app.sync_state, "jellyfin": bool(app.jf),
        "tmdb": bool(app.tmdb_key),
        "pending_renames": len(rename.load_pending(app.catalog_path.parent)),
        "can_edit": client_is_local or bool((app.cfg.get("server") or {}).get("allow_network_edits")),
        "sets": dict(con.execute("SELECT source, count(*) FROM sets GROUP BY source").fetchall()),
        "shows": con.execute("SELECT count(*) FROM shows").fetchone()[0],
        "review": con.execute("SELECT count(*) FROM titles WHERE review IS NOT NULL AND in_library=1 "
                              "AND kind IN ('movie','episode')").fetchone()[0],
    }


class Handler(BaseHTTPRequestHandler):
    app: App = None  # set in serve()
    server_version = f"GuyanonymousMovieManager/{__version__}"

    def log_message(self, fmt, *args):  # quiet
        pass

    # ---------------------------------------------------------------- helpers
    def is_local(self) -> bool:
        return self.client_address[0] in LOCAL_ADDRS

    def send_json(self, obj, code=200):
        body = json.dumps(obj, default=str).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def send_bytes(self, data: bytes, ctype: str, cache: int = 0):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", f"max-age={cache}" if cache else "no-cache")
        self.end_headers()
        self.wfile.write(data)

    def body_json(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}") if n else {}

    # ---------------------------------------------------------------- routes
    def do_GET(self):
        try:
            u = urllib.parse.urlsplit(self.path)
            qs = urllib.parse.parse_qs(u.query)
            p = u.path
            if p in ("/", "/index.html"):
                return self.static("index.html")
            if p.startswith("/static/"):
                return self.static(p[len("/static/"):])
            if p == "/api/search":
                page = int((qs.get("page") or ["0"])[0])
                size = min(int((qs.get("size") or ["60"])[0]), 500)
                total, items = search.search(self.app.db(), qs, page, size)
                return self.send_json({"total": total, "page": page, "items": items})
            if p == "/api/facet":
                kind = (qs.get("facet") or ["genre"])[0]
                return self.send_json(search.facet(self.app.db(), qs, kind))
            if p.startswith("/api/title/"):
                d = title_detail(self.app.db(), p.rsplit("/", 1)[-1])
                return self.send_json(d) if d else self.send_json({"error": "not found"}, 404)
            if p == "/api/people":
                q = (qs.get("q") or [""])[0].strip()
                rows = self.app.db().execute(
                    """SELECT p.name, count(DISTINCT c.title_id) AS n,
                              group_concat(DISTINCT c.type) AS roles FROM people p
                       JOIN credits c ON c.person_id = p.id WHERE p.name LIKE ?
                       GROUP BY p.id ORDER BY n DESC LIMIT 15""", (f"%{q}%",)).fetchall() if len(q) >= 2 else []
                return self.send_json([dict(r) for r in rows])
            if p == "/api/terms":
                kind = (qs.get("kind") or ["genre"])[0]
                q = (qs.get("q") or [""])[0].strip()
                rows = self.app.db().execute(
                    """SELECT tm.value, count(*) AS n FROM terms tm JOIN title_terms tt ON tt.term_id = tm.id
                       WHERE tm.kind = ? AND tm.value LIKE ? GROUP BY tm.id ORDER BY n DESC LIMIT 60""",
                    (kind, f"%{q}%")).fetchall()
                return self.send_json([dict(r) for r in rows])
            if p == "/api/sets":
                return self.send_json(list_sets(self.app.db(), qs))
            if p.startswith("/api/set/"):
                d = library.set_detail(self.app.db(), int(p.rsplit("/", 1)[-1]))
                return self.send_json(d) if d else self.send_json({"error": "not found"}, 404)
            if p == "/api/shows":
                return self.send_json(list_shows(self.app.db(), qs))
            if p.startswith("/api/show/"):
                d = library.show_detail(self.app.db(), int(p.rsplit("/", 1)[-1]))
                return self.send_json(d) if d else self.send_json({"error": "not found"}, 404)
            if p == "/api/dupes":
                return self.send_json(self.list_dupes(qs))
            if p == "/api/dupes/compare":
                ids = [i for i in (_q(qs, "ids").split(",")) if re.fullmatch(r"[0-9a-f]{32}", i)]
                return self.send_json(dupes.compare(self.app.db(), ids))
            if p == "/api/status":
                return self.send_json(status(self.app, self.is_local()))
            if p.startswith("/api/identify/"):
                return self.send_json(self.identify_info(p.rsplit("/", 1)[-1], _q(qs, "q")))
            m = re.match(r"^/api/rename/([0-9a-f]{32})/preview$", p)
            if m:
                return self.rename_preview(m.group(1), qs)
            if p.startswith("/api/frame/"):
                _, _, _, jf_id, idx = p.split("/")
                return self.frame(jf_id, int(idx))
            if p.startswith("/img/"):
                return self.image(p.rsplit("/", 1)[-1], int((qs.get("w") or ["300"])[0]))
            self.send_json({"error": "not found"}, 404)
        except Exception as e:      # noqa: BLE001
            traceback.print_exc()
            self.send_json({"error": str(e)}, 500)

    def do_POST(self):
        try:
            p = urllib.parse.urlsplit(self.path).path
            body = self.body_json()
            if p == "/api/sync":
                started = self.app.start_sync(full=bool(body.get("full")))
                return self.send_json({"started": started})
            if p == "/api/sync/stop":
                return self.send_json({"stopping": self.app.stop_sync()})
            m = re.match(r"^/api/identify/([0-9a-f]{32})/(apply|undo)$", p)
            if m:
                return self.identify_action(m.group(1), m.group(2), body)
            m = re.match(r"^/api/rename/([0-9a-f]{32})$", p)
            if m:
                return self.rename_do(m.group(1), body)
            if p == "/api/dupes/ok":
                return self.dupes_ok(body)
            if p == "/api/dupes/remove":
                return self.dupes_remove(body.get("ids") or [])
            if p == "/api/dupes/restore":
                return self.dupes_restore(body.get("id") or "")
            if p == "/api/review/bulk":
                return self.review_bulk(body.get("action"), body.get("ids") or [])
            m = re.match(r"^/api/review/([0-9a-f]{32})/(dismiss|restore)$", p)
            if m:
                return self.review_action(m.group(1), m.group(2))
            if p in ("/api/open-folder", "/api/play"):
                if not self.is_local():
                    return self.send_json({"error": "Only available on the main PC."}, 403)
                row = self.app.db().execute("SELECT path, status FROM titles WHERE jf_id = ?",
                                            (body.get("id"),)).fetchone()
                if not row:
                    return self.send_json({"error": "not found"}, 404)
                path = row["path"]
                if not os.path.exists(path):
                    drive = os.path.splitdrive(path)[0] + "\\"
                    msg = "The drive is switched off." if not os.path.isdir(drive) else "The file is not there any more."
                    return self.send_json({"error": msg}, 409)
                if sys.platform != "win32":
                    return self.send_json({"error": "Only works on Windows."}, 501)
                if p == "/api/open-folder":
                    subprocess.Popen(f'explorer /select,"{path}"')
                else:
                    os.startfile(path)      # the default player
                return self.send_json({"ok": True})
            self.send_json({"error": "not found"}, 404)
        except Exception as e:      # noqa: BLE001
            traceback.print_exc()
            self.send_json({"error": str(e)}, 500)

    # ---------------------------------------------------------------- identify
    def can_edit(self) -> bool:
        return self.is_local() or bool((self.app.cfg.get("server") or {}).get("allow_network_edits"))

    def identify_info(self, jf_id: str, qtext: str) -> dict:
        con = self.app.db()
        t = con.execute("SELECT * FROM titles WHERE jf_id = ?", (jf_id,)).fetchone()
        if not t:
            return {"error": "not found"}
        t = dict(t)
        if qtext:
            query = identify.parse_query(qtext)
        elif t["p_imdb_id"] and t["p_imdb_id"] != t["imdb_id"]:
            query = {"imdb": t["p_imdb_id"]}
        else:
            query = {"title": t["p_title"] or t["name"], "year": t["p_year"]}
        want_title = query.get("title") or t["p_title"] or t["name"]
        want_year = query.get("year") or t["p_year"]
        cands, source, error = [], None, None
        try:
            if self.app.tmdb_key:
                source = "TMDB"
                cands = identify.tmdb_candidates(self.app.tmdb_key, query)
                if t["tmdb_id"] and all(c["tmdb_id"] != t["tmdb_id"] for c in cands):
                    cur = identify._tmdb_details(self.app.tmdb_key, t["tmdb_id"])
                    if cur:
                        cands.append(cur)
            elif self.app.jf:
                source = "Jellyfin"
                cands = identify.jellyfin_candidates(self.app.jf, jf_id, query)
            else:
                error = "Add a TMDB key or a Jellyfin API key to config.json to look up films."
        except Exception as e:      # noqa: BLE001
            error = f"Lookup failed: {e}"
        for c in cands:
            c["score"] = identify.score(c, want_title, want_year, t["runtime_min"])
            c["runtime_note"] = identify.runtime_note(c.get("runtime"), t["runtime_min"])
            c["year_diff"] = (c["year"] - want_year) if c.get("year") and want_year else None
            c["current"] = bool((t["tmdb_id"] and c.get("tmdb_id") == t["tmdb_id"]) or
                                (t["imdb_id"] and c.get("imdb_id") == t["imdb_id"]))
        cands.sort(key=lambda c: -c["score"])
        dest = (self.app.cfg.get("backup") or {}).get("destination")
        return {
            "file": {k: t[k] for k in ("jf_id", "name", "year", "imdb_id", "tmdb_id", "runtime_min", "p_title",
                                       "p_year", "p_edition", "p_imdb_id", "resolution", "size_bytes", "path",
                                       "folder", "file_name", "status", "review", "drive", "original_title")},
            "query": query, "query_text": qtext or (query.get("imdb") or
                                                    f"{query.get('title') or ''} {query.get('year') or ''}".strip()),
            "source": source, "candidates": cands, "error": error,
            "can_edit": self.can_edit() and bool(self.app.jf),
            "frames": bool(frames.find_ffmpeg(self.app.cfg)) and t["status"] == "online",
            "backup": identify.newest_backup(dest),
            "last_change": identify.last_change(self.app.changes_log, jf_id),
        }

    def _refresh_from_jellyfin(self, jf_id: str, before_ids: tuple, tries: int = 8):
        from .sources.jellyfin_api import read_one
        from .sync import refresh_one
        rec = None
        for i in range(tries):
            time.sleep(1.5 if i else 1.0)
            rec = read_one(self.app.jf, jf_id)
            if rec and (rec.tmdb_id, rec.imdb_id) != before_ids:
                break
        if rec:
            con = self.app.writer()
            try:
                refresh_one(con, self.app.cfg, rec)
            finally:
                con.close()
        return rec

    def identify_action(self, jf_id: str, action: str, body: dict):
        if not self.app.jf:
            return self.send_json({"error": "Jellyfin isn't configured."}, 409)
        if not self.can_edit():
            return self.send_json({"error": "Changes can only be made from the main PC."}, 403)
        con = self.app.db()
        t = con.execute("SELECT name, year, tmdb_id, imdb_id, path FROM titles WHERE jf_id = ?", (jf_id,)).fetchone()
        if not t:
            return self.send_json({"error": "not found"}, 404)
        before = {"title": t["name"], "year": t["year"], "tmdb_id": t["tmdb_id"], "imdb_id": t["imdb_id"]}
        if action == "apply":
            dest = (self.app.cfg.get("backup") or {}).get("destination")
            b = identify.newest_backup(dest)
            max_age = float((self.app.cfg.get("backup") or {}).get("max_age_days_for_edits", 14))
            if not body.get("force") and (not b or b[1] > max_age):
                return self.send_json({"error": "backup", "message":
                                       "No Jellyfin backup from the last two weeks. Run Backup-Jellyfin.ps1 first, "
                                       "or confirm to go ahead anyway."}, 409)
            cand = body.get("candidate") or {}
        else:
            last = identify.last_change(self.app.changes_log, jf_id)
            if not last:
                return self.send_json({"error": "Nothing to undo."}, 409)
            cand = last["before"]
            if not (cand.get("tmdb_id") or cand.get("imdb_id")):
                return self.send_json({"error": "The earlier match had no IDs, so it can't be restored "
                                                 "automatically. Use Jellyfin's Identify."}, 409)
        try:
            identify.apply_match(self.app.jf, jf_id, cand)
        except Exception as e:      # noqa: BLE001
            return self.send_json({"error": f"Jellyfin refused the change: {e}"}, 502)
        after = {k: cand.get(k) for k in ("title", "year", "tmdb_id", "imdb_id")}
        identify.log_change(self.app.changes_log, {"action": "apply" if action == "apply" else "undo",
                                                   "jf_id": jf_id, "path": t["path"], "before": before, "after": after})
        rec = self._refresh_from_jellyfin(jf_id, (t["tmdb_id"], t["imdb_id"]))
        return self.send_json({"ok": True, "updated": bool(rec and (rec.tmdb_id, rec.imdb_id) != (t["tmdb_id"], t["imdb_id"])),
                               "title": rec.name if rec else None, "year": rec.year if rec else None})

    def _title_row(self, jf_id: str):
        r = self.app.db().execute("SELECT * FROM titles WHERE jf_id = ?", (jf_id,)).fetchone()
        return dict(r) if r else None

    def _ids_in_folder(self, t: dict) -> dict:
        folder = os.path.dirname(t["path"])
        rows = self.app.db().execute("SELECT path, imdb_id FROM titles WHERE path LIKE ? AND imdb_id IS NOT NULL",
                                     (folder.replace("%", "_") + "%",)).fetchall()
        return {os.path.basename(r["path"]): r["imdb_id"] for r in rows if os.path.dirname(r["path"]) == folder}

    def rename_preview(self, jf_id: str, qs):
        t = self._title_row(jf_id)
        if not t:
            return self.send_json({"error": "not found"}, 404)
        plan = rename.preview(t, self.app.cfg, add_ids=_q(qs, "ids") == "1",
                              folder_new=_q(qs, "folder") or None, file_new_stem=_q(qs, "file") or None,
                              ids_by_file=self._ids_in_folder(t))
        plan["can_edit"] = self.can_edit()
        plan["match"] = {"title": t["name"], "year": t["year"], "imdb_id": t["imdb_id"], "tmdb_id": t["tmdb_id"]}
        plan["pending"] = any(p["old_jf_id"] == jf_id for p in rename.load_pending(self.app.catalog_path.parent))
        return self.send_json(plan)

    def rename_do(self, jf_id: str, body: dict):
        if not self.can_edit():
            return self.send_json({"error": "Renaming can only be done from the main PC."}, 403)
        t = self._title_row(jf_id)
        if not t:
            return self.send_json({"error": "not found"}, 404)
        plan = rename.preview(t, self.app.cfg, add_ids=bool(body.get("add_ids")),
                              folder_new=body.get("folder") or None, file_new_stem=body.get("file") or None,
                              ids_by_file=self._ids_in_folder(t))
        note = ", ".join(str(x) for x in (t["name"], t["year"], t["imdb_id"]) if x)
        try:
            new_path = rename.apply(plan, f"matched to {note}" if note else "")
        except rename.RenameError as e:
            return self.send_json({"error": str(e)}, 409)
        new_folder = os.path.dirname(new_path)
        moved = rename.new_paths(plan, new_path)
        others = []
        con = self.app.writer()
        try:
            for o, n in moved:
                for r in con.execute("SELECT jf_id FROM titles WHERE path = ?", (o,)).fetchall():
                    con.execute("UPDATE titles SET path = ?, folder = ?, file_name = ? WHERE jf_id = ?",
                                (n, new_folder, os.path.basename(n), r["jf_id"]))
                    if r["jf_id"] != jf_id:
                        others.append(r["jf_id"])
            con.commit()
        finally:
            con.close()
        identify.log_change(self.app.changes_log, {"action": "rename", "jf_id": jf_id,
                                                   "before": {"path": t["path"]}, "after": {"path": new_path}})
        status = "renamed"
        if self.app.jf:
            data = self.app.catalog_path.parent
            items = rename.load_pending(data)
            first = moved[0][1]                       # Jellyfin files a split film under its first part
            items.append({"old_jf_id": jf_id, "other_jf_ids": others, "old_path": t["path"], "new_path": first,
                          "match": {"tmdb_id": t["tmdb_id"], "imdb_id": t["imdb_id"],
                                    "title": t["name"], "year": t["year"]},
                          "created": time.time()})
            rename.save_pending(data, items)
            try:
                rename.notify_jellyfin(self.app.jf, [o for o, _ in moved], [n for _, n in moved],
                                       plan["folder"], new_folder)
                status = "jellyfin_notified"
            except Exception as e:      # noqa: BLE001
                status = f"Renamed, but Jellyfin couldn't be told yet ({e}); the next sync will catch up."
            self.app.start_pending_worker()
        return self.send_json({"ok": True, "new_path": new_path, "status": status})

    # ---------------------------------------------------------------- duplicates
    def list_dupes(self, qs) -> dict:
        groups = self.app.dupe_groups()
        con = self.app.db()
        ok = {r[0] for r in con.execute("SELECT field FROM custom_values WHERE jf_id = 'dupes' AND value = 'ok'")}
        q = _q(qs, "q").lower()
        kind = _q(qs, "kind")
        out = []
        for g in groups:
            g = dict(g, ok=f"ok:{g['key']}" in ok)
            if g["ok"] and _q(qs, "show_ok") != "1":
                continue
            if q and q not in (g["title"] or "").lower():
                continue
            if kind == "suspect" and not g["names_differ"]:
                continue
            if kind == "same" and g["names_differ"]:
                continue
            out.append(g)
        order = _q(qs, "sort")
        if order == "name":
            out.sort(key=lambda g: (g["title"] or "").lower())
        elif order == "count":
            out.sort(key=lambda g: (-g["copies"], -g["free"]))
        else:
            out.sort(key=lambda g: -g["free"])
        page, size = int(_q(qs, "page", "0")), min(int(_q(qs, "size", "60")), 300)
        return {"total": len(out), "free": sum(g["free"] for g in out), "items": out[page * size:(page + 1) * size]}

    def dupes_ok(self, body):
        key = body.get("key") or ""
        if not re.fullmatch(r"[0-9a-f]{16}", key):
            return self.send_json({"error": "bad key"}, 400)
        con = self.app.writer()
        try:
            if body.get("undo"):
                con.execute("DELETE FROM custom_values WHERE jf_id = 'dupes' AND field = ?", (f"ok:{key}",))
            else:
                con.execute("INSERT OR REPLACE INTO custom_values VALUES ('dupes', ?, 'ok', datetime('now'))", (f"ok:{key}",))
            con.commit()
        finally:
            con.close()
        return self.send_json({"ok": True})

    def dupes_remove(self, ids: list):
        if not self.can_edit():
            return self.send_json({"error": "Copies can only be set aside from the main PC."}, 403)
        ids = [i for i in ids if isinstance(i, str) and re.fullmatch(r"[0-9a-f]{32}", i)]
        results = []
        con = self.app.writer()
        try:
            for jf in ids:
                t = con.execute("SELECT * FROM titles WHERE jf_id = ?", (jf,)).fetchone()
                if not t:
                    continue
                t = dict(t)
                cmp = dupes.compare(con, [jf])["copies"][0]
                part_files = None
                if cmp["parts"] > 1:
                    base = rename.split_part(os.path.splitext(t["file_name"])[0])[0].lower()
                    part_files = [r["file_name"] for r in con.execute(
                        "SELECT file_name FROM titles WHERE folder = ? AND kind = 'movie'", (t["folder"],))
                        if rename.split_part(os.path.splitext(r["file_name"])[0])[0].lower() == base]
                try:
                    res = dupes.set_aside(t, self.app.cfg.get("media_roots") or [], part_files)
                except OSError as e:
                    results.append({"jf_id": jf, "error": str(e.strerror or e)})
                    continue
                gone = [jf] + [r["jf_id"] for r in con.execute(
                    "SELECT jf_id FROM titles WHERE folder = ? AND file_name IN (%s)" % ",".join("?" * len(part_files or [])),
                    [t["folder"]] + (part_files or []))] if part_files else [jf]
                for g in dict.fromkeys(gone):
                    con.execute("UPDATE titles SET status = 'removed', in_library = 0 WHERE jf_id = ?", (g,))
                con.execute("INSERT OR REPLACE INTO custom_values VALUES (?, 'removed_to', ?, datetime('now'))",
                            (jf, dupes.dump(res["moved"])))
                identify.log_change(self.app.changes_log, {"action": "set_aside", "jf_id": jf, "moved": res["moved"]})
                if self.app.jf:
                    try:
                        self.app.jf.post("/Library/Media/Updated", {"Updates": [
                            {"Path": m["from"], "UpdateType": "Deleted"} for m in res["moved"]]}, expect_json=False)
                    except Exception:       # noqa: BLE001  the next Jellyfin scan will notice anyway
                        pass
                results.append({"jf_id": jf, "moved": res["moved"]})
            con.commit()
        finally:
            con.close()
        self.app.note_change()
        return self.send_json({"results": results})

    def dupes_restore(self, jf_id: str):
        if not self.can_edit():
            return self.send_json({"error": "Copies can only be restored from the main PC."}, 403)
        con = self.app.writer()
        try:
            r = con.execute("SELECT value FROM custom_values WHERE jf_id = ? AND field = 'removed_to'", (jf_id,)).fetchone()
            if not r:
                return self.send_json({"error": "Nothing to restore."}, 409)
            moved = json.loads(r[0])
            try:
                dupes.restore(moved)
            except OSError as e:
                return self.send_json({"error": f"Couldn't put it back: {e.strerror or e}"}, 409)
            t = dict(con.execute("SELECT * FROM titles WHERE jf_id = ?", (jf_id,)).fetchone())
            con.execute("UPDATE titles SET status = 'online', in_library = 1 WHERE jf_id = ?", (jf_id,))
            con.execute("UPDATE titles SET status = 'online', in_library = 1 WHERE status = 'removed' AND folder = ?",
                        (t["folder"],))
            con.execute("DELETE FROM custom_values WHERE jf_id = ? AND field = 'removed_to'", (jf_id,))
            con.commit()
        finally:
            con.close()
        identify.log_change(self.app.changes_log, {"action": "restore", "jf_id": jf_id, "moved": moved})
        if self.app.jf:
            try:
                self.app.jf.post("/Library/Media/Updated", {"Updates": [
                    {"Path": m["from"], "UpdateType": "Created"} for m in moved]}, expect_json=False)
                data = self.app.catalog_path.parent
                items = rename.load_pending(data)
                items.append({"old_jf_id": jf_id, "old_path": t["path"], "new_path": t["path"],
                              "match": {"tmdb_id": t["tmdb_id"], "imdb_id": t["imdb_id"]}, "created": time.time()})
                rename.save_pending(data, items)
                self.app.start_pending_worker()
            except Exception:       # noqa: BLE001
                pass
        self.app.note_change()
        return self.send_json({"ok": True})

    def review_bulk(self, action: str, ids: list):
        if action not in ("dismiss", "restore"):
            return self.send_json({"error": "bad action"}, 400)
        ids = [i for i in ids if isinstance(i, str) and re.fullmatch(r"[0-9a-f]{32}", i)][:5000]
        con = self.app.writer()
        done = 0
        try:
            if action == "dismiss":
                for jf_id in ids:
                    r = con.execute("SELECT id, review FROM titles WHERE jf_id = ?", (jf_id,)).fetchone()
                    if not r or not r["review"]:
                        continue
                    con.execute("INSERT OR REPLACE INTO custom_values VALUES (?, 'review_ok', ?, datetime('now'))",
                                (jf_id, r["review"]))
                    con.execute("UPDATE titles SET review = NULL WHERE id = ?", (r["id"],))
                    done += 1
            else:
                tids = []
                for jf_id in ids:
                    con.execute("DELETE FROM custom_values WHERE jf_id = ? AND field = 'review_ok'", (jf_id,))
                    r = con.execute("SELECT id FROM titles WHERE jf_id = ?", (jf_id,)).fetchone()
                    if r:
                        tids.append(r["id"])
                if tids:
                    from .sync import post_process
                    post_process(con, tids)
                done = len(tids)
            con.commit()
        finally:
            con.close()
        return self.send_json({"ok": True, "count": done})

    def review_action(self, jf_id: str, action: str):
        con = self.app.writer()
        try:
            r = con.execute("SELECT id, review FROM titles WHERE jf_id = ?", (jf_id,)).fetchone()
            if not r:
                return self.send_json({"error": "not found"}, 404)
            if action == "dismiss":
                con.execute("INSERT OR REPLACE INTO custom_values VALUES (?, 'review_ok', ?, datetime('now'))",
                            (jf_id, r["review"] or ""))
                con.execute("UPDATE titles SET review = NULL WHERE id = ?", (r["id"],))
            else:
                con.execute("DELETE FROM custom_values WHERE jf_id = ? AND field = 'review_ok'", (jf_id,))
                from .sync import post_process
                post_process(con, [r["id"]])
            con.commit()
        finally:
            con.close()
        return self.send_json({"ok": True})

    def frame(self, jf_id: str, idx: int):
        row = self.app.db().execute("SELECT path, runtime_min, status FROM titles WHERE jf_id = ?", (jf_id,)).fetchone()
        ff = frames.find_ffmpeg(self.app.cfg)
        if not row or not ff or not os.path.isfile(row["path"]):
            self.send_response(HTTPStatus.NO_CONTENT)
            return self.end_headers()
        data = frames.frame(self.app.catalog_path.parent / "frames", ff, jf_id, row["path"], row["runtime_min"], idx)
        if not data:
            self.send_response(HTTPStatus.NO_CONTENT)
            return self.end_headers()
        self.send_bytes(data, "image/jpeg", cache=30 * 86400)

    # ---------------------------------------------------------------- files
    def static(self, name: str):
        f = (WEB / name).resolve()
        if WEB not in f.parents or not f.is_file():
            return self.send_json({"error": "not found"}, 404)
        ctype = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript",):
            ctype += "; charset=utf-8"
        self.send_bytes(f.read_bytes(), ctype)       # no-cache: an update shows on the next reload

    def image(self, jf_id: str, width: int):
        """Poster: from the app's own cache, else Jellyfin (then cached), else Jellyfin's file on disk.

        The cache means posters keep showing while a drive is switched off.
        """
        if not jf_id.isalnum():
            return self.send_json({"error": "bad id"}, 400)
        size = "s" if width <= 120 else "m"
        cached = self.app.poster_dir / jf_id[:2] / f"{jf_id}-{size}.jpg"
        if cached.is_file():
            return self.send_bytes(cached.read_bytes(), "image/jpeg", cache=7 * 86400)
        row = self.app.db().execute("SELECT image_path, status FROM titles WHERE jf_id = ?", (jf_id,)).fetchone()
        if row and row["status"] != "online" and row["image_path"] and "metadata" not in row["image_path"].lower():
            # the poster is a file next to the movie on a drive that's off: don't make Jellyfin log an error
            self.send_response(HTTPStatus.NO_CONTENT)
            return self.end_headers()
        if self.app.jf:
            try:
                data, ctype = self.app.jf.get_bytes(f"/Items/{jf_id}/Images/Primary",
                                                    fillWidth=120 if size == "s" else 400, quality=82)
                if data:
                    try:
                        cached.parent.mkdir(parents=True, exist_ok=True)
                        cached.write_bytes(data)
                    except OSError:
                        pass
                    return self.send_bytes(data, ctype, cache=7 * 86400)
            except Exception as e:      # noqa: BLE001  fall back to the file on disk
                self.app.note_image_error(e)
        row = self.app.db().execute("SELECT image_path FROM titles WHERE jf_id = ?", (jf_id,)).fetchone()
        if row and row[0] and os.path.isfile(row[0]):
            return self.send_bytes(Path(row[0]).read_bytes(), "image/jpeg", cache=7 * 86400)
        self.send_response(HTTPStatus.NO_CONTENT)
        self.end_headers()


def lan_address() -> str | None:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return None


class Server(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows, "reuse address" lets a second copy share the port silently,
    # so an old copy keeps answering. Insist on exclusive use instead.
    allow_reuse_address = sys.platform != "win32"

    def server_bind(self):
        if sys.platform == "win32" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def serve(cfg: dict, host: str, port: int, catalog_path: Path):
    try:
        httpd = Server((host, port), Handler)
    except OSError:
        print(f"Port {port} is already in use: Movie Manager is probably already running.")
        print("Double-click 'Stop Movie Manager.cmd', then start it again.")
        return
    Handler.app = App(cfg, catalog_path)
    if rename.load_pending(catalog_path.parent):
        Handler.app.start_pending_worker()
    if Handler.app.jf:
        try:
            info = Handler.app.jf.get("/System/Info/Public")
            print(f"  Jellyfin {info.get('Version')} found at {Handler.app.jf.url}")
        except Exception as e:      # noqa: BLE001
            print(f"  WARNING: can't reach Jellyfin at {Handler.app.jf.url} ({e}).")
            print("  Check jellyfin.url in config.json (Jellyfin: Dashboard > Networking > HTTP port).")
    print(f"Guyanonymous Movie Manager {__version__}")
    print(f"  On this PC:      http://localhost:{port}")
    ip = lan_address()
    if host in ("0.0.0.0", "") and ip:
        print(f"  On your network: http://{ip}:{port}   (phones, other PCs)")
    print("Press Ctrl+C to stop.")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Run the Movie Manager web app.")
    ap.add_argument("--port", type=int)
    ap.add_argument("--host", help="0.0.0.0 = reachable from the home network (default); 127.0.0.1 = this PC only")
    ap.add_argument("--catalog")
    args = ap.parse_args(argv)
    cfg = load_config()
    srv = cfg.get("server", {})
    serve(cfg, args.host or srv.get("host", "0.0.0.0"), args.port or int(srv.get("port", 8765)),
          Path(args.catalog) if args.catalog else data_dir(cfg) / "catalog.db")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
