"""The fix-a-match flow, end to end, against fake Jellyfin and TMDB servers."""

import json
import tempfile
import threading
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from gmm import catalog, identify, tmdb
from gmm.sources import Record
from gmm.sync import DriveCheck, Syncer, post_process

JF_ID = "a" * 32
FILE = r"R:\F\Fast Furious (2009) [2160p]\Fast.Furious.2009.2160p.4K.BluRay.x265.mkv"

MOVIES = {
    "13804": {"id": 13804, "imdb_id": "tt1013752", "title": "Fast & Furious", "release_date": "2009-04-02",
              "runtime": 107, "vote_count": 9000, "credits": {"crew": [{"job": "Director", "name": "Justin Lin"}],
                                                              "cast": [{"name": "Vin Diesel"}]}},
    "584": {"id": 584, "imdb_id": "tt0322259", "title": "2 Fast 2 Furious", "release_date": "2003-06-05",
            "runtime": 107, "vote_count": 9000, "credits": {"crew": [], "cast": []}},
    "9799": {"id": 9799, "imdb_id": "tt0232500", "title": "The Fast and the Furious", "release_date": "2001-06-18",
             "runtime": 106, "vote_count": 9000, "credits": {"crew": [], "cast": []}},
}


class Fake(BaseHTTPRequestHandler):
    applied = []
    current = {"Tmdb": "584", "Imdb": "tt0322259", "Name": "2 Fast 2 Furious", "Year": 2003}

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
        p = self.path
        if p.startswith("/3/search/movie"):
            return self.reply({"results": [{"id": 13804}, {"id": 584}, {"id": 9799}]})
        if p.startswith("/3/movie/"):
            mid = p.split("/")[3].split("?")[0]
            return self.reply(MOVIES[mid]) if mid in MOVIES else self.reply({}, 404)
        if p.startswith("/3/find/"):
            imdb = p.split("/")[3].split("?")[0]
            return self.reply({"movie_results": [{"id": m["id"]} for m in MOVIES.values() if m["imdb_id"] == imdb]})
        if p.startswith("/jf/Items?"):
            c = Fake.current
            assert self.headers.get("X-Emby-Token") == "KEY"
            return self.reply({"Items": [{"Id": JF_ID, "Type": "Movie", "Name": c["Name"], "Path": FILE,
                                          "ProductionYear": c["Year"], "RunTimeTicks": 107 * 600_000_000,
                                          "ProviderIds": {"Tmdb": c["Tmdb"], "Imdb": c["Imdb"]},
                                          "Width": 3840, "Height": 1600}], "TotalRecordCount": 1})
        self.reply({}, 404)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        if self.path.startswith(f"/jf/Items/RemoteSearch/Apply/{JF_ID}"):
            assert "ReplaceAllImages=true" in self.path
            Fake.applied.append(body)
            pid = body["ProviderIds"]
            m = next(m for m in MOVIES.values() if str(m["id"]) == pid.get("Tmdb") or m["imdb_id"] == pid.get("Imdb"))
            Fake.current = {"Tmdb": str(m["id"]), "Imdb": m["imdb_id"], "Name": m["title"],
                            "Year": int(m["release_date"][:4])}
            self.send_response(204)
            self.end_headers()
            return
        self.reply({}, 404)


class IdentifyFlow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fake = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=cls.fake.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{cls.fake.server_port}"
        cls.old_api = tmdb.API
        tmdb.API = base + "/3"

        cls.tmp = tempfile.TemporaryDirectory()
        d = Path(cls.tmp.name)
        (d / "backups" / "Jellyfin-backup-20261105-120000").mkdir(parents=True)
        cls.cfg = {"jellyfin": {"url": base + "/jf", "api_key": "KEY"}, "tmdb": {"api_key": "T" * 32},
                   "backup": {"destination": str(d / "backups")}}
        cls.cat = d / "data" / "catalog.db"
        cls.cat.parent.mkdir()
        con = catalog.connect(cls.cat)

        class On(DriveCheck):
            def __call__(self, drive):
                return True
        sy = Syncer(con, [], On())
        sy.add(Record(jf_id=JF_ID, jf_type="Movie", name="2 Fast 2 Furious", path=FILE, year=2003,
                      tmdb_id="584", imdb_id="tt0322259", runtime_min=107.0, width=3840, height=1600))
        post_process(con)
        con.commit()
        con.close()

        from gmm import server
        server.Handler.app = server.App(cls.cfg, cls.cat)
        cls.app = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=cls.app.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.app.server_port}"

    @classmethod
    def tearDownClass(cls):
        tmdb.API = cls.old_api
        cls.app.shutdown()
        cls.fake.shutdown()
        cls.tmp.cleanup()

    def call(self, path, body=None):
        req = urllib.request.Request(self.url + path, method="POST" if body is not None else "GET",
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.status, json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def title(self):
        con = catalog.connect(self.cat)
        r = con.execute("SELECT name, year, tmdb_id, review FROM titles").fetchone()
        con.close()
        return tuple(r)

    def test_1_flagged(self):
        self.assertIn("year 2009 in name, Jellyfin matched 2003", self.title()[3])

    def test_2_candidates_rank_the_right_film_first(self):
        code, d = self.call(f"/api/identify/{JF_ID}")
        self.assertEqual(code, 200, d)
        self.assertEqual(d["query"], {"title": "Fast Furious", "year": 2009})
        top = d["candidates"][0]
        self.assertEqual((top["title"], top["year"], top["runtime_note"]), ("Fast & Furious", 2009, "match"))
        self.assertEqual(top["directors"], ["Justin Lin"])
        self.assertTrue(next(c for c in d["candidates"] if c["tmdb_id"] == "584")["current"])

    def test_3_apply_then_undo(self):
        code, d = self.call(f"/api/identify/{JF_ID}")
        code, r = self.call(f"/api/identify/{JF_ID}/apply", {"candidate": d["candidates"][0]})
        self.assertEqual(code, 200, r)
        self.assertTrue(r["updated"])
        self.assertEqual(Fake.applied[-1]["ProviderIds"], {"Tmdb": "13804", "Imdb": "tt1013752"})
        name, year, tmdb_id, review = self.title()
        self.assertEqual((name, year, tmdb_id), ("Fast & Furious", 2009, "13804"))
        self.assertIsNone(review)
        log = (self.cat.parent / "changes.jsonl").read_text().splitlines()
        self.assertEqual(json.loads(log[-1])["before"]["tmdb_id"], "584")
        # undo puts the old match back
        code, r = self.call(f"/api/identify/{JF_ID}/undo", {})
        self.assertEqual(code, 200, r)
        self.assertEqual(self.title()[:3], ("2 Fast 2 Furious", 2003, "584"))

    def test_4_lookup_by_imdb_link(self):
        code, d = self.call(f"/api/identify/{JF_ID}?q=https%3A%2F%2Fwww.imdb.com%2Ftitle%2Ftt0232500%2F")
        self.assertEqual(d["candidates"][0]["title"], "The Fast and the Furious")

    def test_5_dismiss_survives_reprocessing(self):
        code, _ = self.call(f"/api/review/{JF_ID}/dismiss", {})
        self.assertEqual(code, 200)
        self.assertIsNone(self.title()[3])
        con = catalog.connect(self.cat)
        post_process(con)
        con.commit()
        con.close()
        self.assertIsNone(self.title()[3])
        self.call(f"/api/review/{JF_ID}/restore", {})
        self.assertIsNotNone(self.title()[3])


    def test_6_bulk_dismiss_and_restore(self):
        code, r = self.call("/api/review/bulk", {"action": "dismiss", "ids": [JF_ID, "f" * 32]})
        self.assertEqual((code, r["count"]), (200, 1))
        self.assertIsNone(self.title()[3])
        code, r = self.call("/api/review/bulk", {"action": "restore", "ids": [JF_ID]})
        self.assertEqual(r["count"], 1)
        self.assertIsNotNone(self.title()[3])


class NeedsBackup(unittest.TestCase):
    def test_no_backup_blocks_changes(self):
        self.assertIsNone(identify.newest_backup("/no/such/folder"))


class Scoring(unittest.TestCase):
    def test_year_beats_popularity(self):
        a = {"title": "Hercules", "year": 1997, "runtime": 93, "votes": 20000}
        b = {"title": "Hercules", "year": 2014, "runtime": 98, "votes": 5000}
        self.assertGreater(identify.score(b, "Hercules", 2014, 98.1), identify.score(a, "Hercules", 2014, 98.1))


if __name__ == "__main__":
    unittest.main()
