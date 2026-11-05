import unittest

from gmm.naming import ParsedName, format_name, parse_name, parse_path


class MovieNames(unittest.TestCase):
    def check(self, name, **expected):
        p = parse_name(name)
        for k, v in expected.items():
            self.assertEqual(getattr(p, k), v, f"{name!r}: {k}")
        return p

    def test_preferred_format(self):
        p = self.check(
            "Star Wars 01 - A New Hope (1977) Theatre Release [1080p].mkv",
            kind="movie", title="Star Wars 01 - A New Hope", year=1977,
            series="Star Wars", series_number=1, subtitle="A New Hope",
            edition="Theatre Release", edition_key="theatrical", resolution="1080p",
        )
        self.assertIn("Star Wars: A New Hope", p.title_variants)

    def test_colon_series(self):
        self.check("Star Wars 02: The Empire Strikes Back (1980)",
                   series="Star Wars", series_number=2, subtitle="The Empire Strikes Back", year=1980)

    def test_watch_order_prefix(self):
        p = self.check("05 Iron Man (2008) [2160p]", order_prefix="05",
                       order_prefix_certain=True, year=2008, resolution="2160p")
        self.assertEqual(p.title_variants[0], "Iron Man")

    def test_lettered_prefix(self):
        self.check("12b Thor (2011)", order_prefix="12b", order_prefix_certain=True)

    def test_number_title_is_not_forced_to_prefix(self):
        p = self.check("12 Angry Men (1957)", title="12 Angry Men", order_prefix_certain=False)
        self.assertEqual(p.title_variants[0], "12 Angry Men")

    def test_sequel_number_stays_in_title(self):
        self.check("Scream 2 (1997) 1080p BluRay x264", title="Scream 2", series=None,
                   year=1997, source="BluRay", video_codec="x264")

    def test_dotted_scene_name(self):
        self.check("Some.Movie.2004.1080p.BluRay.x264-GROUP.mkv",
                   title="Some Movie", year=2004, resolution="1080p", tags=["GROUP"])

    def test_dots_in_real_titles_survive(self):
        self.check("Mr. Smith Goes to Washington (1939)", title="Mr. Smith Goes to Washington")

    def test_number_in_title(self):
        self.check("Blade Runner 2049 (2017)", title="Blade Runner 2049", year=2017)
        self.check("1917 (2019) [1080p]", title="1917", year=2019)
        self.check("2001.A.Space.Odyssey.1968.1080p.mkv", title="2001 A Space Odyssey", year=1968)
        self.check("Blade Runner 2049 1080p", title="Blade Runner 2049", year=None)

    def test_imdb_id(self):
        self.check("Movie Title (1999) tt0123456", title="Movie Title", imdb_id="tt0123456")
        self.check("Movie Title (1999) [imdbid-tt0123456]", imdb_id="tt0123456")
        self.check("Movie Title (1999) {imdb-tt0123456}", imdb_id="tt0123456")

    def test_tmdb_id(self):
        self.check("Movie Title (1999) [tmdbid-603]", tmdb_id=603, title="Movie Title")

    def test_editions(self):
        self.check("Blade Runner The Final Cut (1982)", title="Blade Runner",
                   edition="The Final Cut", edition_key="final_cut")
        self.check("Aliens (1986) Director's Cut [1080p]", edition_key="directors_cut")
        self.check("Movie (2001) Extended Edition", edition_key="extended")
        self.check("Movie (2001) {edition-Special Edition}", edition="Special Edition",
                   edition_key="special")

    def test_resolution_aliases(self):
        self.check("Movie (2010) 4K HDR", resolution="2160p", hdr="HDR")

    def test_3d(self):
        self.check("Avatar (2009) 3D HSBS [1080p]", is_3d=True, three_d_format="HSBS")
        self.check("Avatar (2009) 3D", is_3d=True, three_d_format=None)

    def test_no_year(self):
        p = self.check("Unknown Film 720p", title="Unknown Film", year=None)
        self.assertIn("no year found", p.warnings)


class EpisodeNames(unittest.TestCase):
    def test_basic(self):
        p = parse_name("Showname (2005) S01E03 [1080p].mkv")
        self.assertEqual((p.kind, p.title, p.year, p.season, p.episode, p.resolution),
                         ("episode", "Showname", 2005, 1, 3, "1080p"))

    def test_multi_episode_and_title(self):
        p = parse_name("Showname (2005) S02E05E06 The Big Day [720p] WEB-DL")
        self.assertEqual((p.episode, p.episode_end, p.episode_title, p.source),
                         (5, 6, "The Big Day", "WEB-DL"))

    def test_range(self):
        p = parse_name("Showname S01E01-02")
        self.assertEqual((p.episode, p.episode_end), (1, 2))

    def test_1x03(self):
        p = parse_name("Showname 1x03")
        self.assertEqual((p.season, p.episode), (1, 3))


class LooseEpisodesAndRanges(unittest.TestCase):
    def test_year_range(self):
        p = parse_name("Bugs Bunny Pack (1938-2004)")
        self.assertEqual((p.title, p.year, p.year_end), ("Bugs Bunny Pack", 1938, 2004))
        p = parse_name("Aquaman (1967-69)")
        self.assertEqual((p.year, p.year_end), (1967, 1969))

    def test_year_with_note(self):
        p = parse_name("Dick Tracy - Republic Movie Serial (1937, 15 chapters)")
        self.assertEqual((p.title, p.year), ("Dick Tracy - Republic Movie Serial", 1937))

    def test_season_episode_words(self):
        p = parse_name("ST17 Star Trek Ds9 Season 06 Episode 08 - Resurrection  (tt).avi")
        self.assertEqual((p.kind, p.season, p.episode, p.episode_title), ("episode", 6, 8, "Resurrection"))

    def test_ep_and_chapter(self):
        self.assertEqual(parse_name("Bugs Bunny - (Ep. 47) - Baseball Bugs.avi").episode, 47)
        self.assertEqual(parse_name("Dick Tracy - Chapter 04.avi").episode, 4)
        p = parse_name("Flash Gordon's Trip to Mars (1938) epi 4 - Ancient Enemies.avi")
        self.assertEqual((p.year, p.episode), (1938, 4))

    def test_chapter_in_movie_title_with_year_after(self):
        p = parse_name("John Wick Chapter 2 (2017) [1080p]")
        self.assertEqual((p.kind, p.title), ("movie", "John Wick Chapter 2"))

    def test_placeholder_removed(self):
        self.assertEqual(parse_name("Alien (1979) (tt)").tags, [])


class PathCombining(unittest.TestCase):
    def test_shared_folder_keeps_file_title(self):
        p = parse_path("Bugs Bunny Pack (1938-2004)", "Baseball Bugs.avi", shared_folder=True)
        self.assertEqual((p.title, p.year), ("Baseball Bugs", None))

    def test_dvd_structure(self):
        p = parse_path("Out in the Sun [1960]", "VTS_01_1.VOB")
        self.assertEqual((p.title, p.year), ("Out in the Sun", 1960))

    def test_folder_fills_gaps(self):
        p = parse_path("Movie Title (1999) tt0123456", "movie.title.1080p.mkv")
        self.assertEqual((p.year, p.imdb_id, p.resolution), (1999, "tt0123456", "1080p"))
        self.assertEqual(p.title, "Movie Title")

    def test_disagreement_is_flagged(self):
        p = parse_path("Movie Title (1999)", "Movie Title (2003) [1080p].mkv")
        self.assertTrue(any("differs" in w for w in p.warnings))

    def test_season_folder_ignored(self):
        p = parse_path("Season 01", "Showname (2005) S01E03.mkv")
        self.assertEqual(p.title, "Showname")


class Formatting(unittest.TestCase):
    def test_movie_template(self):
        p = parse_name("Star.Wars.1977.Theatrical.1080p.BluRay.mkv")
        out = format_name(p, "{title} ({year}){ edition}{ [resolution]}")
        self.assertEqual(out, "Star Wars (1977) Theatrical [1080p]")

    def test_optional_parts_vanish(self):
        p = ParsedName(raw="", title="Alien", year=1979)
        self.assertEqual(format_name(p, "{title} ({year}){ edition}{ [resolution]}"), "Alien (1979)")

    def test_episode_template(self):
        p = parse_name("showname.2005.s1e3.720p")
        self.assertEqual(format_name(p, "{title} ({year}) S{season:02}E{episode:02}{ [resolution]}"),
                         "showname (2005) S01E03 [720p]")

    def test_windows_safe(self):
        p = ParsedName(raw="", title="Star Wars: A New Hope", year=1977)
        self.assertEqual(format_name(p, "{title} ({year})"), "Star Wars - A New Hope (1977)")


if __name__ == "__main__":
    unittest.main()
