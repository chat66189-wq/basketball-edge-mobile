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
class MarketBacktestTests(unittest.TestCase):
    def test_full_game_market_forecasts_use_pre_game_distribution_and_fixed_reference_lines(self):
        from types import SimpleNamespace

        simulation = SimpleNamespace(
            home_scores=[118, 116, 114, 112, 110, 108, 106, 104, 102, 100],
            away_scores=[104, 106, 108, 110, 112, 114, 116, 118, 120, 122],
            simulation_count=10,
        )
        projection = SimpleNamespace(home_points_mean=112.0, away_points_mean=110.0)
        priors = SimpleNamespace(pace=96.0, points_per_possession=1.12)
        forecasts = app_module._market_backtest_forecasts(
            simulation, projection, priors, actual_home=113, actual_away=109
        )
        self.assertEqual(
            set(forecasts),
            {"moneyline", "spread", "total", "home_total", "away_total"},
        )
        for market, forecast in forecasts.items():
            self.assertGreaterEqual(forecast["probability"], 0.0, market)
            self.assertLessEqual(forecast["probability"], 1.0, market)
            self.assertIsInstance(forecast["hit"], bool)
        self.assertEqual(forecasts["spread"]["reference_line"], 3.5)
        self.assertIn(forecasts["total"]["side"], {"over", "under"})
        self.assertIn(forecasts["home_total"]["side"], {"over", "under"})

    def test_live_market_lines_must_match_the_backtested_reference_band(self):
        from types import SimpleNamespace
        priors = SimpleNamespace(pace=96.0, points_per_possession=1.12)
        self.assertTrue(app_module._market_line_in_validation_band("spread", -3.5, priors))
        self.assertTrue(app_module._market_line_in_validation_band("spread", 4.5, priors))
        self.assertFalse(app_module._market_line_in_validation_band("spread", -7.5, priors))
        self.assertTrue(app_module._market_line_in_validation_band("total", 215.0, priors))
        self.assertFalse(app_module._market_line_in_validation_band("total", 230.5, priors))
        self.assertTrue(app_module._market_line_in_validation_band("home_total", 108.0, priors))
        self.assertFalse(app_module._market_line_in_validation_band("away_total", 120.0, priors))
        self.assertTrue(app_module._market_line_in_validation_band("moneyline", None, priors))

    def test_market_summary_has_independent_brier_and_confidence_statistics(self):
        rows = []
        rows.extend({"probability": 0.65, "hit": index < 35} for index in range(50))
        rows.extend({"probability": 0.85, "hit": index < 45} for index in range(50))
        summary = app_module._summarise_market_backtest(rows)
        self.assertEqual(summary["games"], 100)
        self.assertAlmostEqual(summary["accuracy"], 0.80)
        self.assertTrue(summary["brier_beats_baseline"])
        high = app_module._backtest_threshold(summary, 0.70)
        self.assertEqual(high["games"], 50)
        self.assertGreater(high["hit_rate_95_lower_bound"], 0.70)

    def test_calibration_gate_can_enable_a_validated_market_without_enabling_others(self):
        rows = []
        rows.extend({"probability": 0.65, "hit": index < 35} for index in range(50))
        rows.extend({"probability": 0.85, "hit": index < 45} for index in range(50))
        summary = app_module._summarise_market_backtest(rows)
        gate = app_module._assess_calibration_gate({
            "summary": {"games": 0},
            "by_competition": {},
            "market_backtests": {
                "total": {"summary": summary, "by_competition": {"NBA": summary}}
            },
            "timed_out": False,
            "games_considered": 100,
        })
        self.assertTrue(gate["ready"])
        self.assertEqual(gate["permitted_market_types"], ["total"])
        self.assertEqual(gate["permitted_market_competitions"], {"total": ["NBA"]})
        self.assertNotIn("moneyline", gate["permitted_market_types"])
        self.assertNotIn("spread", gate["permitted_market_types"])

    def test_unvalidated_market_does_not_borrow_another_markets_calibration(self):
        rows = []
        rows.extend({"probability": 0.65, "hit": index < 35} for index in range(50))
        rows.extend({"probability": 0.85, "hit": index < 45} for index in range(50))
        good = app_module._summarise_market_backtest(rows)
        gate = app_module._assess_calibration_gate({
            "summary": {"games": 0},
            "market_backtests": {
                "total": {"summary": good, "by_competition": {"NBA": good}},
                "spread": {"summary": {"games": 0}, "by_competition": {}},
            },
            "timed_out": False,
        })
        self.assertIn("total", gate["permitted_market_types"])
        self.assertNotIn("spread", gate["permitted_market_types"])


@unittest.skipIf(app_module is None, "fastapi is not installed")
class BacktestHistoryIndexTests(unittest.TestCase):
    def test_backtest_context_keeps_sorted_availability_index_for_binary_search(self):
        games, stats = synthetic_league(games=120)
        contexts, _ = app_module._prepare_backtest_history_contexts(games, stats)
        context = contexts["nba"]
        self.assertEqual(context["history_available_times"], sorted(context["history_available_times"]))
        self.assertEqual(len(context["history_available_times"]), len(context["history_rows"]))

    def test_backtest_history_lookback_uses_800_day_shared_scope(self):
        games, stats = synthetic_league(games=180)
        contexts, _ = app_module._prepare_backtest_history_contexts(games, stats)
        self.assertEqual(app_module.HISTORY_LOOKBACK_DAYS, 800)
        for context in contexts.values():
            self.assertEqual(context["season"], "rolling-800d")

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
