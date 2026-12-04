"""Transparent cross-sport market catalogue.

The catalogue separates markets actually priced by the current simulation/pick
pipeline from markets that exist at sportsbooks but need additional data or
settlement models. It is intentionally not a claim that every sportsbook lists
every market.
"""
from __future__ import annotations

_MARKETS = [
    # Basketball: active full-game model markets
    ("basketball", "Ganador del partido (moneyline)", "resultado", "moneyline", "modelled", True, "Box scores completos de ambos equipos", "Puede depender de si la casa incluye prórroga."),
    ("basketball", "Hándicap / spread de partido", "resultado", "spread", "modelled", True, "Simulación de marcador y línea exacta", "Las líneas alternativas requieren su propia cotización y regla de liquidación."),
    ("basketball", "Total de puntos del partido (over/under)", "totales", "total", "modelled", True, "Simulación de marcador y línea exacta", "Incluye líneas de medio punto y mercados con push según soporte de liquidación."),
    ("basketball", "Total de puntos del equipo local", "totales", "home_total", "modelled", True, "Simulación de puntos local y línea exacta", "Revisar prórroga y reglas de la casa."),
    ("basketball", "Total de puntos del equipo visitante", "totales", "away_total", "modelled", True, "Simulación de puntos visitante y línea exacta", "Revisar prórroga y reglas de la casa."),
    # Basketball: common but not yet independent calibrated market models
    ("basketball", "Ganador al descanso / primer tiempo", "periodos", "first_half_moneyline", "needs_period_model", False, "Marcadores/estadísticas por mitad", "No se infiere dividiendo el promedio de 48 minutos."),
    ("basketball", "Hándicap al descanso / primer tiempo", "periodos", "first_half_spread", "needs_period_model", False, "Marcadores por mitad", "Requiere distribución independiente del primer tiempo."),
    ("basketball", "Total de puntos al descanso / primer tiempo", "periodos", "first_half_total", "needs_period_model", False, "Marcadores por mitad", "No se fuerza a partir del total del partido."),
    ("basketball", "Ganador, hándicap y total por cuarto", "periodos", "quarter_markets", "needs_period_model", False, "Puntos por cuarto, posesiones y rotaciones", "Cada cuarto necesita su propia distribución."),
    ("basketball", "Carrera a 10/15/20/25 puntos", "secuencia", "race_to_points", "needs_play_by_play", False, "Play-by-play o secuencias de anotación", "El box score final no revela el orden de los puntos."),
    ("basketball", "Primer equipo en anotar / primera canasta", "secuencia", "first_score", "needs_play_by_play", False, "Play-by-play", "No se deduce del marcador final."),
    ("basketball", "Margen exacto o bandas de victoria", "resultado", "winning_margin", "needs_score_distribution_extension", False, "Distribución completa del margen", "Se habilitará cuando exista liquidación por bandas y prueba específica."),
    ("basketball", "Total de puntos par/impar", "totales", "total_odd_even", "needs_market_pricing_extension", False, "Distribución simulada de puntos y liquidación", "No tiene una cotización normalizada en el escáner actual."),
    ("basketball", "Puntos de jugador", "jugadores", "player_points", "needs_player_model", False, "Minutos esperados, titularidad, uso y logs de jugador", "No se proyecta usando solo promedios de temporada."),
    ("basketball", "Rebotes de jugador", "jugadores", "player_rebounds", "needs_player_model", False, "Minutos, rebotes potenciales y rival", "Requiere distribución individual."),
    ("basketball", "Asistencias de jugador", "jugadores", "player_assists", "needs_player_model", False, "Minutos, uso, compañeros disponibles y creación", "Requiere distribución individual."),
    ("basketball", "Triples convertidos de jugador", "jugadores", "player_threes", "needs_player_model", False, "Intentos, tasa de triple, minutos y defensa rival", "Requiere intentos y proyección individual."),
    ("basketball", "Robos de jugador", "jugadores", "player_steals", "needs_player_model", False, "Minutos, oportunidades y perfil defensivo", "Muestra ruidosa; requiere modelo propio."),
    ("basketball", "Tapones de jugador", "jugadores", "player_blocks", "needs_player_model", False, "Minutos, oportunidades y perfil defensivo", "Muestra ruidosa; requiere modelo propio."),
    ("basketball", "Pérdidas de balón de jugador", "jugadores", "player_turnovers", "needs_player_model", False, "Minutos, uso y rol ofensivo", "Requiere distribución individual."),
    ("basketball", "Puntos + rebotes + asistencias (PRA)", "combinados", "player_pra", "needs_player_model", False, "Proyecciones conjuntas de puntos, rebotes y asistencias", "No sumar promedios sin modelar covarianza."),
    ("basketball", "Puntos + rebotes / puntos + asistencias / rebotes + asistencias", "combinados", "player_combo_props", "needs_player_model", False, "Distribución conjunta de estadísticas individuales", "Requiere covarianza y minutos."),
    ("basketball", "Doble-doble / triple-doble", "combinados", "double_triple_double", "needs_player_model", False, "Distribuciones conjuntas de estadísticas individuales", "No basta con evaluar cada promedio por separado."),
    ("basketball", "Duelos entre jugadores (player vs player)", "jugadores", "player_vs_player", "needs_player_model", False, "Minutos y distribuciones de ambos jugadores", "Depende de lesiones, titulares y rotaciones."),
    ("basketball", "Faltas personales de jugador/equipo", "estadísticas", "fouls", "needs_foul_data", False, "Faltas históricas, árbitros y minutos", "No se infiere desde puntos y posesiones."),
    # Football: live scanner and scoreline-derived categories
    ("football", "Resultado final 1X2", "resultado", "one_x_two", "modelled", True, "Resultados FT históricos de la competición", "Poisson de goles; exploratorio y sin calibración."),
    ("football", "Ambos equipos marcan (BTTS)", "goles", "btts", "modelled", True, "Resultados FT históricos", "Se calcula desde la matriz de marcadores."),
    ("football", "Total de goles del partido (over/under .5)", "goles", "total", "modelled", True, "Resultados FT y línea .5", "Las líneas enteras/asiáticas requieren modelar devolución."),
    ("football", "Doble oportunidad (1X / 12 / X2)", "resultado", "double_chance", "modelled", True, "Resultados FT históricos", "Se deriva de 1X2 sin necesitar un modelo adicional."),
    ("football", "Empate no válido (Draw No Bet)", "resultado", "draw_no_bet", "modelled_with_push", False, "Resultados FT y liquidación con devolución", "Se calcula probabilidad de ganar/devolución/perder; se excluye de X3 mientras haya riesgo de push."),
    ("football", "Total de goles del local / visitante", "goles", "team_total", "modelled", True, "Matriz FT y línea exacta de medio gol", "Se deriva de la matriz FT; solo se usa si OddsPapi publica las dos selecciones y hay consenso."),
    ("football", "Marcador correcto / resultado exacto", "resultado", "correct_score", "modelled", True, "Matriz FT y catálogo completo con marcadores exactos y tres resultados residuales", "Solo se activa con cobertura completa de resultados y cuotas de todas las selecciones."),
    ("football", "Portería a cero (clean sheet)", "goles", "clean_sheet", "modelled", True, "Matriz FT y mercado sí/no por equipo", "Se deriva de los goles permitidos; requiere cuotas completas para local o visitante."),
    ("football", "Ganar a cero (win to nil)", "goles", "win_to_nil", "modelled", True, "Matriz FT y mercado sí/no por equipo", "Se deriva de la matriz; requiere cuotas completas para el equipo correspondiente."),
    ("football", "Total de goles par/impar", "goles", "odd_even", "modelled", True, "Matriz FT y mercado par/impar completo", "Se deriva del total de goles; no debe confundirse con goles de un equipo."),
    ("football", "Hándicap europeo / 3 vías", "hándicap", "three_way_handicap", "modelled", True, "Matriz FT y hándicap entero con tres resultados", "Separa local/empate/visitante; solo admite líneas enteras identificadas exactamente."),
    ("football", "Hándicap asiático de goles", "hándicap", "asian_handicap", "modelled_with_push", False, "Matriz FT y líneas enteras o de medio gol", "Calcula ganar/devolver/perder; no entra en X3 cuando existe devolución. Líneas de cuarto permanecen bloqueadas."),
    ("football", "Total asiático de goles (líneas enteras y de medio gol)", "goles", "asian_total", "modelled_with_push", False, "Matriz FT y líneas enteras o de medio gol", "Calcula ganar/devolver/perder; no entra en X3 cuando existe devolución. Líneas de cuarto permanecen bloqueadas."),
    ("football", "Descanso / primer tiempo 1X2, BTTS y goles", "periodos", "first_half", "modelled", True, "Al menos 40 partidos de liga y 8 registros HT por equipo", "Modelo independiente con marcadores HT reales; si falta cobertura, se abstiene. No divide artificialmente los goles FT."),
    ("football", "Segundo tiempo 1X2, BTTS y goles", "periodos", "second_half", "modelled", True, "Al menos 40 partidos de liga y 8 marcadores HT+FT válidos por equipo", "Calcula goles del segundo tiempo como FT−HT; solo usa partidos con ambos marcadores válidos."),
    ("football", "Descanso/final (HT/FT)", "periodos", "half_time_full_time", "needs_half_time_data", False, "Marcadores HT y FT", "No se aproxima a partir del resultado final."),
    ("football", "Primer/último equipo en marcar / próximo gol", "secuencia", "goal_sequence", "needs_event_data", False, "Minuto y secuencia de goles", "Los resultados FT no contienen la secuencia de eventos."),
    ("football", "Minuto del primer/último gol y bandas de tiempo", "secuencia", "goal_timing", "needs_event_data", False, "Minutos de gol", "Solo se podrá usar cuando la cobertura esté comprobada."),
    ("football", "Total de córners del partido", "estadísticas", "corners", "modelled", True, "Al menos 40 partidos de liga y 8 observaciones con córners por equipo", "Modelo Poisson independiente de córners local/visitante; solo se habilita con datos no nulos y cuotas completas."),
    ("football", "Total de córners por equipo", "estadísticas", "team_corners", "modelled", True, "Al menos 40 partidos de liga y 8 observaciones de córners por equipo", "Modela córners del local y del visitante por separado; no confunde el total de equipo con el total del partido."),
    ("football", "Totales estadísticos por equipo (remates, tiros al arco, faltas y tarjetas)", "estadísticas", "team_stat_totals", "modelled", True, "Al menos 40 partidos de liga y 8 observaciones de la estadística por equipo", "Modela la estadística del local y visitante por separado; solo acepta el nombre exacto del mercado y datos históricos presentes para ambos."),
    ("football", "Total de tarjetas amarillas", "estadísticas", "yellow_cards", "modelled", True, "Al menos 40 partidos de liga y 8 observaciones con amarillas por equipo", "Solo mercados explícitos de amarillas; no se confunden con puntos de tarjeta ni con tarjetas rojas."),
    ("football", "Total de tarjetas rojas", "estadísticas", "red_cards", "modelled", True, "Al menos 40 partidos de liga y 8 observaciones con rojas por equipo", "Mercado poco frecuente: si el historial no contiene datos suficientes o eventos rojos, el modelo se abstiene."),
    ("football", "Total de faltas del partido", "estadísticas", "fouls", "modelled", True, "Al menos 40 partidos de liga y 8 observaciones con faltas por equipo", "Se modelan faltas totales cuando la fuente aporta los valores para ambos equipos; offsides siguen bloqueados."),
    ("football", "Offsides", "estadísticas", "offsides", "needs_match_stats", False, "Estadística de offsides por equipo", "La fuente actual no publica una columna de offsides consistente."),
    ("football", "Total de remates del partido", "estadísticas", "shots", "modelled", True, "Al menos 40 partidos de liga y 8 observaciones de remates por equipo", "Modelo de volumen de remates; no incluye remates bloqueados como categoría separada."),
    ("football", "Total de remates al arco del partido", "estadísticas", "shots_on_target", "modelled", True, "Al menos 40 partidos de liga y 8 observaciones de remates al arco por equipo", "Usa la columna de remates a puerta de la fuente; solo se acepta el mercado correspondiente exacto."),
    ("football", "Córners totales del primer tiempo", "estadísticas", "corners_first_half", "modelled", True, "Al menos 40 partidos con córners 1T y 8 observaciones por equipo", "Solo competencias con cobertura de córners por tiempo; no se extrapola desde córners FT."),
    ("football", "Córners totales del segundo tiempo", "estadísticas", "corners_second_half", "modelled", True, "Al menos 40 partidos con córners 2T y 8 observaciones por equipo", "Solo competencias con cobertura de córners por tiempo; no se extrapola desde córners FT."),
    ("football", "Penalti: sí/no; penalti convertido", "eventos", "penalties", "needs_event_data", False, "Eventos de penalti y reglas de liquidación", "No se deriva del resultado final."),
    ("football", "Expulsión / tarjeta roja", "eventos", "red_card", "needs_event_data", False, "Eventos disciplinarios", "No se deriva del resultado final."),
    ("football", "Goleador en cualquier momento / primero / último", "jugadores", "anytime_scorer", "needs_lineups_player_data", False, "Titularidad, minutos, xG individual y cuota", "No se calcula sin plantilla y minutos esperados."),
    ("football", "Asistencia de jugador", "jugadores", "player_assists", "needs_lineups_player_data", False, "Asistencias, rol, titularidad y minutos", "No se infiere de estadísticas de equipo."),
    ("football", "Remates / tiros al arco / tarjetas de jugador", "jugadores", "player_shots_cards", "needs_lineups_player_data", False, "Estadísticas por jugador y minutos", "No hay cobertura uniforme en la fuente pública."),
    ("football", "Duelos / pases / intercepciones / tackles de jugador", "jugadores", "player_performance", "needs_lineups_player_data", False, "Eventos individuales y minutos", "Requiere datos de evento de proveedor especializado."),
]

def get_market_catalog() -> dict:
    grouped = {"basketball": [], "football": []}
    for row in _MARKETS:
        sport, name, category, market_id, status, auto_pick, needed, note = row
        grouped[sport].append({
            "sport": sport,
            "name": name,
            "category": category,
            "market_id": market_id,
            "status": status,
            "automatic_pick_eligible": bool(auto_pick),
            "required_data": needed,
            "note": note,
        })
    return {
        "status": "MARKET_CAPABILITY_CATALOG",
        "catalog_is_exhaustive": False,
        "catalog_note": "Incluye las familias comunes de mercados. Cada casa, liga y evento puede ofrecer líneas distintas; no existe una lista universal y fija.",
        "sports": grouped,
        "status_legend": {
            "modelled": "El modelo actual calcula la probabilidad base; la elegibilidad final también depende de cuota, reglas y controles.",
            "modelled_with_push": "El modelo estima ganar/devolver/perder; no se incluye en combinadas mientras haya devolución posible.",
            "scoreline_derived": "La probabilidad puede derivarse de la matriz de goles, pero todavía no está conectada al escáner automático de cuotas.",
            "needs_push_settlement": "Falta implementar y probar la liquidación push/asiática.",
            "needs_period_model": "Falta una distribución independiente por período.",
            "needs_player_model": "Falta un modelo individual y datos de minutos/rotación.",
            "needs_match_stats": "Faltan estadísticas de partido verificables.",
            "needs_event_data": "Faltan datos de secuencia/minuto de eventos.",
            "needs_half_time_data": "Faltan datos de primer y segundo tiempo.",
            "needs_lineups_player_data": "Faltan alineaciones y estadísticas individuales.",
        },
    }
