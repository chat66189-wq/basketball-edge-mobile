"""Walk-forward diagnostic for the football scoreline model.

This does not promote markets to calibrated/approved: historical rows imported
today do not provide point-in-time publication evidence.
"""
from __future__ import annotations

import math
from collections import Counter, defaultdict
from datetime import timedelta
from typing import Any, Mapping, Sequence

from football_engine import (
    MIN_LEAGUE_HISTORY,
    MIN_TEAM_HISTORY,
    _competition_key,
    _is_finished,
    _parse_time,
    _valid_score,
    fit_goal_model,
)


def _brier(probabilities: Sequence[float], actual: int) -> float:
    return sum((probability - (1.0 if index == actual else 0.0)) ** 2
               for index, probability in enumerate(probabilities))


def _summary(rows: list[dict]) -> dict:
    if not rows:
        return {
            "evaluated": 0,
            "accuracy": None,
            "brier_score": None,
            "baseline_brier_score": None,
            "log_loss": None,
            "beats_baseline": False,
        }
    return {
        "evaluated": len(rows),
        "accuracy": sum(int(row["hit"]) for row in rows) / len(rows),
        "brier_score": sum(row["brier"] for row in rows) / len(rows),
        "baseline_brier_score": sum(row["baseline_brier"] for row in rows) / len(rows),
        "log_loss": sum(row["log_loss"] for row in rows) / len(rows),
        "beats_baseline": (
            sum(row["brier"] for row in rows) / len(rows)
            < sum(row["baseline_brier"] for row in rows) / len(rows)
        ),
    }


def run_football_backtest(
    matches: list[dict],
    *,
    max_forecasts: int = 200,
    minimum_league_history: int = MIN_LEAGUE_HISTORY,
    minimum_team_history: int = MIN_TEAM_HISTORY,
) -> dict[str, Any]:
    if not isinstance(matches, list) or not matches:
        raise ValueError("football_history_required")
    if len(matches) > 15000:
        raise ValueError("too_many_football_history_rows")
    if not 20 <= int(max_forecasts) <= 400:
        raise ValueError("max_forecasts_must_be_between_20_and_400")

    candidates = []
    for row in matches:
        if not isinstance(row, Mapping) or not _is_finished(row) or _valid_score(row) is None:
            continue
        try:
            played = _parse_time(row.get("date") or row.get("event_time") or row.get("kickoff_at"))
        except ValueError:
            continue
        comp = str(row.get("competition") or "").strip()
        if not comp:
            continue
        candidates.append((played, dict(row)))
    candidates.sort(key=lambda pair: pair[0])
    candidates = candidates[-int(max_forecasts):]

    market_rows: dict[str, list[dict]] = {
        "one_x_two": [],
        "btts": [],
        "over_2_5": [],
    }
    skipped: Counter[str] = Counter()
    by_comp: dict[str, dict[str, list[dict]]] = defaultdict(
        lambda: {"one_x_two": [], "btts": [], "over_2_5": []}
    )

    for played, target in candidates:
        comp = str(target.get("competition") or "").strip()
        home = str(target.get("home_team") or "").strip()
        away = str(target.get("away_team") or "").strip()
        score = _valid_score(target)
        if not home or not away or score is None:
            skipped["invalid_target_match"] += 1
            continue
        # Only training data from the same competition and at least 24 hours
        # before this kickoff can reach the goal model.
        training = [
            dict(row)
            for row in matches
            if isinstance(row, Mapping)
            and _competition_key(row.get("competition")) == _competition_key(comp)
        ]
        try:
            model = fit_goal_model(
                training,
                competition=comp,
                home_team=home,
                away_team=away,
                as_of=played.isoformat(),
                minimum_team_history=minimum_team_history,
                minimum_league_history=minimum_league_history,
            )
        except ValueError as exc:
            skipped[str(exc).split(":")[0]] += 1
            continue

        home_goals, away_goals = score
        actual_result = 0 if home_goals > away_goals else 1 if home_goals == away_goals else 2
        result_probs = [
            float(model["probabilities"]["home"]),
            float(model["probabilities"]["draw"]),
            float(model["probabilities"]["away"]),
        ]
        # Simple point-in-time competition-rate baseline with Laplace smoothing.
        cutoff = played - timedelta(hours=24)
        prior_rows = []
        for row in training:
            if not _is_finished(row) or _valid_score(row) is None:
                continue
            try:
                stamp = _parse_time(row.get("date") or row.get("event_time") or row.get("kickoff_at"))
            except ValueError:
                continue
            if stamp < played - timedelta(days=900) or stamp >= cutoff:
                continue
            prior_rows.append(_valid_score(row))
        if not prior_rows:
            skipped["baseline_history_missing"] += 1
            continue
        counts = [1.0, 1.0, 1.0]
        for hg, ag in prior_rows:
            counts[0 if hg > ag else 1 if hg == ag else 2] += 1.0
        baseline_result = [value / sum(counts) for value in counts]
        one_x_two = {
            "hit": int(max(range(3), key=lambda index: result_probs[index]) == actual_result),
            "brier": _brier(result_probs, actual_result),
            "baseline_brier": _brier(baseline_result, actual_result),
            "log_loss": -math.log(max(1e-15, result_probs[actual_result])),
        }

        actual_btts = int(home_goals >= 1 and away_goals >= 1)
        btts_probability = float(model["probabilities"]["btts_yes"])
        btts_prediction = int(btts_probability >= 0.5)
        btts_baseline = (sum(int(hg >= 1 and ag >= 1) for hg, ag in prior_rows) + 1.0) / (len(prior_rows) + 2.0)
        btts = {
            "hit": int(btts_prediction == actual_btts),
            "brier": (btts_probability - actual_btts) ** 2,
            "baseline_brier": (btts_baseline - actual_btts) ** 2,
            "log_loss": -math.log(max(1e-15, btts_probability if actual_btts else 1.0 - btts_probability)),
        }

        actual_over = int(home_goals + away_goals > 2.5)
        over_probability = float(model["expected_total_goals"] and sum(
            probability
            for hg, score_row in enumerate(model["score_matrix"])
            for ag, probability in enumerate(score_row)
            if hg + ag > 2.5
        ))
        over_prediction = int(over_probability >= 0.5)
        baseline_over = (sum(int(hg + ag > 2.5) for hg, ag in prior_rows) + 1.0) / (len(prior_rows) + 2.0)
        over_2_5 = {
            "hit": int(over_prediction == actual_over),
            "brier": (over_probability - actual_over) ** 2,
            "baseline_brier": (baseline_over - actual_over) ** 2,
            "log_loss": -math.log(max(1e-15, over_probability if actual_over else 1.0 - over_probability)),
        }

        for key, row in (
            ("one_x_two", one_x_two),
            ("btts", btts),
            ("over_2_5", over_2_5),
        ):
            market_rows[key].append(row)
            by_comp[comp][key].append(row)

    return {
        "status": "WALK_FORWARD_DIAGNOSTIC_ONLY",
        "model_validation_status": "EXPLORATORY_NOT_VALIDATED",
        "calibration_gate_ready": False,
        "markets": {key: _summary(rows) for key, rows in market_rows.items()},
        "by_competition": {
            comp: {key: _summary(rows) for key, rows in markets.items()}
            for comp, markets in sorted(by_comp.items())
        },
        "matches_considered": len(candidates),
        "skipped": dict(skipped),
        "settings": {
            "max_forecasts": int(max_forecasts),
            "minimum_league_history": int(minimum_league_history),
            "minimum_team_history": int(minimum_team_history),
            "minimum_result_availability_buffer_hours": 24,
            "lookback_days": 900,
        },
        "notes": [
            "Cada pronóstico se calcula con resultados de la misma competición, anteriores al partido objetivo y con un corte mínimo de 24 horas.",
            "El baseline es la frecuencia histórica de la propia competición con suavizado de Laplace.",
            "Este informe es diagnóstico y no aprueba mercados. Los resultados históricos retrocargados hoy no acreditan por sí solos la fecha exacta en que cada variable estuvo disponible.",
            "No hay backtest de cuotas históricas, CLV ni ROI porque el proveedor de cuotas entrega precios actuales, no un archivo histórico completo.",
        ],
    }
