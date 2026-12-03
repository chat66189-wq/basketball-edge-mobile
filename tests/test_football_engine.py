import itertools
import unittest
from datetime import datetime, timedelta, timezone

from football_engine import (
    _is_finished,
    _valid_score,
    de_vig_probabilities,
    fit_goal_model,
    market_probability,
)


def sample_matches(count=120):
    teams = ["North FC", "South FC", "East FC", "West FC"]
    start = datetime(2026, 7, 1, tzinfo=timezone.utc)
    rows = []
    for round_number in range(20):
        for pair_index, (a, b) in enumerate(itertools.combinations(teams, 2)):
            home, away = (a, b) if (round_number + pair_index) % 2 == 0 else (b, a)
            rows.append({
                "event_id": f"match-{round_number}-{pair_index}",
                "competition": "Test Premier League",
                "date": (start + timedelta(days=len(rows))).isoformat(),
                "home_team": home,
                "away_team": away,
                "home_goals": 1 + (round_number + pair_index) % 3,
                "away_goals": (round_number + 2 * pair_index) % 2,
                "status": "finished",
            })
    return rows


class FootballGoalModelTests(unittest.TestCase):
    def setUp(self):
        self.matches = sample_matches()

    def test_probability_distribution_is_normalized(self):
        model = fit_goal_model(
            self.matches,
            competition="Test Premier League",
            home_team="North FC",
            away_team="South FC",
            as_of="2026-12-01T00:00:00Z",
        )
        probabilities = model["probabilities"]
        self.assertAlmostEqual(
            probabilities["home"] + probabilities["draw"] + probabilities["away"],
            1.0,
            places=10,
        )
        self.assertAlmostEqual(probabilities["btts_yes"] + probabilities["btts_no"], 1.0, places=10)
        self.assertAlmostEqual(sum(sum(row) for row in model["score_matrix"]), 1.0, places=10)
        self.assertEqual(model["model_validation_status"], "EXPLORATORY_NOT_VALIDATED")

    def test_future_matches_are_excluded(self):
        forecast = "2026-12-01T00:00:00Z"
        baseline = fit_goal_model(
            self.matches, competition="Test Premier League",
            home_team="North FC", away_team="South FC", as_of=forecast,
        )
        later = dict(self.matches[-1])
        later["event_id"] = "future"
        later["date"] = "2026-12-01T00:00:00Z"
        later["home_goals"] = 10
        with_future = fit_goal_model(
            self.matches + [later], competition="Test Premier League",
            home_team="North FC", away_team="South FC", as_of=forecast,
        )
        self.assertEqual(baseline["historical_matches"], with_future["historical_matches"])
        self.assertAlmostEqual(baseline["lambda_home"], with_future["lambda_home"], places=12)

    def test_insufficient_competition_history_abstains(self):
        with self.assertRaisesRegex(ValueError, "insufficient_competition_history"):
            fit_goal_model(
                self.matches[:50], competition="Test Premier League",
                home_team="North FC", away_team="South FC", as_of="2026-12-01T00:00:00Z",
            )

    def test_total_half_goal_over_and_under_are_complements(self):
        model = fit_goal_model(
            self.matches,
            competition="Test Premier League",
            home_team="North FC",
            away_team="South FC",
            as_of="2026-12-01T00:00:00Z",
        )
        over = market_probability(model, "total", "over", 2.5)
        under = market_probability(model, "total", "under", 2.5)
        self.assertAlmostEqual(over + under, 1.0, places=10)

    def test_asian_or_integer_goal_lines_are_not_silently_approximated(self):
        model = fit_goal_model(
            self.matches,
            competition="Test Premier League",
            home_team="North FC",
            away_team="South FC",
            as_of="2026-12-01T00:00:00Z",
        )
        with self.assertRaisesRegex(ValueError, "only_half_goal_totals_supported"):
            market_probability(model, "total", "over", 2.25)

    def test_extra_time_and_penalty_results_are_excluded_from_90_minute_model(self):
        self.assertFalse(_is_finished({"status": "AET"}))
        self.assertFalse(_is_finished({"status": "PEN"}))
        self.assertTrue(_is_finished({"status": "FT"}))

    def test_conflicting_duplicate_fixture_ids_are_rejected(self):
        duplicate = dict(self.matches[-1])
        duplicate["home_goals"] = int(duplicate["home_goals"]) + 1
        with self.assertRaisesRegex(ValueError, "conflicting_duplicate_football_event_id"):
            fit_goal_model(
                self.matches + [duplicate],
                competition="Test Premier League",
                home_team="North FC",
                away_team="South FC",
                as_of="2026-12-01T00:00:00Z",
            )

    def test_non_integer_and_impossible_scores_are_rejected(self):
        self.assertIsNone(_valid_score({"home_goals": 1.5, "away_goals": 0}))
        self.assertIsNone(_valid_score({"home_goals": -1, "away_goals": 0}))
        self.assertIsNone(_valid_score({"home_goals": 0, "away_goals": 31}))

    def test_three_way_de_vig_sums_to_one(self):
        fair = de_vig_probabilities({"home": 2.1, "draw": 3.4, "away": 3.8})
        self.assertEqual(set(fair), {"home", "draw", "away"})
        self.assertAlmostEqual(sum(fair.values()), 1.0, places=12)

    def test_two_way_de_vig_sums_to_one(self):
        fair = de_vig_probabilities({"yes": 1.8, "no": 2.0})
        self.assertAlmostEqual(sum(fair.values()), 1.0, places=12)


if __name__ == "__main__":
    unittest.main()
