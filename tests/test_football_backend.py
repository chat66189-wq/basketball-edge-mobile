import unittest

import httpx
from fastapi import FastAPI
from starlette.middleware.cors import CORSMiddleware

from football_edge_api import merge_matches, team_rows, team_view


def fixture(day="2026-12-01", home="Barcelona", away="Real Madrid", gh=2, ga=1, source="Statz"):
    return {
        "date": day,
        "home": home,
        "away": away,
        "home_goals": gh,
        "away_goals": ga,
        "ht_home": None,
        "ht_away": None,
        "shots_home": None,
        "shots_away": None,
        "sot_home": None,
        "sot_away": None,
        "corners_home": None,
        "corners_away": None,
        "yellow_home": None,
        "yellow_away": None,
        "red_home": None,
        "red_away": None,
        "first_goal_side": None,
        "first_goal_known": False,
        "competition": "Competición no identificada",
        "sources": [source],
        "source_checks": [source],
        "source_urls": [],
        "data_conflict": False,
        "score_conflicts": [],
        "stat_conflicts": [],
    }


class MergeMatchesTests(unittest.TestCase):
    def test_duplicates_merge_sources_and_fill_missing_statistics(self):
        primary = fixture(source="Statz")
        secondary = fixture(home="FC Barcelona", source="Football-data")
        secondary["shots_home"] = 14
        secondary["sot_home"] = 6
        secondary["competition"] = "LaLiga"

        result = merge_matches([[primary], [secondary]])

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["shots_home"], 14)
        self.assertEqual(result[0]["sot_home"], 6)
        self.assertEqual(set(result[0]["sources"]), {"Statz", "Football-data"})
        self.assertEqual(result[0]["competition"], "LaLiga")
        self.assertFalse(result[0]["data_conflict"])

    def test_conflicting_final_scores_are_flagged_not_silently_overwritten(self):
        primary = fixture(source="Fuente A")
        secondary = fixture(gh=0, ga=1, source="Fuente B")

        result = merge_matches([[primary], [secondary]])

        self.assertEqual(len(result), 1)
        self.assertEqual((result[0]["home_goals"], result[0]["away_goals"]), (2, 1))
        self.assertTrue(result[0]["data_conflict"])
        self.assertEqual(result[0]["score_conflicts"][0]["score"], "0-1")

    def test_different_dates_remain_distinct(self):
        first = fixture(day="2026-12-01")
        second = fixture(day="2026-11-25")

        result = merge_matches([[first, second]])

        self.assertEqual(len(result), 2)
        self.assertEqual([row["date"] for row in result], ["2026-12-01", "2026-11-25"])

    def test_team_rows_filters_conflicts_and_sorts_newest_first(self):
        newer = fixture(day="2026-12-01", source="A")
        older = fixture(day="2026-11-20", source="B")
        conflict = fixture(day="2026-11-25", source="C")
        conflict["data_conflict"] = True

        result = team_rows([older, conflict, newer], "FC Barcelona")

        self.assertEqual([row["date"] for row in result], ["2026-12-01", "2026-11-20"])

    def test_team_view_orients_stats_and_preserves_missing_values(self):
        row = fixture(home="Barcelona", away="Bayern Munich", gh=1, ga=2)
        row.update({
            "shots_home": 8, "shots_away": 12,
            "sot_home": 3, "sot_away": 5,
            "corners_home": 4, "corners_away": 6,
            "yellow_home": 2, "yellow_away": None,
            "red_home": 0, "red_away": 1,
            "first_goal_side": "away", "first_goal_known": True,
        })

        view = team_view(row, "Barcelona")

        self.assertEqual(view["team_side"], "home")
        self.assertEqual(view["result"], "D")
        self.assertEqual(view["team_goals"], 1)
        self.assertEqual(view["opponent_goals"], 2)
        self.assertEqual(view["total_shots"], 20)
        self.assertEqual(view["team_sot"], 3)
        self.assertEqual(view["opponent_sot"], 5)
        self.assertEqual(view["team_first_to_score"], False)
        self.assertEqual(view["team_first_to_concede"], True)
        self.assertIsNone(view["total_yellow"])
        self.assertIsNone(view["opponent_yellow"])

    def test_unknown_first_scorer_stays_unknown(self):
        row = fixture(gh=1, ga=0)
        row["first_goal_known"] = False
        view = team_view(row, "Barcelona")
        self.assertIsNone(view["team_first_to_score"])
        self.assertIsNone(view["team_first_to_concede"])

    def test_input_rows_are_not_mutated(self):
        first = fixture(source="Fuente A")
        second = fixture(source="Fuente B")
        second["shots_home"] = 10

        merge_matches([[first], [second]])

        self.assertEqual(first["sources"], ["Fuente A"])
        self.assertIsNone(first["shots_home"])


class CorsErrorVisibilityTests(unittest.IsolatedAsyncioTestCase):
    async def test_cors_header_is_present_on_unhandled_500(self):
        inner = FastAPI()

        @inner.get("/failure")
        async def failure():
            raise RuntimeError("simulated backend failure")

        wrapped = CORSMiddleware(
            inner,
            allow_origins=["*"],
            allow_credentials=False,
            allow_methods=["GET", "POST", "OPTIONS"],
            allow_headers=["*"],
        )
        transport = httpx.ASGITransport(app=wrapped, raise_app_exceptions=False)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://test",
            headers={"Origin": "https://football-edge-mobile.onrender.com"},
        ) as client:
            response = await client.get("/failure")

        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.headers.get("access-control-allow-origin"), "*")


if __name__ == "__main__":
    unittest.main()
