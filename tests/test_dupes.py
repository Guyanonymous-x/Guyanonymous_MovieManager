import os
import tempfile
import unittest
from pathlib import Path

from gmm import catalog, dupes
from gmm.sources import Record
from gmm.sync import DriveCheck, Syncer, post_process


class On(DriveCheck):
    def __call__(self, d):
        return True


def rec(i, path, **kw):
    return Record(jf_id=f"{i:032x}", jf_type="Movie", name=kw.pop("name", "Sons"), path=str(path), **kw)


class Dupes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.con = catalog.connect(self.root / "c.db")

    def tearDown(self):
        self.con.close()
        self.tmp.cleanup()

    def file(self, rel, size=10):
        p = self.root / "drive" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"x" * size)
        return p

    def load(self, recs):
        sy = Syncer(self.con, [], On())
        for r in recs:
            sy.add(r)
        post_process(self.con)
        self.con.commit()

    def test_mismatched_part_twos_do_not_chain(self):
        # Jellyfin reads "(2-2)" as season 2 episode 2 and matches every part 2 to the same TV episode
        recs, n = [], 0
        for title, tt in (("Wild at Heart", "tt0100935"), ("Dead Again", "tt0101669"), ("Heat", "tt0113277")):
            for part in (1, 2):
                n += 1
                f = self.file(f"P/{title} (1990)/{title} (1990) ({tt}) ({part}-2).avi")
                recs.append(rec(n, f, name=title if part == 1 else "Season 2, Episode 2", year=1990 if part == 1 else 1998,
                                imdb_id=tt if part == 1 else "tt0741515"))
        w = self.file("W2/Wild at Heart (1990) [1080p]/Wild at Heart (1990) [1080p].mkv")
        recs.append(rec(99, w, name="Wild at Heart", year=1990, imdb_id="tt0100935"))
        self.load(recs)
        groups = dupes.find_groups(self.con)
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["copies"], 2)
        self.assertEqual(groups[0]["title"], "Wild at Heart")

    def test_groups(self):
        a = self.file("S/Sons (2025) [1080p] [WEBRip]/Sons.2025.1080p.WEBRip.x265.mp4")
        b = self.file("S/Sons (2025) [1080p] [BluRay]/Sons.2025.1080p.BluRay.x264.mp4")
        p1 = self.file("D/Dead Again (1991)/Dead Again (1991) (1-2).avi")
        p2 = self.file("D/Dead Again (1991)/Dead Again (1991) (2-2).avi")
        u1 = self.file("U/Obscure Film (1971)/Obscure Film (1971).avi")
        u2 = self.file("U2/Obscure.Film.1971.DVDRip.avi")
        w1 = self.file("W/Wild at Heart (1990)/Wild at Heart (1990).mkv")
        w2 = self.file("W/Grandmas Kitchen (2011)/Grandmas Kitchen (2011).mkv")
        self.load([
            rec(1, a, name="& Sons", year=2026, imdb_id="tt5265480", size_bytes=2_100, width=1920, height=1080, runtime_min=120),
            rec(2, b, name="& Sons", year=2026, imdb_id="tt5265480", size_bytes=2_300, width=1920, height=1080, runtime_min=120),
            rec(3, p1, name="Dead Again", year=1991, imdb_id="tt0101669"),
            rec(4, p2, name="Episode 2", year=2018),
            rec(5, u1, name="Obscure Film"), rec(6, u2, name="Obscure Film"),
            rec(7, w1, name="Wild at Heart", year=1990, imdb_id="tt0100935"),
            rec(8, w2, name="Wild at Heart", year=1990, imdb_id="tt0100935"),
        ])
        groups = {tuple(sorted(g["ids"])): g for g in dupes.find_groups(self.con)}
        ids = lambda *n: tuple(f"{i:032x}" for i in n)
        self.assertIn(ids(1, 2), groups)                  # same IMDb ID
        self.assertIn(ids(5, 6), groups)                  # same name + year from the file names
        self.assertNotIn(ids(3, 4), groups)               # parts of one split film aren't duplicates
        self.assertFalse(groups[ids(1, 2)]["names_differ"])
        self.assertTrue(groups[ids(7, 8)]["names_differ"])   # probably a wrong match, not a duplicate
        cmp = dupes.compare(self.con, list(ids(1, 2)))
        self.assertEqual(cmp["suggest"], ids(2)[0])       # BluRay beats WEBRip
        self.assertEqual(cmp["best"]["source"], [ids(2)[0]])

    def test_set_aside_and_restore(self):
        a = self.file("S/Sons (2025) [1080p] [WEBRip]/Sons.2025.1080p.WEBRip.x265.mp4")
        (a.parent / "poster.jpg").write_bytes(b"p")
        shared = self.file("Coll (Collection)/Sons (2025).mkv")
        (shared.parent / "Sons (2025).en.srt").write_text("1")
        self.file("Coll (Collection)/Another Film (2001).mkv")
        hold = str(self.root / "drive")
        t = {"path": str(a), "name": "& Sons", "year": 2026, "p_title": "Sons", "p_year": 2025}
        r = dupes.set_aside(t, [hold], hold_root=hold)
        self.assertTrue(r["dedicated"])
        self.assertFalse(a.parent.exists())
        moved_to = Path(r["moved"][0]["to"])
        self.assertEqual(moved_to, self.root / "drive" / dupes.HOLD_DIR / "S" / a.parent.name)
        self.assertTrue((moved_to / "poster.jpg").exists())
        self.assertIn("Sons", (self.root / "drive" / dupes.HOLD_DIR / "Removed by Movie Manager.txt").read_text())
        dupes.restore(r["moved"])
        self.assertTrue(a.exists())
        # in a shared folder only the film and its own files move
        t2 = {"path": str(shared), "name": "& Sons", "year": 2026, "p_title": "Sons", "p_year": 2025}
        r2 = dupes.set_aside(t2, [hold], hold_root=hold)
        self.assertFalse(r2["dedicated"])
        self.assertEqual(sorted(os.listdir(shared.parent)), ["Another Film (2001).mkv"])
        dupes.restore(r2["moved"])
        self.assertTrue((shared.parent / "Sons (2025).en.srt").exists())

    def test_sync_keeps_removed_copies_removed(self):
        a = self.file("S/x/Sons.2025.mp4")
        self.load([rec(1, a, imdb_id="tt5265480")])
        self.con.execute("UPDATE titles SET status='removed', in_library=0")
        self.con.commit()
        self.load([rec(1, a, imdb_id="tt5265480")])       # Jellyfin still lists it for a while
        self.assertEqual(tuple(self.con.execute("SELECT status, in_library FROM titles").fetchone()), ("removed", 0))


if __name__ == "__main__":
    unittest.main()
