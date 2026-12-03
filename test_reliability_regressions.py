import unittest

from oddspapi_provider import _competition_key, _fixture_matches_preferred_competition
from parlay_optimizer import best_automatic_parlay


def make_candidate(event_id, odds, bookmaker="Betano", **overrides):
    candidate = {
        "event_id": event_id,
        "game": f"{event_id} home vs away",
        "market": "total",
        "side": "over",
        "line": 215.5,
        "bookmaker": bookmaker,
        "odds": odds,
        "probability": 0.70,
        "passes_data_quality_filters": True,
        "passes_strict_filters": True,
        "edge_percentage_points": 2.0,
        "expected_value_per_unit": 0.05,
        "market_consensus_bookmakers": 2,
        "quote_age_max_seconds": 30.0,
        "push_probability": 0.0,
    }
    candidate.update(overrides)
    return candidate


class CompetitionIdentityTests(unittest.TestCase):
    def test_g_league_tip_off_tournament_uses_g_league_history(self):
        fixture = {"tournamentName": "NBA G League Tip-Off Tournament"}
        self.assertEqual(_competition_key(fixture["tournamentName"]), "nbagleague")
        self.assertTrue(_fixture_matches_preferred_competition(fixture, {"nbagleague"}))

    def test_nba_and_g_league_are_not_merged(self):
        nba_fixture = {"tournamentName": "NBA"}
        gleague_fixture = {"tournamentName": "NBA G League"}
        self.assertTrue(_fixture_matches_preferred_competition(nba_fixture, {"nba"}))
        self.assertFalse(_fixture_matches_preferred_competition(nba_fixture, {"nbagleague"}))
        self.assertFalse(_fixture_matches_preferred_competition(gleague_fixture, {"nba"}))

    def test_wnba_is_not_merged_with_nba(self):
        fixture = {"tournamentName": "WNBA"}
        self.assertTrue(_fixture_matches_preferred_competition(fixture, {"wnba"}))
        self.assertFalse(_fixture_matches_preferred_competition(fixture, {"nba"}))

    def test_nbl_requires_australian_identity_or_trusted_tournament_id(self):
        foreign = {"tournamentName": "NBL", "categoryName": "International"}
        australia = {"tournamentName": "NBL", "categoryName": "Australia"}
        self.assertFalse(_fixture_matches_preferred_competition(foreign, {"nbl"}))
        self.assertTrue(_fixture_matches_preferred_competition(australia, {"nbl"}))


class AutomaticX3IntegrityTests(unittest.TestCase):
    def test_builds_x3_from_three_distinct_events_at_one_bookmaker(self):
        picks = [
            make_candidate("game-1", 1.60),
            make_candidate("game-2", 1.60),
            make_candidate("game-3", 1.56),
        ]
        result, diagnostics = best_automatic_parlay(picks, 4.0, required_legs=3)
        self.assertIsNotNone(result)
        self.assertAlmostEqual(result["combined_odds"], 3.9936, places=3)
        self.assertEqual(len({leg["event_id"] for leg in result["legs"]}), 3)
        self.assertEqual({leg["bookmaker"] for leg in result["legs"]}, {"Betano"})
        self.assertEqual(diagnostics["strict_candidate_selections"], 3)

    def test_never_treats_multiple_markets_from_two_games_as_x3(self):
        picks = [
            make_candidate("game-1", 1.60, market="total"),
            make_candidate("game-1", 1.58, market="moneyline", side="home", line=None),
            make_candidate("game-1", 1.62, market="spread", side="home", line=-2.5),
            make_candidate("game-2", 2.45),
        ]
        result, _ = best_automatic_parlay(picks, 4.0, required_legs=3)
        self.assertIsNone(result)

    def test_does_not_mix_bookmakers(self):
        picks = [
            make_candidate("game-1", 1.60, bookmaker="Betano"),
            make_candidate("game-2", 1.60, bookmaker="Betano"),
            make_candidate("game-3", 1.56, bookmaker="Pinnacle"),
        ]
        result, _ = best_automatic_parlay(picks, 4.0, required_legs=3)
        self.assertIsNone(result)

    def test_rejects_negative_edge_ev_stale_quotes_or_missing_consensus(self):
        picks = [
            make_candidate("game-1", 1.60, edge_percentage_points=0.0),
            make_candidate("game-2", 1.60, expected_value_per_unit=-0.001),
            make_candidate("game-3", 1.56, quote_age_max_seconds=901),
            make_candidate("game-4", 1.56, market_consensus_bookmakers=1),
        ]
        result, diagnostics = best_automatic_parlay(picks, 4.0, required_legs=3)
        self.assertIsNone(result)
        self.assertEqual(diagnostics["strict_candidate_selections"], 0)

    def test_explicit_failed_quality_flag_overrides_legacy_flag(self):
        picks = [
            make_candidate("game-1", 1.60, passes_data_quality_filters=False),
            make_candidate("game-2", 1.60),
            make_candidate("game-3", 1.56),
        ]
        result, diagnostics = best_automatic_parlay(picks, 4.0, required_legs=3)
        self.assertIsNone(result)
        self.assertEqual(diagnostics["strict_candidate_selections"], 2)


if __name__ == "__main__":
    unittest.main()
