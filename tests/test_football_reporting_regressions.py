import unittest
from unittest.mock import AsyncMock, patch

from football_edge_api import (
    AnalyzeRequest,
    analyze,
    infer_futbol24_country,
    load_available_bookmaker_markets,
    load_totalcorner_h2h,
    make_match,
    parse_futbol24_h2h_page,
    same_team,
    totalcorner_team_slug_options,
)


class FootballH2HAliasRegressionTests(unittest.TestCase):
    def test_psg_and_aston_villa_aliases_are_canonicalised(self):
        self.assertTrue(same_team("PSG", "Paris Saint-Germain"))
        self.assertTrue(same_team("Aston Villa", "Aston Villa FC"))
        self.assertIn("aston-villa", totalcorner_team_slug_options("Aston Villa FC"))
        self.assertIn("paris-saint-germain", totalcorner_team_slug_options("PSG"))

    def test_futbol24_country_hints_cover_psg_and_aston_villa(self):
        self.assertEqual(infer_futbol24_country("PSG", []), "France")
        self.assertEqual(infer_futbol24_country("Aston Villa FC", []), "England")

    def test_futbol24_parser_accepts_provider_display_names(self):
        page = """
        <html><body>
          <h2>Head to head matches</h2>
          <p>04.2025 09.04.2025 UEFA Champions League Paris Saint-Germain 3-1 Aston Villa FC</p>
          <h3>PSG results</h3>
        </body></html>
        """
        rows = parse_futbol24_h2h_page(
            "PSG",
            "Aston Villa",
            page,
            "https://www.futbol24.com/team-compare/France/Paris-Saint-Germain/vs/England/Aston-Villa",
            "2023-12-08",
            "2026-12-08",
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["home_goals"], rows[0]["away_goals"]), (3, 1))
        self.assertEqual(rows[0]["date"], "2025-04-09")


class FootballH2HCollectionTests(unittest.IsolatedAsyncioTestCase):
    async def test_totalcorner_collects_complementary_slug_pages(self):
        def page(day, home, score, away):
            return f"""
            <table>
              <tr><th>League</th><th>Date</th><th>Home</th><th>Score</th><th>Away</th>
              <th>Half</th><th>Corners</th><th>Total Corners</th><th>Result</th></tr>
              <tr><td>UEFA</td><td>{day}</td><td>{home}</td><td>{score}</td><td>{away}</td>
              <td>1 - 0</td><td>2 - 3</td><td>5</td><td>W</td></tr>
            </table>
            """

        pages = [
            page("09/04/2025", "Paris Saint-Germain", "3 - 1", "Aston Villa FC"),
            page("15/04/2025", "Aston Villa", "3 - 2", "PSG"),
            page("12/08/2026", "Paris Saint-Germain", "2 - 1", "Aston Villa"),
        ] + ["<html><body>No matching table</body></html>"] * 5

        with patch("football_edge_api.get_text", new=AsyncMock(side_effect=pages)):
            rows, errors = await load_totalcorner_h2h(
                "PSG", "Aston Villa", "2023-12-08", "2026-12-08"
            )

        self.assertEqual(len(rows), 3, msg=repr(errors))
        self.assertEqual(
            {row["date"] for row in rows},
            {"2025-04-09", "2025-04-15", "2026-08-12"},
        )


class FootballPartialAnalysisTests(unittest.IsolatedAsyncioTestCase):
    async def test_analysis_returns_partial_verified_history_instead_of_discarding_report(self):
        home_row = make_match(
            date_value="2026-12-07", home="Paris Saint-Germain", away="Lyon",
            gh=2, ga=0, competition="Ligue 1", source="Statz",
        )
        away_row = make_match(
            date_value="2026-12-06", home="Aston Villa FC", away="Chelsea",
            gh=1, ga=1, competition="Premier League", source="Statz",
        )
        statz_results = [
            ([home_row], [], {}),
            ([away_row], [], {}),
        ]
        with (
            patch("football_edge_api.load_football_charts", new=AsyncMock(return_value=[])),
            patch("football_edge_api.load_statz_team", new=AsyncMock(side_effect=statz_results)),
            patch("football_edge_api.load_public_team_history", new=AsyncMock(return_value=([], []))),
            patch(
                "football_edge_api.load_open_matchday_current_season",
                new=AsyncMock(return_value=([], [], {})),
            ),
            patch(
                "football_edge_api.load_open_matchday_all_current_season",
                new=AsyncMock(return_value=([], [], {})),
            ),
            patch("football_edge_api.load_totalcorner_h2h", new=AsyncMock(return_value=([], []))),
            patch("football_edge_api.load_futbol24_h2h", new=AsyncMock(return_value=([], []))),
            patch("football_edge_api.enrich_public_match_stats", new=AsyncMock(return_value=([], []))),
            patch(
                "football_edge_api.load_available_bookmaker_markets",
                new=AsyncMock(return_value=({
                    "configured": False,
                    "status": "odds_source_not_configured",
                    "message": "No hay proveedor de cuotas configurado.",
                }, [])),
            ),
        ):
            result = await analyze(AnalyzeRequest(home="PSG", away="Aston Villa"))

        self.assertTrue(result["ok"], msg=result.get("error"))
        self.assertEqual(len(result["home_last10"]), 1)
        self.assertEqual(len(result["away_last10"]), 1)
        self.assertEqual(result["history_status"]["sample_status"], "PARTIAL")
        self.assertFalse(result["history_status"]["home_last10_complete"])
        self.assertFalse(result["history_status"]["away_last10_complete"])
        self.assertEqual(result["best_picks"], [])
        self.assertEqual(result["available_markets"], [])


class FootballBookmakerAvailabilityTests(unittest.IsolatedAsyncioTestCase):
    async def test_no_bookmaker_picks_are_returned_without_odds_source_key(self):
        with patch.dict("os.environ", {"ODDSPAPI_API_KEY": ""}):
            status, markets = await load_available_bookmaker_markets(
                "PSG", "Aston Villa", [{"competition": "Premier League"}]
            )
        self.assertFalse(status["configured"])
        self.assertEqual(status["status"], "odds_source_not_configured")
        self.assertEqual(markets, [])

    async def test_only_exact_markets_from_two_or_more_bookmakers_are_returned(self):
        fixture = {
            "event_id": "fixture-123",
            "competition": "Premier League",
            "home_team": "Aston Villa FC",
            "away_team": "Paris Saint-Germain",
            "start_time": "2026-12-10T19:00:00+00:00",
            "markets": [
                {
                    "market": "one_x_two",
                    "market_label": "Resultado final 1X2",
                    "line": None,
                    "period": "full_time",
                    "captured_at": "2026-12-08T12:00:00+00:00",
                    "bookmakers": {
                        "Bookmaker One": {"home": 2.2, "draw": 3.4, "away": 3.1},
                        "Bookmaker Two": {"home": 2.25, "draw": 3.35, "away": 3.0},
                    },
                },
                {
                    "market": "btts",
                    "market_label": "Ambos equipos marcan",
                    "line": None,
                    "period": "full_time",
                    "captured_at": "2026-12-08T12:00:00+00:00",
                    "bookmakers": {
                        "Bookmaker One": {"yes": 1.8, "no": 2.0},
                    },
                },
            ],
        }
        feed = {"games": [fixture], "provider_warning": ""}
        with (
            patch.dict("os.environ", {"ODDSPAPI_API_KEY": "test-key"}),
            patch("football_odds_provider.games", return_value=feed),
        ):
            status, markets = await load_available_bookmaker_markets(
                "PSG", "Aston Villa", [{"competition": "Premier League"}]
            )

        self.assertEqual(status["status"], "markets_found")
        self.assertTrue(status["requested_order_reversed"])
        self.assertEqual(len(markets), 1)
        self.assertEqual(markets[0]["market"], "Resultado final 1X2")
        self.assertEqual(markets[0]["bookmaker_count"], 2)
        self.assertEqual({item["name"] for item in markets[0]["bookmakers"]}, {
            "Bookmaker One", "Bookmaker Two"
        })


if __name__ == "__main__":
    unittest.main()
