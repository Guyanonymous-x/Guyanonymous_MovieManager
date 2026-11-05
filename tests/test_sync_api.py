"""Sync through Jellyfin's API, against a stand-in that has Jellyfin 10.9's quirks."""

import json
import tempfile
import threading
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from gmm import catalog, sync

ITEMS = [
    {"Id": "1" * 32, "Type": "Movie", "Name": "Alien", "Path": r"R:\Movies\Alien (1979)\Alien (1979).mkv",
     "ProductionYear": 1979, "ProviderIds": {"Imdb": "tt0078748", "Tmdb": "348"}, "DateLastSaved": "2026-11-06T10:00:00Z",
     "People": [{"Name": "Sigourney Weaver", "Type": "Actor", "Role": "Ripley"}], "Genres": ["Horror"]},
    {"Id": "2" * 32, "Type": "Movie", "Name": "Heat", "Path": r"R:\Movies\Heat (1995)\Heat (1995).mkv",
     "ProductionYear": 1995, "ProviderIds": {"Imdb": "tt0113277"}, "DateLastSaved": "2026-11-01T10:00:00Z"},
]
PLAYED = {"2" * 32}


class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, obj, code=200):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        u = urllib.parse.urlsplit(self.path)
        q = dict(urllib.parse.parse_qsl(u.query))
        if u.path == "/Users":
            return self.reply([{"Id": "u" * 32, "Name": "Main", "Policy": {"IsAdministrator": True}}])
        if u.path == "/Items":
            if q.get("MinDateLastSaved") and q.get("userId"):
                return self.reply({"error": "Must add values for the following parameters: @MinDateLastSavedForUser"}, 500)
            if q.get("IncludeItemTypes") == "BoxSet":
                return self.reply({"Items": []})
            items = ITEMS
            if q.get("IsPlayed") == "true":
                items = [i for i in ITEMS if i["Id"] in PLAYED]
            if q.get("MinDateLastSaved"):
                items = [i for i in items if i["DateLastSaved"] > q["MinDateLastSaved"]]
            out = []
            for i in items:
                i = dict(i)
                if q.get("userId"):
                    i["UserData"] = {"Played": i["Id"] in PLAYED}
                out.append(i)
            return self.reply({"Items": out, "TotalRecordCount": len(out)})
        self.reply({}, 404)


class ApiSync(unittest.TestCase):
    def test_full_then_incremental_with_watched(self):
        fake = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=fake.serve_forever, daemon=True).start()
        with tempfile.TemporaryDirectory() as d:
            cfg = {"jellyfin": {"url": f"http://127.0.0.1:{fake.server_port}", "api_key": "K"}}
            cat = Path(d) / "catalog.db"
            r = sync.run(cfg, catalog_path=str(cat), log=lambda m: None)
            self.assertEqual(r["items"], 2)
            con = catalog.connect(cat)
            self.assertEqual(dict(con.execute("SELECT name, played FROM titles")), {"Alien": 0, "Heat": 1})
            con.close()
            # incremental: Jellyfin 10.9 rejects MinDateLastSaved + userId; this must still work
            catalog.connect(cat).execute("UPDATE meta SET value='2026-11-05 00:00:00' WHERE key='last_date_saved'").connection.commit()
            PLAYED.add("1" * 32)
            r = sync.run(cfg, catalog_path=str(cat), log=lambda m: None)
            self.assertEqual(r["items"], 1)          # only Alien changed
            con = catalog.connect(cat)
            self.assertEqual(dict(con.execute("SELECT name, played FROM titles")), {"Alien": 1, "Heat": 1})
            self.assertEqual(con.execute("SELECT count(*) FROM credits").fetchone()[0], 1)
            con.close()
        fake.shutdown()
        fake.server_close()


class ProgressAndStop(unittest.TestCase):
    def test_progress_then_stop_keeps_what_was_read(self):
        fake = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=fake.serve_forever, daemon=True).start()
        with tempfile.TemporaryDirectory() as d:
            cfg = {"jellyfin": {"url": f"http://127.0.0.1:{fake.server_port}", "api_key": "K"}}
            cat = Path(d) / "catalog.db"
            stages = []
            with self.assertRaises(sync.SyncCancelled):
                sync.run(cfg, catalog_path=str(cat), log=lambda m: None,
                         progress=lambda stage, done, total: stages.append(stage),
                         should_stop=lambda: "Checking drives" in stages)
            self.assertIn("Reading from Jellyfin", stages)
            con = catalog.connect(cat)
            self.assertEqual(con.execute("SELECT count(*) FROM titles").fetchone()[0], 2)   # kept
            self.assertIsNone(catalog.get_meta(con, "last_date_saved"))                    # next sync redoes it
            con.close()
            # and a sync afterwards completes normally (the lock was released)
            r = sync.run(cfg, catalog_path=str(cat), log=lambda m: None)
            self.assertEqual(r["items"], 2)
        fake.shutdown()
        fake.server_close()


class SyncButton(unittest.TestCase):
    def test_double_click_starts_one_sync(self):
        import time
        from unittest import mock
        from gmm import server
        with tempfile.TemporaryDirectory() as d:
            app = server.App({}, Path(d) / "c.db")
            started = []
            with mock.patch("gmm.sync.run", side_effect=lambda *a, **k: (started.append(1), time.sleep(0.3), {})[2]):
                results = [app.start_sync() for _ in range(5)]
                time.sleep(0.6)
            self.assertEqual(results.count(True), 1)
            self.assertEqual(len(started), 1)


if __name__ == "__main__":
    unittest.main()
