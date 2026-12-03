import unittest
from unittest.mock import patch

from football_engine import (
    de_vig_probabilities,
    market_probability,
    market_settlement_probabilities,
)
from football_odds_provider import _catalogue, _family, _normalise_fixture, _outcome_key
from market_catalog import get_market_catalog
from football_recommend import _market_sides, _selection_label


MODEL = {
    "score_matrix": [
        [0.10, 0.20],
        [0.30, 0.40],
    ],
    "probabilities": {
        "home": 0.30,
        "draw": 0.50,
        "away": 0.20,
        "btts_yes": 0.40,
        "btts_no": 0.60,
    },
}


class ExpandedFootballProbabilityTests(unittest.TestCase):
    def test_team_totals_are_derived_from_the_correct_score_axis(self):
        self.assertAlmostEqual(
            market_probability(MODEL, "team_total_home", "over", 0.5), 0.70
        )
        self.assertAlmostEqual(
            market_probability(MODEL, "team_total_away", "over", 0.5), 0.60
        )
        self.assertAlmostEqual(
            market_probability(MODEL, "team_total_home", "under", 0.5), 0.30
        )

    def test_clean_sheet_and_win_to_nil_use_opponent_goals(self):
        self.assertAlmostEqual(
            market_probability(MODEL, "clean_sheet_home", "yes"), 0.40
        )
        self.assertAlmostEqual(
            market_probability(MODEL, "clean_sheet_away", "yes"), 0.30
        )
        self.assertAlmostEqual(
            market_probability(MODEL, "win_to_nil_home", "yes"), 0.30
        )
        self.assertAlmostEqual(
            market_probability(MODEL, "win_to_nil_away", "yes"), 0.20
        )

    def test_total_goals_odd_even(self):
        self.assertAlmostEqual(market_probability(MODEL, "odd_even", "odd"), 0.50)
        self.assertAlmostEqual(market_probability(MODEL, "odd_even", "even"), 0.50)

    def test_three_way_handicap_keeps_draw_as_a_separate_outcome(self):
        self.assertAlmostEqual(
            market_probability(MODEL, "three_way_handicap", "home", 1), 0.80
        )
        self.assertAlmostEqual(
            market_probability(MODEL, "three_way_handicap", "draw", 1), 0.20
        )
        self.assertAlmostEqual(
            market_probability(MODEL, "three_way_handicap", "away", 1), 0.0
        )

    def test_draw_no_bet_reports_conditional_probability_and_push(self):
        self.assertAlmostEqual(market_probability(MODEL, "draw_no_bet", "home"), 0.60)
        settlement = market_settlement_probabilities(MODEL, "draw_no_bet", "home")
        self.assertAlmostEqual(settlement["win"], 0.30)
        self.assertAlmostEqual(settlement["push"], 0.50)
        self.assertAlmostEqual(settlement["loss"], 0.20)
        self.assertAlmostEqual(settlement["conditional_win"], 0.60)

    def test_integer_asian_total_and_handicap_keep_push_mass_separate(self):
        total = market_settlement_probabilities(MODEL, "asian_total", "under", 2)
        self.assertAlmostEqual(total["win"], 0.60)
        self.assertAlmostEqual(total["push"], 0.40)
        self.assertAlmostEqual(total["loss"], 0.0)
        self.assertAlmostEqual(total["conditional_win"], 1.0)

        handicap = market_settlement_probabilities(MODEL, "asian_handicap", "home", 0)
        self.assertAlmostEqual(handicap["win"], 0.30)
        self.assertAlmostEqual(handicap["push"], 0.50)
        self.assertAlmostEqual(handicap["loss"], 0.20)
        self.assertAlmostEqual(handicap["conditional_win"], 0.60)

        mirrored = market_settlement_probabilities(MODEL, "asian_handicap", "away", 0)
        self.assertAlmostEqual(mirrored["win"], 0.20)
        self.assertAlmostEqual(mirrored["push"], 0.50)
        self.assertAlmostEqual(mirrored["loss"], 0.30)

    def test_period_models_are_separate_and_convert_count_matrix_to_scorelines(self):
        period_model = {"count_matrix": MODEL["score_matrix"]}
        self.assertAlmostEqual(
            market_probability(period_model, "first_half_one_x_two", "home"), 0.30
        )
        self.assertAlmostEqual(
            market_probability(period_model, "first_half_btts", "yes"), 0.40
        )
        self.assertAlmostEqual(
            market_probability(period_model, "second_half_total", "over", 0.5), 0.90
        )
        settled = market_settlement_probabilities(
            period_model, "first_half_one_x_two", "draw"
        )
        self.assertAlmostEqual(settled["win"], 0.50)
        self.assertAlmostEqual(settled["push"], 0.0)

    def test_quarter_asian_lines_are_rejected_instead_of_mispriced(self):
        with self.assertRaisesRegex(ValueError, "quarter_asian_lines_not_supported"):
            market_probability(MODEL, "asian_total", "over", 2.25)
        with self.assertRaisesRegex(ValueError, "integer_asian_total_required"):
            market_settlement_probabilities(MODEL, "asian_total", "over", 2.25)

    def test_correct_score_requires_context_for_other_score_buckets(self):
        context = {
            "outcome_keys": [
                "score_0_0", "score_0_1", "score_1_0", "score_1_1",
                "other_home_win", "other_draw", "other_away_win",
            ]
        }
        self.assertAlmostEqual(
            market_probability(MODEL, "correct_score", "score_1_0", None, context), 0.30
        )
        self.assertAlmostEqual(
            market_probability(MODEL, "correct_score", "other_home_win", None, context), 0.0
        )
        self.assertAlmostEqual(
            market_probability(MODEL, "correct_score", "other_draw", None, context), 0.0
        )


class ExpandedFootballOddsMappingTests(unittest.TestCase):
    def test_explicit_market_names_only(self):
        self.assertEqual(_family({"marketName": "Home Team Total Goals", "marketType": "totals"}), "team_total_home")
        self.assertEqual(_family({"marketName": "Away Clean Sheet", "marketType": "yes_no"}), "clean_sheet_away")
        self.assertEqual(_family({"marketName": "Home Win To Nil", "marketType": "yes_no"}), "win_to_nil_home")
        self.assertEqual(_family({"marketName": "Total Goals Odd/Even", "marketType": "odd_even"}), "odd_even")
        self.assertEqual(_family({"marketName": "Draw No Bet", "marketType": "draw_no_bet"}), "draw_no_bet")
        self.assertEqual(_family({"marketName": "Correct Score", "marketType": "correct_score"}), "correct_score")
        self.assertEqual(_family({"marketName": "European Handicap", "marketType": "handicap3way"}), "three_way_handicap")
        self.assertEqual(_family({"marketName": "Asian Handicap", "marketType": "handicap2way"}), "asian_handicap")

    def test_correct_score_outcomes_are_parsed_without_guessing(self):
        self.assertEqual(_outcome_key("2-1", "correct_score"), "score_2_1")
        self.assertEqual(_outcome_key("1:0", "correct_score"), "score_1_0")
        self.assertEqual(_outcome_key("Any Other Home Win", "correct_score"), "other_home_win")
        self.assertIsNone(_outcome_key("Home or Draw", "correct_score"))

    def test_correct_score_catalogue_requires_exhaustive_other_buckets(self):
        outcomes = [
            {"outcomeId": 1, "outcomeName": "0-0"},
            {"outcomeId": 2, "outcomeName": "1-0"},
            {"outcomeId": 3, "outcomeName": "0-1"},
            {"outcomeId": 4, "outcomeName": "1-1"},
            {"outcomeId": 5, "outcomeName": "Any Other Home Win"},
            {"outcomeId": 6, "outcomeName": "Any Other Draw"},
            {"outcomeId": 7, "outcomeName": "Any Other Away Win"},
        ]
        rows = [{
            "marketId": 900,
            "marketLength": len(outcomes),
            "marketName": "Correct Score",
            "marketType": "correct_score",
            "playerProp": False,
            "sportId": 10,
            "handicap": 0,
            "period": "fulltime",
            "outcomes": outcomes,
        }]
        with patch("football_odds_provider._get", return_value=rows):
            catalogue = _catalogue()
        self.assertIn("900", catalogue)
        self.assertIn("other_home_win", catalogue["900"]["outcome_keys"])

        incomplete = dict(rows[0])
        incomplete["outcomes"] = outcomes[:-1]
        incomplete["marketLength"] = len(incomplete["outcomes"])
        with patch("football_odds_provider._get", return_value=[incomplete]):
            self.assertEqual(_catalogue(), {})

    def test_market_normalisation_retains_dynamic_outcome_keys(self):
        catalogue = {
            "900": {
                "family": "correct_score",
                "handicap": None,
                "outcomes": {"1": "score_0_0", "2": "score_1_0"},
                "outcome_keys": ["score_0_0", "score_1_0"],
            }
        }

        def book(price):
            return {
                "bookmakerIsActive": True,
                "markets": {
                    "900": {
                        "marketActive": True,
                        "outcomes": {
                            "1": {"players": {"0": {"active": True, "price": price}}},
                            "2": {"players": {"0": {"active": True, "price": price + 0.5}}},
                        },
                    }
                },
            }

        fixture = {
            "fixtureId": "fixture-1",
            "tournamentName": "Test League",
            "startTime": "2026-12-04T19:00:00Z",
            "participant1Name": "Home",
            "participant2Name": "Away",
        }
        result = _normalise_fixture(
            fixture,
            {"pinnacle": book(5.0), "betano": book(5.2)},
            catalogue,
            "2026-12-03T20:00:00+00:00",
        )
        self.assertEqual(result["markets"][0]["outcome_keys"], ["score_0_0", "score_1_0"])
        self.assertEqual(set(result["markets"][0]["bookmakers"]), {"pinnacle", "betano"})

    def test_catalogue_exposes_new_scoreline_markets_but_not_push_markets_for_x3(self):
        football = get_market_catalog()["sports"]["football"]
        by_id = {item["market_id"]: item for item in football}
        for market_id in {
            "team_total", "correct_score", "clean_sheet", "win_to_nil",
            "odd_even", "three_way_handicap",
        }:
            self.assertEqual(by_id[market_id]["status"], "modelled")
            self.assertTrue(by_id[market_id]["automatic_pick_eligible"])
        for market_id in {"draw_no_bet", "asian_total", "asian_handicap"}:
            self.assertEqual(by_id[market_id]["status"], "modelled_with_push")
            self.assertFalse(by_id[market_id]["automatic_pick_eligible"])

    def test_multi_outcome_de_vig_accepts_a_complete_correct_score_board(self):
        result = de_vig_probabilities({"0-0": 2.0, "1-0": 3.0, "other": 4.0}, max_overround=2.0)
        self.assertAlmostEqual(sum(result.values()), 1.0)


if __name__ == "__main__":
    unittest.main()
