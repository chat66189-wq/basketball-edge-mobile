import unittest
from datetime import datetime, timedelta, timezone

from football_engine import fit_count_model, market_probability, market_settlement_probabilities


def count_history(count=120):
    teams = ["North FC", "South FC", "East FC", "West FC"]
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows = []
    for round_number in range(20):
        for pair_index, (a, b) in enumerate(
            [(teams[0], teams[1]), (teams[0], teams[2]), (teams[0], teams[3]),
             (teams[1], teams[2]), (teams[1], teams[3]), (teams[2], teams[3])]
        ):
            home, away = (a, b) if (round_number + pair_index) % 2 == 0 else (b, a)
            rows.append({
                "event_id": f"stats-{round_number}-{pair_index}",
                "competition": "Test Premier League",
                "date": (start + timedelta(days=len(rows))).isoformat(),
                "home_team": home,
                "away_team": away,
                "home_goals": 1,
                "away_goals": 0,
                "home_corners": 4 + (round_number + pair_index) % 4,
                "away_corners": 3 + (2 * round_number + pair_index) % 4,
                "status": "finished",
            })
    return rows[:count]


class FootballCountMarketTests(unittest.TestCase):
    def test_count_model_builds_complete_distributions_from_real_stat_fields(self):
        model = fit_count_model(
            count_history(),
            competition="Test Premier League",
            home_team="North FC",
            away_team="South FC",
            home_metric_field="home_corners",
            away_metric_field="away_corners",
            as_of="2026-12-01T00:00:00Z",
        )
        self.assertEqual(model["model_validation_status"], "EXPLORATORY_NOT_VALIDATED")
        self.assertGreaterEqual(model["home_history"], 8)
        self.assertGreaterEqual(model["away_history"], 8)
        self.assertAlmostEqual(sum(sum(row) for row in model["count_matrix"]), 1.0, places=10)

    def test_count_market_probabilities_are_complements_and_push_free(self):
        model = fit_count_model(
            count_history(),
            competition="Test Premier League",
            home_team="North FC",
            away_team="South FC",
            home_metric_field="home_corners",
            away_metric_field="away_corners",
            as_of="2026-12-01T00:00:00Z",
        )
        over = market_probability(model, "count_total", "over", 8.5)
        under = market_probability(model, "count_total", "under", 8.5)
        self.assertAlmostEqual(over + under, 1.0, places=10)
        self.assertGreaterEqual(over, 0.0)
        self.assertLessEqual(over, 1.0)
        settlement = market_settlement_probabilities(model, "count_total", "over", 8.5)
        self.assertAlmostEqual(settlement["push"], 0.0)
        self.assertAlmostEqual(settlement["win"] + settlement["loss"], 1.0, places=10)

        home_over = market_probability(model, "count_team_home", "over", 3.5)
        away_over = market_probability(model, "count_team_away", "over", 3.5)
        self.assertGreaterEqual(home_over, 0.0)
        self.assertLessEqual(home_over, 1.0)
        self.assertGreaterEqual(away_over, 0.0)
        self.assertLessEqual(away_over, 1.0)
        home_settlement = market_settlement_probabilities(model, "count_team_home", "over", 3.5)
        self.assertAlmostEqual(home_settlement["push"], 0.0)

    def test_count_model_abstains_when_stat_coverage_is_too_low(self):
        with self.assertRaisesRegex(ValueError, "insufficient_stat_competition_history"):
            fit_count_model(
                count_history(25),
                competition="Test Premier League",
                home_team="North FC",
                away_team="South FC",
                home_metric_field="home_corners",
                away_metric_field="away_corners",
                as_of="2026-12-01T00:00:00Z",
            )

    def test_count_model_never_treats_missing_values_as_zero(self):
        rows = count_history()
        for row in rows:
            row.pop("home_corners", None)
            row.pop("away_corners", None)
        with self.assertRaisesRegex(ValueError, "insufficient_stat_competition_history"):
            fit_count_model(
                rows,
                competition="Test Premier League",
                home_team="North FC",
                away_team="South FC",
                home_metric_field="home_corners",
                away_metric_field="away_corners",
                as_of="2026-12-01T00:00:00Z",
            )


if __name__ == "__main__":
    unittest.main()
