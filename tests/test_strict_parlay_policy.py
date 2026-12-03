from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app.py").read_text(encoding="utf-8")
HTML = (ROOT / "index.html").read_text(encoding="utf-8")
SERVICE_WORKER = (ROOT / "sw.js").read_text(encoding="utf-8")
OPTIMIZER = (ROOT / "parlay_optimizer.py").read_text(encoding="utf-8")


class ExploratoryBestAvailablePolicyTests(unittest.TestCase):
    def test_automatic_parlay_applies_65_percent_leg_floor_without_joint_floor(self):
        self.assertIn("MIN_AUTOMATIC_LEG_PROBABILITY = 0.65", APP)
        self.assertNotIn("MIN_RAW_MODEL_PROBABILITY = 0.72", APP)
        self.assertNotIn("MIN_MARKET_PROBABILITY = 0.60", APP)
        self.assertNotIn("MIN_PARLAY_JOINT_PROBABILITY = 0.30", APP)
        self.assertIn("minimum_leg_probability: float = 0.65", OPTIMIZER)
        self.assertNotIn("MIN_PARLAY_JOINT_PROBABILITY", OPTIMIZER)
        self.assertIn('"probability_scope": "minimum_conservative_estimated_leg_probability_0_65"', OPTIMIZER)

    def test_calibration_gate_is_disclosed_but_does_not_block_automatic_search(self):
        route = APP.split('@app.post("/api/parlay/recommend")', 1)[1].split(
            "# ---------------------------------------------------------------------------", 1
        )[0]
        self.assertIn('calibration_gate_ready', route)
        self.assertNotIn('raise HTTPException(status_code=412', route)
        self.assertIn('all_candidates.extend(candidates)', route)
        self.assertIn('"EXPLORATORY_NOT_VALIDATED"', route)
        self.assertIn('calibration_gate_ready', route)

    def test_manual_quote_flow_also_allows_exploratory_mode(self):
        route = APP.split('@app.post("/api/parlay/bookmaker-recommend")', 1)[1].split(
            '@app.get("/api/hoopsapi/status")', 1
        )[0]
        self.assertNotIn('raise HTTPException(status_code=412', route)
        self.assertNotIn("permitted_markets_by_competition", route)
        self.assertIn('candidate.get("passes_strict_filters", False)', route)
        self.assertIn("MIN_AUTOMATIC_BOOKMAKER_CONSENSUS", route)

    def test_automatic_response_defines_calibration_types_for_diagnostics_only(self):
        route = APP.split('@app.post("/api/parlay/recommend")', 1)[1].split(
            '@app.get("/api/parlay/recommendations")', 1
        )[0]
        self.assertIn('permitted_market_types = sorted(gate.get("permitted_market_types") or [])', route)
        self.assertIn('"validated_market_types": permitted_market_types', route)
        self.assertIn('all_candidates.extend(candidates)', route)

    def test_candidates_still_require_positive_edge_and_positive_expected_value(self):
        start = APP.index("def _score_fixture(")
        end = APP.index("def _score_fixture_preview", start)
        score = APP[start:end]
        self.assertIn('if diagnostic_edge <= 0.0:', score)
        self.assertIn('if diagnostic_ev is None or diagnostic_ev <= 0.0:', score)
        self.assertIn('if ev <= 0.0:', score)
        self.assertIn('if bookmaker_count < MIN_AUTOMATIC_BOOKMAKER_CONSENSUS:', score)
        self.assertIn('if max_dispersion_pp > MAX_MARKET_DISPERSION * 100.0:', score)
        self.assertIn('if home_rates.games < minimum_history or away_rates.games < minimum_history:', score)

    def test_auto_and_manual_paths_retain_exact_x3_and_same_bookmaker_selection(self):
        self.assertIn('required_legs=3', APP)
        self.assertIn('event_id = str(item.get("event_id") or "").strip()', OPTIMIZER)
        self.assertIn('bookmaker = str(item.get("bookmaker") or "").strip()', OPTIMIZER)
        self.assertIn('by_bookmaker.setdefault(bookmaker, {})', OPTIMIZER)
        self.assertIn('event_groups = event_groups[:40]', OPTIMIZER)
        self.assertIn('EXPLORATORY_NOT_VALIDATED', HTML)

    def test_odds_freshness_and_market_reference_limits_remain(self):
        self.assertIn('MAX_QUOTE_AGE_SECONDS = 15 * 60', APP)
        self.assertIn('MAX_SPREAD_REFERENCE_LINE_DEVIATION = 1.0', APP)
        self.assertIn('MAX_TOTAL_REFERENCE_LINE_DEVIATION = 6.0', APP)
        self.assertIn('MAX_TEAM_TOTAL_REFERENCE_LINE_DEVIATION = 4.0', APP)

    def test_one_tap_button_discloses_65_percent_floor(self):
        self.assertIn('Buscar picks y combinada automática · mejor ranking', HTML)
        self.assertNotIn('filtro 70%+', HTML)
        self.assertIn("65% de probabilidad conservadora estimada", HTML)
        self.assertNotIn('if(!calibration.calibration_gate?.ready){showCalibrationBlock(calibration);return;}', HTML)

    def test_service_worker_invalidates_previous_cached_interface(self):
        self.assertIn('basketball-edge-v62-period-stat-market-details', SERVICE_WORKER)
        self.assertNotIn('basketball-edge-v60-expanded-football-leagues', SERVICE_WORKER)


if __name__ == "__main__":
    unittest.main()
