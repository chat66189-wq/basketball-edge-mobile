"""Football X3 recommendation service.

The probabilities are exploratory Poisson model outputs. Eligibility additionally
requires exact full-time market mapping, independent bookmaker consensus, fresh
captured prices, positive model-vs-market edge and positive expected value.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from statistics import median
from typing import Any, Mapping, Sequence

from football_engine import (
    MIN_LEAGUE_HISTORY,
    MIN_TEAM_HISTORY,
    de_vig_probabilities,
    fit_goal_model,
    fit_count_model,
    market_probability,
    market_settlement_probabilities,
    median_absolute_deviation,
)
from parlay_optimizer import best_automatic_parlay


SUPPORTED_MARKETS = {
    "one_x_two", "double_chance", "btts", "total",
    "team_total_home", "team_total_away", "clean_sheet_home", "clean_sheet_away",
    "win_to_nil_home", "win_to_nil_away", "odd_even", "correct_score",
    "three_way_handicap", "draw_no_bet", "asian_total", "asian_handicap",
}
MAX_MARKET_DISPERSION_PP = 4.0
MAX_QUOTE_AGE_SECONDS = 15 * 60
PROBABILITY_HAIRCUT = 0.03
MIN_LEG_PROBABILITY = 0.65
MAX_FIXTURES_TO_ANALYSE = 120


def _time(value: Any) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("fixture_start_time_missing")
    parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("fixture_start_time_requires_timezone")
    return parsed.astimezone(timezone.utc)


def _finite_price(value: Any) -> float | None:
    try:
        price = float(value)
    except (TypeError, ValueError):
        return None
    return price if math.isfinite(price) and 1.0001 < price < 1000 else None


def _brand_key(value: str) -> str:
    # Mirror the provider's alias handling for the bet365 family.
    key = "".join(ch for ch in str(value).casefold() if ch.isalnum())
    return "bet365" if key.startswith("bet365") else key


def _market_sides(family: str, market: Mapping[str, Any] | None = None) -> tuple[str, ...]:
    if family == "correct_score":
        return tuple(str(x) for x in ((market or {}).get("outcome_keys") or []))
    return {
        "one_x_two": ("home", "draw", "away"),
        "double_chance": ("1x", "12", "x2"),
        "btts": ("yes", "no"),
        "total": ("over", "under"),
        "team_total_home": ("over", "under"),
        "team_total_away": ("over", "under"),
        "clean_sheet_home": ("yes", "no"),
        "clean_sheet_away": ("yes", "no"),
        "win_to_nil_home": ("yes", "no"),
        "win_to_nil_away": ("yes", "no"),
        "odd_even": ("odd", "even"),
        "draw_no_bet": ("home", "away"),
        "asian_total": ("over", "under"),
        "asian_handicap": ("home", "away"),
        "three_way_handicap": ("home", "draw", "away"),
        "stat_total": ("over", "under"),
    }[family]


def _selection_label(family: str, side: str, line: float | None, metric: str | None = None) -> tuple[str, str]:
    if family == "one_x_two":
        return "Resultado final 1X2", {"home": "Local", "draw": "Empate", "away": "Visitante"}[side]
    if family == "double_chance":
        return "Doble oportunidad", {"1x": "1X (local o empate)", "12": "12 (gana cualquiera)", "x2": "X2 (empate o visitante)"}[side]
    if family == "btts":
        return "Ambos equipos marcan", {"yes": "Sí", "no": "No"}[side]
    if family == "total":
        return "Total de goles", ("Más de " if side == "over" else "Menos de ") + f"{line:g}"
    if family in {"team_total_home", "team_total_away"}:
        team = "local" if family.endswith("_home") else "visitante"
        return f"Total de goles del {team}", ("Más de " if side == "over" else "Menos de ") + f"{line:g}"
    if family in {"clean_sheet_home", "clean_sheet_away"}:
        team = "local" if family.endswith("_home") else "visitante"
        return f"Portería a cero del {team}", "Sí" if side == "yes" else "No"
    if family in {"win_to_nil_home", "win_to_nil_away"}:
        team = "local" if family.endswith("_home") else "visitante"
        return f"El {team} gana sin recibir goles", "Sí" if side == "yes" else "No"
    if family == "odd_even":
        return "Total de goles par/impar", "Impar" if side == "odd" else "Par"
    if family == "correct_score":
        import re
        found = re.fullmatch(r"score_(\d+)_(\d+)", side)
        if found:
            return "Marcador correcto", f"{found.group(1)}-{found.group(2)}"
        return "Marcador correcto", {
            "other_home_win": "Otro resultado a favor del local",
            "other_draw": "Otro empate",
            "other_away_win": "Otro resultado a favor del visitante",
        }[side]
    if family == "three_way_handicap":
        return f"Hándicap europeo ({line:+g})", {"home": "Local", "draw": "Empate", "away": "Visitante"}[side]
    if family == "draw_no_bet":
        return "Empate no válido", {"home": "Local", "away": "Visitante"}[side]
    if family == "asian_total":
        return "Total asiático de goles", ("Más de " if side == "over" else "Menos de ") + f"{line:g}"
    if family == "asian_handicap":
        return f"Hándicap asiático ({line:+g})", {"home": "Local", "away": "Visitante"}[side]
    if family == "stat_total":
        names = {
            "corners": "córners",
            "corners_first_half": "córners del primer tiempo",
            "corners_second_half": "córners del segundo tiempo",
            "shots": "remates",
            "shots_home": "remates del local",
            "shots_away": "remates del visitante",
            "shots_on_target": "remates al arco",
            "shots_on_target_home": "remates al arco del local",
            "shots_on_target_away": "remates al arco del visitante",
            "fouls": "faltas",
            "fouls_home": "faltas del local",
            "fouls_away": "faltas del visitante",
            "yellow_cards": "tarjetas amarillas",
            "yellow_cards_home": "amarillas del local",
            "yellow_cards_away": "amarillas del visitante",
            "red_cards": "tarjetas rojas",
            "red_cards_home": "rojas del local",
            "red_cards_away": "rojas del visitante",
        }
        if metric not in names:
            raise ValueError("unsupported_stat_metric")
        return f"Total de {names[metric]}", ("Más de " if side == "over" else "Menos de ") + f"{line:g}"
    raise ValueError("unsupported_selection_label")

def _competition_labels(matches: Sequence[Mapping[str, Any]]) -> list[str]:
    return sorted({
        str(row.get("competition") or "").strip()
        for row in matches
        if isinstance(row, Mapping) and str(row.get("competition") or "").strip()
    })


def _analyse_fixture(fixture: dict, history: list[dict], now: datetime) -> tuple[list[dict], dict]:
    kickoff = _time(fixture.get("start_time"))
    competition = str(fixture.get("competition") or "").strip()
    home = str(fixture.get("home_team") or "").strip()
    away = str(fixture.get("away_team") or "").strip()
    event_id = str(fixture.get("event_id") or "").strip()
    if not all((competition, home, away, event_id)) or home.casefold() == away.casefold():
        raise ValueError("fixture_fields_missing_or_conflicting")
    goal_model: dict | None = None
    count_models: dict[str, dict] = {}
    stat_fields = {
        "corners": ("home_corners", "away_corners"),
        "corners_home": ("home_corners", "away_corners"),
        "corners_away": ("home_corners", "away_corners"),
        "corners_first_half": ("home_corners_1h", "away_corners_1h"),
        "corners_second_half": ("home_corners_2h", "away_corners_2h"),
        "shots": ("home_shots", "away_shots"),
        "shots_home": ("home_shots", "away_shots"),
        "shots_away": ("home_shots", "away_shots"),
        "shots_on_target": ("home_target", "away_target"),
        "shots_on_target_home": ("home_target", "away_target"),
        "shots_on_target_away": ("home_target", "away_target"),
        "fouls": ("home_fouls", "away_fouls"),
        "fouls_home": ("home_fouls", "away_fouls"),
        "fouls_away": ("home_fouls", "away_fouls"),
        "yellow_cards": ("home_yellow", "away_yellow"),
        "yellow_cards_home": ("home_yellow", "away_yellow"),
        "yellow_cards_away": ("home_yellow", "away_yellow"),
        "red_cards": ("home_red", "away_red"),
        "red_cards_home": ("home_red", "away_red"),
        "red_cards_away": ("home_red", "away_red"),
    }
    candidates: list[dict] = []
    diagnostics = {
        "groups_seen": 0,
        "groups_with_consensus": 0,
        "model_edge_not_positive": 0,
        "expected_value_not_positive": 0,
        "dispersion_over_4pp": 0,
        "unsupported_market": 0,
        "invalid_prices": 0,
        "markets_with_push": 0,
    }

    line_families = {
        "total", "team_total_home", "team_total_away", "asian_total",
        "asian_handicap", "three_way_handicap", "stat_total",
    }
    for market in fixture.get("markets") or []:
        if not isinstance(market, dict):
            continue
        family = str(market.get("market") or "")
        period = str(market.get("period") or "full_time")
        if period not in {"full_time", "first_half", "second_half"}:
            diagnostics["unsupported_market"] += 1
            continue
        if family not in SUPPORTED_MARKETS:
            diagnostics["unsupported_market"] += 1
            continue
        line = market.get("line")
        if family in line_families:
            try:
                line = float(line)
            except (TypeError, ValueError):
                diagnostics["unsupported_market"] += 1
                continue
            if family in {"total", "team_total_home", "team_total_away"}:
                valid = 0.5 <= line <= 8.5 and abs(line % 1.0 - 0.5) <= 1e-8
            elif family == "stat_total":
                metric = str(market.get("metric") or "")
                maximums = {
                    "corners": 40.5, "corners_home": 40.5, "corners_away": 40.5,
                    "corners_first_half": 25.5,
                    "corners_second_half": 25.5, "shots": 60.5,
                    "shots_home": 60.5, "shots_away": 60.5,
                    "shots_on_target": 30.5,
                    "shots_on_target_home": 30.5, "shots_on_target_away": 30.5,
                    "fouls": 60.5, "fouls_home": 60.5, "fouls_away": 60.5,
                    "yellow_cards": 20.5, "yellow_cards_home": 20.5,
                    "yellow_cards_away": 20.5,
                    "red_cards": 5.5, "red_cards_home": 5.5, "red_cards_away": 5.5,
                }
                valid = metric in maximums and 0.5 <= line <= maximums.get(metric, 0.0) and abs(line % 1.0 - 0.5) <= 1e-8
            elif family == "asian_total":
                valid = 0.5 <= line <= 8.5 and round(line % 1.0, 8) in {0.0, 0.5}
            elif family == "asian_handicap":
                valid = -4.0 <= line <= 4.0 and round(line % 1.0, 8) in {0.0, 0.5}
            else:
                valid = -3.0 <= line <= 3.0 and line.is_integer() and line != 0
            if not valid:
                diagnostics["unsupported_market"] += 1
                continue
        else:
            line = None
        if family == "correct_score":
            keys = set(market.get("outcome_keys") or [])
            if not {"other_home_win", "other_draw", "other_away_win"}.issubset(keys):
                diagnostics["unsupported_market"] += 1
                continue
        sides = _market_sides(family, market)
        if len(sides) < 2:
            diagnostics["unsupported_market"] += 1
            continue
        diagnostics["groups_seen"] += 1

        fair_by_book: dict[str, dict[str, float]] = {}
        raw_by_book: dict[str, dict[str, float]] = {}
        display_book_by_identity: dict[str, str] = {}
        for bookmaker, raw_prices in (market.get("bookmakers") or {}).items():
            if not isinstance(raw_prices, dict):
                continue
            prices = {side: _finite_price(raw_prices.get(side)) for side in sides}
            if any(value is None for value in prices.values()):
                diagnostics["invalid_prices"] += 1
                continue
            identity = _brand_key(str(bookmaker))
            if not identity:
                continue
            try:
                fair = de_vig_probabilities(
                    prices, max_overround=2.0 if family == "correct_score" else 1.35
                )  # type: ignore[arg-type]
            except ValueError:
                diagnostics["invalid_prices"] += 1
                continue
            if identity not in fair_by_book:
                fair_by_book[identity] = fair
                raw_by_book[identity] = prices  # type: ignore[assignment]
                display_book_by_identity[identity] = str(bookmaker)

        if len(fair_by_book) < 2:
            continue
        diagnostics["groups_with_consensus"] += 1
        consensus = {side: median([fair[side] for fair in fair_by_book.values()]) for side in sides}
        ranges_pp = {
            side: (max(fair[side] for fair in fair_by_book.values()) -
                   min(fair[side] for fair in fair_by_book.values())) * 100.0
            for side in sides
        }
        market_dispersion = max(ranges_pp.values())
        if market_dispersion > MAX_MARKET_DISPERSION_PP:
            diagnostics["dispersion_over_4pp"] += 1
            continue

        try:
            metric = str(market.get("metric") or "") if family == "stat_total" else None
            if family == "stat_total":
                if metric not in stat_fields:
                    raise ValueError("unsupported_stat_metric")
                count_key = f"{metric}:{period}"
                if count_key not in count_models:
                    home_field, away_field = stat_fields[metric]
                    count_models[count_key] = fit_count_model(
                        history,
                        competition=competition,
                        home_team=home,
                        away_team=away,
                        home_metric_field=home_field,
                        away_metric_field=away_field,
                        as_of=kickoff,
                        minimum_team_history=8,
                        minimum_league_history=40,
                    )
                model = count_models[count_key]
                model_family = (
                    "count_team_home" if metric and metric.endswith("_home")
                    else "count_team_away" if metric and metric.endswith("_away")
                    else "count_total"
                )
            elif period in {"first_half", "second_half"}:
                period_fields = {
                    "first_half": ("ht_home", "ht_away"),
                    "second_half": ("second_half_home_goals", "second_half_away_goals"),
                }
                count_key = f"goals:{period}"
                if count_key not in count_models:
                    home_field, away_field = period_fields[period]
                    count_models[count_key] = fit_count_model(
                        history,
                        competition=competition,
                        home_team=home,
                        away_team=away,
                        home_metric_field=home_field,
                        away_metric_field=away_field,
                        as_of=kickoff,
                        minimum_team_history=8,
                        minimum_league_history=40,
                    )
                model = count_models[count_key]
                model_family = f"{period}_{family}"
            else:
                if goal_model is None:
                    goal_model = fit_goal_model(
                        history,
                        competition=competition,
                        home_team=home,
                        away_team=away,
                        as_of=kickoff,
                        minimum_team_history=MIN_TEAM_HISTORY,
                        minimum_league_history=MIN_LEAGUE_HISTORY,
                    )
                model = goal_model
                model_family = family
            model_prices = {
                side: market_probability(model, model_family, side, line, market)
                for side in sides
            }
            settlements = {
                side: market_settlement_probabilities(model, model_family, side, line, market)
                for side in sides
            }
        except (ValueError, KeyError, TypeError):
            diagnostics["unsupported_market"] += 1
            continue

        for side in sides:
            raw_probability = float(model_prices[side])
            conservative_probability = max(0.001, min(0.999, raw_probability - PROBABILITY_HAIRCUT))
            market_probability_no_vig = float(consensus[side])
            edge = conservative_probability - market_probability_no_vig
            if edge <= 0.0:
                diagnostics["model_edge_not_positive"] += 1
                continue
            settlement = settlements[side]
            push_probability = max(0.0, min(1.0, float(settlement["push"])))
            if push_probability > 1e-8:
                diagnostics["markets_with_push"] += 1
            conditional_decisive_mass = max(
                0.0, 1.0 - push_probability
            )
            expected_win_mass = conservative_probability * conditional_decisive_mass
            for bookmaker, fair in fair_by_book.items():
                raw_price = raw_by_book[bookmaker].get(side)
                if raw_price is None:
                    continue
                expected_value = expected_win_mass * raw_price + push_probability - 1.0
                if expected_value <= 0.0:
                    diagnostics["expected_value_not_positive"] += 1
                    continue
                label, selection = _selection_label(family, side, line, metric)
                if period == "first_half":
                    label += " (1er tiempo)"
                elif period == "second_half":
                    label += " (2º tiempo)"
                captured = str(market.get("captured_at") or fixture.get("captured_at") or "")
                try:
                    captured_at = _time(captured)
                except ValueError:
                    diagnostics["invalid_prices"] += 1
                    continue
                quote_age = (now - captured_at).total_seconds()
                if quote_age < -300 or quote_age > MAX_QUOTE_AGE_SECONDS:
                    diagnostics["invalid_prices"] += 1
                    continue
                candidates.append({
                    "event_id": event_id,
                    "game": f"{home} vs {away}",
                    "competition": competition,
                    "season": str(fixture.get("season_id") or ""),
                    "start_time": fixture.get("start_time"),
                    "market": family,
                    "stat_metric": metric,
                    "period": period,
                    "market_label": label,
                    "side": side,
                    "line": line,
                    "selection": selection,
                    "bookmaker": display_book_by_identity.get(bookmaker, bookmaker),
                    "odds": raw_price,
                    "probability": conservative_probability,
                    "raw_model_probability": raw_probability,
                    "model_unconditional_win_probability": float(settlement["win"]),
                    "push_probability": push_probability,
                    "loss_probability": float(settlement["loss"]),
                    "market_probability": market_probability_no_vig,
                    "market_consensus_bookmakers": len(fair_by_book),
                    "market_probability_range_pp": ranges_pp[side],
                    "market_dispersion_max_pp": market_dispersion,
                    "edge_percentage_points": edge * 100.0,
                    "expected_value_per_unit": expected_value,
                    "quote_age_max_seconds": quote_age,
                    "passes_data_quality_filters": True,
                    "passes_strict_filters": True,
                    "selection_mode": "exploratory",
                    "validation_status": "EXPLORATORY_NOT_VALIDATED",
                    "probability_is_calibrated": False,
                    "home_history_games": model["home_history"],
                    "away_history_games": model["away_history"],
                    "historical_games_used": model["historical_matches"],
                    "lambda_home": model["lambda_home"],
                    "lambda_away": model["lambda_away"],
                    "expected_total_goals": model.get("expected_total_goals"),
                    "expected_total_stat": (
                        model["lambda_home"] if metric and metric.endswith("_home")
                        else model["lambda_away"] if metric and metric.endswith("_away")
                        else model["lambda_home"] + model["lambda_away"]
                    ) if family == "stat_total" else None,
                    "model_distribution": model.get("distribution", "independent_poisson_goals"),
                    "simulation_count": 0,
                    "odds_captured_at": captured,
                    "score": conservative_probability * 0.5 + edge * 0.3 + min(expected_value, 0.5) * 0.2,
                    "joint_probability_note": "Not applicable to an individual selection.",
                })
    return candidates, diagnostics

def recommend_football_parlay(
    *,
    matches: list[dict],
    window_start: datetime,
    window_end: datetime,
    target_odds: float,
    now: datetime | None = None,
) -> dict:
    if not matches:
        raise ValueError("football_history_required")
    if len(matches) > 15000:
        raise ValueError("too_many_football_history_rows")
    if window_end <= window_start or window_end - window_start > timedelta(days=7):
        raise ValueError("football_window_must_be_between_0_and_7_days")
    if not math.isfinite(target_odds) or not 1.01 <= target_odds <= 100.0:
        raise ValueError("target_odds_must_be_between_1_01_and_100")
    current = now
    competitions = _competition_labels(matches)
    if not competitions:
        raise ValueError("football_history_competition_missing")

    from football_odds_provider import _competition_match, _key, games as fetch_football_odds
    feed = fetch_football_odds(window_start, window_end, competitions)
    # Provider capture timestamps are created after the request batch, so only
    # measure quote age against a clock sampled after receiving the batch.
    if current is None:
        current = datetime.now(timezone.utc)
    fixtures = []
    for fixture in feed.get("games") or []:
        try:
            kickoff = _time(fixture.get("start_time"))
        except ValueError:
            continue
        if window_start <= kickoff <= window_end:
            fixtures.append(fixture)
    fixtures.sort(key=lambda row: str(row.get("start_time") or ""))
    fixtures = fixtures[:MAX_FIXTURES_TO_ANALYSE]

    all_candidates: list[dict] = []
    skipped: dict[str, int] = {}
    per_fixture_diagnostics: dict[str, int] = {}
    analysed = 0
    history_by_comp: dict[str, list[dict]] = {}
    original_competition_labels: dict[str, str] = {}
    for row in matches:
        label = str(row.get("competition") or "").strip()
        key = _key(label)
        if not key:
            continue
        history_by_comp.setdefault(key, []).append(row)
        original_competition_labels[key] = label

    for fixture in fixtures:
        fixture_competition = str(fixture.get("competition") or "").strip()
        matching_key = next((
            key for key in history_by_comp
            if _competition_match(fixture_competition, {key})
        ), None)
        history = history_by_comp.get(matching_key) if matching_key else None
        if not history:
            skipped["no_exact_history_for_competition"] = skipped.get("no_exact_history_for_competition", 0) + 1
            continue
        try:
            candidates, diagnostics = _analyse_fixture(fixture, history, current)
            analysed += 1
            all_candidates.extend(candidates)
            for key, value in diagnostics.items():
                per_fixture_diagnostics[key] = per_fixture_diagnostics.get(key, 0) + int(value)
        except ValueError as exc:
            key = str(exc).split(":")[0]
            skipped[key] = skipped.get(key, 0) + 1

    data_quality_candidates = [
        item for item in all_candidates
        if item.get("passes_data_quality_filters")
    ]
    candidates = [
        item for item in data_quality_candidates
        if float(item.get("probability") or 0.0) >= MIN_LEG_PROBABILITY
    ]
    excluded_below_probability_floor = len(data_quality_candidates) - len(candidates)
    by_event = {str(item.get("event_id")) for item in candidates if item.get("event_id")}
    top_picks = sorted(
        candidates,
        key=lambda item: (
            float(item.get("probability") or 0),
            float(item.get("edge_percentage_points") or 0),
            float(item.get("expected_value_per_unit") or 0),
        ),
        reverse=True,
    )[:12]
    best_parlay, search = best_automatic_parlay(candidates, target_odds, required_legs=3)
    warnings = [
        "Modelo propio de goles Poisson ataque/defensa y modelos independientes de conteos para estadísticas FT; usa ponderación temporal y regularización, no porcentajes predictivos de terceros.",
        "MODO EXPLORATORIO: no hay validación walk-forward por liga/mercado integrada todavía. Las probabilidades no están calibradas ni garantizan resultados.",
        "La probabilidad conjunta de la X3 se aproxima multiplicando las probabilidades marginales de tres partidos diferentes; no es un modelo de dependencia entre partidos.",
        "La cobertura histórica depende de los datasets públicos OpenFootball disponibles; las cuotas en vivo dependen del plan de OddsPapi y de los mercados publicados por sus casas.",
        "Cada pierna automática exige al menos 65% de probabilidad estimada conservadora; esto es un filtro, no una tasa de acierto validada ni una garantía.",
        "El escáner admite los mercados FT que OddsPapi identifica de forma completa: 1X2, doble oportunidad, BTTS, totales y totales por equipo, portería a cero, ganar sin recibir goles, par/impar, marcador correcto y hándicap europeo. También estima totales de córners, remates, tiros al arco, faltas y tarjetas cuando hay al menos 40 partidos con ese dato en la liga y 8 por equipo. DNB y líneas asiáticas con devolución quedan fuera de X3.",
    ]
    if feed.get("provider_warning"):
        warnings.append(str(feed["provider_warning"]))
    return {
        "status": "BEST_AVAILABLE_X3" if best_parlay else "NO_BEST_AVAILABLE_X3",
        "sport": "football",
        "provider": "OddsPapi",
        "model_validation_status": "EXPLORATORY_NOT_VALIDATED",
        "calibration_gate_ready": False,
        "matches_in_window": int(feed.get("count") or 0),
        "matches_matching_imported_competitions": int(feed.get("matching_fixture_count") or 0),
        "matches_with_odds_loaded": int(feed.get("matches_with_odds", len(fixtures)) or 0),
        "matches_analysed": analysed,
        "eligible_market_selections": len(candidates),
        "minimum_leg_probability": MIN_LEG_PROBABILITY,
        "excluded_below_probability_floor": excluded_below_probability_floor,
        "eligible_games_with_candidates": len(by_event),
        "minimum_history_games": MIN_TEAM_HISTORY,
        "minimum_league_history": MIN_LEAGUE_HISTORY,
        "bookmakers_requested": feed.get("bookmakers_requested") or [],
        "odds_requests_made": feed.get("odds_requests_made"),
        "quota_remaining_before_scan": feed.get("quota_remaining_before_scan"),
        "quota_remaining_after_scan": feed.get("quota_remaining_after_scan"),
        "tournaments_queried": feed.get("tournaments_queried") or [],
        "odds_catalogue_market_count": feed.get("market_catalogue_size", 0),
        "odds_catalogue_families": feed.get("supported_market_families") or [],
        "odds_catalogue_periods": feed.get("supported_market_periods") or [],
        "normalized_odds_market_count": feed.get("normalized_market_count", 0),
        "normalized_odds_market_families": feed.get("normalized_market_families") or [],
        "normalized_odds_market_periods": feed.get("normalized_market_periods") or [],
        "filter_diagnostics": per_fixture_diagnostics,
        "skipped": skipped,
        "top_picks": top_picks,
        "best_parlay": best_parlay,
        "parlay_search": search,
        "target_odds": target_odds,
        "target_odds_band": {"minimum": target_odds * 0.95, "maximum": target_odds * 1.05, "tolerance_percent": 5},
        "local_games_count": len(matches),
        "competitions_with_history": competitions,
        "warnings": warnings,
        "provider_warning": feed.get("provider_warning") or "",
        "odds_scan_method": "odds-by-tournaments",
        "captured_at": current.isoformat(),
    }
