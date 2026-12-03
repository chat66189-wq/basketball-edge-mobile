import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from football_recommend import recommend_football_parlay


def candidate(event_id, bookmaker="Betano", selection="Local"):
    return {
        "event_id": event_id,
        "game": f"{event_id} home vs away",
        "competition": "Test Premier League",
        "season": "2026",
        "start_time": "2026-12-05T18:00:00Z",
        "market": "one_x_two",
        "market_label": "Resultado final 1X2",
        "side": "home",
        "line": None,
        "selection": selection,
        "bookmaker": bookmaker,
        "odds": 1.60,
        "probability": 0.75,
        "raw_model_probability": 0.78,
        "market_probability": 0.65,
        "market_consensus_bookmakers": 2,
        "market_probability_range_pp": 2.0,
        "market_dispersion_max_pp": 2.0,
        "edge_percentage_points": 10.0,
        "expected_value_per_unit": 0.20,
        "quote_age_max_seconds": 1.0,
        "push_probability": 0.0,
        "passes_data_quality_filters": True,
        "passes_strict_filters": True,
        "validation_status": "EXPLORATORY_NOT_VALIDATED",
        "probability_is_calibrated": False,
    }


def history():
    return [
        {"competition": "Test Premier League", "home_team": "A", "away_team": "B",
         "home_goals": 1, "away_goals": 0, "date": "2026-01-01", "status": "finished"}
    ]


class FootballRecommendationTests(unittest.TestCase):
    def _feed(self, event_count):
        base = datetime(2026, 12, 5, tzinfo=timezone.utc)
        rows = []
        for index in range(event_count):
            kickoff = base + timedelta(hours=index * 3)
            rows.append({
                "event_id": f"game-{index}",
                "competition": "Test Premier League",
                "home_team": f"Home {index}",
                "away_team": f"Away {index}",
                "start_time": kickoff.isoformat(),
                "markets": [],
            })
        return {
            "games": rows,
            "count": event_count,
            "matching_fixture_count": event_count,
            "matches_with_odds": event_count,
            "bookmakers_requested": ["Betano", "Pinnacle"],
            "odds_requests_made": 3,
        }

    def test_builds_exact_x3_from_three_distinct_football_matches(self):
        fixtures = self._feed(3)
        def score(fixture, matches, now):
            return [candidate(fixture["event_id"])], {"groups_seen": 1}
        with patch("football_odds_provider.games", return_value=fixtures), patch(
            "football_recommend._analyse_fixture", side_effect=score
        ):
            result = recommend_football_parlay(
                matches=history(),
                window_start=datetime(2026, 12, 5, tzinfo=timezone.utc),
                window_end=datetime(2026, 12, 6, tzinfo=timezone.utc),
                target_odds=4.0,
                now=datetime(2026, 12, 4, tzinfo=timezone.utc),
            )
        self.assertIsNotNone(result["best_parlay"])
        legs = result["best_parlay"]["legs"]
        self.assertEqual(len(legs), 3)
        self.assertEqual(len({leg["event_id"] for leg in legs}), 3)
        self.assertEqual({leg["bookmaker"] for leg in legs}, {"Betano"})
        self.assertEqual(result["sport"], "football")
        self.assertEqual(result["model_validation_status"], "EXPLORATORY_NOT_VALIDATED")

    def test_does_not_force_x3_when_only_two_distinct_matches_exist(self):
        fixtures = self._feed(2)
        def score(fixture, matches, now):
            return [
                candidate(fixture["event_id"], selection="Local"),
                candidate(fixture["event_id"], selection="Empate"),
            ], {"groups_seen": 2}
        with patch("football_odds_provider.games", return_value=fixtures), patch(
            "football_recommend._analyse_fixture", side_effect=score
        ):
            result = recommend_football_parlay(
                matches=history(),
                window_start=datetime(2026, 12, 5, tzinfo=timezone.utc),
                window_end=datetime(2026, 12, 6, tzinfo=timezone.utc),
                target_odds=4.0,
                now=datetime(2026, 12, 4, tzinfo=timezone.utc),
            )
        self.assertIsNone(result["best_parlay"])
        self.assertEqual(result["eligible_games_with_candidates"], 2)

    def test_rejects_windows_longer_than_seven_days(self):
        with self.assertRaisesRegex(ValueError, "football_window_must_be_between"):
            recommend_football_parlay(
                matches=history(),
                window_start=datetime(2026, 12, 1, tzinfo=timezone.utc),
                window_end=datetime(2026, 12, 9, tzinfo=timezone.utc),
                target_odds=4.0,
            )


if __name__ == "__main__":
    unittest.main()
