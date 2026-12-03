import unittest
from unittest.mock import patch

import open_matchday_data as data


class OpenMatchdayDataTests(unittest.TestCase):
    def test_season_code_supports_european_and_calendar_season_input(self):
        self.assertEqual(data._season_code("2026-27"), "2627")
        self.assertEqual(data._season_code("2026"), "2627")
        with self.assertRaises(data.OpenMatchdayDataError):
            data._season_code("26-27")

    def test_catalog_lists_all_matching_competition_datasets_and_searches_country(self):
        rows = [
            {"type": "blob", "path": "data/ARG_1_liga-profesional/results_2627.csv", "size": 1200},
            {"type": "blob", "path": "data/ENG_1_premier-league/results_2627.csv", "size": 2200},
            {"type": "blob", "path": "data/ARG_1_liga-profesional/fixtures_2627.csv", "size": 800},
        ]
        labels = {
            "ARG_1_liga-profesional": {"name": "Liga Profesional", "country": "Argentina"},
            "ENG_1_premier-league": {"name": "Premier League", "country": "England"},
        }
        with patch.object(data, "_tree", return_value=rows), patch.object(data, "_league_index", return_value=labels):
            all_leagues = data.catalog("2026-27")
            argentina = data.catalog("2026-27", "argentina")
        self.assertEqual(all_leagues["count"], 2)
        self.assertEqual(argentina["count"], 1)
        self.assertEqual(argentina["leagues"][0]["name"], "Liga Profesional")
        self.assertTrue(argentina["leagues"][0]["code"].startswith("openmatchday:"))

    def test_csv_normalisation_imports_only_finished_scores_and_keeps_optional_stats(self):
        csv_text = (
            "gw,date,time,home,away,ft_home,ft_away,ft_result,ht_home,ht_away,home_corners,away_corners,source\n"
            "1,2026-02-01,21:00,Team A,Team B,2,1,H,1,0,6,4,espn\n"
            "1,2026-02-02,22:00,Team C,Team D,,,,,,,,espn\n"
            "1,bad-date,20:00,Team E,Team F,1,0,H,,,3,1,espn\n"
        )
        labels = {"ARG_1_liga-profesional": {"name": "Liga Profesional", "country": "Argentina"}}
        with patch.object(data, "_league_index", return_value=labels):
            games, skipped = data._normalise_csv_rows(csv_text, "ARG_1_liga-profesional", "2026-27", "2627")
        self.assertEqual(len(games), 1)
        self.assertEqual(skipped, 2)
        game = games[0]
        self.assertEqual(game["home_goals"], 2)
        self.assertEqual(game["away_goals"], 1)
        self.assertEqual(game["home_corners"], 6)
        self.assertEqual(game["ht_home"], 1)
        self.assertEqual(game["second_half_home_goals"], 1)
        self.assertEqual(game["second_half_away_goals"], 1)
        self.assertEqual(game["competition"], "Liga Profesional")
        self.assertEqual(game["date"], "2026-02-01T23:59:59+00:00")
        self.assertEqual(game["status"], "finished")
        self.assertEqual(game["provider"], "open-matchday")

    def test_import_rejects_unknown_competition_identifier(self):
        with self.assertRaises(data.OpenMatchdayDataError):
            data.import_competition("../bad")


if __name__ == "__main__":
    unittest.main()
