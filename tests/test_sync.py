import tempfile
import unittest
from pathlib import Path

from gmm import catalog
from gmm.sources import Record
from gmm.sync import DriveCheck, Syncer, post_process


class FakeDrives(DriveCheck):
    def __init__(self, online):
        super().__init__()
        self.on = set(online)

    def __call__(self, drive):
        return drive in self.on


def rec(i, path, **kw):
    return Record(jf_id=f"{i:032x}", jf_type="Movie", name=kw.pop("name", f"Film {i}"), path=path,
                  date_saved=f"2026-01-0{i} 00:00:00", **kw)


class SyncRules(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.con = catalog.connect(Path(self.tmp.name) / "c.db")

    def tearDown(self):
        self.con.close()
        self.tmp.cleanup()

    def full_sync(self, records, online):
        sy = Syncer(self.con, ["H:\\Movies", "Q:\\Movies"], FakeDrives(online))
        for r in records:
            sy.add(r)
        res = sy.finish_full()
        sy.refresh_drive_status()
        post_process(self.con)
        self.con.commit()
        return res

    def status(self):
        return dict(self.con.execute("SELECT name, status FROM titles"))

    def test_offline_drive_is_never_deleted(self):
        a = rec(1, r"H:\Movies\Alien (1979)\Alien (1979).mkv", name="Alien",
                people=[("Sigourney Weaver", "Actor", "Ripley", 0)], genres=["Horror"])
        b = rec(2, r"Q:\Movies\Heat (1995)\Heat (1995).mkv", name="Heat")
        self.full_sync([a, b], online={"H:\\", "Q:\\"})
        self.con.execute("INSERT INTO custom_values VALUES (?, 'location', 'Shelf 3', '')", (a.jf_id,))
        # H: switched off and Jellyfin no longer lists Alien
        res = self.full_sync([b], online={"Q:\\"})
        self.assertEqual(self.status(), {"Alien": "offline", "Heat": "online"})
        self.assertEqual(res, {"not_in_jellyfin": 0, "kept_offline": 1})
        # everything about Alien is still there
        self.assertEqual(self.con.execute("SELECT count(*) FROM credits").fetchone()[0], 1)
        self.assertEqual(self.con.execute("SELECT value FROM custom_values").fetchone()[0], "Shelf 3")
        self.assertIsNotNone(self.con.execute("SELECT last_seen FROM titles WHERE name='Alien'").fetchone()[0])

    def test_missing_with_drive_on_is_flagged_not_deleted(self):
        a = rec(1, r"H:\Movies\Alien (1979)\Alien (1979).mkv", name="Alien")
        self.full_sync([a], online={"H:\\"})
        res = self.full_sync([], online={"H:\\"})
        self.assertEqual(res["not_in_jellyfin"], 1)
        self.assertEqual(self.status(), {"Alien": "not_in_jellyfin"})

    def test_drive_coming_back_online(self):
        a = rec(1, r"H:\Movies\Alien (1979)\Alien (1979).mkv", name="Alien")
        self.full_sync([a], online=set())
        self.assertEqual(self.status(), {"Alien": "offline"})
        self.full_sync([a], online={"H:\\"})
        self.assertEqual(self.status(), {"Alien": "online"})

    def test_review_flags_and_parsing(self):
        r1 = rec(1, r"P:\Movies\Hercules (2014) 3D HSBS\Hercules.2014.1080p.3D.HSBS.mp4",
                 name="Hercules", year=1997, imdb_id="tt0119282", width=1920, height=1080)
        r2 = rec(2, r"P:\Movies\Showname (2005)\Showname (2005) S01E03 [1080p].mkv", name="Showname")
        self.full_sync([r1, r2], online={"P:\\"})
        row = self.con.execute("SELECT kind, p_year, is_3d, review FROM titles WHERE name='Hercules'").fetchone()
        self.assertEqual((row[0], row[1], row[2]), ("movie", 2014, 1))
        self.assertIn("year 2014 in name, Jellyfin matched 1997", row[3])
        self.assertIn("not in a current library folder", row[3])
        self.assertEqual(self.con.execute("SELECT kind FROM titles WHERE name='Showname'").fetchone()[0], "episode")

    def test_search_index(self):
        a = rec(1, r"H:\Movies\Alien (1979)\Alien (1979).mkv", name="Alien",
                people=[("Sigourney Weaver", "Actor", "Ripley", 0)])
        self.full_sync([a], online={"H:\\"})
        hit = self.con.execute("SELECT rowid FROM titles_fts WHERE titles_fts MATCH 'weaver'").fetchall()
        self.assertEqual(len(hit), 1)


class Sorting(unittest.TestCase):
    def test_drive_and_folder_sorts(self):
        from gmm import search
        with tempfile.TemporaryDirectory() as d:
            con = catalog.connect(Path(d) / "c.db")
            sy = Syncer(con, [], FakeDrives({"H:\\", "Q:\\"}))
            for i, (path, name) in enumerate([(r"Q:\B\Zulu (1964)\Zulu (1964).mkv", "Zulu"),
                                              (r"H:\Z\Alien (1979)\Alien (1979).mkv", "Alien"),
                                              (r"H:\A\Heat (1995)\Heat (1995).mkv", "Heat")], 1):
                sy.add(rec(i, path, name=name))
            post_process(con)
            con.commit()
            names = lambda sort: [r["name"] for r in search.search(con, {"sort": sort})[1]]
            self.assertEqual(names("drive"), ["Alien", "Heat", "Zulu"])     # H: first, A-Z inside
            self.assertEqual(names("path"), ["Heat", "Alien", "Zulu"])      # H:\A, H:\Z, Q:\B
            con.close()


class Locking(unittest.TestCase):
    def test_only_one_sync_at_a_time(self):
        from gmm.sync import SyncBusy, _OneAtATime
        with tempfile.TemporaryDirectory() as d:
            with _OneAtATime(Path(d)):
                with self.assertRaises(SyncBusy):
                    with _OneAtATime(Path(d)):
                        pass
            with _OneAtATime(Path(d)):      # free again afterwards
                pass

    def test_opening_the_catalog_does_not_hold_a_write_lock(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as d:
            a = catalog.connect(Path(d) / "c.db")             # e.g. the TMDB updater, left open
            b = sqlite3.connect(str(Path(d) / "c.db"), timeout=0.2)
            b.execute("INSERT INTO meta VALUES ('x', 'y')")   # e.g. a sync: must not be locked out
            b.commit()
            b.close()
            a.close()


if __name__ == "__main__":
    unittest.main()
