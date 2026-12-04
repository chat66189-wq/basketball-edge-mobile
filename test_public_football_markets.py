import unittest
from unittest.mock import patch

import football_public_data
from football_engine import market_probability
from football_odds_provider import _family, _outcome_key
from market_catalog import get_market_catalog
from parlay_optimizer import best_automatic_parlay


class PublicFootballDataTests(unittest.TestCase):
    def test_import_normalises_full_time_rows_and_skips_unscored_fixtures(self):
        rows = [{
            "dataset": "2025-26/en.1.json",
            "code": "en.1",
            "season": "2025-26",
            "size": 1000,
        }]
        payload = {
            "name": "Premier League 2025/26",
            "matches": [
                {"date": "2025-08-15", "team1": "Team A", "team2": "Team B",
                 "score": {"ft": [2, 1]}},
                {"date": "2025-08-22", "team1": "Team C", "team2": "Team D",
                 "score": {}},
            ],
        }
        with patch.object(football_public_data, "_tree_rows", return_value=rows), \
             patch.object(football_public_data, "_load_dataset", return_value=payload):
            result = football_public_data.import_competition("en.1", max_seasons=1)

        self.assertEqual(result["provider"], "OpenFootball")
        self.assertEqual(result["source_license"], "CC0-1.0")
        self.assertEqual(len(result["games"]), 1)
        game = result["games"][0]
        self.assertEqual(game["home_goals"], 2)
        self.assertEqual(game["away_goals"], 1)
        self.assertEqual(game["status"], "finished")
        self.assertEqual(game["source_date_precision"], "calendar_day_only")
        self.assertEqual(game["date"], "2025-08-15T23:59:59+00:00")
        self.assertEqual(result["unscored_fixtures_skipped"], 1)

    def test_invalid_competition_code_is_rejected(self):
        with self.assertRaises(football_public_data.PublicFootballDataError):
            football_public_data.import_competition("../bad", max_seasons=1)


class FootballMarketTests(unittest.TestCase):
    def test_double_chance_is_derived_from_the_1x2_distribution(self):
        model = {
            "score_matrix": [[0.1, 0.2], [0.3, 0.4]],
            "probabilities": {"home": 0.45, "draw": 0.25, "away": 0.30},
        }
        self.assertAlmostEqual(market_probability(model, "double_chance", "1x"), 0.70)
        self.assertAlmostEqual(market_probability(model, "double_chance", "12"), 0.75)
        self.assertAlmostEqual(market_probability(model, "double_chance", "x2"), 0.55)

    def test_odds_catalogue_only_maps_explicit_double_chance_names(self):
        self.assertEqual(_family({"marketName": "Double Chance", "marketType": ""}), "double_chance")
        self.assertEqual(_outcome_key("1X", "double_chance"), "1x")
        self.assertEqual(_outcome_key("12", "double_chance"), "12")
        self.assertEqual(_outcome_key("X2", "double_chance"), "x2")
        self.assertIsNone(_outcome_key("Home or Draw", "double_chance"))

    def test_cross_sport_market_catalog_enables_modelled_data_backed_markets(self):
        catalog = get_market_catalog()
        basketball = catalog["sports"]["basketball"]
        football = catalog["sports"]["football"]
        self.assertIn("moneyline", {item["market_id"] for item in basketball})
        self.assertIn("double_chance", {item["market_id"] for item in football})
        player_points = next(item for item in basketball if item["market_id"] == "player_points")
        corners = next(item for item in football if item["market_id"] == "corners")
        offsides = next(item for item in football if item["market_id"] == "offsides")
        self.assertFalse(player_points["automatic_pick_eligible"])
        self.assertTrue(corners["automatic_pick_eligible"])
        self.assertEqual(corners["status"], "modelled")
        self.assertFalse(offsides["automatic_pick_eligible"])
        for market_id in {
            "team_total", "correct_score", "clean_sheet", "win_to_nil",
            "odd_even", "three_way_handicap", "first_half", "second_half",
            "team_corners", "team_stat_totals", "corners_first_half", "corners_second_half",
            "yellow_cards", "red_cards", "fouls", "shots", "shots_on_target",
        }:
            item = next(item for item in football if item["market_id"] == market_id)
            self.assertEqual(item["status"], "modelled")
            self.assertTrue(item["automatic_pick_eligible"])
        self.assertFalse(catalog["catalog_is_exhaustive"])


class AutomaticParlayProbabilityFloorTests(unittest.TestCase):
    def _candidate(self, event_id, odds=1.6, probability=0.70):
        return {
            "event_id": event_id,
            "game": event_id,
            "market": "moneyline",
            "side": "home",
            "bookmaker": "TestBook",
            "odds": odds,
            "probability": probability,
            "passes_data_quality_filters": True,
            "edge_percentage_points": 3.0,
            "expected_value_per_unit": 0.08,
            "market_consensus_bookmakers": 2,
            "quote_age_max_seconds": 30,
            "push_probability": 0,
        }

    def test_x3_never_uses_a_leg_below_65_percent(self):
        source = [
            self._candidate("a"),
            self._candidate("b"),
            self._candidate("c", probability=0.649),
        ]
        result, diagnostics = best_automatic_parlay(source, 4.0, required_legs=3)
        self.assertIsNone(result)
        self.assertEqual(diagnostics["minimum_leg_probability"], 0.65)
        self.assertEqual(diagnostics["rejected_below_probability_floor"], 1)

    def test_x3_uses_three_eligible_legs(self):
        source = [self._candidate("a"), self._candidate("b"), self._candidate("c")]
        result, _ = best_automatic_parlay(source, 4.0, required_legs=3)
        self.assertIsNotNone(result)
        self.assertEqual(len(result["legs"]), 3)
        self.assertTrue(all(item["probability"] >= 0.65 for item in result["legs"]))


if __name__ == "__main__":
    unittest.main()
