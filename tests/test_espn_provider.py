from datetime import datetime, timedelta, timezone
import time
import unittest
from unittest.mock import patch

import espn_provider


def _event(start):
    return {
        "id": "event-123",
        "date": start.isoformat(),
        "season": {"year": start.year},
        "status": {"type": {"completed": True, "state": "post"}},
        "competitions": [{
            "competitors": [
                {"homeAway": "home", "team": {"id": "1", "displayName": "Home Team"}, "score": "105"},
                {"homeAway": "away", "team": {"id": "2", "displayName": "Away Team"}, "score": "99"},
            ]
        }],
    }


def _summary():
    def team(team_id):
        return {
            "team": {"id": team_id},
            "statistics": [
                {"name": "fieldGoalsMade-fieldGoalsAttempted", "displayValue": "40-85"},
                {"name": "freeThrowsMade-freeThrowsAttempted", "displayValue": "12-15"},
                {"name": "offensiveRebounds", "displayValue": "10"},
                {"name": "totalTurnovers", "displayValue": "12"},
            ],
        }
    return {"boxscore": {"teams": [team("1"), team("2")]}}


class ESPNProviderTests(unittest.TestCase):
    def test_scoreboard_cache_is_bounded_across_multiple_sync_chunks(self):
        previous = list(espn_provider._CACHE.items())
        try:
            espn_provider._CACHE.clear()
            now = time.time()
            size = espn_provider._CACHE_MAX_ENTRY_BYTES
            espn_provider._remember_json("month-a", now + 600, {"month": "a"}, size)
            espn_provider._remember_json("month-b", now + 600, {"month": "b"}, size)
            espn_provider._remember_json("month-c", now + 600, {"month": "c"}, size)

            self.assertEqual(list(espn_provider._CACHE.keys()), ["month-b", "month-c"])
            self.assertLessEqual(len(espn_provider._CACHE), espn_provider._CACHE_MAX_ENTRIES)
            self.assertLessEqual(
                sum(entry[2] for entry in espn_provider._CACHE.values()),
                espn_provider._CACHE_MAX_BYTES,
            )

            espn_provider._remember_json(
                "oversized", now + 600, {}, espn_provider._CACHE_MAX_ENTRY_BYTES + 1
            )
            self.assertNotIn("oversized", espn_provider._CACHE)
            self.assertEqual(espn_provider._cached_json("month-b", now)["month"], "b")
        finally:
            espn_provider._CACHE.clear()
            for key, value in previous:
                espn_provider._CACHE[key] = value

    def test_large_espn_responses_are_processed_serially_with_a_lower_cap(self):
        self.assertEqual(espn_provider.MAX_SCOREBOARD_WORKERS, 1)
        self.assertEqual(espn_provider.MAX_WORKERS, 1)
        self.assertEqual(espn_provider.MAX_RESPONSE_BYTES, 16 * 1024 * 1024)

    def test_competition_aliases_are_explicit_and_keep_women_separate(self):
        self.assertEqual(espn_provider._competition_key("NBA"), "nba")
        self.assertEqual(espn_provider._competition_key("NBA G League Tip-Off Tournament"), "nbagleague")
        self.assertEqual(espn_provider._competition_key("NCAA, Regular Season"), "ncaadivision1men")
        self.assertEqual(espn_provider._competition_key("NCAA Women, Regular Season"), "ncaadivision1women")
        self.assertEqual(espn_provider._competition_key("NBL"), "nbl")
        self.assertNotEqual(
            espn_provider._competition_key("NCAA, Regular Season"),
            espn_provider._competition_key("NCAA Women, Regular Season"),
        )

    def test_team_boxscore_requires_actual_attempts_rebounds_and_turnovers(self):
        entry = _summary()["boxscore"]["teams"][0]
        stats = espn_provider._team_stats(entry, 105.0)
        self.assertIsNotNone(stats)
        self.assertEqual(stats["fga"], 85.0)
        self.assertEqual(stats["fta"], 15.0)
        self.assertEqual(stats["oreb"], 10.0)
        self.assertEqual(stats["tov"], 12.0)
        self.assertAlmostEqual(stats["possessions"], 93.6)
        incomplete = {"statistics": [{"name": "points", "displayValue": "105"}]}
        self.assertIsNone(espn_provider._team_stats(incomplete, 105.0))

    def test_fixture_parser_accepts_scheduled_without_score_and_rejects_started_games(self):
        start = datetime.now(timezone.utc) + timedelta(days=2)
        scheduled = _event(start)
        scheduled["status"] = {"type": {"completed": False, "state": "pre", "name": "STATUS_SCHEDULED"}}
        for competitor in scheduled["competitions"][0]["competitors"]:
            competitor.pop("score", None)
        parsed = espn_provider._fixture_from_scoreboard(
            scheduled, espn_provider.LEAGUES["nba"], start.date(), start.date()
        )
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["fixture_id"], "espn-event-123")
        self.assertEqual(parsed["home_team"], "Home Team")
        self.assertEqual(parsed["away_team"], "Away Team")

        in_progress = dict(scheduled)
        in_progress["status"] = {"type": {"completed": False, "state": "in", "name": "STATUS_IN_PROGRESS"}}
        self.assertIsNone(espn_provider._fixture_from_scoreboard(
            in_progress, espn_provider.LEAGUES["nba"], start.date(), start.date()
        ))

        postponed = dict(scheduled)
        postponed["status"] = {"type": {"completed": False, "state": "pre", "name": "STATUS_POSTPONED"}}
        self.assertIsNone(espn_provider._fixture_from_scoreboard(
            postponed, espn_provider.LEAGUES["nba"], start.date(), start.date()
        ))

    def test_fixtures_reads_public_schedule_without_boxscore_or_odds_calls(self):
        start = datetime.now(timezone.utc) + timedelta(days=3)
        event = _event(start)
        event["status"] = {"type": {"completed": False, "state": "pre", "name": "STATUS_SCHEDULED"}}
        for competitor in event["competitions"][0]["competitors"]:
            competitor.pop("score", None)

        def fake_get(path, params=None, ttl=3600):
            self.assertTrue(path.endswith("/scoreboard"))
            self.assertEqual(ttl, 6 * 3600)
            return {"events": [event]}

        with patch.object(espn_provider, "_month_keys", return_value=[start.strftime("%Y%m")]):
            with patch.object(espn_provider, "_get_json", side_effect=fake_get):
                result = espn_provider.fixtures(
                    "NBA", start.date().isoformat(), start.date().isoformat()
                )

        self.assertEqual(result["provider"], "ESPN public JSON")
        self.assertEqual(result["fixtures_received"], 1)
        self.assertEqual(result["fixtures"][0]["fixture_id"], "espn-event-123")
        self.assertEqual(result["fixtures"][0]["competition"], "NBA")

    def test_fixture_date_window_is_limited_to_31_days(self):
        start = datetime(2026, 1, 1, tzinfo=timezone.utc).date()
        end = start + timedelta(days=31)
        with self.assertRaises(espn_provider.ESPNError) as oversized:
            espn_provider.fixtures("NBA", start.isoformat(), end.isoformat())
        self.assertEqual(oversized.exception.status, 422)

    def test_sync_imports_only_completed_games_with_two_complete_team_boxscores(self):
        played = datetime.now(timezone.utc) - timedelta(days=20)
        event = _event(played)

        def fake_get(path, params=None, ttl=3600):
            if path.endswith("/scoreboard"):
                return {"events": [event]}
            if path.endswith("/summary"):
                return _summary()
            raise AssertionError(path)

        with patch.object(espn_provider, "_get_json", side_effect=fake_get):
            result = espn_provider.sync("NBA", days=30, max_games_per_league=10)

        self.assertEqual(result["provider"], "ESPN public JSON")
        self.assertEqual(result["games_received"], 1)
        self.assertEqual(result["complete_boxscore_games"], 1)
        self.assertEqual(result["team_stats_rows"], 2)
        self.assertEqual(result["games"][0]["event_id"], "espn-event-123")
        self.assertEqual({row["team"] for row in result["team_stats"]}, {"Home Team", "Away Team"})

    def test_sync_keeps_good_months_when_one_scoreboard_returns_invalid_json(self):
        now = datetime.now(timezone.utc)
        played = now - timedelta(days=10)
        bad_month = "190001"
        good_month = played.strftime("%Y%m")
        event = _event(played)

        def fake_get(path, params=None, ttl=3600):
            if path.endswith("/scoreboard"):
                if params.get("dates") == bad_month:
                    raise espn_provider.ESPNError("invalid json", 502)
                if params.get("dates") == good_month:
                    return {"events": [event]}
                return {"events": []}
            if path.endswith("/summary"):
                return _summary()
            raise AssertionError(path)

        with patch.object(espn_provider, "_month_keys", return_value=[bad_month, good_month]):
            with patch.object(espn_provider, "_get_json", side_effect=fake_get):
                result = espn_provider.sync("NBA", days=40, max_games_per_league=10)

        self.assertEqual(result["games_received"], 1)
        self.assertEqual(result["team_stats_rows"], 2)
        self.assertEqual(result["failed_scoreboards"], 1)
        self.assertTrue(any("calendarios mensuales no se pudieron leer" in warning
                            for warning in result["warnings"]))

    def test_sync_accepts_a_bounded_date_chunk_and_excludes_other_dates(self):
        now = datetime.now(timezone.utc)
        inside = now - timedelta(days=4)
        outside = now - timedelta(days=18)
        included = _event(inside)
        included["id"] = "included-event"
        excluded = _event(outside)
        excluded["id"] = "excluded-event"

        def fake_get(path, params=None, ttl=3600):
            if path.endswith("/scoreboard"):
                return {"events": [included, excluded]}
            if path.endswith("/summary"):
                return _summary()
            raise AssertionError(path)

        with patch.object(espn_provider, "_get_json", side_effect=fake_get):
            result = espn_provider.sync(
                "NBA",
                start_date=inside.date().isoformat(),
                end_date=now.date().isoformat(),
                max_games_per_league=10,
            )

        self.assertEqual(result["games_received"], 1)
        self.assertEqual(result["start_date"], inside.date().isoformat())
        self.assertEqual(result["end_date"], now.date().isoformat())
        self.assertEqual(result["games"][0]["event_id"], "espn-included-event")

    def test_sync_rejects_unpaired_or_oversized_date_chunks(self):
        with self.assertRaises(espn_provider.ESPNError) as unpaired:
            espn_provider.sync("NBA", start_date="2026-11-01")
        self.assertEqual(unpaired.exception.status, 422)

        with self.assertRaises(espn_provider.ESPNError) as oversized:
            espn_provider.sync("NBA", start_date="2026-10-01", end_date="2026-11-01")
        self.assertEqual(oversized.exception.status, 422)

    def test_unsupported_competition_is_not_silently_mapped(self):
        result = espn_provider.sync("EuroLeague", days=10, max_games_per_league=10)
        self.assertEqual(result["games_received"], 0)
        self.assertEqual(result["competitions_supported"], [])


class ESPNFixtureRouteTests(unittest.TestCase):
    def test_api_exposes_fixture_discovery_endpoint(self):
        from pathlib import Path
        app_source = (Path(__file__).resolve().parents[1] / "app.py").read_text(encoding="utf-8")
        self.assertIn('@app.get("/api/espn/fixtures")', app_source)
        self.assertIn("return await run_in_threadpool(", app_source)
        self.assertIn("fixtures, competitions, start_date, end_date, max_fixtures_per_competition", app_source)


if __name__ == "__main__":
    unittest.main()
