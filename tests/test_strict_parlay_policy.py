from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app.py").read_text(encoding="utf-8")
HTML = (ROOT / "index.html").read_text(encoding="utf-8")
SERVICE_WORKER = (ROOT / "sw.js").read_text(encoding="utf-8")
ODDSPAPI = (ROOT / "oddspapi_provider.py").read_text(encoding="utf-8")
OPTIMIZER = (ROOT / "parlay_optimizer.py").read_text(encoding="utf-8")


class StrictParlayPolicyTests(unittest.TestCase):
    def test_automatic_parlays_cannot_enable_best_effort(self):
        self.assertIn("best_effort_requested = False", APP)
        self.assertNotIn('id="best-effort-mode"', HTML)
        self.assertIn("best_effort:false", HTML)

    def test_each_leg_keeps_seventy_percent_conservative_minimum(self):
        self.assertIn("MIN_ESTIMATED_LEG_PROBABILITY = 0.70", APP)
        self.assertIn("MIN_RAW_MODEL_PROBABILITY = 0.72", APP)
        self.assertIn('"conservative_probability_below_70pct"', APP)

    def test_automatic_search_uses_alternative_aware_grouped_optimizer(self):
        self.assertIn("strict_best_parlay, parlay_search_diagnostics = best_automatic_parlay(", APP)
        self.assertIn('"parlay_search": parlay_search_diagnostics', APP)
        self.assertIn("grouped_log_odds_dynamic_programming", OPTIMIZER)

    def test_two_bookmaker_paired_consensus_is_required(self):
        self.assertIn("MIN_AUTOMATIC_BOOKMAKER_CONSENSUS = 2", APP)
        self.assertIn('reject("fewer_than_2_bookmakers")', APP)
        self.assertIn("MAX_MARKET_DISPERSION = 0.04", APP)

    def test_uncertainty_haircut_is_dynamic_but_capped(self):
        self.assertIn("PROBABILITY_UNCERTAINTY_HAIRCUT = 0.02", APP)
        self.assertIn("MAX_DYNAMIC_UNCERTAINTY_ADJUSTMENT = 0.005", APP)
        self.assertIn("effective_haircut, haircut_adjustments = _uncertainty_haircut(", APP)
        self.assertIn('"probability_uncertainty_adjustments_pp"', APP)

    def test_joint_parlay_estimate_has_a_thirty_percent_floor(self):
        self.assertIn("MIN_PARLAY_JOINT_PROBABILITY = 0.30", APP)
        self.assertIn("if hit_probability < MIN_PARLAY_JOINT_PROBABILITY:", OPTIMIZER)
        self.assertIn('"minimum_joint_probability": MIN_PARLAY_JOINT_PROBABILITY', OPTIMIZER)

    def test_consensus_breakdown_is_reported(self):
        self.assertIn("bookmaker_groups_1_house", APP)
        self.assertIn("bookmaker_groups_2_houses", APP)
        self.assertIn("bookmaker_groups_3plus_houses", APP)
        self.assertIn("fewer_than_2_bookmakers", HTML)

    def test_near_miss_diagnostics_do_not_relax_strict_filters(self):
        self.assertIn('"near_miss_markets": sorted(', APP)
        self.assertIn('"failed_filters": failed_filters', APP)
        self.assertIn("MIN_ESTIMATED_LEG_PROBABILITY = 0.70", APP)
        self.assertIn("MIN_RAW_MODEL_PROBABILITY = 0.72", APP)

    def test_app_attempts_history_for_missing_leagues_even_when_some_games_match(self):
        self.assertIn("const hasMissingFixtureHistory=fixtureLabelsForTopUp.some", HTML)
        self.assertIn("if(data.provider==='OddsPapi'&&(hasMissingFixtureHistory||hasTeamHistoryDeficit))", HTML)
        self.assertNotIn("data.matches_matching_imported_competitions||0)===0", HTML)

    def test_ncaam_and_g_league_fixture_aliases_are_normalized_consistently(self):
        self.assertIn(') else "men"', APP)
        self.assertIn('return "nbagleague"', APP)
        self.assertIn(') else "men"', ODDSPAPI)
        self.assertIn('return "nbagleague"', ODDSPAPI)
        self.assertIn("const ncaaGender=(label.includes('women')", HTML)
        self.assertIn("if(label.startsWith('nbagleague'))return 'nbagleague'", HTML)

    def test_service_worker_refreshes_navigation_and_invalidates_prior_cache(self):
        self.assertIn("basketball-edge-v52-market-calibrated-x3", SERVICE_WORKER)
        self.assertIn("event.request.mode==='navigate'", SERVICE_WORKER)

    def test_automatic_parlay_requires_current_walk_forward_calibration(self):
        self.assertIn("CALIBRATION_MIN_HIGH_CONFIDENCE_GAMES = 50", APP)
        self.assertIn("CALIBRATION_REQUIRED_LOWER_BOUND = 0.70", APP)
        self.assertIn("calibration_record = CALIBRATION_REPORT_CACHE.get(calibration_id)", APP)
        self.assertIn("_history_fingerprint(all_games, all_stats)", APP)
        self.assertIn("market_type_not_validated_by_backtest", HTML)

    def test_automatic_parlay_is_exactly_three_legs_and_market_specific_validation(self):
        self.assertIn("required_legs=3", APP)
        self.assertIn("MARKET_BACKTEST_TYPES = (", APP)
        self.assertIn("_market_backtest_forecasts(", APP)
        self.assertIn("candidate.get(\"market\") in permitted_for_competition", APP)
        self.assertIn('"permitted_market_competitions": permitted_market_competitions', APP)
        self.assertIn("Calibración independiente por mercado", HTML)
        self.assertIn("X3 exacta", HTML)
        self.assertIn('"required_parlay_legs": 3', APP)

    def test_manual_quote_consensus_requires_two_houses_but_keeps_selected_house(self):
        start = APP.index('@app.post("/api/parlay/bookmaker-recommend")')
        end = APP.index('@app.get("/api/hoopsapi/status")', start)
        manual_route = APP[start:end]
        self.assertIn('quote_house not in {"GanamosVIP", "Azar247"}', manual_route)
        self.assertIn('"bookmaker": quote_house', manual_route)
        self.assertIn('candidate.get("bookmaker") == house', manual_route)
        score_start = APP.index("def _score_fixture")
        score_end = APP.index("def _score_fixture_preview", score_start)
        score = APP[score_start:score_end]
        self.assertIn("if bookmaker_count < MIN_AUTOMATIC_BOOKMAKER_CONSENSUS:", score)
        self.assertIn("if max_dispersion_pp > MAX_MARKET_DISPERSION * 100.0:", score)

    def test_ui_discloses_brier_and_calibrated_but_not_guaranteed_parlay_status(self):
        self.assertIn("<th>Brier</th>", HTML)
        self.assertIn("CALIBRATED_MARKETS_NOT_GUARANTEED", APP)
        self.assertIn("superaron la calibración histórica independiente", HTML)
        self.assertIn("no con cuotas históricas de la casa", HTML)

    def test_manual_bookmaker_route_requires_current_calibration_and_exact_x3(self):
        start = APP.index('@app.post("/api/parlay/bookmaker-recommend")')
        end = APP.index('@app.get("/api/hoopsapi/status")', start)
        manual_route = APP[start:end]
        self.assertIn("CALIBRATION_REPORT_CACHE.get(calibration_id)", manual_route)
        self.assertIn("_history_fingerprint(all_games, all_stats)", manual_route)
        self.assertIn("candidate.get(\"passes_strict_filters\", False)", manual_route)
        self.assertIn("candidate.get(\"market\") in permitted_markets_by_competition", manual_route)
        self.assertIn("manual_consensus_candidates", manual_route)
        self.assertIn("manual_consensus_candidates, target_odds, required_legs=3", manual_route)
        self.assertNotIn("for leg_count in range(1,", manual_route)
        self.assertIn("MIN_AUTOMATIC_BOOKMAKER_CONSENSUS", manual_route)

    def test_one_tap_runs_backtest_before_odds_lookup(self):
        self.assertIn("requestCalibration(games,teamStats)", HTML)
        self.assertLess(HTML.index("let calibration=await requestCalibration(games,teamStats)"), HTML.index("let data=await requestRecommendation(games,teamStats,calibration.calibration_id)"))
        self.assertIn("simulations:1000", HTML)


    def test_backtest_only_top_ups_teams_in_the_selected_fixture_window(self):
        self.assertIn("refreshHistoryBeforeCalibration", HTML)
        self.assertLess(
            HTML.index("calibration=await refreshHistoryBeforeCalibration(calibration)"),
            HTML.index("let data=await requestRecommendation(games,teamStats,calibration.calibration_id)")
        )
        refresh_flow = HTML.split("const refreshHistoryBeforeCalibration=async report=>{", 1)[1].split(
            "const showCalibrationBlock=", 1
        )[0]
        self.assertIn("fixtureRows.filter", refresh_flow)
        self.assertIn("inWindow.slice(0,40)", refresh_flow)
        self.assertIn("if(deficits.length>=12)break", refresh_flow)
        self.assertIn("autoTopUpHistoryForFixtures({", refresh_flow)
        self.assertNotIn("Object.entries(audit).flatMap", refresh_flow)

    def test_backtest_uses_normalized_team_matching_but_keeps_12_game_forecast_minimum(self):
        self.assertIn('team_key = _normalise_team_label(row.get("team"))', APP)
        self.assertIn('home_key, away_key = _normalise_team_label(home), _normalise_team_label(away)', APP)
        self.assertIn('if h_rates.games < minimum_history or a_rates.games < minimum_history:', APP)
        self.assertIn("eligibility_minimum_history = max(8, minimum_history - 4)", APP)

    def test_backtest_ui_explains_zero_sample_with_coverage_diagnostics(self):
        self.assertIn("Diagnóstico del historial utilizado", HTML)
        self.assertIn("candidate_games_after_league_filter", HTML)
        self.assertIn("No calculable: 0 partidos", HTML)


if __name__ == "__main__":
    unittest.main()
