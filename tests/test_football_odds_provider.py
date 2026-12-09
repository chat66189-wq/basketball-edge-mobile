import io
import json
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from oddspapi_provider import _read_market_array_for_sport

from football_odds_provider import (
    SPORT_ID_FOOTBALL,
    _catalogue,
    OddsPapiError,
    _competition_match,
    _family,
    _fixture_matches_target,
    _outcome_key,
    _period_is_fulltime,
    _subscribed_bookmakers,
    games as fetch_football_games,
)


def market(market_id, name, market_type, length, outcomes, handicap=None, sport_id=SPORT_ID_FOOTBALL, period="Full Time"):
    return {
        "sportId": sport_id,
        "marketId": market_id,
        "marketName": name,
        "marketType": market_type,
        "marketLength": length,
        "period": period,
        "playerProp": False,
        "handicap": handicap,
        "outcomes": [
            {"outcomeId": str(index), "outcomeName": label}
            for index, label in enumerate(outcomes, start=1)
        ],
    }


class OddsPapiSportCatalogueReaderTests(unittest.TestCase):
    def test_football_markets_are_preserved_by_sport_specific_catalogue_reader(self):
        rows = [
            market(100, "Full Time Result", "1x2", 3, ["1", "X", "2"]),
            market(101, "Both Teams To Score", "btts", 2, ["Yes", "No"]),
            market(102, "Full Game Total Points", "total", 2, ["Over", "Under"], 2.5,
                   sport_id=11),
        ]
        stream = io.BytesIO(json.dumps(rows).encode("utf-8"))
        parsed = _read_market_array_for_sport(stream, sport_id=SPORT_ID_FOOTBALL)
        self.assertEqual({str(row["marketId"]) for row in parsed}, {"100", "101"})
        self.assertTrue(all(str(row["sportId"]) == str(SPORT_ID_FOOTBALL) for row in parsed))


class DynamicBookmakerCoverageTests(unittest.TestCase):
    def test_any_subscribed_bookmakers_can_be_selected_without_brand_allowlist(self):
        available = ["bet365.bet.ar", "pinnacle", "betano", "williamhill", "betfair-ex"]
        selected = _subscribed_bookmakers(available)
        self.assertEqual(len(selected), 5)
        self.assertLessEqual(len(selected), 5)
        self.assertTrue(set(selected).issubset(set(available)))

    def test_regional_aliases_are_not_independent_operators(self):
        from oddspapi_provider import _bookmaker_identity
        self.assertEqual(_bookmaker_identity("bet365"), _bookmaker_identity("bet365.bet.ar"))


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

    def test_team_corner_totals_are_separated_from_match_corner_totals(self):
        rows = [
            market(30, "Total Corners", "total", 2, ["Over", "Under"], 9.5),
            market(31, "Home Team Total Corners", "total", 2, ["Over", "Under"], 4.5),
            market(32, "Away Team Total Corners", "total", 2, ["Over", "Under"], 4.5),
            market(33, "Total Cards", "total", 2, ["Over", "Under"], 5.5),
            market(34, "Home Team Total Shots", "total", 2, ["Over", "Under"], 12.5),
            market(35, "Away Team Total Fouls", "total", 2, ["Over", "Under"], 10.5),
            market(36, "Home Team Total Yellow Cards", "total", 2, ["Over", "Under"], 1.5),
        ]
        with patch("football_odds_provider._get", return_value=rows):
            result = _catalogue()
        self.assertEqual(set(result), {"30", "31", "32", "34", "35", "36"})
        self.assertEqual(result["30"]["metric"], "corners")
        self.assertEqual(result["31"]["metric"], "corners_home")
        self.assertEqual(result["32"]["metric"], "corners_away")
        self.assertEqual(result["34"]["metric"], "shots_home")
        self.assertEqual(result["35"]["metric"], "fouls_away")
        self.assertEqual(result["36"]["metric"], "yellow_cards_home")

    def test_non_fulltime_period_is_bucketed_exactly(self):
        self.assertTrue(_period_is_fulltime("Full Time"))
        self.assertFalse(_period_is_fulltime("First Half"))
        from football_odds_provider import _period_key
        self.assertEqual(_period_key("firsthalf"), "first_half")
        self.assertEqual(_period_key("1H"), "first_half")
        self.assertEqual(_period_key("secondhalf"), "second_half")
        self.assertEqual(_period_key("2H"), "second_half")
        self.assertIsNone(_period_key("unknown period"))

    def test_half_period_market_catalogue_includes_only_exact_supported_periods(self):
        rows = [
            market(20, "Full Time Result", "1x2", 3, ["1", "X", "2"]),
            market(21, "Full Time Result", "1x2", 3, ["1", "X", "2"], period="firsthalf"),
            market(22, "Over Under First Half", "total", 2, ["Over", "Under"], 0.5, period="1H"),
            market(23, "Over Under Second Half", "total", 2, ["Over", "Under"], 0.5, period="secondhalf"),
            market(24, "Total Corners", "total", 2, ["Over", "Under"], 4.5, period="1H"),
            market(25, "Total Corners", "total", 2, ["Over", "Under"], 4.5, period="2H"),
            market(26, "Full Time Result", "1x2", 3, ["1", "X", "2"], period="live_unknown"),
        ]
        with patch("football_odds_provider._get", return_value=rows):
            result = _catalogue()
        self.assertEqual(set(result), {"20", "21", "22", "23", "24", "25"})
        self.assertEqual(result["21"]["period"], "first_half")
        self.assertEqual(result["22"]["period"], "first_half")
        self.assertEqual(result["23"]["period"], "second_half")
        self.assertEqual(result["24"]["metric"], "corners_first_half")
        self.assertEqual(result["25"]["metric"], "corners_second_half")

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

    def test_fulltime_stat_total_markets_are_mapped_only_when_explicit(self):
        rows = [
            market(10, "Total Corners", "total", 2, ["Over", "Under"], 9.5),
            market(11, "Total Shots on Target", "total", 2, ["Over", "Under"], 8.5),
            market(12, "Total Fouls", "total", 2, ["Over", "Under"], 21.5),
            market(13, "Total Yellow Cards", "total", 2, ["Over", "Under"], 4.5),
            market(14, "Total Red Cards", "total", 2, ["Over", "Under"], 0.5),
            market(15, "Total Cards", "total", 2, ["Over", "Under"], 5.5),
            market(16, "Total Corners", "total", 2, ["Over", "Under"], 9.0),
        ]
        with patch("football_odds_provider._get", return_value=rows):
            result = _catalogue()
        self.assertEqual(set(result), {"10", "11", "12", "13", "14"})
        self.assertEqual(result["10"]["metric"], "corners")
        self.assertEqual(result["11"]["metric"], "shots_on_target")
        self.assertEqual(result["12"]["metric"], "fouls")
        self.assertEqual(result["13"]["metric"], "yellow_cards")
        self.assertEqual(result["14"]["metric"], "red_cards")
        self.assertEqual(result["10"]["family"], "stat_total")

    def test_target_fixture_filter_accepts_reverse_orientation_and_team_aliases(self):
        fixture = {
            "participant1Name": "Urawa Red Diamonds",
            "participant2Name": "Gamba Osaka",
        }
        self.assertTrue(_fixture_matches_target(fixture, "Gamba Osaka", "Urawa Reds"))
        self.assertTrue(_fixture_matches_target(fixture, "Urawa Reds", "Gamba Osaka"))
        self.assertFalse(_fixture_matches_target(fixture, "Gamba Osaka", "Kawasaki Frontale"))


    def test_safe_competition_aliases(self):
        self.assertTrue(_competition_match("English Premier League", {"premierleague"}))
        self.assertTrue(_competition_match("Spain La Liga", {"laliga"}))
        self.assertFalse(_competition_match("Premier League 2", {"premierleague"}))



class OddsQuotaPreflightTests(unittest.TestCase):
    def test_does_not_query_fixtures_when_only_reserved_monthly_quota_remains(self):
        now = datetime.now(timezone.utc)
        with (
            patch("football_odds_provider.account_status", return_value={
                "football_included": True,
                "bookmakers_available_in_plan": ["pinnacle", "bet365.bet.ar"],
                "requests_remaining": 2,
            }),
            patch("football_odds_provider._subscribed_bookmakers", return_value=["pinnacle", "bet365.bet.ar"]),
            patch("football_odds_provider._cache_is_fresh", return_value=False),
            patch("football_odds_provider._get") as request,
        ):
            with self.assertRaises(OddsPapiError):
                fetch_football_games(
                    now, now + timedelta(days=7), ["Premier League"],
                    target_home="Liverpool", target_away="Manchester United",
                )
        request.assert_not_called()


class PerFixtureOddsFetchTests(unittest.TestCase):
    def test_uses_single_fixture_endpoint_with_all_selected_bookmakers(self):
        now = datetime.now(timezone.utc)
        account = {
            "football_included": True,
            "bookmakers_available_in_plan": ["pinnacle", "bet365.bet.ar"],
            "requests_remaining": 200,
        }
        fixture = {
            "fixtureId": "id-fixture-123",
            "sportId": SPORT_ID_FOOTBALL,
            "tournamentId": "17",
            "tournamentName": "Premier League",
            "startTime": (now + timedelta(hours=4)).isoformat(),
            "participant1Name": "Liverpool",
            "participant2Name": "Manchester United",
        }
        selected = ["pinnacle", "bet365.bet.ar"]
        boards = {
            bookmaker: {
                "bookmakerIsActive": True,
                "suspended": False,
                "markets": {
                    "100": {
                        "marketActive": True,
                        "outcomes": {
                            "1": {"players": {"0": {"active": True, "price": price_over, "changedAt": now.isoformat()}}},
                            "2": {"players": {"0": {"active": True, "price": price_under, "changedAt": now.isoformat()}}},
                        },
                    }
                },
            }
            for bookmaker, price_over, price_under in [
                ("pinnacle", 1.91, 1.93),
                ("bet365.bet.ar", 1.95, 1.89),
            ]
        }
        catalogue = {
            "100": {
                "market_id": "100",
                "period": "full_time",
                "family": "total",
                "market_name": "Over Under Full Time",
                "handicap": 2.5,
                "outcomes": {"1": "over", "2": "under"},
                "outcome_keys": ["over", "under"],
                "market_type": "total",
                "metric": None,
            }
        }

        unrelated_fixture = {
            "fixtureId": "id-unrelated-456",
            "sportId": SPORT_ID_FOOTBALL,
            "tournamentId": "17",
            "tournamentName": "Premier League",
            "startTime": (now + timedelta(hours=2)).isoformat(),
            "participant1Name": "Chelsea",
            "participant2Name": "Arsenal",
        }

        def fake_get(path, params=None, **kwargs):
            if path == "fixtures":
                return [unrelated_fixture, fixture]
            if path == "odds":
                self.assertEqual(params["fixtureId"], "id-fixture-123")
                self.assertEqual(params["bookmakers"], ",".join(selected))
                return {"fixtureId": "id-fixture-123", "bookmakerOdds": boards}
            self.fail(f"Unexpected OddsPapi endpoint: {path}")

        with (
            patch("football_odds_provider.account_status", return_value=account),
            patch("football_odds_provider._subscribed_bookmakers", return_value=selected),
            patch("football_odds_provider._cache_is_fresh", return_value=True),
            patch("football_odds_provider._catalogue", return_value=catalogue),
            patch("football_odds_provider._get", side_effect=fake_get) as mocked_get,
            patch("football_odds_provider.time.sleep"),
        ):
            result = fetch_football_games(now, now + timedelta(days=7), ["Premier League"], target_home="Liverpool", target_away="Manchester United")

        self.assertEqual([call.args[0] for call in mocked_get.call_args_list], ["fixtures", "odds"])
        self.assertEqual(result["fixture_odds_requests_made"], 1)
        self.assertEqual(result["matches_with_odds"], 1)
        self.assertEqual(result["games"][0]["markets"][0]["line"], 2.5)
        self.assertEqual(len(result["games"][0]["markets"][0]["bookmakers"]), 2)
        self.assertEqual(result["games"][0]["markets"][0]["outcome_keys"], ["over", "under"])


if __name__ == "__main__":
    unittest.main()
