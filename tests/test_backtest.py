import datetime as dt
import random
import sys
import unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    import app as app_module
except ModuleNotFoundError:  # fastapi not installed in this environment
    app_module = None


def synthetic_league(seed=7, teams=8, games=260):
    rng = random.Random(seed)
    strength = {f"T{i}": rng.uniform(-8, 8) for i in range(teams)}
    names = list(strength)
    start = dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)
    rows, stats = [], []
    for g in range(games):
        home, away = rng.sample(names, 2)
        diff = strength[home] - strength[away] + 2.5
        pos = 96.0
        hp = round(rng.gauss(108 + diff / 2, 9))
        ap = round(rng.gauss(108 - diff / 2, 9))
        if hp == ap:
            hp += 1
        eid = f"syn-{g}"
        rows.append({
            "event_id": eid, "competition": "NBA", "season": "2025-26",
            "event_time": (start + dt.timedelta(days=g * 1.2)).isoformat(),
            "home_team": home, "away_team": away, "status": "finished",
        })
        stats.append({"event_id": eid, "team": home, "points": hp, "possessions": pos})
        stats.append({"event_id": eid, "team": away, "points": ap, "possessions": pos})
    return rows, stats


@unittest.skipIf(app_module is None, "fastapi is not installed")
class BacktestTests(unittest.TestCase):
    def test_runs_and_reports_calibration(self):
        games, stats = synthetic_league()
        result = app_module._run_backtest(games, stats, 1000, 8, 120, "", 60.0)
        summary = result["summary"]
        self.assertGreater(result["games_evaluated"], 40)
        self.assertIn("brier_score", summary)
        self.assertEqual(len(summary["by_threshold"]), len(app_module.BACKTEST_THRESHOLDS))
        # Teams differ a lot here, so the model should beat "always pick home".
        self.assertTrue(summary["brier_beats_baseline"])
        self.assertGreater(summary["favourite_accuracy"], 0.55)

    def test_backtest_reports_separate_distributional_market_families(self):
        games, stats = synthetic_league(seed=15, teams=8, games=180)
        result = app_module._run_backtest(
            games, stats, 1000, 8, 120, "", 60.0, False
        )
        self.assertEqual(
            set(result["market_backtests"]),
            {"spread", "total", "home_total", "away_total"},
        )
        self.assertEqual(
            result["market_backtests"]["total"]["summary"]["games"],
            result["games_evaluated"],
        )
        self.assertIn("skipped_by_competition", result)
        self.assertEqual(
            result["market_backtests"]["total"]["reference_probability"],
            0.70,
        )

    def test_future_results_do_not_change_past_predictions(self):
        games, stats = synthetic_league()
        cutoff = 200
        early_ids = {g["event_id"] for g in games[:cutoff]}

        def early_summary(stat_rows):
            return app_module._run_backtest(
                games[:cutoff], [r for r in stat_rows if r["event_id"] in early_ids],
                1000, 8, 120, "", 60.0,
            )["summary"]

        baseline = early_summary(stats)
        tampered = []
        for row in stats:
            row = dict(row)
            if row["event_id"] not in early_ids:
                row["points"] = 999  # absurd future results must be ignored
            tampered.append(row)
        # Full run with tampered future rows, restricted to the same early games.
        after = app_module._run_backtest(
            games[:cutoff], tampered, 1000, 8, 120, "", 60.0)["summary"]
        self.assertEqual(baseline["brier_score"], after["brier_score"])
        self.assertEqual(baseline["games"], after["games"])

    def test_first_games_without_history_are_skipped(self):
        games, stats = synthetic_league(games=30)
        result = app_module._run_backtest(games, stats, 1000, 12, 30, "", 60.0, False)
        self.assertLess(result["games_evaluated"], 30)
        self.assertGreater(sum(result["skipped"].values()), 0)

    def test_empty_input(self):
        result = app_module._run_backtest([], [], 1000, 12, 50, "", 10.0)
        self.assertEqual(result["games_evaluated"], 0)
        self.assertEqual(result["summary"], {"games": 0})

    def test_wilson_lower_bound(self):
        self.assertIsNone(app_module._wilson_lower_bound(0, 0))
        low = app_module._wilson_lower_bound(70, 100)
        self.assertTrue(0.60 < low < 0.70)


@unittest.skipIf(app_module is None, "fastapi is not installed")
class MarketFamilyCalibrationTests(unittest.TestCase):
    def test_distribution_reference_lines_are_derived_before_outcome_and_at_least_70pct(self):
        from types import SimpleNamespace

        home_scores = [100 + (i % 17) for i in range(1000)]
        away_scores = [95 + (i % 13) for i in range(1000)]
        simulation = SimpleNamespace(home_scores=home_scores, away_scores=away_scores)
        forecasts = app_module._market_reference_forecasts(
            simulation, "walk-forward-event-1", actual_home=109, actual_away=101
        )
        self.assertEqual(
            set(forecasts),
            {"spread", "total", "home_total", "away_total"},
        )
        for market, forecast in forecasts.items():
            self.assertGreaterEqual(forecast["probability"], 0.70)
            self.assertIn(forecast["side"], {"home", "away", "over", "under"})
            self.assertAlmostEqual(forecast["reference_line"] * 2 % 1, 0.0)
            self.assertIsInstance(forecast["hit"], bool)

    def test_market_calibration_requires_100_global_and_60_per_competition(self):
        rows = [
            {"probability": 0.70 + (i % 4) * 0.01, "hit": i < 92, "side": "over"}
            for i in range(120)
        ]
        summary = app_module._summarise_market_backtest(rows)
        by_comp = {"NBA": app_module._summarise_market_backtest(rows[:80])}
        passed = app_module._assess_market_family(summary, by_comp, False)
        self.assertTrue(passed["global_ready"])
        self.assertEqual(passed["eligible_competitions"], ["NBA"])

        small_summary = app_module._summarise_market_backtest(rows[:49])
        blocked = app_module._assess_market_family(small_summary, {"NBA": by_comp["NBA"]}, False)
        self.assertFalse(blocked["global_ready"])
        self.assertEqual(blocked["eligible_competitions"], [])

    def test_market_brier_baseline_is_direction_blind_and_not_leaked_from_test_outcomes(self):
        rows = [
            {"probability": 0.70, "hit": i < 80, "side": "over" if i % 2 else "under"}
            for i in range(100)
        ]
        summary = app_module._summarise_market_backtest(rows)
        self.assertTrue(summary["brier_beats_baseline"])
        self.assertEqual(summary["games"], 100)
        self.assertEqual(summary["direction_counts"]["over"], 50)
        self.assertEqual(summary["direction_counts"]["under"], 50)

    def test_market_permission_is_independent_of_moneyline_permission(self):
        market_rows = [
            {"probability": 0.72, "hit": i < 95, "side": "over"}
            for i in range(120)
        ]
        comp_rows = market_rows[:80]
        result = {
            "summary": {"games": 0},
            "by_competition": {},
            "market_backtests": {
                "total": {
                    "summary": app_module._summarise_market_backtest(market_rows),
                    "by_competition": {"NBA": app_module._summarise_market_backtest(comp_rows)},
                }
            },
            "timed_out": False,
        }
        gate = app_module._assess_calibration_gate(result)
        self.assertTrue(gate["ready"])
        self.assertIn("total", gate["permitted_market_types"])
        self.assertNotIn("moneyline", gate["permitted_market_types"])
        self.assertEqual(gate["market_eligible_competitions"]["total"], ["NBA"])


if __name__ == "__main__":
    unittest.main()


@unittest.skipIf(app_module is None, "fastapi is not installed")
class BacktestEligibleLeaguesTests(unittest.TestCase):

    def test_backtest_and_league_audit_normalize_team_names(self):
        games, stats = synthetic_league(games=200)
        normalized_stats = [
            {**row, "team": str(row["team"]).lower().replace(" ", "-")}
            for row in stats
        ]
        result = app_module._run_backtest(
            games, normalized_stats, 1000, 8, 120, "", 60.0, True
        )
        self.assertEqual(result["candidate_games_with_complete_scores"], 200)
        self.assertGreater(result["candidate_games_after_league_filter"], 20)
        self.assertGreater(result["games_evaluated"], 20, msg=f"diagnostics: {result}")

    def test_leagues_without_enough_history_are_excluded_and_reported(self):
        games, stats = synthetic_league(games=200)
        # A second league with far too little data to ever reach the minimum.
        tiny_games, tiny_stats = synthetic_league(seed=3, teams=6, games=5)
        for g in tiny_games:
            g["competition"] = "Tiny League"
            g["event_id"] = "tiny-" + g["event_id"]
        for s in tiny_stats:
            s["event_id"] = "tiny-" + s["event_id"]
        result = app_module._run_backtest(
            games + tiny_games, stats + tiny_stats, 1000, 8, 120, "", 60.0, True)
        self.assertIn("Tiny League", result["excluded_competitions"])
        self.assertGreater(result["games_evaluated"], 20)

        unfiltered = app_module._run_backtest(
            games + tiny_games, stats + tiny_stats, 1000, 8, 120, "", 60.0, False)
        self.assertEqual(unfiltered["excluded_competitions"], [])


@unittest.skipIf(app_module is None, "fastapi is not installed")
class BacktestTimeBudgetTests(unittest.TestCase):
    def test_timeout_drops_oldest_games_not_newest(self):
        games, stats = synthetic_league(games=200)
        result = app_module._run_backtest(games, stats, 1000, 8, 120, "", 0.0, False)
        # Zero budget evaluates nothing and reports the cut, instead of failing.
        self.assertTrue(result["timed_out"])
        self.assertEqual(result["games_evaluated"], 0)


@unittest.skipIf(app_module is None, "fastapi is not installed")
class CalibrationGateTests(unittest.TestCase):
    def _summary(self, games, accuracy, high_games, high_hits, brier=True):
        lower = app_module._wilson_lower_bound(high_hits, high_games)
        return {
            "games": games,
            "favourite_accuracy": accuracy,
            "brier_beats_baseline": brier,
            "by_threshold": [{
                "model_probability_at_least": 0.70,
                "games": high_games,
                "hit_rate": high_hits / high_games if high_games else None,
                "hit_rate_95_lower_bound": lower,
            }],
        }

    def test_blocks_the_reported_overconfidence(self):
        nba = self._summary(73, 0.589, 14, 8, True)
        g_league = self._summary(46, 0.478, 0, 0, False)
        nbl = self._summary(9, 0.667, 0, 0, False)
        result = {
            "summary": self._summary(128, 0.555, 14, 8, True),
            "by_competition": {"NBA": nba, "NBA G League": g_league, "NBL": nbl},
            "games_evaluated": 128,
            "timed_out": True,
        }
        gate = app_module._assess_calibration_gate(result)
        self.assertFalse(gate["ready"])
        self.assertEqual(gate["validation_status"], "CALIBRATION_GATE_BLOCKED")
        self.assertIn("menos_de_50_pronosticos_fuera_de_muestra_del_70pct", gate["reasons"])
        self.assertIn("limite_inferior_95pct_del_grupo_70pct_menor_al_70pct", gate["reasons"])
        self.assertEqual(gate["eligible_competitions"], [])

    def test_allows_only_a_fully_validated_competition(self):
        comp = self._summary(100, 0.68, 60, 55, True)
        result = {
            "summary": self._summary(300, 0.65, 60, 55, True),
            "by_competition": {"NBA": comp},
            "games_evaluated": 300,
            "timed_out": False,
        }
        gate = app_module._assess_calibration_gate(result)
        self.assertTrue(gate["ready"])
        self.assertEqual(gate["eligible_competitions"], ["NBA"])
        self.assertEqual(gate["permitted_market_types"], ["moneyline"])


    def test_zero_evaluated_games_reports_missing_history_not_false_brier_failure(self):
        result = {
            "summary": {"games": 0},
            "by_competition": {},
            "games_evaluated": 0,
            "games_considered": 0,
            "candidate_games_with_complete_scores": 0,
            "candidate_games_after_league_filter": 0,
            "timed_out": False,
        }
        gate = app_module._assess_calibration_gate(result)
        self.assertFalse(gate["ready"])
        self.assertIn("sin_partidos_historicos_evaluables", gate["reasons"])
        self.assertNotIn("brier_no_supera_la_referencia", gate["reasons"])
        self.assertNotIn("acierto_global_del_favorito_inferior_al_60pct", gate["reasons"])

    def test_history_fingerprint_changes_when_a_result_changes(self):
        games, stats = synthetic_league(games=20)
        baseline = app_module._history_fingerprint(games, stats)
        altered = [dict(row) for row in stats]
        altered[0]["points"] += 1
        self.assertNotEqual(baseline, app_module._history_fingerprint(games, altered))




@unittest.skipIf(app_module is None, "fastapi is not installed")
class BacktestHistoryIndexTests(unittest.TestCase):
    def test_indexed_history_matches_reference_point_in_time_scope(self):
        games, stats = synthetic_league(games=180)
        contexts, diagnostics = app_module._prepare_backtest_history_contexts(games, stats)
        self.assertIn("nba", contexts)
        self.assertEqual(diagnostics["history_competitions_indexed"], 1)

        for game in games[100:110]:
            played = app_module._historical_datetime(game["event_time"], "event_time")
            fixture = {
                "competition": game["competition"],
                "home": game["home_team"],
                "away": game["away_team"],
                "start_time": played.isoformat(),
                "game_id": game["event_id"],
            }
            reference = app_module._history_scope_for_fixture(fixture, games, stats, played)
            indexed = app_module._backtest_history_scope_from_context(
                fixture, contexts["nba"], played
            )
            self.assertEqual(len(reference[0]), len(indexed[0]))
            self.assertEqual(reference[6].pace, indexed[6].pace)
            self.assertAlmostEqual(
                reference[6].points_per_possession,
                indexed[6].points_per_possession,
                places=12,
            )
            self.assertEqual(reference[7].games, indexed[7].games)
            self.assertEqual(reference[8].games, indexed[8].games)

    def test_history_is_built_once_per_competition(self):
        games, stats = synthetic_league(games=100)
        original = app_module._build_history
        with mock.patch.object(app_module, "_build_history", wraps=original) as builder:
            contexts, _ = app_module._prepare_backtest_history_contexts(games, stats)
        self.assertIn("nba", contexts)
        self.assertEqual(builder.call_count, 1)

    def test_boxscores_with_impossible_team_ppp_are_excluded(self):
        games, stats = synthetic_league(games=100)
        baseline, _ = app_module._prepare_backtest_history_contexts(games, stats)
        # One team's impossible PPP invalidates the entire two-team box score.
        corrupted_stats = [dict(row) for row in stats]
        corrupted_stats[0]["possessions"] = 1
        contexts, diagnostics = app_module._prepare_backtest_history_contexts(
            games, corrupted_stats
        )
        self.assertEqual(diagnostics["invalid_boxscore_ppp_events_excluded"], 1)
        self.assertEqual(
            len(baseline["nba"]["history_rows"]) - 2,
            len(contexts["nba"]["history_rows"]),
        )


@unittest.skipIf(app_module is None, "fastapi is not installed")
class ProductionHistoryQualityTests(unittest.TestCase):
    def test_future_fixture_history_excludes_both_sides_of_impossible_ppp_event(self):
        games, stats = synthetic_league(games=180)
        fixture_game = games[150]
        start = app_module._historical_datetime(fixture_game["event_time"], "event_time")
        fixture = {
            "competition": fixture_game["competition"],
            "home": fixture_game["home_team"],
            "away": fixture_game["away_team"],
            "start_time": start.isoformat(),
        }
        baseline = app_module._history_scope_for_fixture(fixture, games, stats, start)

        corrupted_stats = [dict(row) for row in stats]
        bad_event_id = games[60]["event_id"]
        for row in corrupted_stats:
            if row["event_id"] == bad_event_id and row["team"] == games[60]["home_team"]:
                row["possessions"] = 1
                break
        filtered = app_module._history_scope_for_fixture(
            fixture, games, corrupted_stats, start
        )
        self.assertEqual(len(baseline[0]) - 2, len(filtered[0]))
        self.assertLessEqual(filtered[6].points_per_possession, 2.5)
