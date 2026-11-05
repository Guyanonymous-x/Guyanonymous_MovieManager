import json
import tempfile
import unittest
from pathlib import Path

from gmm import catalog, library
from gmm.sources import Record
from gmm.sync import DriveCheck, Syncer, post_process


class On(DriveCheck):
    def __call__(self, drive):
        return True


def rec(i, path, **kw):
    return Record(jf_id=f"{i:032x}", jf_type="Movie", name=kw.pop("name", f"Item {i}"), path=path, **kw)


class SetsAndShows(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.con = catalog.connect(Path(self.tmp.name) / "c.db")
        sy = Syncer(self.con, [], On())
        recs = [
            rec(1, r"R:\!.Movies (Collections)\B\Blade (Collection)\Blade 1 (1998)\Blade (1998).mkv", name="Blade", year=1998,
                tmdb_collection="735", tmdb_id="36647"),
            rec(2, r"R:\!.Movies (Collections)\B\Blade (Collection)\Blade 2 (2002)\Blade II (2002).mkv", name="Blade II", year=2002,
                tmdb_collection="735", tmdb_id="36586"),
            rec(3, r"R:\TV\Showname (2005)\Season 1\Showname (2005) S01E01.mkv", name="Showname"),
            rec(4, r"R:\TV\Showname (2005)\Season 1\Showname (2005) S01E02E03.mkv", name="Showname"),
            rec(5, r"R:\TV\Showname (2005)\Season 1\Showname (2005) S01E05.mkv", name="Showname"),
            rec(6, r"Q:\Copies\Showname (2005)\Season 1\Showname (2005) S01E05.mkv", name="Showname"),
            rec(7, r"R:\TV\Showname (2005)\Season 2\Showname (2005) S02E01.mkv", name="Showname"),
        ]
        for r in recs:
            sy.add(r)
        self.con.execute("INSERT INTO collection_names VALUES ('735', 'Blade Collection', 'Vampires.', 'x')")
        post_process(self.con)
        self.con.commit()

    def tearDown(self):
        self.con.close()
        self.tmp.cleanup()

    def test_tmdb_and_folder_sets(self):
        sets = {(s, n): o for s, n, o in self.con.execute("SELECT source, name, owned FROM sets")}
        self.assertEqual(sets[("tmdb", "Blade Collection")], 2)
        self.assertEqual(sets[("folder", "Blade")], 2)

    def test_set_missing_parts(self):
        sid = self.con.execute("SELECT id FROM sets WHERE source='tmdb'").fetchone()[0]
        parts = [{"tmdb_id": "36647", "title": "Blade", "year": 1998}, {"tmdb_id": "36586", "title": "Blade II", "year": 2002},
                 {"tmdb_id": "36648", "title": "Blade: Trinity", "year": 2004}]
        self.con.execute("UPDATE sets SET parts_json=?, total=3 WHERE id=?", (json.dumps(parts), sid))
        d = library.set_detail(self.con, sid)
        self.assertEqual([m["title"] for m in d["missing"]], ["Blade: Trinity"])
        # a rebuild keeps what TMDB told us
        library.build_sets(self.con)
        self.assertEqual(self.con.execute("SELECT total FROM sets WHERE source='tmdb'").fetchone()[0], 3)

    def test_show_gaps_and_duplicates(self):
        s = self.con.execute("SELECT id, name, year, seasons, episodes, gaps, dupes FROM shows").fetchall()
        self.assertEqual(len(s), 1)
        sid, name, year, seasons, eps, gaps, dupes = s[0]
        self.assertEqual((name, year, seasons), ("Showname", 2005, 2))
        self.assertEqual(eps, 5)      # S1: 1,2,3,5  S2: 1
        self.assertEqual(gaps, 1)     # S1E04
        self.assertEqual(dupes, 1)    # S1E05 twice
        d = library.show_detail(self.con, sid)
        s1 = d["season_list"][0]
        self.assertEqual([e["n"] for e in s1["episodes"] if not e["files"]], [4])

    def test_season_folder(self):
        self.assertEqual(library.show_folder(r"R:\TV\Show\Season 03"), (r"R:\TV\Show", 3))
        self.assertEqual(library.clean_set_name("!!.Marvel (Collection)"), "Marvel")


if __name__ == "__main__":
    unittest.main()
