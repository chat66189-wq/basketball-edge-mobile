from pathlib import Path
import unittest


class FootballEdgeUiRegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (Path(__file__).resolve().parents[1] / "football-edge" / "index.html").read_text(
            encoding="utf-8"
        )

    def test_h2h_renderer_uses_a_non_shadowed_formatter(self):
        self.assertIn('const formatValue=v=>v===null||v===undefined?"N/D":fmt(v);', self.html)
        self.assertIn(
            'values.map(stat=>stat[0]+": "+formatValue(stat[1])+"–"+formatValue(stat[2]))',
            self.html,
        )
        self.assertNotIn(
            'values.map(value=>value[0]+": "+value(value[1])',
            self.html,
        )

    def test_h2h_and_pick_detail_sections_are_present(self):
        self.assertIn('id="h2hTrends"', self.html)
        self.assertIn('id="h2hMatches"', self.html)
        self.assertIn('id="bestPicks"', self.html)
        self.assertIn("Ver comparación de ataque, defensa y H2H", self.html)
        self.assertIn("h2h_source_status", self.html)

    def test_pick_cards_display_counter_evidence(self):
        self.assertIn("counter_evidence", self.html)
        self.assertIn("evidence-block contra", self.html)
        self.assertIn("fit_index_percent", self.html)


if __name__ == "__main__":
    unittest.main()
