"""Exploratory football goal model and full-time scoreline markets.

Uses only completed, same-competition matches strictly before kickoff. Forecast
probabilities are model outputs, not calibrated claims or guarantees.
"""
from __future__ import annotations

import math
import re
import unicodedata
from datetime import date, datetime, timedelta, timezone
from typing import Any, Mapping, Sequence


MIN_TEAM_HISTORY = 12
MIN_LEAGUE_HISTORY = 80
HALF_LIFE_DAYS = 180.0
PRIOR_MATCHES = 6.0
MAX_GOALS = 12


def _team_key(value: Any) -> str:
    raw = unicodedata.normalize("NFKD", str(value or "")).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", "", raw.casefold())


def _competition_key(value: Any) -> str:
    return _team_key(value)


def _parse_time(value: Any) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, date):
        parsed = datetime(value.year, value.month, value.day, tzinfo=timezone.utc)
    else:
        raw = str(value or "").strip()
        if not raw:
            raise ValueError("match_date_missing")
        try:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError as exc:
            try:
                parsed = datetime.strptime(raw[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
            except ValueError:
                raise ValueError("match_date_invalid") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _is_finished(row: Mapping[str, Any]) -> bool:
    status = str(row.get("status") or row.get("status_short") or "").strip().casefold()
    return status in {"finished", "final", "ft", "complete", "completed", "ended"}


def _valid_score(row: Mapping[str, Any]) -> tuple[int, int] | None:
    if isinstance(row.get("home_goals"), bool) or isinstance(row.get("away_goals"), bool):
        return None
    try:
        home_float = float(row.get("home_goals"))
        away_float = float(row.get("away_goals"))
    except (TypeError, ValueError):
        return None
    if (not math.isfinite(home_float) or not math.isfinite(away_float)
            or not home_float.is_integer() or not away_float.is_integer()):
        return None
    home, away = int(home_float), int(away_float)
    if not (0 <= home <= 30 and 0 <= away <= 30):
        return None
    return home, away


def _poisson_pmf(lam: float, max_goals: int) -> list[float]:
    if not math.isfinite(lam) or not 0.05 <= lam <= 6.0:
        raise ValueError("expected_goals_outside_supported_range")
    values = [math.exp(-lam)]
    for k in range(1, max_goals + 1):
        values.append(values[-1] * lam / k)
    total = sum(values)
    if total <= 0 or not math.isfinite(total):
        raise ValueError("invalid_poisson_distribution")
    return [x / total for x in values]


def _weighted_rate(rows: Sequence[tuple[dict, int, int, float]], selector) -> tuple[float, float]:
    numerator = denominator = 0.0
    for row, home_goals, away_goals, weight in rows:
        value = selector(row, home_goals, away_goals)
        if value is None:
            continue
        numerator += float(value) * weight
        denominator += weight
    return numerator, denominator


def fit_goal_model(
    matches: Sequence[Mapping[str, Any]],
    *,
    competition: str,
    home_team: str,
    away_team: str,
    as_of: str | datetime,
    minimum_team_history: int = MIN_TEAM_HISTORY,
    minimum_league_history: int = MIN_LEAGUE_HISTORY,
    lookback_days: int = 900,
) -> dict[str, Any]:
    """Fit a recency-weighted, regularized home/away attack-defence baseline."""
    cutoff = _parse_time(as_of)
    comp_key = _competition_key(competition)
    home_key, away_key = _team_key(home_team), _team_key(away_team)
    if not comp_key or not home_key or not away_key or home_key == away_key:
        raise ValueError("competition_and_two_distinct_teams_required")
    rows = []
    seen_events: dict[str, tuple] = {}
    lower = cutoff - timedelta(days=lookback_days)
    for raw in matches:
        if not isinstance(raw, Mapping):
            continue
        if _competition_key(raw.get("competition")) != comp_key:
            continue
        if not _is_finished(raw):
            continue
        score = _valid_score(raw)
        if score is None:
            continue
        h_name = str(raw.get("home_team") or "").strip()
        a_name = str(raw.get("away_team") or "").strip()
        if not h_name or not a_name or _team_key(h_name) == _team_key(a_name):
            continue
        try:
            played_at = _parse_time(raw.get("date") or raw.get("event_time") or raw.get("kickoff_at"))
        except ValueError:
            continue
        event_id = str(raw.get("event_id") or "").strip()
        fingerprint = (
            comp_key, played_at, _team_key(h_name), _team_key(a_name), score[0], score[1]
        )
        dedupe_key = event_id or "|".join(map(str, fingerprint))
        previous = seen_events.get(dedupe_key)
        if previous is not None:
            if previous != fingerprint:
                raise ValueError("conflicting_duplicate_football_event_id")
            continue
        seen_events[dedupe_key] = fingerprint
        # Strict cutoff: a match on the same timestamp/day is not presumed available.
        # Keep a full 24-hour result-availability buffer before the forecast.
        if played_at + timedelta(hours=24) >= cutoff or played_at < lower:
            continue
        age_days = max(0.0, (cutoff - played_at).total_seconds() / 86400.0)
        weight = math.exp(-math.log(2.0) * age_days / HALF_LIFE_DAYS)
        rows.append((dict(raw), score[0], score[1], weight, played_at))
    rows.sort(key=lambda item: item[4])
    if len(rows) < minimum_league_history:
        raise ValueError(f"insufficient_competition_history:{len(rows)}/{minimum_league_history}")
    home_history = [r for r in rows if _team_key(r[0].get("home_team")) == home_key or _team_key(r[0].get("away_team")) == home_key]
    away_history = [r for r in rows if _team_key(r[0].get("home_team")) == away_key or _team_key(r[0].get("away_team")) == away_key]
    if len(home_history) < minimum_team_history or len(away_history) < minimum_team_history:
        raise ValueError(
            f"insufficient_team_history:{len(home_history)}/{len(away_history)}/{minimum_team_history}"
        )

    total_weight = sum(r[3] for r in rows)
    league_home_mean = sum(r[1] * r[3] for r in rows) / total_weight
    league_away_mean = sum(r[2] * r[3] for r in rows) / total_weight
    if league_home_mean <= 0 or league_away_mean <= 0:
        raise ValueError("invalid_league_goal_baseline")

    def rates_for(team_key: str):
        home_for = home_against = home_w = 0.0
        away_for = away_against = away_w = 0.0
        for row, hg, ag, weight, _played in rows:
            hkey = _team_key(row.get("home_team"))
            akey = _team_key(row.get("away_team"))
            if hkey == team_key:
                home_for += hg * weight
                home_against += ag * weight
                home_w += weight
            if akey == team_key:
                away_for += ag * weight
                away_against += hg * weight
                away_w += weight
        # Shrink venue splits toward the league baseline to prevent small-sample spikes.
        prior = PRIOR_MATCHES
        h_attack = (home_for + prior * league_home_mean) / (home_w + prior) / league_home_mean
        h_defence = (home_against + prior * league_away_mean) / (home_w + prior) / league_away_mean
        a_attack = (away_for + prior * league_away_mean) / (away_w + prior) / league_away_mean
        a_defence = (away_against + prior * league_home_mean) / (away_w + prior) / league_home_mean
        return {
            "home_attack": h_attack,
            "home_defence": h_defence,
            "away_attack": a_attack,
            "away_defence": a_defence,
            "home_matches": sum(1 for r in home_history if _team_key(r[0].get("home_team")) == team_key),
            "away_matches": sum(1 for r in home_history if _team_key(r[0].get("away_team")) == team_key),
        }

    h = rates_for(home_key)
    a = rates_for(away_key)
    # Venue-specific attack meets opponent venue-specific defensive weakness.
    lambda_home = league_home_mean * h["home_attack"] * a["away_defence"]
    lambda_away = league_away_mean * a["away_attack"] * h["home_defence"]
    lambda_home = min(4.5, max(0.15, lambda_home))
    lambda_away = min(4.5, max(0.15, lambda_away))
    home_pmf = _poisson_pmf(lambda_home, MAX_GOALS)
    away_pmf = _poisson_pmf(lambda_away, MAX_GOALS)
    matrix = [[ph * pa for pa in away_pmf] for ph in home_pmf]
    prob_home = prob_draw = prob_away = 0.0
    btts_yes = 0.0
    for hg, line in enumerate(matrix):
        for ag, prob in enumerate(line):
            if hg > ag:
                prob_home += prob
            elif hg == ag:
                prob_draw += prob
            else:
                prob_away += prob
            if hg >= 1 and ag >= 1:
                btts_yes += prob
    return {
        "competition": competition,
        "home_team": home_team,
        "away_team": away_team,
        "as_of": cutoff.isoformat(),
        "historical_matches": len(rows),
        "home_history": len(home_history),
        "away_history": len(away_history),
        "league_home_goals_mean": league_home_mean,
        "league_away_goals_mean": league_away_mean,
        "lambda_home": lambda_home,
        "lambda_away": lambda_away,
        "expected_total_goals": lambda_home + lambda_away,
        "probabilities": {
            "home": prob_home, "draw": prob_draw, "away": prob_away,
            "btts_yes": btts_yes, "btts_no": 1.0 - btts_yes,
        },
        "score_matrix": matrix,
        "distribution": "independent_poisson_attack_defence_regularized",
        "model_validation_status": "EXPLORATORY_NOT_VALIDATED",
        "weighting": {"half_life_days": HALF_LIFE_DAYS, "prior_matches": PRIOR_MATCHES},
    }


def _matrix_rows(model: Mapping[str, Any]) -> list[list[float]]:
    matrix = model.get("score_matrix")
    if not isinstance(matrix, list) or not matrix:
        raise ValueError("score_matrix_required")
    rows: list[list[float]] = []
    for row in matrix:
        if not isinstance(row, list) or not row:
            raise ValueError("invalid_score_matrix")
        values = [float(value) for value in row]
        if any(not math.isfinite(value) or value < 0 for value in values):
            raise ValueError("invalid_score_matrix")
        rows.append(values)
    return rows



def _valid_count(row: Mapping[str, Any], key: str, maximum: int = 100) -> int | None:
    raw = row.get(key)
    if raw in (None, "") or isinstance(raw, bool):
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value) or not value.is_integer() or not 0 <= value <= maximum:
        return None
    return int(value)


def _count_pmf(lam: float, max_count: int = 80) -> list[float]:
    if not math.isfinite(lam) or not 0.01 <= lam <= 50.0:
        raise ValueError("expected_count_outside_supported_range")
    values = [math.exp(-lam)]
    for k in range(1, max_count + 1):
        values.append(values[-1] * lam / k)
    total = sum(values)
    if total <= 0 or not math.isfinite(total):
        raise ValueError("invalid_count_distribution")
    return [x / total for x in values]


def fit_count_model(
    matches: Sequence[Mapping[str, Any]],
    *,
    competition: str,
    home_team: str,
    away_team: str,
    home_metric_field: str,
    away_metric_field: str,
    as_of: str | datetime,
    minimum_team_history: int = 8,
    minimum_league_history: int = 40,
    lookback_days: int = 900,
) -> dict[str, Any]:
    """Fit a conservative, recency-weighted count model for a matched team statistic.

    The model is intentionally separate from the goal model. It only uses
    completed games with both teams' metric values present, then abstains when
    the league or either team lacks enough comparable observations.
    """
    cutoff = _parse_time(as_of)
    comp_key = _competition_key(competition)
    home_key, away_key = _team_key(home_team), _team_key(away_team)
    if (not comp_key or not home_key or not away_key or home_key == away_key
            or not home_metric_field or not away_metric_field):
        raise ValueError("competition_teams_and_stat_fields_required")
    lower = cutoff - timedelta(days=lookback_days)
    rows: list[tuple[dict, int, int, float, datetime]] = []
    seen: dict[str, tuple] = {}
    for raw in matches:
        if not isinstance(raw, Mapping):
            continue
        if _competition_key(raw.get("competition")) != comp_key or not _is_finished(raw):
            continue
        # Keep all data aligned to a completed FT result and its strict availability cutoff.
        if _valid_score(raw) is None:
            continue
        home_value = _valid_count(raw, home_metric_field)
        away_value = _valid_count(raw, away_metric_field)
        if home_value is None or away_value is None:
            continue
        h_name = str(raw.get("home_team") or "").strip()
        a_name = str(raw.get("away_team") or "").strip()
        if not h_name or not a_name or _team_key(h_name) == _team_key(a_name):
            continue
        try:
            played_at = _parse_time(raw.get("date") or raw.get("event_time") or raw.get("kickoff_at"))
        except ValueError:
            continue
        if played_at + timedelta(hours=24) >= cutoff or played_at < lower:
            continue
        event_id = str(raw.get("event_id") or "").strip()
        fingerprint = (
            comp_key, played_at, _team_key(h_name), _team_key(a_name),
            home_value, away_value,
        )
        dedupe_key = event_id or "|".join(map(str, fingerprint))
        prior = seen.get(dedupe_key)
        if prior is not None:
            if prior != fingerprint:
                raise ValueError("conflicting_duplicate_count_event_id")
            continue
        seen[dedupe_key] = fingerprint
        age_days = max(0.0, (cutoff - played_at).total_seconds() / 86400.0)
        weight = math.exp(-math.log(2.0) * age_days / HALF_LIFE_DAYS)
        rows.append((dict(raw), home_value, away_value, weight, played_at))
    rows.sort(key=lambda item: item[4])
    if len(rows) < minimum_league_history:
        raise ValueError(
            f"insufficient_stat_competition_history:{len(rows)}/{minimum_league_history}"
        )

    team_for: dict[str, float] = {}
    team_against: dict[str, float] = {}
    team_weight: dict[str, float] = {}
    team_games: dict[str, int] = {}
    home_values = away_values = home_weights = away_weights = 0.0
    for row, hv, av, weight, _played in rows:
        home_values += hv * weight
        away_values += av * weight
        home_weights += weight
        away_weights += weight
        hkey = _team_key(row.get("home_team"))
        akey = _team_key(row.get("away_team"))
        for key, scored, conceded in ((hkey, hv, av), (akey, av, hv)):
            team_for[key] = team_for.get(key, 0.0) + scored * weight
            team_against[key] = team_against.get(key, 0.0) + conceded * weight
            team_weight[key] = team_weight.get(key, 0.0) + weight
            team_games[key] = team_games.get(key, 0) + 1
    league_home = home_values / home_weights if home_weights else 0.0
    league_away = away_values / away_weights if away_weights else 0.0
    league_mean = (home_values + away_values) / (home_weights + away_weights)
    if min(league_home, league_away, league_mean) <= 0:
        raise ValueError("invalid_stat_league_baseline")
    if team_games.get(home_key, 0) < minimum_team_history:
        raise ValueError(
            f"insufficient_stat_home_team_history:{team_games.get(home_key, 0)}/{minimum_team_history}"
        )
    if team_games.get(away_key, 0) < minimum_team_history:
        raise ValueError(
            f"insufficient_stat_away_team_history:{team_games.get(away_key, 0)}/{minimum_team_history}"
        )

    prior_games = 8.0

    def strengths(key: str) -> tuple[float, float]:
        weight = team_weight.get(key, 0.0)
        attack_rate = (
            team_for.get(key, 0.0) + prior_games * league_mean
        ) / (weight + prior_games)
        defence_rate = (
            team_against.get(key, 0.0) + prior_games * league_mean
        ) / (weight + prior_games)
        attack = attack_rate / league_mean
        defence = defence_rate / league_mean
        return attack, defence

    home_attack, home_defence = strengths(home_key)
    away_attack, away_defence = strengths(away_key)
    lambda_home = league_home * home_attack * away_defence
    lambda_away = league_away * away_attack * home_defence
    lambda_home = min(40.0, max(0.05, lambda_home))
    lambda_away = min(40.0, max(0.05, lambda_away))
    home_pmf = _count_pmf(lambda_home)
    away_pmf = _count_pmf(lambda_away)
    matrix = [[ph * pa for pa in away_pmf] for ph in home_pmf]
    return {
        "competition": competition,
        "home_team": home_team,
        "away_team": away_team,
        "as_of": cutoff.isoformat(),
        "metric_fields": {"home": home_metric_field, "away": away_metric_field},
        "historical_matches": len(rows),
        "home_history": team_games[home_key],
        "away_history": team_games[away_key],
        "league_home_mean": league_home,
        "league_away_mean": league_away,
        "lambda_home": lambda_home,
        "lambda_away": lambda_away,
        "count_matrix": matrix,
        "distribution": "independent_poisson_team_stat_attack_defence_regularized",
        "model_validation_status": "EXPLORATORY_NOT_VALIDATED",
    }


def _score_model_from_count_model(model):
    matrix = model.get("count_matrix")
    if not isinstance(matrix, list) or not matrix:
        raise ValueError("count_matrix_required")
    total_mass = sum(float(value) for row in matrix if isinstance(row, list) for value in row)
    if not math.isfinite(total_mass) or total_mass <= 0:
        raise ValueError("invalid_count_matrix")
    normalized = [[float(value) / total_mass for value in row] for row in matrix]
    home = draw = away = btts = 0.0
    for home_count, row in enumerate(normalized):
        for away_count, probability in enumerate(row):
            if home_count > away_count:
                home += probability
            elif home_count == away_count:
                draw += probability
            else:
                away += probability
            if home_count > 0 and away_count > 0:
                btts += probability
    return {
        "score_matrix": normalized,
        "probabilities": {
            "home": home, "draw": draw, "away": away,
            "btts_yes": btts, "btts_no": 1.0 - btts,
        },
    }


def market_probability(
    model: Mapping[str, Any],
    market: str,
    selection: str,
    line: float | None = None,
    market_context: Mapping[str, Any] | None = None,
) -> float:
    """Return an exploratory probability from a goal or count distribution.

    Push markets return the win probability conditional on no refund. Their
    unconditional win/push/loss probabilities are returned separately.
    """
    market = str(market).strip().lower()
    selection = str(selection).strip().lower()

    for prefix in ("first_half_", "second_half_"):
        if market.startswith(prefix):
            return market_probability(
                _score_model_from_count_model(model),
                market[len(prefix):],
                selection,
                line,
                market_context,
            )

    if market in {"count_total", "count_team_home", "count_team_away"}:
        count_matrix = model.get("count_matrix")
        if not isinstance(count_matrix, list) or not count_matrix:
            raise ValueError("count_matrix_required")
        if selection not in {"over", "under"} or line is None:
            raise ValueError("invalid_stat_total_market")
        value = float(line)
        if abs(value % 1.0 - 0.5) > 1e-8:
            raise ValueError("stat_half_count_line_required")
        if market == "count_total":
            over = sum(
                probability for hv, row in enumerate(count_matrix)
                for av, probability in enumerate(row) if hv + av > value
            )
        elif market == "count_team_home":
            over = sum(
                probability for hv, row in enumerate(count_matrix)
                for _av, probability in enumerate(row) if hv > value
            )
        else:
            over = sum(
                probability for row in count_matrix
                for av, probability in enumerate(row) if av > value
            )
        return float(over if selection == "over" else 1.0 - over)

    matrix = _matrix_rows(model)

    def total(predicate) -> float:
        return sum(
            probability
            for home_goals, row in enumerate(matrix)
            for away_goals, probability in enumerate(row)
            if predicate(home_goals, away_goals)
        )

    if market == "one_x_two":
        if selection not in {"home", "draw", "away"}:
            raise ValueError("invalid_1x2_selection")
        return float(model["probabilities"][selection])
    if market == "double_chance":
        if selection not in {"1x", "12", "x2"}:
            raise ValueError("invalid_double_chance_selection")
        probs = model["probabilities"]
        return float({
            "1x": probs["home"] + probs["draw"],
            "12": probs["home"] + probs["away"],
            "x2": probs["draw"] + probs["away"],
        }[selection])
    if market == "btts":
        if selection not in {"yes", "no"}:
            raise ValueError("invalid_btts_selection")
        return float(model["probabilities"]["btts_" + selection])
    if market == "total":
        if selection not in {"over", "under"} or line is None:
            raise ValueError("invalid_total_market")
        value = float(line)
        if abs(value % 1.0 - 0.5) > 1e-8:
            raise ValueError("only_half_goal_totals_supported_without_push")
        over = total(lambda hg, ag: hg + ag > value)
        return float(over if selection == "over" else 1.0 - over)
    if market in {"team_total_home", "team_total_away"}:
        if selection not in {"over", "under"} or line is None:
            raise ValueError("invalid_team_total_market")
        value = float(line)
        if abs(value % 1.0 - 0.5) > 1e-8:
            raise ValueError("half_goal_team_total_required")
        over = (
            total(lambda hg, ag: hg > value)
            if market == "team_total_home"
            else total(lambda hg, ag: ag > value)
        )
        return float(over if selection == "over" else 1.0 - over)
    if market in {"clean_sheet_home", "clean_sheet_away"}:
        if selection not in {"yes", "no"}:
            raise ValueError("invalid_clean_sheet_selection")
        yes = (
            total(lambda hg, ag: ag == 0)
            if market == "clean_sheet_home"
            else total(lambda hg, ag: hg == 0)
        )
        return float(yes if selection == "yes" else 1.0 - yes)
    if market in {"win_to_nil_home", "win_to_nil_away"}:
        if selection not in {"yes", "no"}:
            raise ValueError("invalid_win_to_nil_selection")
        yes = (
            total(lambda hg, ag: hg > ag and ag == 0)
            if market == "win_to_nil_home"
            else total(lambda hg, ag: ag > hg and hg == 0)
        )
        return float(yes if selection == "yes" else 1.0 - yes)
    if market == "odd_even":
        if selection not in {"odd", "even"}:
            raise ValueError("invalid_odd_even_selection")
        odd = total(lambda hg, ag: (hg + ag) % 2 == 1)
        return float(odd if selection == "odd" else 1.0 - odd)
    if market == "draw_no_bet":
        if selection not in {"home", "away"}:
            raise ValueError("invalid_draw_no_bet_selection")
        probs = model["probabilities"]
        decisive = float(probs["home"]) + float(probs["away"])
        if decisive <= 0:
            raise ValueError("draw_no_bet_has_no_decisive_probability")
        return float(probs[selection]) / decisive
    if market in {"asian_total", "asian_handicap"}:
        if line is None:
            raise ValueError("asian_line_required")
        value = float(line)
        fraction = round(value % 1.0, 8)
        if fraction not in {0.0, 0.5}:
            raise ValueError("quarter_asian_lines_not_supported")
        if market == "asian_total":
            if selection not in {"over", "under"}:
                raise ValueError("invalid_asian_total_selection")
            wins = total(lambda hg, ag: hg + ag > value) if selection == "over" else total(lambda hg, ag: hg + ag < value)
            pushes = total(lambda hg, ag: hg + ag == value)
        else:
            if selection not in {"home", "away"}:
                raise ValueError("invalid_asian_handicap_selection")
            # OddsPapi's handicap value is the home-side line; mirror it for away.
            margin = (
                (lambda hg, ag: hg - ag + value)
                if selection == "home"
                else (lambda hg, ag: ag - hg - value)
            )
            wins = total(lambda hg, ag: margin(hg, ag) > 0)
            pushes = total(lambda hg, ag: margin(hg, ag) == 0)
        decisive = wins + max(0.0, 1.0 - wins - pushes)
        if decisive <= 0:
            raise ValueError("asian_market_has_no_decisive_probability")
        return wins / decisive
    if market == "three_way_handicap":
        if selection not in {"home", "draw", "away"} or line is None:
            raise ValueError("invalid_three_way_handicap_market")
        value = float(line)
        if not value.is_integer():
            raise ValueError("three_way_handicap_requires_integer_line")
        adjusted = lambda hg, ag: hg + value - ag
        if selection == "home":
            return total(lambda hg, ag: adjusted(hg, ag) > 0)
        if selection == "draw":
            return total(lambda hg, ag: adjusted(hg, ag) == 0)
        return total(lambda hg, ag: adjusted(hg, ag) < 0)
    if market == "correct_score":
        import re
        match = re.fullmatch(r"score_(\d+)_(\d+)", selection)
        if match:
            home_goals, away_goals = int(match.group(1)), int(match.group(2))
            return total(lambda hg, ag: hg == home_goals and ag == away_goals)
        known_scores = set()
        for key in (market_context or {}).get("outcome_keys") or []:
            found = re.fullmatch(r"score_(\d+)_(\d+)", str(key))
            if found:
                known_scores.add((int(found.group(1)), int(found.group(2))))
        if selection == "other_home_win":
            return total(lambda hg, ag: hg > ag and (hg, ag) not in known_scores)
        if selection == "other_draw":
            return total(lambda hg, ag: hg == ag and (hg, ag) not in known_scores)
        if selection == "other_away_win":
            return total(lambda hg, ag: ag > hg and (hg, ag) not in known_scores)
        raise ValueError("invalid_correct_score_selection")
    raise ValueError("unsupported_football_market")


def market_settlement_probabilities(
    model: Mapping[str, Any],
    market: str,
    selection: str,
    line: float | None = None,
    market_context: Mapping[str, Any] | None = None,
) -> dict[str, float]:
    """Return unconditional win/push/loss and conditional decisive-win chance."""
    market = str(market).strip().lower()
    selection = str(selection).strip().lower()
    if market.startswith(("first_half_", "second_half_")):
        prefix = "first_half_" if market.startswith("first_half_") else "second_half_"
        return market_settlement_probabilities(
            _score_model_from_count_model(model),
            market[len(prefix):],
            selection,
            line,
            market_context,
        )
    if market in {"count_total", "count_team_home", "count_team_away"}:
        win = market_probability(model, market, selection, line, market_context)
        push = 0.0
        loss = max(0.0, 1.0 - win)
    else:
        matrix = _matrix_rows(model)

        def total(predicate) -> float:
            return sum(
                probability
                for home_goals, row in enumerate(matrix)
                for away_goals, probability in enumerate(row)
                if predicate(home_goals, away_goals)
            )

        if market == "draw_no_bet":
            if selection not in {"home", "away"}:
                raise ValueError("invalid_draw_no_bet_selection")
            win = float(model["probabilities"][selection])
            push = float(model["probabilities"]["draw"])
            loss = float(model["probabilities"]["away" if selection == "home" else "home"])
        elif market == "asian_total":
            if line is None:
                raise ValueError("asian_line_required")
            value = float(line)
            if round(value % 1.0, 8) == 0.5:
                win = market_probability(model, market, selection, value)
                push = 0.0
                loss = max(0.0, 1.0 - win)
            else:
                if selection not in {"over", "under"} or not value.is_integer():
                    raise ValueError("integer_asian_total_required")
                if selection == "over":
                    win = total(lambda hg, ag: hg + ag > value)
                    loss = total(lambda hg, ag: hg + ag < value)
                else:
                    win = total(lambda hg, ag: hg + ag < value)
                    loss = total(lambda hg, ag: hg + ag > value)
                push = total(lambda hg, ag: hg + ag == value)
        elif market == "asian_handicap":
            if line is None or not float(line).is_integer():
                raise ValueError("integer_asian_handicap_required_for_push_settlement")
            value = float(line)
            if selection not in {"home", "away"}:
                raise ValueError("invalid_asian_handicap_selection")
            margin = (
                (lambda hg, ag: hg - ag + value)
                if selection == "home"
                else (lambda hg, ag: ag - hg - value)
            )
            win = total(lambda hg, ag: margin(hg, ag) > 0)
            loss = total(lambda hg, ag: margin(hg, ag) < 0)
            push = total(lambda hg, ag: margin(hg, ag) == 0)
        else:
            win = market_probability(model, market, selection, line, market_context)
            push = 0.0
            loss = max(0.0, 1.0 - win)
    decisive = win + loss
    if decisive <= 0:
        raise ValueError("market_has_no_decisive_probability")
    return {
        "win": float(win),
        "push": float(push),
        "loss": float(loss),
        "conditional_win": float(win / decisive),
    }


def de_vig_probabilities(
    prices: Mapping[str, float],
    *,
    max_overround: float = 1.35,
) -> dict[str, float]:
    """Normalize a complete 2-way, 3-way or multi-outcome market."""
    values = {str(k): float(v) for k, v in prices.items()}
    if not 2 <= len(values) <= 50 or any(
        not math.isfinite(v) or v <= 1.0001 for v in values.values()
    ):
        raise ValueError("complete_decimal_market_prices_required")
    inverse = {k: 1.0 / v for k, v in values.items()}
    total = sum(inverse.values())
    if not 1.0 <= total <= max_overround:
        raise ValueError("implausible_bookmaker_overround")
    return {k: v / total for k, v in inverse.items()}


def median(values: Sequence[float]) -> float:
    ordered = sorted(float(x) for x in values if math.isfinite(float(x)))
    if not ordered:
        raise ValueError("nonempty_finite_values_required")
    n = len(ordered)
    return ordered[n // 2] if n % 2 else (ordered[n // 2 - 1] + ordered[n // 2]) / 2.0


def median_absolute_deviation(values: Sequence[float]) -> float:
    center = median(values)
    return median([abs(float(x) - center) for x in values])
