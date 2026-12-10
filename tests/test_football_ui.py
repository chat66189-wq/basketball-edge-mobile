from pathlib import Path
import unittest


class FootballEdgeUiRegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (Path(__file__).resolve().parents[1] / "football-edge" / "index.html").read_text(
            encoding="utf-8"
        )

    def test_h2h_renderer_uses_a_non_shadowed_formatter(self):
        self.assertIn('const formatValue=v=>v===null||v===undefined?"Sin dato publicado":fmt(v);', self.html)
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
        self.assertIn("Selecciones del modelo y cuotas verificadas", self.html)
        self.assertIn("h2h_source_status", self.html)
        self.assertIn("Búsqueda web independiente", self.html)
        self.assertIn('pill("Statarea",status.statarea)', self.html)
        self.assertIn('pill("ScoutPicks",status.scoutpicks)', self.html)
        self.assertIn("Tarjetas totales", self.html)
        self.assertIn("El historial queda visible debajo", self.html)

    def test_recent_match_cards_show_team_and_opponent_stats_beyond_the_basic_six(self):
        for metric in (
            '["Faltas equipo","team_fouls"]',
            '["Faltas rival","opponent_fouls"]',
            '["Fuera de juego equipo","team_offsides"]',
            '["Atajadas equipo","team_saves"]',
            '["Entradas equipo","team_tackles"]',
            '["Posesión equipo","team_possession"]',
            '["Pases precisos equipo","team_accurate_passes"]',
            '["Saques de meta equipo","team_goal_kicks"]',
            '["Saques de banda equipo","team_throw_ins"]',
            '["Centros equipo","team_crosses"]',
            '["Tiros libres equipo","team_free_kicks"]',
        ):
            self.assertIn(metric, self.html)


    def test_every_available_stat_category_is_rendered_for_each_h2h_match(self):
        for label in (
            "Tiros", "Tiros a puerta", "Córners", "Amarillas", "Rojas",
            "Tarjetas totales", "Faltas", "Fuera de juego", "Atajadas",
            "Entradas", "Posesión", "Pases", "Pases precisos",
            "Saques de meta", "Saques de banda", "Centros", "Tiros libres",
        ):
            self.assertIn('["' + label + '"', self.html)


    def test_missing_and_conflicting_match_stats_are_explained(self):
        self.assertIn("Sin dato publicado:", self.html)
        self.assertIn("Conflicto entre fuentes:", self.html)
        self.assertIn("stat_conflicts", self.html)
        self.assertIn("matchAuditNote", self.html)


    def test_only_verified_odds_markets_are_rendered(self):
        self.assertIn("best_picks", self.html)
        self.assertIn("selection_label", self.html)
        self.assertIn("bookmaker_count", self.html)
        self.assertIn("cuotas capturadas:", self.html)
        self.assertIn("No hay cuotas actuales verificadas", self.html)
        self.assertNotIn("markets.map", self.html)
        self.assertIn("model_picks", self.html)
        self.assertIn("Candidatos estadísticos del modelo", self.html)
        self.assertIn("No es una probabilidad ni una cuota", self.html)
        self.assertIn("fit_index_percent", self.html)


if __name__ == "__main__":
    unittest.main()
