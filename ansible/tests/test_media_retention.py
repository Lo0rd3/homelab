import importlib.util
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = ROOT / "roles/media_retention/files/retention.py"
SPEC = importlib.util.spec_from_file_location("media_retention", MODULE_PATH)
retention = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(retention)


class MediaRetentionTest(unittest.TestCase):
    def test_jellyfin_path_matches_servarr_library_path(self):
        class Jellyfin:
            def call(self, method, path):
                return {"Items": [{
                    "Path": "/media/movies/Film/movie.mkv",
                    "UserData": {
                        "Played": True,
                        "LastPlayedDate": "2025-01-01T00:00:00Z",
                    },
                }]}

        watched = retention.gather_watches(Jellyfin(), [{"Id": "account"}])
        self.assertIn("/data/movies/Film/movie.mkv", watched)

    def test_fully_watched_film_becomes_eligible_after_five_days(self):
        film = {"kind": "movie", "watched_by": {"a", "b"}, "accounts": {"a", "b"},
                "watched_at": 1_000, "now": 1_000 + 5 * 86400}
        self.assertTrue(retention.is_eligible(film))

    def test_unwatched_and_recently_watched_items_are_ineligible(self):
        base = {"kind": "movie", "watched_by": {"a"}, "accounts": {"a"},
                "watched_at": 10_000, "now": 10_000 + 4 * 86400}
        self.assertFalse(retention.is_eligible(base))
        base["watched_by"] = set()
        base["now"] += 30 * 86400
        self.assertFalse(retention.is_eligible(base))

    def test_partial_watch_by_any_account_is_ineligible(self):
        episode = {"kind": "episode", "watched_by": {"a"}, "accounts": {"a", "b"},
                   "watched_at": 0, "now": 10 * 86400}
        self.assertFalse(retention.is_eligible(episode))

    def test_movie_and_episode_candidates_share_watched_eligibility(self):
        now = 1_000 + 5 * 86400
        watched_at = 1_000
        watched = {
            "/data/movies/film.mkv": {"account": watched_at},
            "/data/tv/episode.mkv": {"account": watched_at},
        }
        plan = retention.plan_deletions(
            watched,
            [{"Id": "account"}],
            [{"movieFile": {"id": 1, "path": "/data/movies/film.mkv"}}],
            [{
                "id": 2,
                "seriesId": 3,
                "seasonNumber": 1,
                "episodeIds": [4],
                "path": "/data/tv/episode.mkv",
            }],
            [{"id": 3, "seasons": [{"seasonNumber": 1, "monitored": False}]}],
            now,
        )
        self.assertEqual(
            plan,
            [
                ("movie", 1, "/data/movies/film.mkv"),
                ("episode", 2, "/data/tv/episode.mkv"),
            ],
        )

    def test_series_keeps_a_full_season_before_later_requested_start_season(self):
        seasons = {
            1: {"episode_ids": {1, 2, 3}, "requested": False},
            2: {"episode_ids": {4, 5, 6}, "requested": False},
            3: {"episode_ids": {7, 8}, "requested": True},
        }
        removable = retention.seasons_outside_buffer(seasons, full_seasons={1, 2, 3})
        self.assertEqual(removable, {1})
        seasons[1]["requested"] = True
        self.assertEqual(
            retention.seasons_outside_buffer(seasons, full_seasons={1, 2, 3}),
            {2},
        )


if __name__ == "__main__":
    unittest.main()
