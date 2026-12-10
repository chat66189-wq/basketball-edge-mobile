import unittest
from unittest.mock import AsyncMock, patch

from football_edge_api import (
    AnalyzeRequest,
    analyze,
    align_public_h2h_rows,
    build_verified_bookmaker_picks,
    infer_futbol24_country,
    load_general_public_h2h,
    load_available_bookmaker_markets,
    load_totalcorner_h2h,
    load_statarea_h2h,
    parse_scoutpicks_h2h_page,
    parse_scoutpicks_team_match_stats,
    date_mentioned,
    parse_public_match_stats_page,
    extract_scoutpicks_match_detail_urls,
    parse_statarea_h2h_page,
    parse_espn_summary_match_stats,
    espn_league_slug_for_match,
    make_match,
    parse_futbol24_h2h_page,
    parse_public_h2h_result_page,
    parse_public_h2h_table_page,
    public_h2h_directory_urls,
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
            patch("football_edge_api.load_statarea_h2h", new=AsyncMock(return_value=([], []))),
            patch("football_edge_api.load_scoutpicks_h2h", new=AsyncMock(return_value=([], []))),
            patch("football_edge_api.load_scoutpicks_team_match_stats", new=AsyncMock(return_value=([], [], {"pages": 0, "matches": 0}))),
            patch("football_edge_api.load_futbol24_h2h", new=AsyncMock(return_value=([], []))),
            patch("football_edge_api.load_general_public_h2h", new=AsyncMock(return_value=([], [], {"matches": 0}))),
            patch("football_edge_api.enrich_matches_from_espn", new=AsyncMock(return_value=([], [], {"targets": 0, "scoreboards": 0, "summaries": 0}))),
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


class FootballGeneralH2HRegressionTests(unittest.TestCase):
    def test_como_and_betis_aliases(self):
        self.assertTrue(same_team("Como", "Como 1907"))
        self.assertTrue(same_team("Real Betis", "Real Betis Balompié"))

    def test_public_h2h_table_parser_recovers_all_four_meetings_and_venue_order(self):
        page = """
        <html><body><table>
          <tr><th>Date</th><th>Match</th><th>Result</th><th>Score</th><th>Competition</th></tr>
          <tr><td>08 Dec 2026</td><td>Aston Villa v Paris Saint-Germain</td><td>D</td><td>1-1</td><td>UEFA Champions League</td></tr>
          <tr><td>12 Aug 2026</td><td>Paris Saint-Germain v Aston Villa</td><td>L</td><td>2-1</td><td>UEFA Super Cup</td></tr>
          <tr><td>15 Apr 2025</td><td>Aston Villa v Paris Saint-Germain</td><td>W</td><td>3-2</td><td>UEFA Champions League</td></tr>
          <tr><td>09 Apr 2025</td><td>Paris Saint-Germain v Aston Villa</td><td>L</td><td>3-1</td><td>UEFA Champions League</td></tr>
        </table></body></html>
        """
        rows = parse_public_h2h_table_page(
            "PSG", "Aston Villa", page, "https://www.11v11.com/example",
            "2023-12-10", "2026-12-10",
        )
        self.assertEqual({row["date"] for row in rows}, {
            "2026-12-08", "2026-08-12", "2025-04-15", "2025-04-09",
        })
        by_date = {row["date"]: row for row in rows}
        self.assertEqual((by_date["2026-12-08"]["home"], by_date["2026-12-08"]["away"]), ("Aston Villa", "PSG"))
        self.assertEqual((by_date["2026-12-08"]["home_goals"], by_date["2026-12-08"]["away_goals"]), (1, 1))
        self.assertEqual((by_date["2025-04-15"]["home"], by_date["2025-04-15"]["away"]), ("Aston Villa", "PSG"))
        self.assertEqual((by_date["2025-04-15"]["home_goals"], by_date["2025-04-15"]["away_goals"]), (3, 2))
        self.assertEqual((by_date["2025-04-09"]["home"], by_date["2025-04-09"]["away"]), ("PSG", "Aston Villa"))
        self.assertEqual((by_date["2025-04-09"]["home_goals"], by_date["2025-04-09"]["away_goals"]), (3, 1))

    def test_public_h2h_text_archive_recovers_every_sportsmole_meeting(self):
        page = """
        <html><body>
          <h2>Head-to-head record</h2>
          <p>Previous meetings: 4</p>
          <p>Dec 08, 2026: Aston Villa 1-1 Paris Saint-Germain (Champions League league phase)</p>
          <p>Aug 12, 2026: Paris Saint-Germain 2-1 Aston Villa (UEFA Super Cup)</p>
          <p>Apr 15, 2025: Aston Villa 3-2 Paris Saint-Germain (Champions League Quarter-Finals Second Leg)</p>
          <p>Apr 09, 2025: Paris Saint-Germain 3-1 Aston Villa (Champions League Quarter-Finals First Leg)</p>
        </body></html>
        """
        rows = parse_public_h2h_table_page(
            "PSG", "Aston Villa", page, "https://www.sportsmole.co.uk/football/psg/head-to-head/example",
            "2023-12-10", "2026-12-10",
        )
        self.assertEqual({row["date"] for row in rows}, {
            "2026-12-08", "2026-08-12", "2025-04-15", "2025-04-09",
        })
        by_date = {row["date"]: row for row in rows}
        self.assertEqual((by_date["2026-12-08"]["home"], by_date["2026-12-08"]["away"]), ("Aston Villa", "PSG"))
        self.assertEqual((by_date["2026-12-08"]["home_goals"], by_date["2026-12-08"]["away_goals"]), (1, 1))
        self.assertEqual((by_date["2025-04-15"]["home_goals"], by_date["2025-04-15"]["away_goals"]), (3, 2))
        self.assertEqual((by_date["2025-04-09"]["home"], by_date["2025-04-09"]["away"]), ("PSG", "Aston Villa"))
        self.assertEqual((by_date["2025-04-09"]["home_goals"], by_date["2025-04-09"]["away_goals"]), (3, 1))

    def test_public_h2h_directory_urls_include_generic_dfb_and_11v11_sources(self):
        urls = public_h2h_directory_urls("PSG", "Aston Villa", [])
        self.assertTrue(any("datencenter.dfb.de" in url and "paris-saint-germain" in url for url in urls))
        self.assertTrue(any("11v11.com" in url and "Paris%20St%20Germain" in url for url in urls))

    def test_general_h2h_parser_recovers_friendly_result_and_date(self):
        page = """
        <html><head>
          <title>06/08/2025 Friendly | Real Betis - Como 1907 2-3</title>
          <meta name="description" content="6 August 2025. Friendly. Real Betis - Como 1907 2-3." />
        </head><body>
          <h1>Real Betis - Como 1907 2-3</h1>
          <p>Friendly match played on 6 August 2025.</p>
        </body></html>
        """
        rows = parse_public_h2h_result_page(
            "Real Betis", "Como",
            page, "https://sportpremi.com/match/real-betis-como",
            "2023-12-09", "2026-12-09",
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["date"], "2025-08-06")
        self.assertEqual((rows[0]["home"], rows[0]["away"]), ("Real Betis", "Como"))
        self.assertEqual((rows[0]["home_goals"], rows[0]["away_goals"]), (2, 3))
        self.assertEqual(rows[0]["competition"], "Amistoso")

    def test_official_same_day_recap_uses_article_publication_metadata_for_match_date(self):
        page = """
        <html><head>
          <meta property="article:published_time" content="2025-08-06T21:45:00+02:00" />
          <meta name="description" content="Derrota ante el Como 1907 en el amistoso de pretemporada." />
        </head><body>
          <h1>Derrota ante el Como 1907 en el penúltimo amistoso (2-3)</h1>
          <p>El amistoso disputado hoy en el Estadio Ciudad de La Línea.</p>
          <p>Real Betis - Como 1907 2-3.</p>
        </body></html>
        """
        rows = parse_public_h2h_result_page(
            "Real Betis", "Como", page,
            "https://en.realbetisbalompie.es/noticias/actualidad/derrota-ante-el-como-1907",
            "2023-12-09", "2026-12-09",
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["date"], "2025-08-06")
        self.assertEqual((rows[0]["home_goals"], rows[0]["away_goals"]), (2, 3))
        self.assertEqual(rows[0]["competition"], "Amistoso")

    def test_general_h2h_requires_two_independent_domains(self):
        page = """
        <html><head><title>6 August 2025 Friendly | Real Betis - Como 1907 2-3</title></head>
        <body><p>Real Betis - Como 1907 2-3, friendly, 6 August 2025.</p></body></html>
        """
        links = [
            {"url": "https://comofootball.com/report/real-betis-como", "title": "Real Betis Como 2-3", "snippet": ""},
            {"url": "https://sportpremi.com/match/real-betis-como", "title": "Real Betis Como 2-3", "snippet": ""},
        ]
        search_pages = ["search"] * 12
        with (
            patch("football_edge_api.get_text", new=AsyncMock(side_effect=search_pages + [page, page])),
            patch("football_edge_api.parse_search_results", return_value=links),
            patch("football_edge_api.extract_public_search_links", return_value=[]),
            patch("football_edge_api.public_h2h_directory_urls", return_value=[]),
        ):
            rows, errors, details = self._run_loader(
                "Real Betis", "Como", "2023-12-09", "2026-12-09"
            )
        self.assertEqual(len(rows), 1, msg=repr(errors))
        self.assertEqual(rows[0]["date"], "2025-08-06")
        self.assertEqual(len(rows[0]["source_checks"]), 2)
        self.assertEqual(details["independent_domains_required"], 2)

    @staticmethod
    def _run_loader(home, away, cutoff, end_date):
        import asyncio
        return asyncio.run(load_general_public_h2h(home, away, cutoff, end_date))


class FootballOddsAvailabilityTests(unittest.IsolatedAsyncioTestCase):
    async def test_uses_any_subscribed_bookmakers_and_reports_actual_names(self):
        from datetime import datetime, timezone
        captured = datetime.now(timezone.utc).isoformat()
        feed = {
            "games": [{
                "event_id": "fixture-1",
                "competition": "Serie A",
                "home_team": "Como",
                "away_team": "Real Betis",
                "start_time": "2026-12-10T19:00:00+00:00",
                "markets": [{
                    "market": "Total de goles",
                    "family": "total",
                    "line": 2.5,
                    "metric": None,
                    "period": "full_time",
                    "captured_at": captured,
                    "bookmakers": {
                        "bet365.bet.ar": {"over": 1.9, "under": 1.9},
                        "pinnacle": {"over": 1.92, "under": 1.88},
                    },
                }],
            }],
        }
        with (
            patch.dict("os.environ", {"ODDSPAPI_API_KEY": "test-key"}),
            patch("football_odds_provider.games", return_value=feed),
        ):
            status, markets = await load_available_bookmaker_markets(
                "Como", "Real Betis", [{"competition": "Serie A"}]
            )
        self.assertEqual(status["status"], "markets_found")
        self.assertEqual({b["name"] for b in markets[0]["bookmakers"]}, {"bet365.bet.ar", "pinnacle"})
        self.assertEqual(markets[0]["bookmaker_count"], 2)


class FootballOddsVerifiedPickTests(unittest.TestCase):
    def setUp(self):
        from datetime import date, timedelta, datetime, timezone
        self.home = "Como"
        self.away = "Real Betis"
        start = date(2026, 10, 1)
        self.home_rows = []
        self.away_rows = []
        for index in range(10):
            day = (start + timedelta(days=index)).isoformat()
            self.home_rows.append(make_match(
                date_value=day, home=self.home, away=f"Opponent H{index}",
                gh=2, ga=1, competition="Serie A", source="test",
            ))
            self.away_rows.append(make_match(
                date_value=day, home=f"Opponent A{index}", away=self.away,
                gh=1, ga=2, competition="La Liga", source="test",
            ))
        self.captured = datetime.now(timezone.utc).isoformat()

    def market(self, family="total", line=2.5, bookmakers=None):
        return {
            "market": "Total de goles",
            "family": family,
            "metric": None,
            "line": line,
            "period": "full_time",
            "captured_at": self.captured,
            "bookmakers": bookmakers if bookmakers is not None else [
                {"name": "Bookmaker One", "outcomes": {"over": 1.85, "under": 1.95}},
                {"name": "Bookmaker Two", "outcomes": {"over": 1.90, "under": 1.90}},
            ],
        }

    def test_pick_side_is_over_only_when_exact_over_is_quoted_by_two_houses(self):
        picks = build_verified_bookmaker_picks(
            self.home, self.away, self.home_rows, self.away_rows, [],
            [self.market(line=2.5)],
        )
        self.assertEqual(len(picks), 1)
        self.assertEqual(picks[0]["selection"], "over")
        self.assertEqual(picks[0]["line"], 2.5)
        self.assertEqual(picks[0]["bookmaker_count"], 2)

    def test_under_pick_is_supported_when_the_under_line_is_the_matching_side(self):
        picks = build_verified_bookmaker_picks(
            self.home, self.away, self.home_rows, self.away_rows, [],
            [self.market(line=3.5)],
        )
        self.assertEqual(len(picks), 1)
        self.assertEqual(picks[0]["selection"], "under")
        self.assertEqual(picks[0]["line"], 3.5)

    def test_no_pick_when_only_one_bookmaker_quotes_the_exact_line(self):
        one_book = [{"name": "Bookmaker One", "outcomes": {"over": 1.85, "under": 1.95}}]
        picks = build_verified_bookmaker_picks(
            self.home, self.away, self.home_rows, self.away_rows, [],
            [self.market(line=2.5, bookmakers=one_book)],
        )
        self.assertEqual(picks, [])

    def test_identical_prices_at_two_distinct_bookmakers_still_confirm_availability(self):
        identical_prices = [
            {"name": "GanamosVIP", "outcomes": {"over": 1.85, "under": 1.95}},
            {"name": "Azar247", "outcomes": {"over": 1.85, "under": 1.95}},
        ]
        picks = build_verified_bookmaker_picks(
            self.home, self.away, self.home_rows, self.away_rows, [],
            [self.market(line=2.5, bookmakers=identical_prices)],
        )
        self.assertEqual(len(picks), 1)
        self.assertEqual(picks[0]["selection"], "over")
        self.assertEqual(picks[0]["bookmaker_count"], 2)
        self.assertEqual(
            {item["name"] for item in picks[0]["bookmakers"]},
            {"GanamosVIP", "Azar247"},
        )

    def test_known_regional_aliases_do_not_count_as_two_bookmakers(self):
        aliases = [
            {"name": "bet365", "outcomes": {"over": 1.85, "under": 1.95}},
            {"name": "bet365.bet.ar", "outcomes": {"over": 1.90, "under": 1.90}},
        ]
        picks = build_verified_bookmaker_picks(
            self.home, self.away, self.home_rows, self.away_rows, [],
            [self.market(line=2.5, bookmakers=aliases)],
        )
        self.assertEqual(picks, [])

    def test_no_pick_when_quotes_do_not_contain_the_recommended_side(self):
        no_over = [
            {"name": "Bookmaker One", "outcomes": {"under": 1.95}},
            {"name": "Bookmaker Two", "outcomes": {"under": 1.90}},
        ]
        picks = build_verified_bookmaker_picks(
            self.home, self.away, self.home_rows, self.away_rows, [],
            [self.market(line=2.5, bookmakers=no_over)],
        )
        self.assertEqual(picks, [])




class FootballStatareaH2HRegressionTests(unittest.TestCase):
    def test_statarea_recovers_all_six_recent_match_rows_with_aliases_and_orientation(self):
        page = """
        <html><body><table>
        <tr><th>Date</th><th>Team host</th><th>Score</th><th>Team guest</th></tr>
        <tr><td>25/10/2026</td><td>Monterrey</td><td>0 1</td><td>Guadalajara-Chivas</td></tr>
        <tr><td>22/03/2026</td><td>Monterrey</td><td>2 3</td><td>Guadalajara-Chivas</td></tr>
        <tr><td>08/11/2025</td><td>Guadalajara-Chivas</td><td>4 2</td><td>Monterrey</td></tr>
        <tr><td>06/04/2025</td><td>Monterrey</td><td>3 1</td><td>Guadalajara-Chivas</td></tr>
        <tr><td>29/09/2024</td><td>Guadalajara-Chivas</td><td>1 1</td><td>Monterrey</td></tr>
        <tr><td>31/03/2024</td><td>Monterrey</td><td>0 2</td><td>Guadalajara-Chivas</td></tr>
        <tr><td>03/09/2023</td><td>Guadalajara-Chivas</td><td>1 2</td><td>Monterrey</td></tr>
        </table></body></html>
        """
        rows = parse_statarea_h2h_page(
            "Guadalajara", "Monterrey", page,
            "https://old.statarea.com/results.php?team_guest=Monterrey",
            "2023-12-09", "2026-12-09",
        )
        self.assertEqual(len(rows), 6)
        self.assertEqual(
            {(r["date"], r["home"], r["away"], r["home_goals"], r["away_goals"]) for r in rows},
            {
                ("2026-10-25", "Monterrey", "Guadalajara", 0, 1),
                ("2026-03-22", "Monterrey", "Guadalajara", 2, 3),
                ("2025-11-08", "Guadalajara", "Monterrey", 4, 2),
                ("2025-04-06", "Monterrey", "Guadalajara", 3, 1),
                ("2024-09-29", "Guadalajara", "Monterrey", 1, 1),
                ("2024-03-31", "Monterrey", "Guadalajara", 0, 2),
            },
        )

    def test_statarea_rejects_ambiguous_score_rows_with_penalty_numbers(self):
        page = """
        <table><tr><th>Date</th><th>Match</th></tr>
        <tr><td>08/11/2025</td><td>Guadalajara-Chivas 4 2 (5 4) Monterrey</td></tr>
        </table>
        """
        rows = parse_statarea_h2h_page(
            "Guadalajara", "Monterrey", page,
            "https://old.statarea.com/results.php",
            "2023-12-09", "2026-12-09",
        )
        self.assertEqual(rows, [])

    def test_statarea_loader_checks_both_home_away_orders(self):
        page_a = """
        <table><tr><th>Date</th><th>Team</th><th>Score</th></tr>
        <tr><td>25/10/2026</td><td>Monterrey</td><td>0 1</td><td>Guadalajara-Chivas</td></tr></table>
        """
        page_b = """
        <table><tr><th>Date</th><th>Team</th><th>Score</th></tr>
        <tr><td>22/03/2026</td><td>Monterrey</td><td>2 3</td><td>Guadalajara-Chivas</td></tr></table>
        """
        with patch("football_edge_api.get_text", new=AsyncMock(side_effect=[page_a, page_b])):
            rows, errors = self._run_loader()
        self.assertEqual(len(rows), 2, msg=repr(errors))
        self.assertEqual({r["date"] for r in rows}, {"2026-10-25", "2026-03-22"})

    @staticmethod
    async def _async_loader():
        from football_edge_api import load_statarea_h2h
        return await load_statarea_h2h(
            "Guadalajara", "Monterrey", [], "2023-12-09", "2026-12-09"
        )

    @classmethod
    def _run_loader(cls):
        import asyncio
        return asyncio.run(cls._async_loader())


class FootballEspnStatisticsRegressionTests(unittest.TestCase):
    def test_liga_mx_match_routes_to_mexican_espn_scoreboard(self):
        self.assertEqual(
            espn_league_slug_for_match({"competition": "MEX 1 liga-mx"}),
            "mex.1",
        )

    def test_espn_summary_maps_shots_sot_corners_and_cards_for_both_teams(self):
        fixture = {
            "date": "2026-12-07",
            "home": "Guadalajara",
            "away": "Monterrey",
            "home_goals": 1,
            "away_goals": 1,
            "competition": "Liga MX",
        }
        payload = {
            "boxscore": {"teams": [
                {"team": {"displayName": "Guadalajara-Chivas"}, "statistics": [
                    {"name": "total shots", "displayValue": "16"},
                    {"name": "shots on target", "displayValue": "4"},
                    {"name": "won corners", "displayValue": "7"},
                    {"name": "yellow cards", "displayValue": "3"},
                    {"name": "red cards", "displayValue": "0"},
                ]},
                {"team": {"displayName": "Monterrey"}, "statistics": [
                    {"name": "total shots", "displayValue": "6"},
                    {"name": "shots on target", "displayValue": "1"},
                    {"name": "won corners", "displayValue": "2"},
                    {"name": "yellow cards", "displayValue": "4"},
                    {"name": "red cards", "displayValue": "2"},
                ]},
            ]}
        }
        row = parse_espn_summary_match_stats(
            fixture, payload,
            "https://site.api.espn.com/apis/site/v2/sports/soccer/mex.1/summary?event=1",
        )
        self.assertIsNotNone(row)
        self.assertEqual(
            (row["shots_home"], row["shots_away"], row["sot_home"], row["sot_away"]),
            (16, 6, 4, 1),
        )
        self.assertEqual(
            (row["corners_home"], row["corners_away"], row["yellow_home"], row["yellow_away"]),
            (7, 2, 3, 4),
        )

    def test_espn_summary_rejects_non_team_but_keeps_valid_partial_team_stats(self):
        fixture = {
            "date": "2026-12-07", "home": "Guadalajara", "away": "Monterrey",
            "home_goals": 1, "away_goals": 1,
        }
        wrong_team = parse_espn_summary_match_stats(
            fixture,
            {"boxscore": {"teams": [{"team": {"displayName": "Unrelated FC"}, "statistics": [
                {"name": "total shots", "displayValue": "16"}
            ]}]}},
            "https://site.api.espn.com/summary?event=2",
        )
        self.assertIsNone(wrong_team)

        partial = parse_espn_summary_match_stats(
            fixture,
            {"boxscore": {"teams": [{"team": {"displayName": "Guadalajara"}, "statistics": [
                {"name": "total shots", "displayValue": "16"}
            ]}]}},
            "https://site.api.espn.com/summary?event=2",
        )
        self.assertIsNotNone(partial)
        self.assertEqual(partial["shots_home"], 16)
        self.assertIsNone(partial["shots_away"])




    def test_scoutpicks_returns_eight_verified_matches_and_corner_card_data(self):
        page = """
        <html><body><table>
        <tr><th>Fecha</th><th>Partido y resultado</th><th>Córners</th><th>Tarjetas</th><th>Torneo</th></tr>
        <tr><td>6 dic 2026</td><td>Guadalajara 1-1 Monterrey</td><td>7-2</td><td>3-6</td><td>Apertura</td></tr>
        <tr><td>3 dic 2026</td><td>Monterrey 0-0 Guadalajara</td><td>6-5</td><td>3-2</td><td>Apertura</td></tr>
        <tr><td>24 oct 2026</td><td>Monterrey 0-1 Guadalajara</td><td>8-3</td><td>3-0</td><td>Apertura</td></tr>
        <tr><td>21 mar 2026</td><td>Monterrey 2-3 Guadalajara</td><td>9-4</td><td>1-3</td><td>Clausura</td></tr>
        <tr><td>8 nov 2025</td><td>Guadalajara 4-2 Monterrey</td><td>6-0</td><td>4-1</td><td>Apertura</td></tr>
        <tr><td>5 abr 2025</td><td>Monterrey 3-1 Guadalajara</td><td>4-4</td><td>1-4</td><td>Clausura</td></tr>
        <tr><td>28 sept 2024</td><td>Guadalajara 1-1 Monterrey</td><td>8-1</td><td>2-6</td><td>Apertura</td></tr>
        <tr><td>30 mar 2024</td><td>Monterrey 0-2 Guadalajara</td><td>4-3</td><td>3-0</td><td>Clausura</td></tr>
        <tr><td>3 sept 2023</td><td>Guadalajara 1-2 Monterrey</td><td>5-8</td><td>1-1</td><td>Apertura</td></tr>
        </table></body></html>
        """
        rows = parse_scoutpicks_h2h_page(
            "Guadalajara", "Monterrey", page,
            "https://scoutpicks.app/es/enfrentamientos/liga-mx/guadalajara-vs-monterrey",
            "2023-12-09", "2026-12-09",
        )
        self.assertEqual(len(rows), 8)
        newest = rows[0]
        self.assertEqual(newest["date"], "2026-12-06")
        self.assertEqual(
            (newest["home_goals"], newest["away_goals"], newest["corners_home"], newest["corners_away"]),
            (1, 1, 7, 2),
        )
        self.assertEqual((newest["cards_home"], newest["cards_away"]), (3, 6))
        self.assertIsNone(newest["yellow_home"])
        self.assertIsNone(newest["shots_home"])

    def test_scoutpicks_combined_cards_are_not_treated_as_yellow_cards(self):
        from football_edge_api import build_h2h_summary
        rows = [
            make_match(
                date_value="2026-12-06", home="Guadalajara", away="Monterrey",
                gh=1, ga=1, corners_h=7, corners_a=2, cards_h=3, cards_a=6,
            )
        ]
        summary = build_h2h_summary("Guadalajara", "Monterrey", rows)
        averages = {item["label"]: item for item in summary["averages"]}
        self.assertEqual(averages["Tarjetas totales"]["average"], 9)
        self.assertEqual(averages["Tarjetas totales"]["available"], 1)
        self.assertIsNone(averages["Amarillas totales"]["average"])



class FootballH2HDateAlignmentTests(unittest.TestCase):
    def test_eight_liga_mx_h2h_are_deduplicated_across_one_day_timezone_offsets(self):
        scout_dates = [
            ("2026-12-06", "Guadalajara", "Monterrey", 1, 1, 7, 2, 3, 6),
            ("2026-12-03", "Monterrey", "Guadalajara", 0, 0, 6, 5, 3, 2),
            ("2026-10-24", "Monterrey", "Guadalajara", 0, 1, 8, 3, 3, 0),
            ("2026-03-21", "Monterrey", "Guadalajara", 2, 3, 9, 4, 1, 3),
            ("2025-11-08", "Guadalajara", "Monterrey", 4, 2, 6, 0, 4, 1),
            ("2025-04-05", "Monterrey", "Guadalajara", 3, 1, 4, 4, 1, 4),
            ("2024-09-28", "Guadalajara", "Monterrey", 1, 1, 8, 1, 2, 6),
            ("2024-03-30", "Monterrey", "Guadalajara", 0, 2, 4, 3, 3, 0),
        ]
        scout_rows = [
            make_match(date_value=d, home=h, away=a, gh=hg, ga=ag,
                       corners_h=ch, corners_a=ca, cards_h=kh, cards_a=ka,
                       source="ScoutPicks")
            for d, h, a, hg, ag, ch, ca, kh, ka in scout_dates
        ]
        statarea_dates = [
            ("2026-10-25", "Monterrey", "Guadalajara", 0, 1),
            ("2026-03-22", "Monterrey", "Guadalajara", 2, 3),
            ("2025-11-08", "Guadalajara", "Monterrey", 4, 2),
            ("2025-04-06", "Monterrey", "Guadalajara", 3, 1),
            ("2024-09-29", "Guadalajara", "Monterrey", 1, 1),
            ("2024-03-31", "Monterrey", "Guadalajara", 0, 2),
        ]
        statarea_rows = [
            make_match(date_value=d, home=h, away=a, gh=hg, ga=ag, source="Statarea")
            for d, h, a, hg, ag in statarea_dates
        ]
        current_results = [
            make_match(date_value="2026-12-07", home="Guadalajara", away="Monterrey",
                       gh=1, ga=1, source="Open Matchday"),
            make_match(date_value="2026-12-04", home="Monterrey", away="Guadalajara",
                       gh=0, ga=0, source="Open Matchday"),
        ]
        merged = align_public_h2h_rows(
            scout_rows + statarea_rows, current_results
        )
        self.assertEqual(len(merged), 8)
        by_date = {row["date"]: row for row in merged}
        self.assertIn("2026-12-07", by_date)
        self.assertIn("2026-12-04", by_date)
        self.assertEqual((by_date["2026-12-07"]["cards_home"], by_date["2026-12-07"]["cards_away"]), (3, 6))
        self.assertEqual((by_date["2026-10-24"]["corners_home"], by_date["2026-10-24"]["corners_away"]), (8, 3))

    def test_same_fixture_wrong_score_is_dropped_instead_of_added_as_h2h(self):
        verified = make_match(
            date_value="2024-09-28", home="Guadalajara", away="Monterrey",
            gh=1, ga=1, corners_h=8, corners_a=1, cards_h=8, cards_a=1,
            source="ScoutPicks",
        )
        bad_provider_row = make_match(
            date_value="2024-09-29", home="Guadalajara", away="Monterrey",
            gh=11, ga=2, source="Statarea",
        )
        merged = align_public_h2h_rows(
            [verified, bad_provider_row], []
        )
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["date"], "2024-09-28")
        self.assertEqual((merged[0]["home_goals"], merged[0]["away_goals"]), (1, 1))
        self.assertEqual((merged[0]["corners_home"], merged[0]["corners_away"]), (8, 1))




class FootballScoutPicksTeamStatsTests(unittest.TestCase):
    def test_team_archive_matches_fixture_by_rival_venue_score_and_one_day_shift(self):
        fixtures = [
            make_match(
                date_value="2026-11-23", home="Guadalajara", away="Cruz Azul",
                gh=1, ga=0, competition="MEX 1 liga-mx",
            ),
            make_match(
                date_value="2026-11-09", home="Leon", away="Guadalajara",
                gh=1, ga=1, competition="MEX 1 liga-mx",
            ),
        ]
        page = """
        <html><body><table>
        <tr><th>Fecha</th><th>Rival</th><th>L/V</th><th>Resultado</th><th>Córners</th><th>Tarjetas</th></tr>
        <tr><td>22 nov</td><td>Cruz Azul</td><td>L</td><td>1-0 (G)</td><td>3-5</td><td>1-4</td></tr>
        <tr><td>8 nov</td><td>León</td><td>V</td><td>1-1 (E)</td><td>6-2</td><td>1-3</td></tr>
        </table></body></html>
        """
        rows = parse_scoutpicks_team_match_stats(
            "Guadalajara", page, fixtures,
            "https://scoutpicks.app/es/equipos/liga-mx/guadalajara",
        )
        self.assertEqual(len(rows), 2)
        by_date = {row["date"]: row for row in rows}
        self.assertEqual(
            (by_date["2026-11-23"]["corners_home"], by_date["2026-11-23"]["corners_away"]),
            (3, 5),
        )
        self.assertEqual(
            (by_date["2026-11-09"]["corners_home"], by_date["2026-11-09"]["corners_away"]),
            (2, 6),
        )
        self.assertEqual(
            (by_date["2026-11-09"]["cards_home"], by_date["2026-11-09"]["cards_away"]),
            (3, 1),
        )
        self.assertIsNone(by_date["2026-11-09"]["yellow_home"])

    def test_team_archive_rejects_wrong_rival_or_wrong_score(self):
        fixture = make_match(
            date_value="2026-11-23", home="Guadalajara", away="Cruz Azul",
            gh=1, ga=0, competition="MEX 1 liga-mx",
        )
        page = """
        <table><tr><th>Fecha</th><th>Rival</th><th>L/V</th><th>Resultado</th><th>Córners</th><th>Tarjetas</th></tr>
        <tr><td>22 nov</td><td>Tigres UANL</td><td>L</td><td>1-0 (G)</td><td>3-5</td><td>1-4</td></tr>
        <tr><td>22 nov</td><td>Cruz Azul</td><td>L</td><td>0-1 (P)</td><td>7-2</td><td>2-3</td></tr>
        </table>
        """
        rows = parse_scoutpicks_team_match_stats(
            "Guadalajara", page, [fixture],
            "https://scoutpicks.app/es/equipos/liga-mx/guadalajara",
        )
        self.assertEqual(rows, [])



class FootballScoutPicksMatchDetailTests(unittest.TestCase):
    def test_scoutpicks_detail_url_extractor_only_keeps_match_reports(self):
        page = """
        <html><body>
        <a href="/es/partidos/liga-mx/guadalajara-vs-monterrey-19902652">6 dic 2026 · Guadalajara 1-1 Monterrey</a>
        <a href="/es/equipos/liga-mx/guadalajara">Guadalajara</a>
        <a href="https://example.com/es/partidos/liga-mx/fake">external</a>
        </body></html>
        """
        urls = extract_scoutpicks_match_detail_urls(
            page, "https://scoutpicks.app/es/equipos/liga-mx/guadalajara"
        )
        self.assertEqual(
            urls,
            ["https://scoutpicks.app/es/partidos/liga-mx/guadalajara-vs-monterrey-19902652"],
        )

    def test_spanish_written_date_and_scoutpicks_match_metrics_are_verified(self):
        self.assertTrue(date_mentioned("domingo, 6 de diciembre de 2026", "2026-12-07"))
        fixture = {
            "date": "2026-12-07", "home": "Guadalajara", "away": "Monterrey",
            "home_goals": 1, "away_goals": 1, "competition": "Liga MX",
        }
        page = """
        <html><body>
        <h1>Guadalajara 1-1 Monterrey</h1>
        <p>domingo, 6 de diciembre de 2026</p>
        <table>
          <tr><td>16</td><td>Tiros</td><td>6</td></tr>
          <tr><td>4</td><td>Tiros a puerta</td><td>1</td></tr>
          <tr><td>7</td><td>Córners</td><td>2</td></tr>
          <tr><td>3</td><td>Amarillas</td><td>4</td></tr>
          <tr><td>0</td><td>Rojas</td><td>2</td></tr>
        </table>
        </body></html>
        """
        row = parse_public_match_stats_page(
            fixture, page,
            "https://scoutpicks.app/es/partidos/liga-mx/guadalajara-vs-monterrey-19902652",
        )
        self.assertIsNotNone(row)
        self.assertEqual(
            (row["shots_home"], row["shots_away"], row["sot_home"], row["sot_away"]),
            (16, 6, 4, 1),
        )
        self.assertEqual((row["cards_home"], row["cards_away"]), (3, 6))
        self.assertEqual((row["yellow_home"], row["yellow_away"]), (3, 4))
        self.assertEqual((row["red_home"], row["red_away"]), (0, 2))

