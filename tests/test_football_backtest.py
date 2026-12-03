import itertools
import unittest
from datetime import datetime, timedelta, timezone

from football_backtest import run_football_backtest


def sample_matches():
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


class FootballBacktestTests(unittest.TestCase):
    def test_runs_chronological_diagnostics_without_approving_calibration(self):
        result = run_football_backtest(sample_matches(), max_forecasts=20)
        self.assertEqual(result["status"], "WALK_FORWARD_DIAGNOSTIC_ONLY")
        self.assertFalse(result["calibration_gate_ready"])
        self.assertGreater(result["markets"]["one_x_two"]["evaluated"], 0)
        self.assertIsNotNone(result["markets"]["one_x_two"]["brier_score"])
        self.assertIsNotNone(result["markets"]["one_x_two"]["baseline_brier_score"])
        self.assertEqual(result["settings"]["minimum_result_availability_buffer_hours"], 24)

    def test_rejects_too_small_backtest_window(self):
        with self.assertRaisesRegex(ValueError, "max_forecasts_must_be_between"):
            run_football_backtest(sample_matches(), max_forecasts=5)


if __name__ == "__main__":
    unittest.main()
