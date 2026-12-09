"""OddsPapi soccer adapter (sportId=10) with exact market/outcome grouping.

Only full-time markets with a complete, explicit catalogue mapping are normalized.
Market IDs, outcome IDs, periods and lines are taken from OddsPapi's live catalogue.
"""
from __future__ import annotations

import re
import time
from datetime import datetime, timedelta, timezone
from statistics import median
from typing import Any

from oddspapi_provider import (
    OddsPapiError, _get, _odds_by_tournament_rows, _select_bookmakers,
    _bookmaker_identity, _cache_is_fresh, account_status,
)

SPORT_ID_FOOTBALL = 10
MAX_FIXTURE_WINDOW_DAYS = 7
MAX_TOURNAMENTS_PER_SCAN = 9
MAX_BOOKMAKERS_PER_SCAN = 3
MAX_TOURNAMENT_IDS_PER_CALL = 3
MAX_FIXTURES_TO_RETURN = 120
MAX_QUOTE_AGE_SECONDS = 15 * 60

# The app's target betting operators are GanamosVIP and Azar247. Do not
# substitute prices from unrelated sportsbooks: their lines may differ.
TARGET_BOOKMAKER_TOKENS = {
    "GanamosVIP": "ganamosvip",
    "Azar247": "azar247",
}


def _target_bookmakers(available_bookmakers: list[str]) -> tuple[list[str], list[str]]:
    available = [
        str(value).strip()
        for value in available_bookmakers or []
        if str(value).strip()
    ]
    selected = []
    missing = []
    for display_name, token in TARGET_BOOKMAKER_TOKENS.items():
        match = next((slug for slug in available if token in _key(slug)), None)
        if match:
            selected.append(match)
        else:
            missing.append(display_name)
    return selected, missing





def _key(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value or "").casefold())


def _subscribed_bookmakers(available_bookmakers: list[str]) -> list[str]:
    """Select a small, deterministic set of distinct bookmakers from this plan."""
    return _select_bookmakers(available_bookmakers or [])[:MAX_BOOKMAKERS_PER_SCAN]


def _period_key(value: Any) -> str | None:
    key = _key(value)
    if key in {"fulltime", "ft", "fullmatch", "fulltime90", "matchresult"}:
        return "full_time"
    if key in {"firsthalf", "halftime", "1sthalf", "half1", "h1", "1h", "firstperiod", "period1", "ht"}:
        return "first_half"
    if key in {"secondhalf", "2ndhalf", "half2", "h2", "2h", "secondperiod", "period2", "2ht"}:
        return "second_half"
    return None


def _period_is_fulltime(value: Any) -> bool:
    return _period_key(value) == "full_time"


def _outcome_key(value: Any, family: str) -> str | None:
    label = _key(value)
    if family == "one_x_two":
        return {"1": "home", "home": "home", "participant1": "home", "team1": "home",
                "x": "draw", "draw": "draw", "tie": "draw",
                "2": "away", "away": "away", "participant2": "away", "team2": "away"}.get(label)
    if family == "double_chance":
        return {"1x": "1x", "12": "12", "x2": "x2", "homedraw": "1x", "homeaway": "12", "drawaway": "x2"}.get(label)
    if family in {"btts", "clean_sheet_home", "clean_sheet_away",
                  "win_to_nil_home", "win_to_nil_away"}:
        return {"yes": "yes", "no": "no"}.get(label)
    if family in {"total", "team_total_home", "team_total_away", "asian_total", "stat_total"}:
        return {"over": "over", "o": "over", "under": "under", "u": "under"}.get(label)
    if family == "odd_even":
        return {"odd": "odd", "even": "even", "oddnumber": "odd", "evennumber": "even"}.get(label)
    if family in {"draw_no_bet", "asian_handicap"}:
        return {"1": "home", "home": "home", "participant1": "home", "team1": "home",
                "2": "away", "away": "away", "participant2": "away", "team2": "away"}.get(label)
    if family == "three_way_handicap":
        return {"1": "home", "home": "home", "participant1": "home", "team1": "home",
                "x": "draw", "draw": "draw", "tie": "draw",
                "2": "away", "away": "away", "participant2": "away", "team2": "away"}.get(label)
    if family == "correct_score":
        import re
        score = re.fullmatch(r"(\d+)\s*[:\-]\s*(\d+)", str(value or "").strip())
        if score:
            return f"score_{int(score.group(1))}_{int(score.group(2))}"
        aliases = {
            "anyotherhomewin": "other_home_win",
            "otherhomewin": "other_home_win",
            "anyotherdraw": "other_draw",
            "otherdraw": "other_draw",
            "anyotherawaywin": "other_away_win",
            "otherawaywin": "other_away_win",
        }
        return aliases.get(label)
    return None


def _stat_metric(row: dict) -> str | None:
    name = _key(row.get("marketName"))
    kind = _key(row.get("marketType"))
    period = _period_key(row.get("period"))

    if "corner" in name:
        base = "corners"
    elif "yellowcard" in name or "yellowcards" in name:
        base = "yellow_cards"
    elif "redcard" in name or "redcards" in name:
        base = "red_cards"
    elif "shotontarget" in name or "shotsontarget" in name or "ontarget" in name:
        base = "shots_on_target"
    elif "shot" in name:
        base = "shots"
    elif "foul" in name:
        base = "fouls"
    else:
        return None

    home_side = any(token in name for token in ("hometeam", "participant1", "team1")) or name.startswith("home")
    away_side = any(token in name for token in ("awayteam", "participant2", "team2")) or name.startswith("away")
    if home_side and away_side:
        return None
    if home_side or away_side:
        if period != "full_time":
            return None
        return f"{base}_{'home' if home_side else 'away'}"

    if base == "corners" and period == "first_half":
        metric = "corners_first_half"
    elif base == "corners" and period == "second_half":
        metric = "corners_second_half"
    elif period in {"first_half", "second_half"}:
        return None
    else:
        metric = base

    if not (
        "total" in name or "overunder" in name
        or kind in {"total", "totals", "overunder", "totalpoints"}
    ):
        return None
    return metric


def _family(row: dict) -> str | None:
    name = _key(row.get("marketName"))
    kind = _key(row.get("marketType"))
    try:
        handicap = float(row.get("handicap"))
    except (TypeError, ValueError):
        handicap = 0.0

    if _stat_metric(row):
        return "stat_total"
    if "hometeamtotal" in name or "hometeamgoals" in name or "totalgoalshome" in name:
        return "team_total_home"
    if "awayteamtotal" in name or "awayteamgoals" in name or "totalgoalsaway" in name:
        return "team_total_away"
    if "cleansheet" in name:
        if any(token in name for token in ("home", "participant1", "team1")):
            return "clean_sheet_home"
        if any(token in name for token in ("away", "participant2", "team2")):
            return "clean_sheet_away"
    if "wintonil" in name or "wintosnil" in name:
        if any(token in name for token in ("home", "participant1", "team1")):
            return "win_to_nil_home"
        if any(token in name for token in ("away", "participant2", "team2")):
            return "win_to_nil_away"
    if "oddeven" in name or name in {"oddoreven", "totalgoalsparimpar"}:
        return "odd_even"
    if "drawnobet" in name:
        return "draw_no_bet"
    if "correctscore" in name or "exactscore" in name:
        return "correct_score"
    if "europeanhandicap" in name or "threewayhandicap" in name or kind in {"europeanhandicap", "handicap3way"}:
        return "three_way_handicap"
    if "asianhandicap" in name or kind in {"asianhandicap", "handicap2way"}:
        return "asian_handicap"

    if kind == "1x2" or name in {"fulltimeresult", "matchresult", "fulltime1x2", "1x2"}:
        return "one_x_two"
    if "doublechance" in name or "doublechance" in kind:
        return "double_chance"
    if "bothteamstoscore" in name or name in {"btts", "bothteamsscore"}:
        return "btts"
    if "overunder" in name or "totalgoals" in name or name in {"fulltimeoverunder", "overundergoals"}:
        if abs(handicap % 1.0) < 1e-8:
            return "asian_total"
        return "total"
    return None

def _catalogue() -> dict[str, dict]:
    rows = _get("markets", {"language": "en"}, ttl=86400)
    if not isinstance(rows, list):
        raise OddsPapiError("OddsPapi devolvió un catálogo de mercados inesperado.")
    result: dict[str, dict] = {}
    fixed_sides = {
        "one_x_two": {"home", "draw", "away"},
        "double_chance": {"1x", "12", "x2"},
        "btts": {"yes", "no"},
        "total": {"over", "under"},
        "stat_total": {"over", "under"},
        "team_total_home": {"over", "under"},
        "team_total_away": {"over", "under"},
        "clean_sheet_home": {"yes", "no"},
        "clean_sheet_away": {"yes", "no"},
        "win_to_nil_home": {"yes", "no"},
        "win_to_nil_away": {"yes", "no"},
        "odd_even": {"odd", "even"},
        "draw_no_bet": {"home", "away"},
        "asian_total": {"over", "under"},
        "asian_handicap": {"home", "away"},
        "three_way_handicap": {"home", "draw", "away"},
    }
    for row in rows:
        if not isinstance(row, dict) or str(row.get("sportId") or "") != str(SPORT_ID_FOOTBALL):
            continue
        if row.get("playerProp") is not False:
            continue
        period = _period_key(row.get("period"))
        if period not in {"full_time", "first_half", "second_half"}:
            continue
        family = _family(row)
        if not family:
            continue
        if period != "full_time" and family in {"stat_total"}:
            metric = _stat_metric(row)
            if metric not in {"corners_first_half", "corners_second_half"}:
                continue
        raw = row.get("outcomes") or []
        outcomes: dict[str, str] = {}
        if isinstance(raw, list):
            iterable = ((item.get("outcomeId"), item.get("outcomeName"))
                        for item in raw if isinstance(item, dict))
        elif isinstance(raw, dict):
            iterable = ((outcome_id, item.get("outcomeName") if isinstance(item, dict) else item)
                        for outcome_id, item in raw.items())
        else:
            continue
        for outcome_id, outcome_name in iterable:
            if outcome_id is None:
                continue
            side = _outcome_key(outcome_name, family)
            if side:
                outcomes[str(outcome_id)] = side
        if len(outcomes) != len(set(outcomes.values())):
            continue
        try:
            market_length = int(row.get("marketLength") or 0)
        except (TypeError, ValueError):
            continue
        if market_length != len(outcomes):
            continue
        side_keys = set(outcomes.values())
        if family == "correct_score":
            exact_scores = {key for key in side_keys if key.startswith("score_")}
            required_other = {"other_home_win", "other_draw", "other_away_win"}
            if len(exact_scores) < 4 or not required_other.issubset(side_keys):
                continue
        elif side_keys != fixed_sides.get(family):
            continue

        handicap = None
        if family in {"total", "team_total_home", "team_total_away"}:
            try:
                handicap = float(row.get("handicap"))
            except (TypeError, ValueError):
                continue
            if not (0.5 <= handicap <= 8.5) or abs(handicap % 1.0 - 0.5) > 1e-8:
                continue
        elif family == "asian_total":
            try:
                handicap = float(row.get("handicap"))
            except (TypeError, ValueError):
                continue
            if not (0.5 <= handicap <= 8.5) or round(handicap % 1.0, 8) not in {0.0, 0.5}:
                continue
        elif family == "stat_total":
            try:
                handicap = float(row.get("handicap"))
            except (TypeError, ValueError):
                continue
            metric = _stat_metric(row)
            maximums = {
                "corners": 40.5, "corners_home": 40.5, "corners_away": 40.5,
                "corners_first_half": 25.5, "corners_second_half": 25.5,
                "shots": 60.5, "shots_home": 60.5, "shots_away": 60.5,
                "shots_on_target": 30.5, "shots_on_target_home": 30.5, "shots_on_target_away": 30.5,
                "fouls": 60.5, "fouls_home": 60.5, "fouls_away": 60.5,
                "yellow_cards": 20.5, "yellow_cards_home": 20.5, "yellow_cards_away": 20.5,
                "red_cards": 5.5, "red_cards_home": 5.5, "red_cards_away": 5.5,
            }
            if metric not in maximums or not (0.5 <= handicap <= maximums[metric]):
                continue
            if abs(handicap % 1.0 - 0.5) > 1e-8:
                continue
        elif family in {"asian_handicap", "three_way_handicap"}:
            try:
                handicap = float(row.get("handicap"))
            except (TypeError, ValueError):
                continue
            if family == "asian_handicap":
                if not (-4.0 <= handicap <= 4.0) or round(handicap % 1.0, 8) not in {0.0, 0.5}:
                    continue
            elif not (-3.0 <= handicap <= 3.0) or not handicap.is_integer() or handicap == 0:
                continue
        else:
            handicap = None

        result[str(row.get("marketId"))] = {
            "market_id": str(row.get("marketId")),
            "period": period,
            "family": family,
            "market_name": str(row.get("marketName") or family),
            "handicap": handicap,
            "outcomes": outcomes,
            "outcome_keys": sorted(side_keys),
            "market_type": str(row.get("marketType") or ""),
            "metric": _stat_metric(row) if family == "stat_total" else None,
        }
    return result

def _fixture_competition(fixture: dict) -> str:
    for field in ("tournamentName", "tournamentSlug", "categoryName"):
        value = str(fixture.get(field) or "").strip()
        if value:
            return value
    return ""


def _competition_match(label: str, known: set[str]) -> bool:
    key = _key(label)
    if not key:
        return False
    if key in known:
        return True
    # Safe aliases only for well-known display-name differences.
    aliases = {
        "englishpremierleague": "premierleague",
        "spainlaliga": "laliga",
        "italyseriea": "seriea",
        "germanybundesliga": "bundesliga",
        "franceligue1": "ligue1",
        "uefachampionsleague": "uefachampionsleague",
    }
    return aliases.get(key, "") in known


def _fixture_rows(payload: Any) -> list[dict]:
    if isinstance(payload, list):
        return [x for x in payload if isinstance(x, dict)]
    return _odds_by_tournament_rows(payload)


def _normalise_fixture(fixture: dict, boards: dict, catalogue: dict[str, dict], captured_at: str) -> dict:
    groups: dict[tuple[str, float | None, str | None, str], dict[str, dict[str, float]]] = {}
    quote_sources: dict[tuple[str, float | None, str | None, str], dict[str, dict[str, str]]] = {}
    outcome_keys_by_market: dict[tuple[str, float | None, str | None, str], set[str]] = {}
    for bookmaker, board in (boards or {}).items():
        if not isinstance(board, dict) or not board.get("bookmakerIsActive", True) or board.get("suspended"):
            continue
        for market_id, market in (board.get("markets") or {}).items():
            metadata = catalogue.get(str(market_id))
            if not metadata or not isinstance(market, dict) or not market.get("marketActive", True):
                continue
            family = metadata["family"]
            line = metadata["handicap"]
            metric = metadata.get("metric")
            period = metadata.get("period") or "full_time"
            key = (family, line, metric, period)
            outcome_keys_by_market.setdefault(key, set(metadata["outcome_keys"]))
            prices: dict[str, float] = {}
            changed: dict[str, str] = {}
            for outcome_id, outcome in (market.get("outcomes") or {}).items():
                side = metadata["outcomes"].get(str(outcome_id))
                if not side or not isinstance(outcome, dict):
                    continue
                players = outcome.get("players") or {}
                player = players.get("0") if isinstance(players, dict) else None
                if not isinstance(player, dict) or not player.get("active", True) or player.get("playerName"):
                    continue
                try:
                    price = float(player.get("price"))
                except (TypeError, ValueError):
                    continue
                if not 1.0001 < price < 1000:
                    continue
                prices[side] = price
                changed[side] = str(player.get("changedAt") or player.get("bookmakerChangedAt") or "")
            expected = set(metadata["outcome_keys"])
            if set(prices) != expected:
                continue
            group = groups.setdefault(key, {})
            previous = group.get(str(bookmaker))
            if previous is None:
                group[str(bookmaker)] = prices
                quote_sources.setdefault(key, {})[str(bookmaker)] = changed

    markets = []
    for (family, line, metric, period), bookmakers in groups.items():
        identities = {_bookmaker_identity(book) for book in bookmakers}
        identities.discard(None)
        if len(identities) < 2:
            continue
        family_labels = {
            "one_x_two": "Resultado final 1X2",
            "double_chance": "Doble oportunidad",
            "btts": "Ambos equipos marcan",
            "total": "Total de goles",
            "team_total_home": "Total de goles del local",
            "team_total_away": "Total de goles del visitante",
            "clean_sheet_home": "Local mantiene la portería a cero",
            "clean_sheet_away": "Visitante mantiene la portería a cero",
            "win_to_nil_home": "Local gana sin recibir goles",
            "win_to_nil_away": "Visitante gana sin recibir goles",
            "odd_even": "Total de goles par/impar",
            "draw_no_bet": "Empate no válido",
            "asian_total": "Total asiático de goles",
            "asian_handicap": "Hándicap asiático",
            "three_way_handicap": "Hándicap europeo",
            "correct_score": "Marcador correcto",
        }
        stat_labels = {
            "corners": "Total de córners",
            "corners_first_half": "Córners del primer tiempo",
            "corners_second_half": "Córners del segundo tiempo",
            "shots": "Total de remates",
            "shots_on_target": "Total de remates al arco",
            "fouls": "Total de faltas",
            "yellow_cards": "Total de tarjetas amarillas",
            "red_cards": "Total de tarjetas rojas",
        }
        market_label = stat_labels.get(metric) if family == "stat_total" else family_labels.get(family)
        period_labels = {"first_half": " (1er tiempo)", "second_half": " (2º tiempo)"}
        if period != "full_time" and period not in period_labels:
            continue
        if not market_label:
            continue
        markets.append({
            "market": family,
            "market_label": market_label + period_labels.get(period, ""),
            "line": line,
            "metric": metric,
            "period": period,
            "outcome_keys": sorted(outcome_keys_by_market.get((family, line, metric, period), set())),
            "bookmakers": bookmakers,
            "source_changed_at": quote_sources.get((family, line, metric, period), {}),
            "captured_at": captured_at,
            "market_identities": len(identities),
        })
    return {
        "event_id": str(fixture.get("fixtureId") or ""),
        "competition": _fixture_competition(fixture),
        "tournament_id": str(fixture.get("tournamentId") or ""),
        "season_id": str(fixture.get("seasonId") or ""),
        "start_time": str(fixture.get("startTime") or ""),
        "home_team": str(fixture.get("participant1Name") or ""),
        "away_team": str(fixture.get("participant2Name") or ""),
        "markets": markets,
    }


def games(window_start: datetime, window_end: datetime, preferred_competitions: list[str]) -> dict:
    if window_end <= window_start:
        raise OddsPapiError("La ventana de fútbol debe tener un final posterior al inicio.", 422)
    if window_end - window_start > timedelta(days=MAX_FIXTURE_WINDOW_DAYS):
        raise OddsPapiError("La ventana máxima de fútbol es de 7 días.", 422)
    known = {_key(value) for value in preferred_competitions if _key(value)}
    if not known:
        return {"games": [], "count": 0, "matching_fixture_count": 0,
                "provider_warning": "Primero importá historial de al menos una liga de fútbol."}

    account = account_status(force_refresh=True)
    if account.get("football_included") is False:
        raise OddsPapiError(
            "La suscripción actual de OddsPapi no incluye fútbol (sportId=10). Verificá la cobertura del plan antes de buscar cuotas.",
            422,
        )
    available = account.get("bookmakers_available_in_plan") or []
    target_bookmakers, missing_targets = _target_bookmakers(available)
    if missing_targets:
        return {
            "games": [],
            "count": 0,
            "matching_fixture_count": 0,
            "provider_status": "target_bookmakers_not_available",
            "provider_warning": (
                "No se publican picks porque OddsPapi no confirma en este plan las casas objetivo: "
                + ", ".join(missing_targets) + ". No se reemplazan por cuotas de otras casas."
            ),
        }
    selected = _select_bookmakers(target_bookmakers)[:MAX_BOOKMAKERS_PER_SCAN]
    if len(selected) < 2:
        return {
            "games": [],
            "count": 0,
            "matching_fixture_count": 0,
            "provider_status": "target_bookmakers_not_available",
            "provider_warning": (
                "No se publican picks: no se pudieron resolver ambas casas objetivo "
                "en la suscripción de OddsPapi."
            ),
        }

    # GET /fixtures with sportId alone accepts short date ranges. Query in <=24h chunks
    # so a 7-day user window stays within the provider's documented range.
    fixtures_by_id: dict[str, dict] = {}
    cursor = window_start.astimezone(timezone.utc)
    fixture_calls = 0
    while cursor < window_end.astimezone(timezone.utc):
        chunk_end = min(cursor + timedelta(hours=24), window_end.astimezone(timezone.utc))
        params = {
            "sportId": SPORT_ID_FOOTBALL,
            "from": cursor.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
            "to": chunk_end.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
            "statusId": 0,
            "hasOdds": "true",
            "bookmakers": ",".join(selected),
            "language": "en",
        }
        result = _get("fixtures", params, ttl=90)
        fixture_calls += 1
        for fixture in _fixture_rows(result):
            if fixture.get("sportId") is not None and str(fixture.get("sportId")) != str(SPORT_ID_FOOTBALL):
                continue
            fixture_id = str(fixture.get("fixtureId") or "").strip()
            if not fixture_id:
                continue
            start_raw = str(fixture.get("startTime") or "")
            if not start_raw:
                continue
            label = _fixture_competition(fixture)
            if not _competition_match(label, known):
                continue
            fixtures_by_id[fixture_id] = fixture
        cursor = chunk_end

    matching = list(fixtures_by_id.values())
    matching.sort(key=lambda x: str(x.get("startTime") or ""))
    if not matching:
        after_fixtures = account_status(force_refresh=True)
        remaining = int(after_fixtures.get("requests_remaining") or 0)
        return {
            "games": [], "count": 0, "matching_fixture_count": 0,
            "odds_requests_made": fixture_calls,
            "total_requests_made": fixture_calls,
            "quota_remaining_before_scan": account.get("requests_remaining"),
            "quota_remaining_after_scan": remaining,
            "bookmakers_requested": selected,
            "provider_warning": "No hay partidos de las competiciones con historial local dentro de esa ventana y con cuotas en OddsPapi.",
        }

    # Spend odds calls only on tournaments that match imported history. Cap to the
    # nine busiest tournament IDs to avoid burning the monthly quota.
    counts: dict[str, int] = {}
    for fixture in matching:
        tid = str(fixture.get("tournamentId") or "")
        if tid:
            counts[tid] = counts.get(tid, 0) + 1
    chosen_tournaments = [
        tid for tid, _ in sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    ][:MAX_TOURNAMENTS_PER_SCAN]
    groups = [chosen_tournaments[i:i + MAX_TOURNAMENT_IDS_PER_CALL]
              for i in range(0, len(chosen_tournaments), MAX_TOURNAMENT_IDS_PER_CALL)]
    if not groups:
        after_fixtures = account_status(force_refresh=True)
        return {
            "games": [], "count": len(matching), "matching_fixture_count": len(matching),
            "odds_requests_made": fixture_calls,
            "total_requests_made": fixture_calls,
            "quota_remaining_before_scan": account.get("requests_remaining"),
            "quota_remaining_after_scan": after_fixtures.get("requests_remaining"),
            "provider_warning": "Los fixtures de OddsPapi no incluyeron tournamentId; no es posible consultar cuotas en bloque.",
        }

    refreshed = account_status(force_refresh=True)
    remaining = int(refreshed.get("requests_remaining") or 0)
    market_request_cost = 0 if _cache_is_fresh("markets", {"language": "en"}) else 1
    # Reserve the exact number of upcoming billable calls before starting:
    # one call per selected bookmaker and tournament group, plus the catalogue
    # request only when it is not already cached.
    required_calls = market_request_cost + len(groups) * len(selected)
    if remaining < required_calls:
        raise OddsPapiError(
            f"Cuota mensual de OddsPapi insuficiente para consultar {len(selected)} casas en {len(groups)} grupos: "
            f"quedan {remaining} llamadas y se requieren {required_calls}. No se rebaja el consenso.",
            429,
        )
    catalogue = _catalogue()
    boards_by_fixture: dict[str, dict] = {}
    requests_made = fixture_calls + market_request_cost
    odds_calls_made = 0
    for bookmaker in selected:
        for group in groups:
            if odds_calls_made:
                # OddsPapi documents a one-second cooldown between bulk calls.
                time.sleep(1.05)
            payload = _get(
                "odds-by-tournaments",
                {"tournamentIds": ",".join(group), "bookmaker": bookmaker, "language": "en", "verbosity": 3},
                ttl=30,
            )
            requests_made += 1
            odds_calls_made += 1
            for row in _fixture_rows(payload):
                fixture_id = str(row.get("fixtureId") or "")
                if fixture_id not in fixtures_by_id:
                    continue
                boards = row.get("bookmakerOdds") or {}
                if not isinstance(boards, dict):
                    continue
                dest = boards_by_fixture.setdefault(fixture_id, {})
                if bookmaker in boards:
                    dest[bookmaker] = boards[bookmaker]

    captured = datetime.now(timezone.utc).isoformat()
    games_out = []
    for fixture in matching[:MAX_FIXTURES_TO_RETURN]:
        fixture_id = str(fixture.get("fixtureId") or "")
        row = _normalise_fixture(fixture, boards_by_fixture.get(fixture_id) or {}, catalogue, captured)
        if row["markets"]:
            games_out.append(row)
    final_account = account_status(force_refresh=True)
    return {
        "games": games_out,
        "count": len(matching),
        "matching_fixture_count": len(matching),
        "matches_with_odds": len(games_out),
        "odds_requests_made": requests_made,
        "total_requests_made": requests_made,
        "bulk_odds_requests_made": odds_calls_made,
        "fixture_requests_made": fixture_calls,
        "quota_remaining_before_scan": account.get("requests_remaining"),
        "quota_remaining_after_scan": final_account.get("requests_remaining"),
        "bookmakers_requested": selected,
        "bookmaker_count": len(selected),
        "tournaments_queried": chosen_tournaments,
        "market_catalogue_size": len(catalogue),
        "supported_market_families": sorted({item["family"] for item in catalogue.values()}),
        "supported_market_periods": sorted({
            f'{item["family"]}:{item.get("period") or "full_time"}'
            for item in catalogue.values()
        }),
        "normalized_market_count": sum(len(item.get("markets") or []) for item in games_out),
        "normalized_market_families": sorted({
            market["market"]
            for item in games_out
            for market in (item.get("markets") or [])
        }),
        "normalized_market_periods": sorted({
            f'{market["market"]}:{market.get("period") or "full_time"}'
            for item in games_out
            for market in (item.get("markets") or [])
        }),
        "provider_warning": "" if games_out else "Se encontraron fixtures, pero no hay mercados FT completos y compatibles en GanamosVIP y Azar247 para ninguno.",
    }
