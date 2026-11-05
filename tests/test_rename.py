import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from gmm import catalog, rename
from gmm.sources import Record
from gmm.sync import DriveCheck, Syncer, post_process

OLD_FOLDER = "Fast Furious (2009) [2160p] [4K] [BluRay] [5.1] [YTS.MX]"
OLD_FILE = "Fast.Furious.2009.2160p.4K.BluRay.x265.mkv"


def make_movie(root, folder=OLD_FOLDER, file=OLD_FILE, extra=("poster.jpg",), subs=True):
    d = Path(root) / "Movies" / folder
    d.mkdir(parents=True, exist_ok=True)
    (d / file).write_bytes(b"video")
    if subs:
        (d / (Path(file).stem + ".en.srt")).write_text("1")
    for e in extra:
        (d / e).write_bytes(b"x")
    return d / file


def row(path, **kw):
    t = {"path": str(path), "name": "Fast & Furious", "year": 2009, "resolution": "2160p", "p_title": "Fast Furious",
         "p_year": 2009, "imdb_id": "tt1013752", "tmdb_id": "13804", "p_edition": None, "p_resolution": "2160p",
         "p_series": None, "p_series_number": None, "p_order_prefix": None}
    t.update(kw)
    return t


class Renaming(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.cfg = {"media_roots": [os.path.join(self.root, "Movies")]}

    def tearDown(self):
        self.tmp.cleanup()

    def test_folder_file_sidecars_and_history(self):
        p = make_movie(self.root)
        plan = rename.preview(row(p), self.cfg)
        self.assertEqual(plan["problems"], [])
        self.assertEqual(plan["new_folder_name"], "Fast & Furious (2009) [2160p]")
        self.assertEqual(plan["new_file_name"], "Fast & Furious (2009) [2160p].mkv")
        self.assertEqual(plan["sidecars"], [{"old": Path(OLD_FILE).stem + ".en.srt",
                                             "new": "Fast & Furious (2009) [2160p].en.srt"}])
        new = rename.apply(plan, "matched to Fast & Furious, 2009, tt1013752")
        d = Path(new).parent
        self.assertEqual(d.name, "Fast & Furious (2009) [2160p]")
        self.assertEqual(sorted(os.listdir(d)), sorted([
            "Fast & Furious (2009) [2160p].mkv", "Fast & Furious (2009) [2160p].en.srt", "poster.jpg",
            rename.HISTORY_NAME]))
        hist = (d / rename.HISTORY_NAME).read_text(encoding="utf-8")
        self.assertIn(f"Original\n  Folder: {OLD_FOLDER}\n  File:   {OLD_FILE}", hist.replace("\r\n", "\n"))
        self.assertIn("Renamed (matched to Fast & Furious, 2009, tt1013752)", hist)

        # a second correction is added after the first; the original stays first
        plan2 = rename.preview(row(new), self.cfg, add_ids=True, file_new_stem="Fast and Furious 4 (2009)")
        self.assertEqual(plan2["new_folder_name"], "Fast & Furious (2009) [2160p] [imdbid-tt1013752]")
        new2 = rename.apply(plan2, "edited by hand")
        hist2 = (Path(new2).parent / rename.HISTORY_NAME).read_text(encoding="utf-8").replace("\r\n", "\n")
        self.assertEqual(hist2.count("Original"), 1)
        self.assertEqual(hist2.count("  Renamed"), 2)
        self.assertLess(hist2.index("Original"), hist2.index("edited by hand"))
        self.assertEqual(rename.read_history(str(Path(new2).parent))["original_folder"], OLD_FOLDER)

    def test_shared_folder_renames_file_only(self):
        p = make_movie(self.root, folder="Fast & Furious (Collection)")
        make_movie(self.root, folder="Fast & Furious (Collection)", file="Fast Five (2011).mkv", subs=False, extra=())
        plan = rename.preview(row(p), self.cfg)
        self.assertFalse(plan["rename_folder"])
        self.assertIn("collection", plan["folder_note"])
        new = rename.apply(plan, "")
        self.assertEqual(Path(new).parent.name, "Fast & Furious (Collection)")

    def test_keeps_watch_order_and_series_numbers(self):
        self.assertEqual(rename.base_name(row("x", name="Iron Man", year=2008, resolution="1080p", p_order_prefix="05")),
                         "05 Iron Man (2008) [1080p]")
        self.assertEqual(rename.base_name(row("x", name="Star Wars", year=1977, resolution="1080p",
                                              p_title="Star Wars 01 - A New Hope", p_series="Star Wars",
                                              p_series_number=1, p_edition="Theatre Release")),
                         "Star Wars 01 - A New Hope (1977) Theatre Release [1080p]")

    def test_never_overwrites(self):
        p = make_movie(self.root)
        (Path(self.root) / "Movies" / "Fast & Furious (2009) [2160p]").mkdir()
        plan = rename.preview(row(p), self.cfg)
        self.assertTrue(plan["problems"])
        with self.assertRaises(rename.RenameError):
            rename.apply(plan, "")
        self.assertTrue(p.exists())

    def test_failure_part_way_is_undone(self):
        p = make_movie(self.root)
        plan = rename.preview(row(p), self.cfg)
        real = os.rename

        def flaky(a, b):
            if os.path.isdir(a):
                raise PermissionError(13, "in use")
            real(a, b)
        with mock.patch("gmm.rename.os.rename", side_effect=flaky):
            with self.assertRaises(rename.RenameError):
                rename.apply(plan, "")
        self.assertTrue(p.exists())
        self.assertTrue((p.parent / (p.stem + ".en.srt")).exists())
        self.assertFalse((p.parent / rename.HISTORY_NAME).exists())

    def test_split_film_renamed_together(self):
        d = Path(self.root) / "Movies" / "Dead Again (1991)"
        d.mkdir(parents=True)
        for n in ("Dead Again (1991) (tt0101669) (1-2).avi", "Dead Again (1991) (tt0101669) (2-2).avi",
                  "Dead Again (1991) (tt0101669) (2-2).en.srt"):
            (d / n).write_bytes(b"x")
        t = row(d / "Dead Again (1991) (tt0101669) (1-2).avi", name="Dead Again", year=1991, resolution="480p",
                p_title="Dead Again", imdb_id="tt0101669")
        plan = rename.preview(t, self.cfg)
        self.assertEqual(plan["problems"], [])
        self.assertTrue(plan["rename_folder"] is False or plan["new_folder_name"] == "Dead Again (1991) [480p]")
        self.assertEqual([p["new"] for p in plan["parts"]],
                         ["Dead Again (1991) [480p] - part1.avi", "Dead Again (1991) [480p] - part2.avi"])
        new = rename.apply(plan, "")
        names = sorted(os.listdir(Path(new).parent))
        self.assertIn("Dead Again (1991) [480p] - part2.en.srt", names)
        self.assertEqual(len(rename.new_paths(plan, new)), 2)
        hist = (Path(new).parent / rename.HISTORY_NAME).read_text(encoding="utf-8")
        self.assertIn("(1-2).avi", hist)
        self.assertIn("(2-2).avi", hist)

    def test_two_films_called_part_1_and_2_stay_separate(self):
        d = Path(self.root) / "Movies" / "Kill Bill (Collection)"
        d.mkdir(parents=True)
        for n in ("Kill Bill Part 1.mkv", "Kill Bill Part 2.mkv"):
            (d / n).write_bytes(b"x")
        t = row(d / "Kill Bill Part 1.mkv", name="Kill Bill: Vol. 1", year=2003, imdb_id="tt0266697")
        plan = rename.preview(t, self.cfg, ids_by_file={"Kill Bill Part 1.mkv": "tt0266697",
                                                        "Kill Bill Part 2.mkv": "tt0378194"})
        self.assertEqual(plan["parts"], [])
        self.assertEqual(plan["new_file_name"], "Kill Bill - Vol. 1 (2003) [2160p].mkv")

    def test_missing_file(self):
        plan = rename.preview(row(os.path.join(self.root, "nope", "x.mkv")), self.cfg)
        self.assertTrue(plan["problems"])


class FakeJellyfin(BaseHTTPRequestHandler):
    updates, applied = [], []
    new_path = None
    new_ids = {"Tmdb": "584", "Imdb": "tt0322259"}     # Jellyfin auto-matched the wrong film again

    def log_message(self, *a):
        pass

    def reply(self, obj):
        b = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def item(self):
        return {"Id": "b" * 32, "Type": "Movie", "Name": "Fast & Furious", "Path": FakeJellyfin.new_path,
                "ProductionYear": 2009, "ProviderIds": dict(FakeJellyfin.new_ids)}

    def do_GET(self):
        if self.path.startswith("/Items?"):
            return self.reply({"Items": [self.item()] if FakeJellyfin.new_path else [], "TotalRecordCount": 1})
        self.reply({})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        if self.path == "/Library/Media/Updated":
            FakeJellyfin.updates.append(body)
            FakeJellyfin.new_path = next(u["Path"] for u in body["Updates"]
                                         if os.path.splitext(u["Path"])[1] and u["UpdateType"] == "Created")
        elif self.path.startswith("/Items/RemoteSearch/Apply/"):
            FakeJellyfin.applied.append((self.path.split("/")[4].split("?")[0], body["ProviderIds"]))
            FakeJellyfin.new_ids = {"Tmdb": body["ProviderIds"].get("Tmdb"), "Imdb": body["ProviderIds"].get("Imdb")}
        self.send_response(204)
        self.end_headers()


class JellyfinHandOff(unittest.TestCase):
    def test_rename_then_jellyfin_gets_the_right_match(self):
        from gmm.sources.jellyfin_api import JellyfinClient
        fake = ThreadingHTTPServer(("127.0.0.1", 0), FakeJellyfin)
        threading.Thread(target=fake.serve_forever, daemon=True).start()
        client = JellyfinClient(f"http://127.0.0.1:{fake.server_port}", "KEY")
        with tempfile.TemporaryDirectory() as root:
            p = make_movie(root)
            data = Path(root) / "data"
            data.mkdir()
            con = catalog.connect(data / "catalog.db")

            class On(DriveCheck):
                def __call__(self, d):
                    return True
            sy = Syncer(con, [], On())
            sy.add(Record(jf_id="a" * 32, jf_type="Movie", name="Fast & Furious", path=str(p), year=2009,
                          tmdb_id="13804", imdb_id="tt1013752", width=3840, height=1600))
            post_process(con)
            con.execute("INSERT INTO custom_values VALUES (?, 'location', 'Shelf 9', '')", ("a" * 32,))
            con.commit()
            t = dict(con.execute("SELECT * FROM titles").fetchone())
            plan = rename.preview(t, {})
            new = rename.apply(plan, "")
            rename.notify_jellyfin(client, str(p), new, plan["folder"], os.path.dirname(new))
            self.assertIn({"Path": new, "UpdateType": "Created"}, FakeJellyfin.updates[-1]["Updates"])
            self.assertIn({"Path": str(p), "UpdateType": "Deleted"}, FakeJellyfin.updates[-1]["Updates"])
            rename.save_pending(data, [{"old_jf_id": "a" * 32, "old_path": str(p), "new_path": new,
                                        "match": {"tmdb_id": "13804", "imdb_id": "tt1013752"}, "created": 0}])
            with mock.patch("gmm.rename.time.sleep"):
                done = rename.process_pending(con, client, {}, data, log=lambda m: None)
            self.assertEqual(done, 1)
            self.assertEqual(FakeJellyfin.applied[-1], ("b" * 32, {"Tmdb": "13804", "Imdb": "tt1013752"}))
            rows = con.execute("SELECT jf_id, path, tmdb_id FROM titles").fetchall()
            self.assertEqual([tuple(r) for r in rows], [("b" * 32, new, "13804")])
            self.assertEqual(con.execute("SELECT jf_id, value FROM custom_values WHERE field='location'").fetchone()[:],
                             ("b" * 32, "Shelf 9"))
            self.assertEqual(rename.load_pending(data), [])
            con.close()
        fake.shutdown()
        fake.server_close()

    def test_split_film_becomes_one_item(self):
        from gmm.sources.jellyfin_api import JellyfinClient
        fake = ThreadingHTTPServer(("127.0.0.1", 0), FakeJellyfin)
        threading.Thread(target=fake.serve_forever, daemon=True).start()
        client = JellyfinClient(f"http://127.0.0.1:{fake.server_port}", "KEY")
        with tempfile.TemporaryDirectory() as root:
            d = Path(root) / "Movies" / "Dead Again (1991)"
            d.mkdir(parents=True)
            for n in ("Dead Again (1991) (1-2).avi", "Dead Again (1991) (2-2).avi"):
                (d / n).write_bytes(b"x")
            data = Path(root) / "data"
            data.mkdir()
            con = catalog.connect(data / "catalog.db")

            class On(DriveCheck):
                def __call__(self, x):
                    return True
            sy = Syncer(con, [], On())
            sy.add(Record(jf_id="d" * 32, jf_type="Movie", name="Dead Again", path=str(d / "Dead Again (1991) (1-2).avi"),
                          year=1991, tmdb_id="11498", imdb_id="tt0101669"))
            sy.add(Record(jf_id="e" * 32, jf_type="Movie", name="Episode 2", path=str(d / "Dead Again (1991) (2-2).avi"),
                          year=2018))
            post_process(con)
            con.commit()
            t = dict(con.execute("SELECT * FROM titles WHERE jf_id = ?", ("d" * 32,)).fetchone())
            plan = rename.preview(t, {})
            new = rename.apply(plan, "")
            moved = rename.new_paths(plan, new)
            rename.notify_jellyfin(client, [o for o, _ in moved], [n for _, n in moved], plan["folder"],
                                   os.path.dirname(new))
            self.assertEqual(len([u for u in FakeJellyfin.updates[-1]["Updates"] if u["UpdateType"] == "Created"]), 2)
            FakeJellyfin.new_ids = {"Tmdb": "11498", "Imdb": "tt0101669"}
            rename.save_pending(data, [{"old_jf_id": "d" * 32, "other_jf_ids": ["e" * 32], "old_path": t["path"],
                                        "new_path": moved[0][1], "match": {"tmdb_id": "11498", "imdb_id": "tt0101669"},
                                        "created": 0}])
            with mock.patch("gmm.rename.time.sleep"):
                self.assertEqual(rename.process_pending(con, client, {}, data, log=lambda m: None), 1)
            rows = [tuple(r) for r in con.execute("SELECT jf_id, path FROM titles")]
            self.assertEqual(rows, [("b" * 32, moved[0][1])])       # one film, filed under part 1
            con.close()
        fake.shutdown()
        fake.server_close()


if __name__ == "__main__":
    unittest.main()
