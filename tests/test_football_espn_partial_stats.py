import unittest

from football_edge_api import (
    _espn_statistics,
    enrich_matches_from_pool,
    make_match,
    parse_espn_summary_match_stats,
)


class ESPNFootballPartialStatsTests(unittest.TestCase):
    def setUp(self):
        self.fixture = make_match(
            date_value="2026-11-21", home="Home FC", away="Away FC",
            gh=2, ga=1, competition="Premier League", source="fixture",
        )

    def test_espn_aliases_cover_extended_match_statistics(self):
        stats = _espn_statistics({"statistics": [
            {"name": "totalShots", "displayValue": "14"},
            {"name": "shotsOnTarget", "displayValue": "6"},
            {"name": "wonCorners", "displayValue": "7"},
            {"name": "foulsCommitted", "displayValue": "9"},
            {"name": "offsides", "displayValue": "2"},
            {"name": "saves", "displayValue": "3"},
            {"name": "totalTackles", "displayValue": "18"},
            {"name": "possessionPct", "displayValue": "58%"},
            {"name": "totalPasses", "displayValue": "510"},
            {"name": "accuratePasses", "displayValue": "451"},
        ]})
        for key, value in {
            "shots": 14, "sot": 6, "corners": 7, "fouls": 9,
            "offsides": 2, "saves": 3, "tackles": 18, "possession": 58,
            "passes": 510, "accurate_passes": 451,
        }.items():
            self.assertEqual(stats[key], value)

    def test_partial_single_side_boxscore_is_kept_without_fabricating_away_stats(self):
        payload = {"team_stats": [{
            "team_name": "Home FC",
            "statistics": [
                {"name": "totalShots", "displayValue": "12"},
                {"name": "shotsOnTarget", "displayValue": "5"},
                {"name": "wonCorners", "displayValue": "4"},
                {"name": "yellowCards", "displayValue": "2"},
            ],
        }]}
        row = parse_espn_summary_match_stats(
            self.fixture, payload, "https://site.api.espn.com/summary?event=1"
        )
        self.assertIsNotNone(row)
        self.assertEqual(row["shots_home"], 12)
        self.assertIsNone(row["shots_away"])
        self.assertEqual(row["sot_home"], 5)
        self.assertIsNone(row["sot_away"])
        self.assertEqual(row["corners_home"], 4)
        self.assertIsNone(row["corners_away"])
        self.assertEqual(row["yellow_home"], 2)
        self.assertIsNone(row["yellow_away"])

    def test_partial_stats_merge_with_another_verified_source_field_by_field(self):
        target = dict(self.fixture)
        espn = parse_espn_summary_match_stats(
            self.fixture,
            {"team_stats": [{
                "team_name": "Home FC",
                "statistics": [{"name": "totalShots", "displayValue": "12"}],
            }]},
            "https://site.api.espn.com/summary?event=1",
        )
        other = make_match(
            date_value="2026-11-21", home="Home FC", away="Away FC",
            gh=2, ga=1, source="otra fuente pública",
            sot_h=5, sot_a=3, corners_h=4, corners_a=6,
        )
        merged = enrich_matches_from_pool([target], [espn, other])[0]
        self.assertEqual(merged["shots_home"], 12)
        self.assertIsNone(merged["shots_away"])
        self.assertEqual(merged["sot_home"], 5)
        self.assertEqual(merged["sot_away"], 3)
        self.assertEqual(merged["corners_home"], 4)
        self.assertEqual(merged["corners_away"], 6)


if __name__ == "__main__":
    unittest.main()
