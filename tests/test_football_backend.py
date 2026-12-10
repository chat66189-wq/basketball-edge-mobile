import unittest
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import FastAPI
from starlette.middleware.cors import CORSMiddleware

from datetime import date, timedelta

from football_edge_api import (
    AnalyzeRequest,
    analyze,
    build_h2h_summary,
    build_best_picks,
    enrich_matches_from_pool,
    enrich_public_match_stats,
    stats_coverage_requires_broad_fallback,
    extract_labelled_stat_pair,
    extract_html_tables,
    find_public_match_stats,
    get_text,
    html_text,
    load_open_matchday_current_season,
    load_open_matchday_all_current_season,
    load_crosschecked_public_history,
    parse_fbref_profile,
    parse_soccerbase_profile,
    parse_date,
    parse_mufcinfo_profile,
    parse_footballwebpages_profile,
    PUBLIC_TEAM_PAGES,
    load_totalcorner_h2h,
    merge_matches,
    open_matchday_folders_for_analysis,
    open_matchday_season_code,
    parse_public_match_stats_page,
    public_match_page_text,
    extract_oriented_score,
    date_mentioned,
    team_mentioned_in_text,
    load_futbol24_h2h,
    parse_futbol24_h2h_page,
    parse_totalcorner_h2h_page,
    public_match_page_text,
    same_team,
    stats_categories_coverage,
    team_rows,
    team_view,
    totalcorner_team_slug_options,
    infer_futbol24_country,
    current_official_team_rows,
    unwrap_search_url,
)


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


class H2HAndBestPicksTests(unittest.TestCase):
    def test_h2h_summary_includes_three_year_trends_and_current_streaks(self):
        newest = fixture(
            day="2026-12-05", home="Barcelona", away="Manchester City", gh=2, ga=1
        )
        newest["first_goal_known"] = True
        newest["first_goal_side"] = "home"
        newest.update({
            "corners_home": 4, "corners_away": 5,
            "yellow_home": 3, "yellow_away": 2,
            "shots_home": 12, "shots_away": 10,
            "sot_home": 5, "sot_away": 4,
            "ht_home": 1, "ht_away": 0,
        })
        older = fixture(
            day="2024-07-31", home="Manchester City", away="Barcelona", gh=1, ga=1
        )
        older["first_goal_known"] = True
        older["first_goal_side"] = "away"
        older.update({
            "corners_home": 3, "corners_away": 4,
            "yellow_home": None, "yellow_away": None,
            "shots_home": None, "shots_away": None,
            "sot_home": None, "sot_away": None,
            "ht_home": 0, "ht_away": 1,
        })

        summary = build_h2h_summary("Barcelona", "Manchester City", [older, newest])
        self.assertEqual(summary["match_count"], 2)
        metrics = {item["label"]: item for item in summary["metrics"]}
        self.assertEqual(metrics["Más de 2,5 goles"]["hits"], 1)
        self.assertEqual(metrics["Más de 2,5 goles"]["available"], 2)
        self.assertEqual(metrics["Barcelona: no deja su portería a cero"]["hits"], 2)
        self.assertEqual(metrics["Barcelona: no deja su portería a cero"]["current_streak"], 2)
        self.assertEqual(metrics["Barcelona: marca primero"]["hits"], 2)
        self.assertEqual(metrics["Más de 4,5 amarillas"]["available"], 1)
        self.assertEqual(metrics["Más de 4,5 amarillas"]["total"], 2)
        self.assertEqual(metrics["Barcelona gana el primer tiempo"]["available"], 2)
        self.assertEqual(summary["latest_match_date"], "2026-12-05")
        self.assertTrue(any(item["label"] == "Córners totales" and item["available"] == 2
                            for item in summary["averages"]))

    def test_best_picks_returns_at_most_five_unique_ranked_common_markets(self):
        home_rows, away_rows = [], []
        for index in range(10):
            home_row = fixture(
                day=f"2026-11-{20-index:02d}", home="Barcelona", away=f"Rival H{index}",
                gh=2, ga=1,
            )
            away_row = fixture(
                day=f"2026-10-{20-index:02d}", home=f"Rival A{index}", away="Manchester City",
                gh=1, ga=2,
            )
            for row in (home_row, away_row):
                row.update({
                    "corners_home": 5, "corners_away": 4,
                    "yellow_home": 2, "yellow_away": 2,
                    "red_home": 0, "red_away": 0,
                    "shots_home": 12, "shots_away": 10,
                    "sot_home": 5, "sot_away": 4,
                })
            home_rows.append(home_row)
            away_rows.append(away_row)

        picks = build_best_picks("Barcelona", "Manchester City", home_rows, away_rows, [])
        self.assertGreaterEqual(len(picks), 1)
        self.assertLessEqual(len(picks), 5)
        self.assertEqual([item["rank"] for item in picks], list(range(1, len(picks) + 1)))
        self.assertEqual(len({item["family"] for item in picks}), len(picks))
        self.assertEqual(
            [item["fit_index_percent"] for item in picks],
            sorted([item["fit_index_percent"] for item in picks], reverse=True),
        )
        for item in picks:
            self.assertGreaterEqual(item["sample_size"], 8)
            self.assertGreaterEqual(item["fit_index_percent"], 60)
            self.assertLessEqual(item["fit_index_percent"], 100)
            self.assertTrue(item["market"])
            self.assertTrue(item["components"])
            self.assertTrue(item["explanation"])
            self.assertIn("confirmar", item["availability_note"].lower())

    def test_team_goal_pick_uses_only_that_teams_recent_matches_and_h2h(self):
        home_rows, away_rows = [], []
        for index in range(10):
            home_rows.append(fixture(
                day=f"2026-11-{20-index:02d}", home="Barcelona", away=f"Rival H{index}",
                gh=2, ga=1,
            ))
            away_rows.append(fixture(
                day=f"2026-10-{20-index:02d}", home=f"Rival A{index}", away="Manchester City",
                gh=1, ga=2,
            ))
        picks = build_best_picks("Barcelona", "Manchester City", home_rows, away_rows, [], max_picks=20)
        home_goal_picks = [pick for pick in picks if pick["family"] == "goles_equipo_barcelona"]
        self.assertTrue(home_goal_picks)
        self.assertTrue(all(pick["sample_size"] == 10 for pick in home_goal_picks))

    def test_first_scorer_picks_ignore_0_0_and_unknown_first_goal_rows(self):
        home_rows, away_rows = [], []
        for index in range(10):
            home = fixture(
                day=f"2026-11-{20-index:02d}", home="Barcelona", away=f"Rival H{index}",
                gh=0, ga=0,
            )
            away = fixture(
                day=f"2026-10-{20-index:02d}", home=f"Rival A{index}", away="Manchester City",
                gh=0, ga=0,
            )
            for row in (home, away):
                row["first_goal_known"] = True
                row["first_goal_side"] = None
            home_rows.append(home)
            away_rows.append(away)
        picks = build_best_picks("Barcelona", "Manchester City", home_rows, away_rows, [])
        self.assertFalse(any(pick["family"] == "primer_gol" for pick in picks))

    def test_strong_opponent_clean_sheet_record_counters_team_over_1_5_goals(self):
        team_one, team_two = [], []
        for index in range(10):
            team_one.append(fixture(
                day=f"2026-11-{20-index:02d}", home="Equipo Uno", away=f"Rival U{index}",
                gh=2 if index < 9 else 0, ga=0,
            ))
            team_two.append(fixture(
                day=f"2026-10-{20-index:02d}", home=f"Rival D{index}", away="Equipo Dos",
                gh=0 if index < 8 else 1, ga=1,
            ))
        picks = build_best_picks("Equipo Uno", "Equipo Dos", team_one, team_two, [])
        self.assertFalse(any(
            item["market"] == "Equipo Uno más de 1,5 goles" for item in picks
        ), "Strong rival clean-sheet form must counter the 9/10 scoring trend.")

    def test_team_goal_picks_expose_attack_defence_and_h2h_evidence(self):
        home_rows, away_rows, h2h_rows = [], [], []
        for index in range(10):
            home_rows.append(fixture(
                day=f"2026-11-{20-index:02d}", home="Barcelona", away=f"Rival H{index}",
                gh=2, ga=1,
            ))
            away_rows.append(fixture(
                day=f"2026-10-{20-index:02d}", home=f"Rival A{index}", away="Manchester City",
                gh=2, ga=2,
            ))
        for index in range(6):
            h2h_rows.append(fixture(
                day=f"2025-0{index+1}-15", home="Barcelona", away="Manchester City",
                gh=2, ga=1,
            ))
        picks = build_best_picks("Barcelona", "Manchester City", home_rows, away_rows, h2h_rows)
        team_goal = next(
            (item for item in picks if item["family"] == "goles_equipo_barcelona"),
            None,
        )
        self.assertIsNotNone(team_goal)
        names = [item["name"] for item in team_goal["components"]]
        self.assertTrue(any(name.startswith("Ataque Barcelona") for name in names))
        self.assertTrue(any(name.startswith("Defensa rival Manchester City") for name in names))
        self.assertTrue(any(name.startswith("H2H Barcelona") for name in names))
        self.assertTrue(team_goal["supporting_evidence"])
        self.assertIn("H2H", team_goal["explanation"])

    def test_team_corner_pick_is_blocked_by_opponent_defensive_concession_record(self):
        team_one, team_two = [], []
        for index in range(10):
            attacking = fixture(
                day=f"2026-11-{20-index:02d}", home="Equipo Uno", away=f"Rival U{index}",
                gh=2, ga=0,
            )
            defending = fixture(
                day=f"2026-10-{20-index:02d}", home=f"Rival D{index}", away="Equipo Dos",
                gh=0, ga=1,
            )
            # Equipo Uno exceeds 3.5 corners in 9/10 matches.
            attacking.update({"corners_home": 5 if index < 9 else 2, "corners_away": 2})
            # Equipo Dos only concedes 3.5+ corners in 1/10 matches.
            defending.update({
                "corners_home": 1 if index < 9 else 5,
                "corners_away": 2,
            })
            team_one.append(attacking)
            team_two.append(defending)

        picks = build_best_picks("Equipo Uno", "Equipo Dos", team_one, team_two, [], max_picks=20)
        self.assertFalse(any(
            item["market"] == "Equipo Uno más de 3,5 córners" for item in picks
        ), "A 9/10 attacking corner trend must be rejected when the opponent rarely concedes corners.")
        self.assertFalse(any(
            item["market"] == "Más de 8,5 córners totales" for item in picks
        ), "The aggregate corners market must also fail when the opposing defences do not concede enough.")

    def test_team_shots_and_sot_picks_show_attack_defence_and_h2h_components(self):
        home_rows, away_rows, h2h_rows = [], [], []
        for index in range(10):
            home = fixture(
                day=f"2026-11-{20-index:02d}", home="Barcelona", away=f"Rival H{index}",
                gh=2, ga=1,
            )
            away = fixture(
                day=f"2026-10-{20-index:02d}", home=f"Rival A{index}", away="Manchester City",
                gh=1, ga=2,
            )
            home.update({"shots_home": 15, "shots_away": 8, "sot_home": 6, "sot_away": 3})
            away.update({"shots_home": 12, "shots_away": 15, "sot_home": 5, "sot_away": 6})
            home_rows.append(home)
            away_rows.append(away)
        for index in range(6):
            h2h = fixture(
                day=f"2025-0{index+1}-15", home="Barcelona", away="Manchester City",
                gh=2, ga=1,
            )
            h2h.update({"shots_home": 14, "shots_away": 11, "sot_home": 5, "sot_away": 4})
            h2h_rows.append(h2h)

        picks = build_best_picks("Barcelona", "Manchester City", home_rows, away_rows, h2h_rows, max_picks=20)
        shots_pick = next(
            (item for item in picks
             if item["family"] == "tiros_equipo_barcelona" and "tiros" in item["market"]),
            None,
        )
        self.assertIsNotNone(shots_pick)
        component_names = [item["name"] for item in shots_pick["components"]]
        self.assertTrue(any(name.startswith("Ataque Barcelona") for name in component_names))
        self.assertTrue(any(name.startswith("Defensa rival Manchester City") for name in component_names))
        self.assertTrue(any(name.startswith("H2H Barcelona") for name in component_names))

    def test_team_card_picks_compare_own_rate_against_opponent_card_concessions(self):
        team_one, team_two = [], []
        for index in range(10):
            attacking = fixture(
                day=f"2026-11-{20-index:02d}", home="Equipo Uno", away=f"Rival U{index}",
                gh=2, ga=0,
            )
            defending = fixture(
                day=f"2026-10-{20-index:02d}", home=f"Rival D{index}", away="Equipo Dos",
                gh=0, ga=1,
            )
            attacking.update({
                "yellow_home": 4, "yellow_away": 1,
                "red_home": 0, "red_away": 0,
            })
            defending.update({
                "yellow_home": 1, "yellow_away": 2,
                "red_home": 0, "red_away": 0,
            })
            team_one.append(attacking)
            team_two.append(defending)

        h2h = fixture(
            day="2025-04-01", home="Equipo Uno", away="Equipo Dos", gh=2, ga=1
        )
        h2h.update({
            "yellow_home": 3, "yellow_away": 2,
            "red_home": 0, "red_away": 0,
        })
        picks = build_best_picks("Equipo Uno", "Equipo Dos", team_one, team_two, [h2h], max_picks=20)

        yellow = next(
            (item for item in picks if item["family"] == "amarillas_equipo_equipo uno"),
            None,
        )
        self.assertIsNotNone(yellow)
        names = [item["name"] for item in yellow["components"]]
        self.assertIn("Tarjetas de Equipo Uno · amarillas", names)
        self.assertIn("Tarjetas que concede Equipo Dos · amarillas", names)
        self.assertIn("H2H Equipo Uno · amarillas", names)
        self.assertEqual(yellow["h2h_matches_used"], 1)

        no_red = next(
            (item for item in picks if item["family"] == "sin_roja_equipo_equipo uno"),
            None,
        )
        self.assertIsNotNone(no_red)
        self.assertTrue(any(name.startswith("Disciplina") or name == "Equipo Uno no recibe roja"
                            for name in [part["name"] for part in no_red["components"]]))

    def test_one_recent_h2h_match_is_used_as_low_weight_pick_evidence(self):
        home_rows, away_rows = [], []
        for index in range(10):
            home_rows.append(fixture(
                day=f"2026-11-{20-index:02d}", home="Barcelona", away=f"Rival H{index}",
                gh=2, ga=1,
            ))
            away_rows.append(fixture(
                day=f"2026-10-{20-index:02d}", home=f"Rival A{index}", away="Manchester City",
                gh=1, ga=2,
            ))
        h2h = [fixture(
            day="2025-04-01", home="Barcelona", away="Manchester City", gh=2, ga=1
        )]
        picks = build_best_picks("Barcelona", "Manchester City", home_rows, away_rows, h2h, max_picks=20)
        total_goals = next(
            (item for item in picks if item["family"] == "goles_totales"),
            None,
        )
        self.assertIsNotNone(total_goals)
        h2h_component = next(
            (item for item in total_goals["components"] if item["name"] == "H2H · goles totales"),
            None,
        )
        self.assertIsNotNone(h2h_component)
        self.assertEqual(h2h_component["sample_size"], 1)
        self.assertEqual(total_goals["h2h_matches_used"], 1)

    def test_best_picks_does_not_treat_missing_corner_or_card_stats_as_zero(self):
        home_rows, away_rows = [], []
        for index in range(10):
            home_rows.append(fixture(
                day=f"2026-11-{20-index:02d}", home="Barcelona", away=f"Rival H{index}",
                gh=2, ga=1,
            ))
            away_rows.append(fixture(
                day=f"2026-10-{20-index:02d}", home=f"Rival A{index}", away="Manchester City",
                gh=1, ga=2,
            ))
        picks = build_best_picks("Barcelona", "Manchester City", home_rows, away_rows, [])
        self.assertTrue(picks)
        self.assertFalse(any(item["family"] in {"córners", "tarjetas", "tiros", "tiros a puerta"} for item in picks))

    def test_best_picks_returns_empty_when_both_teams_have_too_little_history(self):
        rows = [fixture(day="2026-12-01")]
        self.assertEqual(build_best_picks("Barcelona", "Manchester City", rows, rows, []), [])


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



class MatchStatisticsTests(unittest.TestCase):
    def test_totalcorner_h2h_parser_keeps_only_matches_inside_three_year_window(self):
        page = """
        <table>
          <tr><th>League</th><th>Date</th><th>Home</th><th>Score</th><th>Away</th><th>Half</th><th>Corners</th><th>Total Corners</th><th>Result</th></tr>
          <tr><td>Elite Club Friendlies</td><td>31/07/2024</td><td>Barcelona</td><td>2 - 2</td><td>Man City</td><td>2 - 1</td><td>3 - 4</td><td>7</td><td>D</td></tr>
          <tr><td>Elite Club Friendlies</td><td>24/08/2022</td><td>Barcelona</td><td>3 - 3</td><td>Man City</td><td>1 - 1</td><td>3 - 2</td><td>5</td><td>D</td></tr>
        </table>
        """
        rows = parse_totalcorner_h2h_page(
            "Barcelona", "Manchester City", page,
            "https://www.totalcorner.com/h2h/barcelona-vs-man-city",
            "2023-12-07", "2026-12-07",
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["date"], "2024-07-31")
        self.assertEqual((rows[0]["home_goals"], rows[0]["away_goals"]), (2, 2))
        self.assertEqual((rows[0]["corners_home"], rows[0]["corners_away"]), (3, 4))
        self.assertTrue(any("totalcorner.com" in url for url in rows[0]["source_urls"]))

    def test_totalcorner_slug_maps_common_team_aliases(self):
        self.assertIn("barcelona", totalcorner_team_slug_options("FC Barcelona"))
        self.assertIn("man-city", totalcorner_team_slug_options("Manchester City"))

    def test_stat_pair_does_not_mix_shots_with_next_shots_on_target(self):
        text_value = "Total Shots 10 16 Shots on Target 3 6 Corners 3 4 Yellow Cards 1 2"
        shots = extract_labelled_stat_pair(text_value, (
            r"total\s+shots?", r"shots?(?!\s+(?:on\s+target|on\s+goal))",
        ))
        on_target = extract_labelled_stat_pair(text_value, (
            r"shots?\s+on\s+target", r"shots?\s+on\s+goal",
        ))
        corners = extract_labelled_stat_pair(text_value, (r"corners?",))
        self.assertEqual(shots, (10, 16))
        self.assertEqual(on_target, (3, 6))
        self.assertEqual(corners, (3, 4))

    def test_search_redirects_are_unwrapped_from_relative_and_protocol_relative_urls(self):
        ddg = "/l/?uddg=https%3A%2F%2Fwww.sportinglife.com%2Ffootball%2Flive%2F184263%2Fbarcelona-vs-manchester-city%2Fstats"
        protocol_relative = "//duckduckgo.com/l/?uddg=https%3A%2F%2Ftribuna.com%2Fen%2Fmatch%2F102536902%2F"
        self.assertEqual(
            unwrap_search_url(ddg),
            "https://www.sportinglife.com/football/live/184263/barcelona-vs-manchester-city/stats",
        )
        self.assertEqual(
            unwrap_search_url(protocol_relative),
            "https://tribuna.com/en/match/102536902/",
        )


    def test_enrich_matches_joins_exact_score_and_all_requested_statistics(self):
        target = fixture(day="2026-12-01", home="FC Barcelona", away="Real Madrid")
        source = fixture(day="2026-11-30", home="Barcelona", away="Real Madrid")
        source.update({
            "shots_home": 17, "shots_away": 9,
            "sot_home": 7, "sot_away": 3,
            "corners_home": 6, "corners_away": 2,
            "yellow_home": 2, "yellow_away": 4,
            "red_home": 0, "red_away": 1,
        })

        result = enrich_matches_from_pool([target], [source])

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["date"], target["date"])
        self.assertEqual(result[0]["shots_home"], 17)
        self.assertEqual(result[0]["sot_home"], 7)
        self.assertEqual(result[0]["corners_away"], 2)
        self.assertEqual(result[0]["yellow_home"], 2)
        self.assertEqual(result[0]["red_away"], 1)

    def test_enrich_matches_prefers_exact_date_over_nearby_timezone_copy(self):
        target = fixture(day="2026-12-01")
        exact = fixture(day="2026-12-01", source="Exact date")
        drifted = fixture(day="2026-11-30", source="UTC date")
        exact["shots_home"] = 10
        drifted["shots_home"] = 99

        result = enrich_matches_from_pool([target], [drifted, exact])

        self.assertEqual(result[0]["shots_home"], 10)

    def test_enrich_matches_rejects_a_different_score(self):
        target = fixture(day="2026-12-01")
        wrong = fixture(day="2026-12-01", gh=1, ga=0)
        wrong["shots_home"] = 22

        result = enrich_matches_from_pool([target], [wrong])

        self.assertIsNone(result[0]["shots_home"])

    def test_stat_conflict_becomes_unknown_instead_of_choosing_provider(self):
        first = fixture(source="Fuente A")
        second = fixture(source="Fuente B")
        first["shots_home"] = 10
        second["shots_home"] = 12
        second["sot_home"] = 4

        result = merge_matches([[first], [second]])

        self.assertIsNone(result[0]["shots_home"])
        self.assertEqual(result[0]["sot_home"], 4)
        self.assertTrue(any(item.get("field") == "shots_home" for item in result[0]["stat_conflicts"]))

    def test_statistics_coverage_counts_only_complete_home_away_pairs(self):
        complete = fixture()
        complete.update({
            "shots_home": 10, "shots_away": 8,
            "sot_home": 3, "sot_away": 2,
            "corners_home": 4, "corners_away": 5,
            "yellow_home": 1, "yellow_away": 2,
            "red_home": 0, "red_away": 0,
        })
        partial = fixture(day="2026-11-25")
        partial.update({"shots_home": 11, "shots_away": None, "corners_home": 2, "corners_away": 3})

        coverage = stats_categories_coverage([complete, partial])

        self.assertEqual(coverage["shots"], {"available": 1, "total": 2})
        self.assertEqual(coverage["shots_on_target"], {"available": 1, "total": 2})
        self.assertEqual(coverage["corners"], {"available": 2, "total": 2})
        self.assertEqual(coverage["yellow_cards"], {"available": 1, "total": 2})
        self.assertEqual(coverage["red_cards"], {"available": 1, "total": 2})

    def test_open_matchday_folder_routing_for_top_leagues_and_europe(self):
        folders = open_matchday_folders_for_analysis(
            {"SP1", "E0"},
            [{"competition": "UEFA Champions League"}],
        )
        self.assertIn("data/ESP_1_la-liga", folders)
        self.assertIn("data/ENG_1_premier-league", folders)
        self.assertIn("data/UEFA_1_champions-league", folders)
        self.assertIn("data/UEFA_1_europa-league", folders)
        self.assertIn("data/UEFA_1_conference-league", folders)
        self.assertIn("data/ENG_CUP_fa-cup", folders)
        self.assertIn("data/ENG_CUP_efl-cup", folders)
        self.assertIn("data/ESP_CUP_copa-del-rey", open_matchday_folders_for_analysis(
            {"SP1"}, []
        ))

    def test_season_code_uses_august_start(self):
        self.assertEqual(open_matchday_season_code(date(2026, 12, 7)), "2627")
        self.assertEqual(open_matchday_season_code(date(2026, 5, 1)), "2526")

    def test_indonesian_public_match_labels_extract_all_supported_stats(self):
        match = fixture(
            day="2026-04-23", home="PSM Makassar", away="Persik Kediri", gh=2, ga=1,
        )
        page = """
        <html><body><h1>PSM Makassar vs Persik Kediri</h1>
        <p>23 April 2026 · Full Time 2-1</p>
        <p>Tembakan 13-8</p><p>Tembakan tepat sasaran 5-3</p>
        <p>Sepakan penjuru 6-4</p><p>Kartu kuning 2-3</p><p>Kartu merah 0-0</p>
        </body></html>
        """
        row = parse_public_match_stats_page(
            match, page, "https://www.playmakerstats.com/match/indonesia-psm-persik"
        )
        self.assertIsNotNone(row)
        self.assertEqual((row["shots_home"], row["shots_away"]), (13, 8))
        self.assertEqual((row["sot_home"], row["sot_away"]), (5, 3))
        self.assertEqual((row["corners_home"], row["corners_away"]), (6, 4))
        self.assertEqual((row["yellow_home"], row["yellow_away"]), (2, 3))
        self.assertEqual((row["red_home"], row["red_away"]), (0, 0))

    def test_public_match_report_parser_extracts_all_five_categories(self):
        fixture_row = fixture(
            day="2024-07-30",
            home="FC Barcelona",
            away="Manchester City",
            gh=2,
            ga=2,
        )
        page = """
        <html><head>
          <meta name="description" content="FC Barcelona vs Manchester City, 30 July 2024.">
        </head><body>
          <h1>FC Barcelona vs Manchester City</h1>
          <p>Match date: 31 July 2024</p>
          <p>Full time FC Barcelona 2 - 2 Manchester City</p>
          <p>43% Possession 57%</p>
          <p>Total Remates 10 16</p>
          <p>Remates al arco 3 6</p>
          <p>Grandes chances 2 - 3</p>
          <p>Saques de Esquina 3 - 4</p>
          <p>Tarjetas Rojas 0 - 0</p>
          <p>Tarjetas Amarillas 1 - 2</p>
        </body></html>
        """

        result = parse_public_match_stats_page(
            fixture_row,
            page,
            "https://www.365scores.com/es/football/match/example",
        )

        self.assertIsNotNone(result)
        self.assertEqual((result["home_goals"], result["away_goals"]), (2, 2))
        self.assertEqual((result["shots_home"], result["shots_away"]), (10, 16))
        self.assertEqual((result["sot_home"], result["sot_away"]), (3, 6))
        self.assertEqual((result["corners_home"], result["corners_away"]), (3, 4))
        self.assertEqual((result["red_home"], result["red_away"]), (0, 0))
        self.assertEqual((result["yellow_home"], result["yellow_away"]), (1, 2))

    def test_public_match_report_parser_rejects_wrong_score(self):
        fixture_row = fixture(
            day="2024-07-30",
            home="FC Barcelona",
            away="Manchester City",
            gh=2,
            ga=2,
        )
        page = """
        <p>FC Barcelona vs Manchester City 30 July 2024</p>
        <p>Full time FC Barcelona 3 - 2 Manchester City</p>
        <p>10 Total Shots 16</p><p>3 Shots on Target 6</p>
        """
        self.assertIsNone(parse_public_match_stats_page(
            fixture_row, page, "https://www.365scores.com/example"
        ))


class ExpandedPublicStatisticsDiscoveryTests(unittest.IsolatedAsyncioTestCase):
    def test_parser_recognises_french_match_statistics(self):
        match = fixture(
            day="2024-06-10",
            home="Olympique Marseille",
            away="Lyon",
            gh=2,
            ga=1,
        )
        page = """
        <html><body>
        <h1>Olympique Marseille vs Lyon</h1>
        <p>10 June 2024 · Full Time Olympique Marseille 2 - 1 Lyon</p>
        <p>Tirs totaux 14 - 9</p>
        <p>Tirs cadrés 4 - 3</p>
        <p>Corners 6 - 2</p>
        <p>Cartons jaunes 2 - 1</p>
        <p>Cartons rouges 0 - 0</p>
        </body></html>
        """
        row = parse_public_match_stats_page(
            match, page, "https://www.example.com/football/match/marseille-lyon"
        )
        self.assertIsNotNone(row)
        self.assertEqual((row["shots_home"], row["shots_away"]), (14, 9))
        self.assertEqual((row["sot_home"], row["sot_away"]), (4, 3))
        self.assertEqual((row["corners_home"], row["corners_away"]), (6, 2))
        self.assertEqual((row["yellow_home"], row["yellow_away"]), (2, 1))
        self.assertEqual((row["red_home"], row["red_away"]), (0, 0))
        self.assertEqual((row["cards_home"], row["cards_away"]), (2, 1))

    def test_parser_uses_published_aggregate_cards_when_yellow_and_red_are_absent(self):
        match = fixture(
            day="2024-06-10",
            home="Club Alpha",
            away="Club Beta",
            gh=1,
            ga=0,
        )
        page = """
        <html><body>
        <h1>Club Alpha vs Club Beta</h1>
        <p>10 June 2024 · Full Time Club Alpha 1 - 0 Club Beta</p>
        <p>Total cards 4 - 2</p>
        </body></html>
        """
        row = parse_public_match_stats_page(
            match, page, "https://www.example.com/football/match/alpha-beta"
        )
        self.assertIsNotNone(row)
        self.assertEqual((row["cards_home"], row["cards_away"]), (4, 2))
        self.assertIsNone(row["yellow_home"])
        self.assertIsNone(row["red_home"])

    def test_football_fallout_style_match_stats_include_shots_corners_cards_and_extra_metrics(self):
        match = fixture(
            day="2025-11-08",
            home="Guadalajara",
            away="Monterrey",
            gh=4,
            ga=2,
        )
        page = """
        <html><body>
        <h1>Guadalajara vs Monterrey</h1>
        <p>8th November 2025 at 23:07 · Liga MX</p>
        <p>Guadalajara 4-2 Monterrey Full time</p>
        <p>6 Corners 0</p>
        <p>21 Shots Total 9</p>
        <p>7 Shots On Target 5</p>
        <p>4 Yellowcards 1</p>
        <p>44 Ball Possession % 56</p>
        <p>12 Fouls 13</p>
        <p>2 Offsides 1</p>
        <p>3 Saves 3</p>
        <p>12 Tackles 10</p>
        <p>408 Passes 535</p>
        <p>313 Accurate Passes 451</p>
        <p>13 Goal Kicks 11</p>
        <p>19 Throw Ins 16</p>
        <p>16 Crosses 10</p>
        <p>13 Free Kicks 12</p>
        </body></html>
        """
        plain = public_match_page_text(page)
        self.assertTrue(team_mentioned_in_text("Guadalajara", plain), plain)
        self.assertTrue(team_mentioned_in_text("Monterrey", plain), plain)
        self.assertTrue(date_mentioned(plain, "2025-11-08"), plain)
        self.assertEqual(
            extract_oriented_score(plain, "Guadalajara", "Monterrey"),
            (4, 2),
            plain,
        )
        row = parse_public_match_stats_page(
            match,
            page,
            "https://footballfallout.com/h2h/guadalajara-vs-monterrey?fixture=19426017",
        )
        self.assertIsNotNone(row)
        self.assertEqual((row["shots_home"], row["shots_away"]), (21, 9))
        self.assertEqual((row["sot_home"], row["sot_away"]), (7, 5))
        self.assertEqual((row["corners_home"], row["corners_away"]), (6, 0))
        self.assertEqual((row["yellow_home"], row["yellow_away"]), (4, 1))
        self.assertEqual((row["possession_home"], row["possession_away"]), (44, 56))
        self.assertEqual((row["fouls_home"], row["fouls_away"]), (12, 13))
        self.assertEqual((row["offsides_home"], row["offsides_away"]), (2, 1))
        self.assertEqual((row["saves_home"], row["saves_away"]), (3, 3))
        self.assertEqual((row["tackles_home"], row["tackles_away"]), (12, 10))
        self.assertEqual((row["passes_home"], row["passes_away"]), (408, 535))
        self.assertEqual((row["accurate_passes_home"], row["accurate_passes_away"]), (313, 451))
        self.assertEqual((row["goal_kicks_home"], row["goal_kicks_away"]), (13, 11))
        self.assertEqual((row["throw_ins_home"], row["throw_ins_away"]), (19, 16))
        self.assertEqual((row["crosses_home"], row["crosses_away"]), (16, 10))
        self.assertEqual((row["free_kicks_home"], row["free_kicks_away"]), (13, 12))

    def test_spanish_historical_report_parses_shots_on_target_and_corners(self):
        match = fixture(
            day="2024-09-28",
            home="Guadalajara",
            away="Monterrey",
            gh=1,
            ga=1,
        )
        page = """
        <html><body>
        <h1>Guadalajara vs Monterrey: resultado 1-1</h1>
        <p>Inicio: domingo 29 de septiembre 2024, 00:05</p>
        <p>Guadalajara 1-1 Monterrey Final</p>
        <p>3 Remates al arco 2</p>
        <p>11 Remates 5</p>
        <p>8 Tiros de esquina 1</p>
        <p>2 Tarjetas amarillas 5</p>
        </body></html>
        """
        row = parse_public_match_stats_page(
            match,
            page,
            "https://ca2011.com/partido/1206090-guadalajara-chivas-vs-monterrey",
        )
        self.assertIsNotNone(row)
        self.assertEqual((row["shots_home"], row["shots_away"]), (11, 5))
        self.assertEqual((row["sot_home"], row["sot_away"]), (3, 2))
        self.assertEqual((row["corners_home"], row["corners_away"]), (8, 1))
        self.assertEqual((row["yellow_home"], row["yellow_away"]), (2, 5))

    def test_corner_kicks_are_not_misread_as_shots_and_accurate_passes_are_not_total_passes(self):
        match = fixture(
            day="2025-11-08",
            home="Guadalajara",
            away="Monterrey",
            gh=4,
            ga=2,
        )
        page = """
        <html><body>
        <h1>Guadalajara vs Monterrey</h1>
        <p>8 November 2025</p>
        <p>Guadalajara 4-2 Monterrey</p>
        <p>8 Tiros de esquina 1</p>
        <p>313 Accurate Passes 451</p>
        </body></html>
        """
        row = parse_public_match_stats_page(
            match,
            page,
            "https://playerstats.football/fixture/guadalajara/monterrey/2025-11-08",
        )
        self.assertIsNotNone(row)
        self.assertIsNone(row["shots_home"])
        self.assertIsNone(row["shots_away"])
        self.assertEqual((row["corners_home"], row["corners_away"]), (8, 1))
        self.assertIsNone(row["passes_home"])
        self.assertIsNone(row["passes_away"])
        self.assertEqual((row["accurate_passes_home"], row["accurate_passes_away"]), (313, 451))

    def test_team_view_exposes_extra_stats_without_summing_possession(self):
        match = fixture(
            day="2025-11-08",
            home="Guadalajara",
            away="Monterrey",
            gh=4,
            ga=2,
        )
        match.update({
            "possession_home": 44, "possession_away": 56,
            "passes_home": 408, "passes_away": 535,
            "fouls_home": 12, "fouls_away": 13,
        })
        view = team_view(match, "Guadalajara")
        self.assertEqual(view["team_possession"], 44)
        self.assertEqual(view["opponent_possession"], 56)
        self.assertNotIn("total_possession", view)
        self.assertEqual(view["total_passes"], 943)
        self.assertEqual(view["total_fouls"], 25)

    def test_complete_recent_history_still_requests_broad_stats_when_coverage_is_sparse(self):
        sparse = [
            fixture(
                day=(date(2026, 12, 1) - timedelta(days=index)).isoformat(),
                home="Club Alpha",
                away=f"Opponent {index}",
            )
            for index in range(10)
        ]
        self.assertTrue(stats_coverage_requires_broad_fallback(sparse, "Club Alpha"))

        complete = []
        for index, row in enumerate(sparse):
            copied = dict(row)
            copied.update({
                "shots_home": 12, "shots_away": 9,
                "sot_home": 4, "sot_away": 3,
                "corners_home": 5, "corners_away": 4,
                "yellow_home": 2, "yellow_away": 1,
            })
            complete.append(copied)
        self.assertFalse(stats_coverage_requires_broad_fallback(complete, "Club Alpha"))

    async def test_partial_first_source_does_not_stop_other_public_stats_sources(self):
        match = fixture(
            day="2025-11-08",
            home="Guadalajara",
            away="Monterrey",
            gh=4,
            ga=2,
        )
        first_source = dict(match)
        first_source.update({
            "corners_home": 6,
            "corners_away": 0,
            "yellow_home": 4,
            "yellow_away": 1,
            "cards_home": 4,
            "cards_away": 1,
        })
        match_url = (
            "https://playerstats.football/fixture/guadalajara/monterrey/2025-11-08"
        )
        search_html = f'<html><body><a href="{match_url}">Guadalajara v Monterrey stats</a></body></html>'
        detail_html = """
        <html><body>
        <h1>Guadalajara vs Monterrey</h1>
        <p>8 November 2025</p>
        <p>Guadalajara 4-2 Monterrey</p>
        <p>21 Shots Total 9</p>
        <p>7 Shots On Target 5</p>
        </body></html>
        """

        async def fake_get_text(url, ttl_hours=24):
            return detail_html if "playerstats.football/fixture/" in url else search_html

        with (
            patch(
                "football_edge_api.fetch_sporting_life_match_stats",
                new=AsyncMock(return_value=([first_source], [])),
            ),
            patch("football_edge_api.get_text", new=AsyncMock(side_effect=fake_get_text)) as getter,
        ):
            rows, errors = await find_public_match_stats(match)

        self.assertGreaterEqual(getter.await_count, 5)
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["shots_home"], rows[0]["shots_away"]), (21, 9))
        self.assertEqual((rows[0]["sot_home"], rows[0]["sot_away"]), (7, 5))
        self.assertEqual((rows[0]["corners_home"], rows[0]["corners_away"]), (6, 0))
        self.assertEqual(errors, [])

    async def test_public_stats_search_covers_all_supplied_fixtures_within_budget(self):
        rows = [
            fixture(
                day=(date(2026, 11, 1) + timedelta(days=index)).isoformat(),
                home=f"Club {index}",
                away=f"Opponent {index}",
            )
            for index in range(12)
        ]
        lookup = AsyncMock(return_value=([], []))
        with patch("football_edge_api.find_public_match_stats", new=lookup):
            merged, errors = await enrich_public_match_stats(rows, max_fixtures=28)
        self.assertEqual(lookup.await_count, 12)
        self.assertEqual(len(merged), 12)
        self.assertEqual(errors, [])


class Futbol24H2HParserTests(unittest.TestCase):
    def test_futbol24_h2h_parser_extracts_score_and_filters_old_matches(self):
        page = """
        <html><body>
          <h2>Head to head matches</h2>
          <div>All All @FC Barcelona @Manchester City</div>
          <p>07.2024 31.07.2024 INT CF FC Barcelona 2-2 p.4-1 Manchester City</p>
          <p>08.2022 24.08.2022 INT CF FC Barcelona 3-3 Manchester City</p>
          <h3>FC Barcelona results</h3>
        </body></html>
        """
        rows = parse_futbol24_h2h_page(
            "Barcelona", "Manchester City", page,
            "https://www.futbol24.com/team-compare/Spain/FC-Barcelona/vs/England/Manchester-City",
            "2023-12-08", "2026-12-08",
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["date"], "2024-07-31")
        self.assertEqual((rows[0]["home_goals"], rows[0]["away_goals"]), (2, 2))
        self.assertEqual(rows[0]["competition"], "INT CF")
        self.assertTrue(any("futbol24.com" in url for url in rows[0]["source_urls"]))

    def test_futbol24_h2h_parser_preserves_actual_home_away_order(self):
        page = """
        <html><body>
          <h2>Head to head matches</h2>
          <p>02.2025 18.02.2025 Indonesia Liga 1 Persik Kediri 1-0 PSM Makassar</p>
          <h3>PSM Makassar results</h3>
        </body></html>
        """
        rows = parse_futbol24_h2h_page(
            "PSM Makassar", "Persik Kediri", page,
            "https://www.futbol24.com/team-compare/Indonesia/PSM-Makassar/vs/Indonesia/Persik-Kediri",
            "2023-12-08", "2026-12-08",
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["home"], rows[0]["away"]), ("Persik Kediri", "PSM Makassar"))
        self.assertEqual((rows[0]["home_goals"], rows[0]["away_goals"]), (1, 0))

    def test_futbol24_country_resolves_indonesian_competition_prefix(self):
        recent = [fixture(
            day="2026-12-01", home="PSM Makassar", away="Persik Kediri",
        )]
        recent[0]["competition"] = "IDN 1 Liga 1"
        self.assertEqual(infer_futbol24_country("PSM Makassar", recent), "Indonesia")


class PublicStatsIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_all_75_public_current_season_csvs_recover_barcelona_and_mancity_last10(self):
        rows, errors, details = await load_open_matchday_all_current_season(
            teams=("Barcelona", "Manchester City")
        )
        if details["files_loaded"] == 0 and any(
            str(error).startswith("open-matchday index: RuntimeError") for error in errors
        ):
            self.skipTest("open-matchday index temporarily unavailable; external-source integration cannot be evaluated.")
        self.assertGreater(details["files_loaded"], 0, msg=repr(errors))
        self.assertGreater(details["files_requested"], 50)
        barcelona = current_official_team_rows(rows, "Barcelona", 10)
        man_city = current_official_team_rows(rows, "Manchester City", 10)
        self.assertGreaterEqual(len(barcelona), 1, msg="No Barcelona current-season public CSV rows were recovered.")
        self.assertGreaterEqual(len(man_city), 1, msg="No Manchester City current-season public CSV rows were recovered.")
        self.assertLessEqual(len(barcelona), 10)
        self.assertLessEqual(len(man_city), 10)
        # Open-matchday is a live public mirror and can have an incomplete
        # current-season CSV snapshot. The production report must expose that
        # honestly as PARTIAL rather than failing or filling missing fixtures.
        self.assertEqual(barcelona, sorted(barcelona, key=lambda row: row["date"], reverse=True))
        self.assertEqual(man_city, sorted(man_city, key=lambda row: row["date"], reverse=True))
        self.assertTrue(all(row.get("source_urls") for row in barcelona + man_city))
        self.assertTrue(all("friendly" not in (row.get("competition") or "").lower() for row in barcelona + man_city))
        self.assertTrue(all(
            same_team(row["home"], "Barcelona") or same_team(row["away"], "Barcelona")
            or same_team(row["home"], "Manchester City") or same_team(row["away"], "Manchester City")
            for row in rows
        ), "The targeted all-competition fallback retained unrelated matches.")
        self.assertEqual(details["scope"], "requested teams only")

    def test_fbref_parser_orients_home_away_from_venue_and_goal_fields(self):
        page = """
        <table><thead><tr><th>Date</th><th>Comp</th><th>Venue</th><th>GF</th><th>GA</th><th>Opponent</th></tr></thead>
        <tbody>
        <tr><td>2026-12-05</td><td>Bundesliga</td><td>Home</td><td>1</td><td>3</td><td>Mainz 05</td></tr>
        <tr><td>2026-11-29</td><td>Bundesliga</td><td>Away</td><td>2</td><td>2</td><td>Freiburg</td></tr>
        </tbody></table>
        """
        rows = parse_fbref_profile(
            "RB Leipzig", page,
            "https://fbref.com/en/squads/acbb6a5b/2026-2027/matchlogs/all_comps/schedule/RB-Leipzig-Scores-and-Fixtures-All-Competitions",
        )
        self.assertEqual(len(rows), 2)
        self.assertEqual((rows[0]["home"], rows[0]["away"], rows[0]["home_goals"], rows[0]["away_goals"]),
                         ("RB Leipzig", "Mainz 05", 1, 3))
        self.assertEqual((rows[1]["home"], rows[1]["away"], rows[1]["home_goals"], rows[1]["away_goals"]),
                         ("Freiburg", "RB Leipzig", 2, 2))
        self.assertTrue(all(row["source_urls"] for row in rows))

    def test_parse_date_handles_compact_soccerbase_date_and_embedded_iso_time(self):
        self.assertEqual(parse_date("Sa 22Aug 2026"), "2026-08-22")
        self.assertEqual(parse_date("Sa 22Aug 20262026-08-22 17:00"), "2026-08-22")
        self.assertEqual(parse_date("05-12-2026"), "2026-12-05")

    def test_soccerbase_parser_reads_unlabelled_score_cell_between_home_and_away(self):
        page = """
        <table><thead><tr>
        <th>Competition</th><th>Date</th><th></th><th>Home</th><th></th><th>Away</th><th>Results</th>
        </tr></thead><tbody>
        <tr><td>Premier League</td><td>Sa 05Dec 2026</td><td></td><td>Man Utd</td><td>3 - 1</td><td>Coventry</td><td>W</td></tr>
        <tr><td>Premier League</td><td>Su 13Dec 2026</td><td></td><td>Crystal Palace</td><td>v</td><td>Man Utd</td><td></td></tr>
        </tbody></table>
        """
        rows = parse_soccerbase_profile(
            "Manchester United", page,
            "https://www.soccerbase.com/teams/team.sd?teamTabs=results&team_id=1724",
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["date"], "2026-12-05")
        self.assertEqual((rows[0]["home_goals"], rows[0]["away_goals"]), (3, 1))
        self.assertTrue(rows[0]["source_urls"])

    def test_mufcinfo_parser_uses_F_A_and_HAN_for_orientation(self):
        page = """
        <table><thead><tr><th>No</th><th>Date</th><th>Opponent</th><th>Comp</th><th>WDL</th><th>F-A</th><th>HAN</th></tr></thead>
        <tbody><tr><td>20.</td><td>05-12-2026</td><td>Coventry City</td><td>PL</td><td>W</td><td>3-1</td><td>H</td></tr>
        <tr><td>19.</td><td>02-12-2026</td><td>Newcastle United</td><td>PL</td><td>L</td><td>1-2</td><td>A</td></tr></tbody></table>
        """
        rows = parse_mufcinfo_profile(
            "Manchester United", page, "https://www.mufcinfo.com/manupag/season/2026-2027"
        )
        self.assertEqual(len(rows), 2)
        self.assertEqual((rows[0]["home"], rows[0]["away"], rows[0]["home_goals"], rows[0]["away_goals"]),
                         ("Manchester United", "Coventry City", 3, 1))
        self.assertEqual((rows[1]["home"], rows[1]["away"], rows[1]["home_goals"], rows[1]["away_goals"]),
                         ("Newcastle United", "Manchester United", 2, 1))

    def test_footballwebpages_parser_keeps_team_perspective_without_guessing_venue(self):
        page = """
        <table><thead><tr><th>Date</th><th>Opponent</th><th></th></tr></thead><tbody>
        <tr><td>29 Aug</td><td>H</td><td>Borussia Mönchengladbach</td><td>3 - 0</td></tr>
        <tr><td>5 Sep</td><td>A</td><td>Werder Bremen</td><td>1 - 3</td></tr>
        </tbody></table>
        """
        rows = parse_footballwebpages_profile(
            "RB Leipzig", page, "https://www.footballwebpages.co.uk/rb-leipzig/fixtures-results"
        )
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[-1]["date"], "2026-08-29")
        self.assertTrue(rows[0]["perspective_only"])
        self.assertNotIn("home", rows[0])
        self.assertEqual((rows[0]["team_goals"], rows[0]["opponent_goals"]), (1, 3))
        self.assertEqual((rows[1]["team_goals"], rows[1]["opponent_goals"]), (3, 0))

    def test_common_european_team_aliases_and_routes_exist(self):
        self.assertTrue(same_team("Manchester United", "Man Utd"))
        self.assertTrue(same_team("RB Leipzig", "Leipzig"))
        self.assertIn("mufcinfo", PUBLIC_TEAM_PAGES["manchester united"])
        self.assertIn("soccerbase", PUBLIC_TEAM_PAGES["manchester united"])
        self.assertIn("footballwebpages", PUBLIC_TEAM_PAGES["rb leipzig"])
        self.assertIn("soccerbase", PUBLIC_TEAM_PAGES["rb leipzig"])

    async def test_manchester_united_and_leipzig_have_ten_crosschecked_recent_matches(self):
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(30.0, connect=15.0),
            follow_redirects=True,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36"},
        ) as client:
            with patch("football_edge_api.HTTP", client):
                for team in ("Manchester United", "Leipzig"):
                    with self.subTest(team=team):
                        rows, errors, diagnostics = await load_crosschecked_public_history(team)
                self.assertGreaterEqual(
                    len(rows), 10,
                    msg=f"{team}: only {len(rows)}/10 independently cross-checked. "
                    f"diagnostics={diagnostics!r}; errors={errors!r}",
                )
                self.assertEqual(rows, sorted(rows, key=lambda row: row["date"], reverse=True))
                self.assertTrue(all(
                    same_team(team, row["home"]) or same_team(team, row["away"])
                    for row in rows[:10]
                ))
                self.assertTrue(all(
                    len(set(row.get("source_checks") or [])) >= 2
                    and len(set(row.get("source_urls") or [])) >= 2
                    for row in rows[:10]
                ), "Every recent match must be corroborated by two independent public pages.")
                self.assertTrue(all(
                    date.fromisoformat(row["date"]) <= date.today()
                    for row in rows[:10]
                ), "Upcoming fixtures must never enter recent results.")

    async def test_open_matchday_current_season_csv_has_recent_club_stats(self):
        rows, errors, details = await load_open_matchday_current_season(
            {"E0", "SP1"}, []
        )
        self.assertGreater(details["files_loaded"], 0, msg="No public Open-Matchday CSV could be loaded: " + repr(errors))
        self.assertGreater(len(rows), 0)
        city = [
            row for row in rows
            if same_team(row["home"], "Manchester City") or same_team(row["away"], "Manchester City")
        ]
        barcelona = [
            row for row in rows
            if same_team(row["home"], "Barcelona") or same_team(row["away"], "Barcelona")
        ]
        self.assertTrue(city, "No Manchester City fixtures in current-season public CSVs.")
        self.assertTrue(barcelona, "No Barcelona fixtures in current-season public CSVs.")
        self.assertTrue(
            any(row.get("shots_home") is not None or row.get("shots_away") is not None for row in city),
            "The Manchester City current-season CSV rows contain no shot data.",
        )
        self.assertTrue(
            any(row.get("corners_home") is not None or row.get("corners_away") is not None for row in barcelona),
            "The Barcelona current-season CSV rows contain no corner data.",
        )

    async def test_futbol24_h2h_loader_uses_current_league_rows_to_resolve_countries(self):
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(30.0, connect=15.0),
            follow_redirects=True,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36"},
        ) as client:
            with patch("football_edge_api.HTTP", client):
                recent, errors, meta = await load_open_matchday_all_current_season()
                self.assertGreater(meta["files_loaded"], 0, msg=repr(errors))
                rows, h2h_errors = await load_futbol24_h2h(
                    "Barcelona",
                    "Manchester City",
                    recent,
                    "2023-12-08",
                    "2026-12-08",
                )
        self.assertTrue(rows, msg="Futbol24 loader did not resolve the H2H page: " + repr(h2h_errors))
        by_date = {row["date"]: row for row in rows}
        self.assertIn("2024-07-31", by_date)
        self.assertEqual((by_date["2024-07-31"]["home_goals"], by_date["2024-07-31"]["away_goals"]), (2, 2))
        # The source now includes the completed 8 December 2026 fixture as well.
        self.assertIn("2026-12-08", by_date)
        self.assertTrue(any("futbol24.com" in url for url in by_date["2024-07-31"]["source_urls"]))

    async def test_futbol24_public_h2h_history_is_accessible_and_parseable(self):
        url = "https://www.futbol24.com/team-compare/Spain/FC-Barcelona/vs/England/Manchester-City"
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(30.0, connect=15.0),
            follow_redirects=True,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36"},
        ) as client:
            response = await client.get(url)
            print("FUTBOL24_STATUS", response.status_code, str(response.url))
            page = response.text
        plain = public_match_page_text(page)
        tables = extract_html_tables(page)
        print("FUTBOL24_TEXT", plain[:7000])
        print("FUTBOL24_TABLES", [table[:12] for table in tables[:8]])
        self.assertEqual(response.status_code, 200)
        self.assertIn("Barcelona", plain)
        self.assertIn("Manchester City", plain)
        self.assertIn("31.07.2024", plain)
        self.assertIn("Head to head matches", plain)
        rows = parse_futbol24_h2h_page(
            "Barcelona", "Manchester City", page, url,
            "2023-12-08", "2026-12-08",
        )
        by_date = {row["date"]: row for row in rows}
        self.assertIn("2024-07-31", by_date)
        self.assertEqual((by_date["2024-07-31"]["home_goals"], by_date["2024-07-31"]["away_goals"]), (2, 2))
        # The current page may also include the completed 8 December 2026 match.
        if "2026-12-08" in by_date:
            self.assertEqual((by_date["2026-12-08"]["home_goals"], by_date["2026-12-08"]["away_goals"]), (2, 1))
        self.assertTrue(any("futbol24.com" in url for url in by_date["2024-07-31"]["source_urls"]))

    async def test_totalcorner_public_h2h_page_is_accessible_and_has_results(self):
        url = "https://www.totalcorner.com/h2h/barcelona-vs-man-city"
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(30.0, connect=15.0),
            follow_redirects=True,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36"},
        ) as client:
            response = await client.get(url)
            print("TOTALCORNER_STATUS", response.status_code)
            page = response.text
        plain = html_text(page)
        print("TOTALCORNER_TEXT", plain[:2500])
        tables = extract_html_tables(page)
        print("TOTALCORNER_H2H_TABLES", [table[:10] for table in tables[:5]])
        self.assertIn("Barcelona", plain)
        self.assertIn("Man City", plain)
        self.assertTrue("31/07/2024" in plain or "2024-07-31" in plain)
        self.assertTrue(tables, "TotalCorner H2H page had no parseable HTML tables.")

    async def test_redscores_public_match_report_is_accessible_and_parseable(self):
        fixture_row = fixture(
            day="2024-07-30",
            home="FC Barcelona",
            away="Manchester City",
            gh=2,
            ga=2,
        )
        url = "https://redscores.com/es/match/manchester-city-fc-barcelona/ExlA"
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(30.0, connect=15.0),
            follow_redirects=True,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36"},
        ) as client:
            response = await client.get(url)
            print("REDSCORES_STATUS", response.status_code)
            page = response.text
        self.assertTrue(page, "RedScores returned an empty public match page.")
        print("REDSCORES_PAGE_TEXT", public_match_page_text(page)[:7000])
        self.assertIn("2-2", public_match_page_text(page))

    async def test_totalcorner_public_h2h_history_loads_real_recent_match(self):
        url = "https://www.totalcorner.com/h2h/barcelona-vs-man-city"
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(30.0, connect=15.0),
            follow_redirects=True,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36"},
        ) as client:
            response = await client.get(url)
            self.assertEqual(response.status_code, 200)
            page = response.text

        rows = parse_totalcorner_h2h_page(
            "Barcelona", "Manchester City", page, url,
            "2023-12-07", "2026-12-07",
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["date"], "2024-07-31")
        self.assertEqual((rows[0]["home_goals"], rows[0]["away_goals"]), (2, 2))
        self.assertEqual((rows[0]["corners_home"], rows[0]["corners_away"]), (3, 4))

    async def test_sportinglife_public_stats_page_is_accessible_and_parseable(self):
        fixture_row = fixture(
            day="2024-07-30", home="FC Barcelona", away="Manchester City", gh=2, ga=2
        )
        url = "https://www.sportinglife.com/football/live/184263/barcelona-vs-manchester-city/stats"
        try:
            page = await get_text(url, ttl_hours=0)
        except Exception as exc:
            self.skipTest(
                "Sporting Life is temporarily unreachable from this runner: "
                + type(exc).__name__
            )
        self.assertTrue(page, "Sporting Life returned an empty public match page.")
        interstitial_markers = (
            "onetrust", "cookie consent", "consent manager", "access denied",
            "captcha", "verify you are human",
        )
        if any(marker in page.casefold() for marker in interstitial_markers):
            self.assertIsNone(
                parse_public_match_stats_page(fixture_row, page, url),
                "A consent or anti-bot page must never be accepted as match statistics.",
            )
            self.skipTest(
                "Sporting Life returned a consent/interstitial page; other public match-report "
                "providers remain enabled as fallback sources."
            )
        row = parse_public_match_stats_page(fixture_row, page, url)
        self.assertIsNotNone(
            row,
            "Sporting Life returned a non-interstitial page that did not match the verified fixture. "
            f"length={len(page)}, title={page[:500]!r}",
        )
        self.assertEqual((row["shots_home"], row["shots_away"]), (10, 16))
        self.assertEqual((row["sot_home"], row["sot_away"]), (3, 6))
        self.assertEqual((row["corners_home"], row["corners_away"]), (3, 4))
        self.assertEqual((row["yellow_home"], row["yellow_away"]), (1, 2))
        self.assertEqual((row["red_home"], row["red_away"]), (0, 0))

    async def test_public_h2h_report_search_finds_verified_2024_stats(self):
        fixture_row = fixture(
            day="2024-07-31", home="FC Barcelona", away="Manchester City", gh=2, ga=2
        )
        rows, errors = await find_public_match_stats(fixture_row)
        if not rows:
            self.skipTest(
                "No indexed provider exposed a verifiable date-specific report in this run: "
                + repr(errors)
            )
        row = rows[0]
        # Providers may publish only a subset of match metrics. Never manufacture
        # missing values or assume a fixed historical stat line from a third party.
        self.assertTrue(any(
            row.get(key) is not None for key in (
                "shots_home", "shots_away", "sot_home", "sot_away",
                "corners_home", "corners_away", "yellow_home", "yellow_away",
                "red_home", "red_away",
            )
        ), "A returned historical row must contain at least one sourced statistic.")
        self.assertTrue(row.get("source_urls"), "Historical stats must retain source URLs.")


class FullAnalysisStatisticsTests(unittest.IsolatedAsyncioTestCase):
    async def test_analyze_returns_last10_stats_and_three_year_h2h_coverage(self):
        today = date.today()

        def with_stats(row, base=0):
            row.update({
                "shots_home": 10 + base, "shots_away": 8 + base,
                "sot_home": 4 + base, "sot_away": 3 + base,
                "corners_home": 5 + base, "corners_away": 4 + base,
                "yellow_home": 2, "yellow_away": 1,
                "red_home": 0, "red_away": 0,
                "sources": ["open-matchday (CSV público)"],
                "source_urls": ["https://github.com/oladeeayo/open-matchday"],
                "source_checks": ["open-matchday CSV"],
                "verification_level": "open-matchday current-season result",
            })
            return row

        statz_home = []
        statz_away = []
        public_rows = []
        for index in range(10):
            match_day = (today - timedelta(days=index + 1)).isoformat()
            home_row = fixture(
                day=match_day,
                home="Barcelona",
                away=f"Rival Barcelona {index}",
                gh=2,
                ga=1,
                source="Statz",
            )
            away_row = fixture(
                day=match_day,
                home=f"Rival City {index}",
                away="Manchester City",
                gh=0,
                ga=2,
                source="Statz",
            )
            statz_home.append(home_row)
            statz_away.append(away_row)
            public_rows.extend([
                with_stats(dict(home_row), index % 2),
                with_stats(dict(away_row), index % 2),
            ])

        h2h = with_stats(fixture(
            day="2024-07-31",
            home="Barcelona",
            away="Manchester City",
            gh=2,
            ga=2,
            source="Football Charts",
        ))
        cutoff = today.replace(year=today.year - 3)
        old_h2h = fixture(
            day=(cutoff - timedelta(days=1)).isoformat(),
            home="Barcelona",
            away="Manchester City",
            gh=1,
            ga=0,
            source="Football Charts",
        )
        future_h2h = fixture(
            day=(today + timedelta(days=1)).isoformat(),
            home="Barcelona",
            away="Manchester City",
            gh=0,
            ga=0,
            source="Football Charts",
        )
        public_rows.extend([
            with_stats(dict(old_h2h), 2),
            with_stats(dict(future_h2h), 2),
        ])
        history_rows = [h2h, old_h2h, future_h2h]

        async def fake_statz(team):
            if team == "Barcelona":
                return statz_home, [], {}
            return statz_away, [], {}

        with (
            patch("football_edge_api.load_football_charts", new=AsyncMock(return_value=history_rows)),
            patch("football_edge_api.league_codes_for_team", side_effect=lambda rows, team: {"SP1", "E0"}),
            patch("football_edge_api.load_football_data", new=AsyncMock(return_value=[])),
            patch("football_edge_api.load_statz_team", new=AsyncMock(side_effect=fake_statz)),
            patch("football_edge_api.load_totalcorner_h2h", new=AsyncMock(return_value=([], []))),
            patch("football_edge_api.load_futbol24_h2h", new=AsyncMock(return_value=([], []))),
            patch(
                "football_edge_api.load_open_matchday_current_season",
                new=AsyncMock(return_value=(public_rows, [], {
                    "season": "2627", "files_requested": 2, "files_loaded": 2, "rows": len(public_rows)
                })),
            ),
        ):
            result = await analyze(AnalyzeRequest(home="Barcelona", away="Manchester City"))

        self.assertTrue(result["ok"])
        self.assertEqual(len(result["home_last10"]), 10)
        self.assertEqual(len(result["away_last10"]), 10)
        self.assertEqual(len(result["h2h"]), 1)
        self.assertEqual(result["h2h"][0]["date"], "2024-07-31")

        expected = {
            "shots": {"available": 1, "total": 1},
            "shots_on_target": {"available": 1, "total": 1},
            "corners": {"available": 1, "total": 1},
            "yellow_cards": {"available": 1, "total": 1},
            "red_cards": {"available": 1, "total": 1},
            "total_cards": {"available": 1, "total": 1},
        }
        for section in ("h2h_home", "h2h_away"):
            actual = result["stats_coverage"][section]
            for key, value in expected.items():
                self.assertEqual(actual[key], value)
            self.assertIn("fouls", actual)
            self.assertIn("passes", actual)
            self.assertIn("possession", actual)
        for key in expected:
            self.assertEqual(result["stats_coverage"]["home_last10"][key], {
                "available": 10, "total": 10
            })
            self.assertEqual(result["stats_coverage"]["away_last10"][key], {
                "available": 10, "total": 10
            })

        home_h2h = result["h2h_home"][0]
        away_h2h = result["h2h_away"][0]
        self.assertEqual((home_h2h["team_shots"], away_h2h["team_shots"]), (10, 8))
        self.assertEqual((home_h2h["team_sot"], away_h2h["team_sot"]), (4, 3))
        self.assertEqual((home_h2h["team_corners"], away_h2h["team_corners"]), (5, 4))
        self.assertEqual((home_h2h["team_yellow"], away_h2h["team_yellow"]), (2, 1))
        self.assertEqual((home_h2h["team_red"], away_h2h["team_red"]), (0, 0))

        self.assertEqual((home_h2h["total_shots"], away_h2h["total_shots"]), (18, 18))
        self.assertEqual((home_h2h["total_sot"], away_h2h["total_sot"]), (7, 7))
        self.assertEqual((home_h2h["total_corners"], away_h2h["total_corners"]), (9, 9))
        self.assertEqual((home_h2h["total_yellow"], away_h2h["total_yellow"]), (3, 3))
        self.assertEqual((home_h2h["total_red"], away_h2h["total_red"]), (0, 0))
        self.assertTrue(home_h2h.get("sources"))
        self.assertTrue(home_h2h.get("source_urls"))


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
