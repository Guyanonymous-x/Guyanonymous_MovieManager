"""The app's local web server.

    python -m gmm.server            # then open http://localhost:8765

Serves the search screen to browsers on this PC and on the home network.
Actions that touch this PC (Open folder, Play) are only accepted from a
browser running on this PC itself.
"""

from __future__ import annotations

import argparse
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

from . import __version__, catalog, library, search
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

    def db(self) -> sqlite3.Connection:
        con = getattr(self.local, "con", None)
        if con is None:
            con = sqlite3.connect(f"file:{self.catalog_path}?mode=ro", uri=True, check_same_thread=False)
            con.row_factory = sqlite3.Row
            self.local.con = con
        return con

    def start_sync(self, full: bool = False):
        if self.sync_state["running"]:
            return False
        from . import sync

        def work():
            st = self.sync_state
            st.update(running=True, message="Starting ...", result=None)
            try:
                st["result"] = sync.run(self.cfg, full=full, catalog_path=str(self.catalog_path),
                                        log=lambda m: st.__setitem__("message", m))
                st["message"] = "Finished"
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
        "tmdb": bool((app.cfg.get("tmdb") or {}).get("api_key")),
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
            if p == "/api/status":
                return self.send_json(status(self.app, self.is_local()))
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

    # ---------------------------------------------------------------- files
    def static(self, name: str):
        f = (WEB / name).resolve()
        if WEB not in f.parents or not f.is_file():
            return self.send_json({"error": "not found"}, 404)
        ctype = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript",):
            ctype += "; charset=utf-8"
        self.send_bytes(f.read_bytes(), ctype)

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


def serve(cfg: dict, host: str, port: int, catalog_path: Path):
    Handler.app = App(cfg, catalog_path)
    if Handler.app.jf:
        try:
            info = Handler.app.jf.get("/System/Info/Public")
            print(f"  Jellyfin {info.get('Version')} found at {Handler.app.jf.url}")
        except Exception as e:      # noqa: BLE001
            print(f"  WARNING: can't reach Jellyfin at {Handler.app.jf.url} ({e}).")
            print("  Check jellyfin.url in config.json (Jellyfin: Dashboard > Networking > HTTP port).")
    httpd = ThreadingHTTPServer((host, port), Handler)
    httpd.daemon_threads = True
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
