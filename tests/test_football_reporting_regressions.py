import unittest
from unittest.mock import AsyncMock, patch

from football_edge_api import (
    AnalyzeRequest,
    analyze,
    build_verified_bookmaker_picks,
    infer_futbol24_country,
    load_aiscore_h2h,
    load_general_public_h2h,
    load_available_bookmaker_markets,
    load_totalcorner_h2h,
    make_match,
    parse_aiscore_h2h_page,
    parse_public_match_stats_page,
    parse_aiscore_match_stats_page,
    extract_aiscore_pair_around_label,
    parse_aiscore_match_stats_page,
    extract_aiscore_pair_around_label,
    extract_aiscore_match_report_links,
    parse_futbol24_h2h_page,
    parse_public_h2h_result_page,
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

    def test_gamba_and_urawa_aliases_resolve_across_provider_names(self):
        self.assertTrue(same_team("Gamba Osaka", "Gamba Osaka FC"))
        self.assertTrue(same_team("Urawa Reds", "Urawa Red Diamonds"))
        self.assertEqual(infer_futbol24_country("Urawa Reds", []), "Japan")
        self.assertEqual(infer_futbol24_country("Gamba Osaka", []), "Japan")
        self.assertIn("urawa-red-diamonds", totalcorner_team_slug_options("Urawa Reds"))
        self.assertIn("gamba-osaka", totalcorner_team_slug_options("Gamba Osaka"))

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


class AiScoreMatchStatisticsTests(unittest.TestCase):
    def test_offsidescores_table_layout_extracts_total_shots_sot_corners_and_cards(self):
        fixture = {
            "date": "2026-08-07",
            "home": "Gamba Osaka",
            "away": "Urawa Reds",
            "home_goals": 4,
            "away_goals": 3,
            "competition": "JPN J1",
        }
        page = """
        <html><body>
        <h1>Gamba Osaka 4 - 3 Urawa Red Diamonds</h1>
        <p>Friday, 7 August 2026</p>
        <h2>Match summary</h2>
        <p>Gamba Osaka Urawa Red Diamonds</p>
        <p>12 | Total Shots | 19</p>
        <p>9 | Shots on target | 6</p>
        <p>5 | Corners | 6</p>
        <p>0 | Yellow cards | 4</p>
        <p>0 | Red cards | 1</p>
        </body></html>
        """
        row = parse_public_match_stats_page(
            fixture, page, "https://offsidescores.com/football/match/gamba-urawa-20260807/example/detail"
        )
        self.assertIsNotNone(row)
        self.assertEqual((row["shots_home"], row["shots_away"]), (12, 19))
        self.assertEqual((row["sot_home"], row["sot_away"]), (9, 6))
        self.assertEqual((row["corners_home"], row["corners_away"]), (5, 6))
        self.assertEqual((row["yellow_home"], row["yellow_away"]), (0, 4))
        self.assertEqual((row["red_home"], row["red_away"]), (0, 1))

    def test_public_stats_pair_parser_handles_kickingdata_and_telefootball_layouts(self):
        fixture = {
            "date": "2024-09-14", "home": "Gamba Osaka", "away": "Urawa Reds",
            "home_goals": 0, "away_goals": 1,
        }
        page = """
        <h1>Gamba Osaka vs Urawa Red Diamonds</h1>
        <p>14 September 2024</p><p>Full Time 0 - 1</p>
        <p>3 Shots on Goal 2</p><p>17 Total Shots 7</p>
        <p>4 Corner Kicks 3</p><p>1 Yellow Cards 0</p>
        """
        row = parse_public_match_stats_page(
            fixture, page, "https://www.telefootball.net/SG/Gamba-Osaka-Urawa-Red-Diamonds-2024-09-14-534528.html"
        )
        self.assertIsNotNone(row)
        self.assertEqual((row["shots_home"], row["shots_away"]), (17, 7))
        self.assertEqual((row["sot_home"], row["sot_away"]), (3, 2))
        self.assertEqual((row["corners_home"], row["corners_away"]), (4, 3))
        self.assertEqual((row["yellow_home"], row["yellow_away"]), (1, 0))

    def test_aiscore_stats_parser_accepts_only_exact_match_and_keeps_missing_as_none(self):
        fixture = {
            "date": "2026-08-07",
            "home": "Gamba Osaka",
            "away": "Urawa Reds",
            "home_goals": 4,
            "away_goals": 3,
            "competition": "JPN J1",
        }
        page = """
        <html><body>
        <h1>Gamba Osaka vs Urawa Red Diamonds</h1>
        <p>7 August 2026</p><p>Full Time 4 - 3</p>
        <p>9 Shots on target 6</p>
        <p>3 Shots off target 13</p>
        </body></html>
        """
        row = parse_aiscore_match_stats_page(
            fixture, page, "https://www.aiscore.com/match-gamba-osaka-urawa-red-diamonds/example"
        )
        self.assertIsNotNone(row)
        self.assertEqual((row["sot_home"], row["sot_away"]), (9, 6))
        self.assertIsNone(row["shots_home"])
        self.assertIsNone(row["shots_away"])
        self.assertIsNone(row["corners_home"])
        self.assertIsNone(row["yellow_home"])
        self.assertIsNone(row["red_home"])

    def test_aiscore_parser_uses_actual_home_away_order_when_fixture_is_reversed(self):
        fixture = {
            "date": "2026-08-07", "home": "Urawa Reds", "away": "Gamba Osaka",
            "home_goals": 3, "away_goals": 4,
        }
        page = """
        <h1>Urawa Red Diamonds vs Gamba Osaka</h1>
        <p>Urawa Red Diamonds 3 HT 1 - 2 4 Gamba Osaka</p>
        <p>7 August 2026</p><p>FT 3 - 4</p>
        <p>6 Shots on target 9</p>
        """
        row = parse_aiscore_match_stats_page(
            fixture, page,
            "https://www.aiscore.com/match-urawa-red-diamonds-gamba-osaka/example",
        )
        self.assertIsNotNone(row)
        self.assertEqual((row["home_goals"], row["away_goals"]), (3, 4))
        self.assertEqual((row["sot_home"], row["sot_away"]), (6, 9))

    def test_aiscore_stats_parser_rejects_half_time_only_without_explicit_full_time(self):
        fixture = {
            "date": "2026-08-07", "home": "Gamba Osaka", "away": "Urawa Reds",
            "home_goals": 4, "away_goals": 3,
        }
        page = """
        <h1>Gamba Osaka vs Urawa Red Diamonds</h1>
        <p>Gamba Osaka 4 HT 2 - 1 3 Urawa Red Diamonds</p>
        <p>7 August 2026</p><p>9 Shots on target 6</p>
        """
        self.assertIsNone(parse_aiscore_match_stats_page(
            fixture, page, "https://www.aiscore.com/match-gamba-osaka-urawa-red-diamonds/example"
        ))

    def test_aiscore_stats_parser_rejects_wrong_date_or_wrong_final_score(self):
        fixture = {
            "date": "2026-08-07", "home": "Gamba Osaka", "away": "Urawa Reds",
            "home_goals": 4, "away_goals": 3,
        }
        wrong_date = """
        <h1>Gamba Osaka vs Urawa Red Diamonds</h1><p>8 August 2026</p>
        <p>Full Time 4 - 3</p><p>9 Shots on target 6</p>
        """
        wrong_score = """
        <h1>Gamba Osaka vs Urawa Red Diamonds</h1><p>7 August 2026</p>
        <p>Full Time 3 - 4</p><p>9 Shots on target 6</p>
        """
        self.assertIsNone(parse_aiscore_match_stats_page(
            fixture, wrong_date, "https://www.aiscore.com/match/example"
        ))
        self.assertIsNone(parse_aiscore_match_stats_page(
            fixture, wrong_score, "https://www.aiscore.com/match/example"
        ))

    def test_aiscore_stat_pair_extraction_reads_values_around_label(self):
        self.assertEqual(
            extract_aiscore_pair_around_label("9 Shots on target 6", (r"shots?\s+on\s+target",)),
            (9, 6),
        )
        self.assertIsNone(
            extract_aiscore_pair_around_label("9 Shots off target 6", (r"shots?\s+on\s+target",))
        )

    def test_h2h_parser_attaches_exact_individual_match_report_link(self):
        page = """
        <html><body>
        <h2>Past H2H Results</h2>
        JPN J1 2026/08/07 Gamba Osaka 4 - 3 Urawa Red Diamonds 2 - 1 W O
        <a href="/match-gamba-osaka-urawa-red-diamonds/example">4 - 3</a>
        </body></html>
        """
        rows = parse_aiscore_h2h_page(
            "Gamba Osaka", "Urawa Reds", page,
            "https://www.aiscore.com/head-to-head/soccer-gamba-osaka-vs-urawa-red-diamonds",
            "2023-12-09", "2026-12-09",
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(
            rows[0]["match_report_url"],
            "https://www.aiscore.com/match-gamba-osaka-urawa-red-diamonds/example",
        )

class AiScoreMatchStatisticsTests(unittest.TestCase):
    def test_aiscore_match_report_parser_extracts_exact_bilateral_stats(self):
        fixture = {
            "date": "2026-08-07", "home": "Gamba Osaka", "away": "Urawa Reds",
            "home_goals": 4, "away_goals": 3, "competition": "JPN J1",
        }
        page = """
        <html><body>
        <h1>Gamba Osaka vs Urawa Red Diamonds</h1>
        <p>Gamba Osaka 4 HT 2 - 1 3 Urawa Red Diamonds</p>
        <p>Fri 7 August 2026</p><p>FT 4 - 3</p>
        <p>12 Total shots 19</p>
        <p>9 Shots on target 6</p>
        <p>5 Corners 6</p>
        <p>0 Yellow cards 3</p>
        <p>0 Red cards 1</p>
        </body></html>
        """
        row = parse_aiscore_match_stats_page(
            fixture, page,
            "https://www.aiscore.com/match-gamba-osaka-urawa-red-diamonds/example",
        )
        self.assertIsNotNone(row)
        self.assertEqual((row["shots_home"], row["shots_away"]), (12, 19))
        self.assertEqual((row["sot_home"], row["sot_away"]), (9, 6))
        self.assertEqual((row["corners_home"], row["corners_away"]), (5, 6))
        self.assertEqual((row["yellow_home"], row["yellow_away"]), (0, 3))
        self.assertEqual((row["red_home"], row["red_away"]), (0, 1))

    def test_public_stats_parser_supports_spanish_value_label_value_layout(self):
        fixture = {
            "date": "2025-09-13", "home": "Gamba Osaka", "away": "Urawa Reds",
            "home_goals": 1, "away_goals": 0, "competition": "JPN J1",
        }
        page = """
        <html><body>
        <h1>Gamba Osaka vs Urawa Red Diamonds</h1>
        <p>13 September 2025</p><p>Final 1 - 0</p>
        <p>19 Tiros 13</p><p>4 Tiros a gol 4</p>
        <p>7 Tiros de esquina 6</p><p>1 Amarillas 3</p>
        <p>0 Rojas 0</p>
        </body></html>
        """
        row = parse_aiscore_match_stats_page(
            fixture, page, "https://www.tribuna.com/es/match/example/"
        )
        self.assertIsNotNone(row)
        self.assertEqual((row["shots_home"], row["shots_away"]), (19, 13))
        self.assertEqual((row["sot_home"], row["sot_away"]), (4, 4))
        self.assertEqual((row["corners_home"], row["corners_away"]), (7, 6))
        self.assertEqual((row["yellow_home"], row["yellow_away"]), (1, 3))
        self.assertEqual((row["red_home"], row["red_away"]), (0, 0))

    def test_spanish_shots_on_target_and_corners_are_not_misread_as_total_shots(self):
        fixture = {
            "date": "2025-09-13", "home": "Gamba Osaka", "away": "Urawa Reds",
            "home_goals": 1, "away_goals": 0,
        }
        page = """
        <h1>Gamba Osaka vs Urawa Red Diamonds</h1>
        <p>13 September 2025</p><p>Final 1 - 0</p>
        <p>4 Tiros a gol 4</p><p>7 Tiros de esquina 6</p>
        """
        row = parse_aiscore_match_stats_page(
            fixture, page, "https://www.tribuna.com/es/match/gamba-vs-urawa/"
        )
        self.assertIsNotNone(row)
        self.assertEqual((row["sot_home"], row["sot_away"]), (4, 4))
        self.assertEqual((row["corners_home"], row["corners_away"]), (7, 6))
        self.assertIsNone(row["shots_home"])
        self.assertIsNone(row["shots_away"])

    def test_aiscore_stats_are_not_accepted_without_exact_date_and_score(self):
        fixture = {
            "date": "2026-08-07", "home": "Gamba Osaka", "away": "Urawa Reds",
            "home_goals": 4, "away_goals": 3,
        }
        page = """
        <h1>Gamba Osaka vs Urawa Red Diamonds</h1>
        <p>10 August 2026</p><p>Full Time 4 - 3</p><p>9 Shots on target 6</p>
        """
        self.assertIsNone(parse_aiscore_match_stats_page(
            fixture, page, "https://www.aiscore.com/match/example"
        ))
        wrong_score = page.replace("10 August 2026", "7 August 2026").replace("4 - 3", "3 - 4")
        self.assertIsNone(parse_aiscore_match_stats_page(
            fixture, wrong_score, "https://www.aiscore.com/match/example"
        ))

    def test_stat_extractor_never_confuses_shots_off_target_with_on_target(self):
        self.assertEqual(
            extract_aiscore_pair_around_label(
                "9 Shots on target 6", (r"shots?\s+on\s+target",)
            ),
            (9, 6),
        )
        self.assertIsNone(
            extract_aiscore_pair_around_label(
                "3 Shots off target 7", (r"shots?\s+on\s+target",)
            )
        )

class AiScoreH2HParserTests(unittest.TestCase):
    def test_aiscore_parser_returns_all_five_recent_rows_with_actual_home_away_order(self):
        page = """
        <html><body>
          <h2>Head to Head Record</h2>
          <p>62 Total Matches</p>
          <h2>Past H2H Results</h2>
          <p>JPN J1 2026/08/07 Gamba Osaka 4 - 3 Urawa Red Diamonds 2 - 1 W O</p>
          <p>JPN J1 2025/09/13 Gamba Osaka 1 - 0 Urawa Red Diamonds 0 - 0 W U</p>
          <p>JPN J1 2025/05/06 Urawa Red Diamonds 0 - 1 Gamba Osaka 0 - 0 L U</p>
          <p>JPN J1 2024/09/14 Gamba Osaka 0 - 1 Urawa Red Diamonds 0 - 0 L U</p>
          <p>JPN J1 2024/04/20 Urawa Red Diamonds 0 - 1 Gamba Osaka 0 - 0 L U</p>
          <p>JPN J1 2023/09/24 Gamba Osaka 1 - 3 Urawa Red Diamonds 1 - 1 L O</p>
          <h2>Gamba Osaka Fixture</h2>
          <p>2026/12/12 Gamba Osaka vs Tokyo Verdy</p>
        </body></html>
        """
        rows = parse_aiscore_h2h_page(
            "Gamba Osaka", "Urawa Reds", page,
            "https://www.aiscore.com/head-to-head/soccer-gamba-osaka-vs-urawa-red-diamonds",
            "2023-12-09", "2026-12-09",
        )
        self.assertEqual(len(rows), 5)
        self.assertEqual(
            [row["date"] for row in rows],
            ["2026-08-07", "2025-09-13", "2025-05-06", "2024-09-14", "2024-04-20"],
        )
        self.assertEqual(
            [(row["home"], row["away"], row["home_goals"], row["away_goals"]) for row in rows],
            [
                ("Gamba Osaka", "Urawa Reds", 4, 3),
                ("Gamba Osaka", "Urawa Reds", 1, 0),
                ("Urawa Reds", "Gamba Osaka", 0, 1),
                ("Gamba Osaka", "Urawa Reds", 0, 1),
                ("Urawa Reds", "Gamba Osaka", 0, 1),
            ],
        )
        self.assertEqual((rows[2]["ht_home"], rows[2]["ht_away"]), (0, 0))

    def test_aiscore_parser_excludes_future_and_out_of_window_rows(self):
        page = """
        <html><body><h2>Past H2H Results</h2>
        2026/12/10 Gamba Osaka 2 - 1 Urawa Red Diamonds
        2023/09/24 Gamba Osaka 1 - 3 Urawa Red Diamonds
        2024/04/20 Urawa Red Diamonds 0 - 1 Gamba Osaka
        </body></html>
        """
        rows = parse_aiscore_h2h_page(
            "Gamba Osaka", "Urawa Reds", page, "https://www.aiscore.com/head-to-head/test",
            "2023-12-09", "2026-12-09",
        )
        self.assertEqual([row["date"] for row in rows], ["2024-04-20"])


class FootballH2HCollectionTests(unittest.IsolatedAsyncioTestCase):
    async def test_aiscore_loader_checks_both_orientations_and_merges_duplicate_rows(self):
        page = """
        <html><body><h2>Past H2H Results</h2>
        JPN J1 2026/08/07 Gamba Osaka 4 - 3 Urawa Red Diamonds 2 - 1 W O
        JPN J1 2025/09/13 Gamba Osaka 1 - 0 Urawa Red Diamonds 0 - 0 W U
        JPN J1 2025/05/06 Urawa Red Diamonds 0 - 1 Gamba Osaka 0 - 0 L U
        JPN J1 2024/09/14 Gamba Osaka 0 - 1 Urawa Red Diamonds 0 - 0 L U
        JPN J1 2024/04/20 Urawa Red Diamonds 0 - 1 Gamba Osaka 0 - 0 L U
        </body></html>
        """
        with patch("football_edge_api.get_text", new=AsyncMock(return_value=page)) as fetch:
            rows, errors = await load_aiscore_h2h(
                "Gamba Osaka", "Urawa Reds", "2023-12-09", "2026-12-09"
            )
        self.assertEqual(fetch.await_count, 1)
        self.assertEqual(len(rows), 5, msg=repr(errors))
        self.assertEqual(rows[0]["date"], "2026-08-07")

    async def test_aiscore_loader_uses_reverse_orientation_only_for_partial_results(self):
        first_page = """
        <html><body><h2>Past H2H Results</h2>
        JPN J1 2026/08/07 Gamba Osaka 4 - 3 Urawa Red Diamonds 2 - 1 W O
        JPN J1 2025/09/13 Gamba Osaka 1 - 0 Urawa Red Diamonds 0 - 0 W U
        JPN J1 2025/05/06 Urawa Red Diamonds 0 - 1 Gamba Osaka 0 - 0 L U
        </body></html>
        """
        reverse_page = """
        <html><body><h2>Past H2H Results</h2>
        JPN J1 2026/08/07 Gamba Osaka 4 - 3 Urawa Red Diamonds 2 - 1 W O
        JPN J1 2025/09/13 Gamba Osaka 1 - 0 Urawa Red Diamonds 0 - 0 W U
        JPN J1 2025/05/06 Urawa Red Diamonds 0 - 1 Gamba Osaka 0 - 0 L U
        JPN J1 2024/09/14 Gamba Osaka 0 - 1 Urawa Red Diamonds 0 - 0 L U
        JPN J1 2024/04/20 Urawa Red Diamonds 0 - 1 Gamba Osaka 0 - 0 L U
        </body></html>
        """
        with patch(
            "football_edge_api.get_text",
            new=AsyncMock(side_effect=[first_page, reverse_page]),
        ) as fetch:
            rows, errors = await load_aiscore_h2h(
                "Gamba Osaka", "Urawa Reds", "2023-12-09", "2026-12-09"
            )
        self.assertEqual(fetch.await_count, 2)
        self.assertEqual(len(rows), 5, msg=repr(errors))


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
            patch("football_edge_api.load_aiscore_h2h", new=AsyncMock(return_value=([], []))),
            patch("football_edge_api.load_general_public_h2h", new=AsyncMock(return_value=([], [], {"matches": 0}))),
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
        search_pages = ["search"] * 6
        with (
            patch("football_edge_api.get_text", new=AsyncMock(side_effect=search_pages + [page, page])),
            patch("football_edge_api.parse_search_results", return_value=links),
            patch("football_edge_api.extract_public_search_links", return_value=[]),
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
    async def test_monthly_quota_exhaustion_is_reported_as_safe_abstention(self):
        with (
            patch.dict("os.environ", {"ODDSPAPI_API_KEY": "test-key"}),
            patch(
                "football_odds_provider.games",
                side_effect=RuntimeError("Se agotó la cuota mensual de OddsPapi."),
            ),
        ):
            status, markets = await load_available_bookmaker_markets(
                "Gamba Osaka", "Urawa Reds", [{"competition": "JPN J1"}]
            )
        self.assertEqual(status["status"], "monthly_quota_exhausted")
        self.assertIn("No se inventaron", status["message"])
        self.assertEqual(markets, [])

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
            patch("football_odds_provider.games", return_value=feed) as odds_games,
        ):
            status, markets = await load_available_bookmaker_markets(
                "Como", "Real Betis", [{"competition": "Serie A"}]
            )
        self.assertEqual(odds_games.call_args.kwargs["target_home"], "Como")
        self.assertEqual(odds_games.call_args.kwargs["target_away"], "Real Betis")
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

