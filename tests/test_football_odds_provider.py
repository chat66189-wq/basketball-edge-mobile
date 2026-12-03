import unittest
from unittest.mock import patch

from football_odds_provider import (
    SPORT_ID_FOOTBALL,
    _catalogue,
    _competition_match,
    _family,
    _outcome_key,
    _period_is_fulltime,
)


def market(market_id, name, market_type, length, outcomes, handicap=None, sport_id=SPORT_ID_FOOTBALL):
    return {
        "sportId": sport_id,
        "marketId": market_id,
        "marketName": name,
        "marketType": market_type,
        "marketLength": length,
        "period": "Full Time",
        "playerProp": False,
        "handicap": handicap,
        "outcomes": [
            {"outcomeId": str(index), "outcomeName": label}
            for index, label in enumerate(outcomes, start=1)
        ],
    }


class FootballOddsCatalogueTests(unittest.TestCase):
    def test_supported_fulltime_families_are_recognized(self):
        self.assertEqual(_family(market(1, "Full Time Result", "1x2", 3, ["1", "X", "2"])), "one_x_two")
        self.assertEqual(_family(market(2, "Both Teams To Score", "btts", 2, ["Yes", "No"])), "btts")
        self.assertEqual(_family(market(3, "Over Under Full Time", "total", 2, ["Over", "Under"], 2.5)), "total")

    def test_market_outcome_semantics_are_exact(self):
        self.assertEqual(_outcome_key("1", "one_x_two"), "home")
        self.assertEqual(_outcome_key("X", "one_x_two"), "draw")
        self.assertEqual(_outcome_key("2", "one_x_two"), "away")
        self.assertEqual(_outcome_key("Yes", "btts"), "yes")
        self.assertIsNone(_outcome_key("Home", "btts"))

    def test_non_fulltime_period_is_rejected(self):
        self.assertTrue(_period_is_fulltime("Full Time"))
        self.assertFalse(_period_is_fulltime("First Half"))

    def test_catalogue_keeps_only_supported_soccer_binary_markets(self):
        rows = [
            market(1, "Full Time Result", "1x2", 3, ["1", "X", "2"]),
            market(2, "Both Teams To Score", "btts", 2, ["Yes", "No"]),
            market(3, "Over Under Full Time", "total", 2, ["Over", "Under"], 2.5),
            market(4, "Over Under Full Time", "total", 2, ["Over", "Under"], 2.25),
            market(5, "Player To Score", "player", 2, ["Yes", "No"]),
            market(6, "Full Time Result", "1x2", 3, ["1", "X", "2"], sport_id=11),
        ]
        with patch("football_odds_provider._get", return_value=rows):
            result = _catalogue()
        self.assertEqual(set(result), {"1", "2", "3"})
        self.assertEqual(result["1"]["family"], "one_x_two")
        self.assertEqual(result["3"]["handicap"], 2.5)

    def test_safe_competition_aliases(self):
        self.assertTrue(_competition_match("English Premier League", {"premierleague"}))
        self.assertTrue(_competition_match("Spain La Liga", {"laliga"}))
        self.assertFalse(_competition_match("Premier League 2", {"premierleague"}))


if __name__ == "__main__":
    unittest.main()
