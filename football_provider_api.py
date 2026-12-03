"""API-Football v3 adapter for football history. Secrets stay in Render env vars."""
from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

BASE = "https://v3.football.api-sports.io"
_CACHE: dict[str, tuple[float, dict]] = {}
_LOCK = threading.Lock()
_FINISHED = {"FT"}


class FootballProviderError(Exception):
    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.status = status


def _api_key() -> str:
    return (os.environ.get("API_FOOTBALL_KEY") or os.environ.get("APISPORTS_KEY") or "").strip()


def _get(path: str, params: dict | None = None, ttl: int = 0) -> dict:
    key = _api_key()
    if not key:
        raise FootballProviderError(
            "Falta API_FOOTBALL_KEY o APISPORTS_KEY en Render. La clave del producto Basketball API no garantiza acceso a Football API.",
            503,
        )
    query = urlencode({k: v for k, v in (params or {}).items() if v not in (None, "")})
    url = BASE + "/" + path.lstrip("/") + ("?" + query if query else "")
    with _LOCK:
        hit = _CACHE.get(url)
        if ttl and hit and hit[0] > time.time():
            return hit[1]
    try:
        req = Request(url, headers={"x-apisports-key": key, "Accept": "application/json"}, method="GET")
        with urlopen(req, timeout=25) as response:
            raw = response.read(8 * 1024 * 1024 + 1)
            if len(raw) > 8 * 1024 * 1024:
                raise FootballProviderError("API-Football respondió más de 8 MB; reducí el alcance de importación.", 413)
            data = json.loads(raw.decode("utf-8"))
            quota = {
                "daily_limit": response.headers.get("x-ratelimit-requests-limit"),
                "daily_remaining": response.headers.get("x-ratelimit-requests-remaining"),
                "minute_limit": response.headers.get("X-RateLimit-Limit"),
                "minute_remaining": response.headers.get("X-RateLimit-Remaining"),
            }
    except HTTPError as exc:
        if exc.code in (401, 403):
            raise FootballProviderError("API-Football rechazó la clave o la suscripción no tiene acceso a Football API.", 502) from exc
        if exc.code == 429:
            raise FootballProviderError("Se alcanzó el límite diario o por minuto de API-Football.", 429) from exc
        raise FootballProviderError(f"API-Football respondió HTTP {exc.code}.", 502) from exc
    except (URLError, TimeoutError):
        raise FootballProviderError("No se pudo conectar con API-Football.") from None
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise FootballProviderError("API-Football devolvió JSON inválido.") from None
    if not isinstance(data, dict):
        raise FootballProviderError("API-Football devolvió un formato inesperado.")
    if data.get("errors"):
        message = str(data.get("errors"))[:240]
        raise FootballProviderError("API-Football: " + message, 422)
    data["_quota"] = quota
    if ttl:
        with _LOCK:
            _CACHE[url] = (time.time() + ttl, data)
    return data


def status() -> dict:
    if not _api_key():
        return {"configured": False, "connected": False, "provider": "API-Football",
                "message": "No hay clave de Football API configurada en Render."}
    data = _get("status", ttl=30)
    response = data.get("response") or {}
    if isinstance(response, list):
        response = response[0] if response else {}
    sub = response.get("subscription") or {}
    req = response.get("requests") or {}
    return {
        "configured": True,
        "connected": True,
        "provider": "API-Football",
        "subscription_active": bool(sub.get("active")),
        "plan": sub.get("plan"),
        "subscription_end": sub.get("end"),
        "requests": {
            "current": req.get("current"),
            "daily_limit": req.get("limit_day"),
            "daily_remaining": _get_quota(data).get("daily_remaining"),
        },
        "quota": _get_quota(data),
        "note": "La clave responde al endpoint status; los endpoints y temporadas pueden tener cobertura distinta.",
    }


def _get_quota(data: dict) -> dict:
    quota = dict(data.get("_quota") or {})
    response = data.get("response") or {}
    if isinstance(response, dict):
        requests = response.get("requests") or {}
        quota.setdefault("daily_limit", requests.get("limit_day"))
        if requests.get("limit_day") is not None and requests.get("current") is not None:
            quota.setdefault("daily_remaining", max(0, int(requests["limit_day"]) - int(requests["current"])))
    return quota


def leagues(season: str | int, search: str | None = None) -> dict:
    season_text = str(season).strip()
    if not season_text.isdigit() or len(season_text) != 4:
        raise FootballProviderError("La temporada debe ser el año inicial, por ejemplo 2026.", 422)
    params = {"season": season_text, "search": search}
    data = _get("leagues", params, ttl=21600)
    rows = data.get("response") or []
    return {
        "count": len(rows),
        "season": season_text,
        "leagues": rows,
        "quota": _get_quota(data),
        "provider": "API-Football",
    }


def sync(league: int, season: str | int, start_date: str | None = None,
         end_date: str | None = None, limit: int = 500) -> dict:
    try:
        league_id = int(league)
        season_year = int(season)
        limit_n = int(limit)
    except (TypeError, ValueError):
        raise FootballProviderError("Liga, temporada y límite deben ser numéricos.", 422)
    if league_id < 1 or not 1900 <= season_year <= 2100 or not 1 <= limit_n <= 500:
        raise FootballProviderError("Parámetros de importación inválidos (límite máximo 500 partidos).", 422)
    if bool(start_date) != bool(end_date):
        raise FootballProviderError("Para filtrar por fechas, indicá desde y hasta.", 422)
    if start_date and end_date and start_date > end_date:
        raise FootballProviderError("La fecha inicial debe ser anterior a la final.", 422)
    params = {"league": league_id, "season": season_year, "from": start_date, "to": end_date}
    data = _get("fixtures", params, ttl=1800)
    rows = data.get("response") or []
    normalized = []
    skipped = 0
    captured_at = datetime.now(timezone.utc).isoformat()
    for item in rows:
        fixture = item.get("fixture") or {}
        league_row = item.get("league") or {}
        teams = item.get("teams") or {}
        scores = item.get("goals") or {}
        home = teams.get("home") or {}
        away = teams.get("away") or {}
        state = fixture.get("status") or {}
        code = str(state.get("short") or "").upper()
        if code not in _FINISHED:
            skipped += 1
            continue
        if not fixture.get("date") or not home.get("name") or not away.get("name"):
            skipped += 1
            continue
        hgoals, agoals = scores.get("home"), scores.get("away")
        if hgoals is None or agoals is None:
            skipped += 1
            continue
        try:
            hgoals, agoals = int(hgoals), int(agoals)
        except (TypeError, ValueError):
            skipped += 1
            continue
        if not (0 <= hgoals <= 30 and 0 <= agoals <= 30):
            skipped += 1
            continue
        normalized.append({
            "event_id": str(fixture.get("id") or ""),
            "competition": str(league_row.get("name") or ""),
            "country": str(league_row.get("country") or ""),
            "season": str(league_row.get("season") or season_year),
            "date": str(fixture.get("date")),
            "home_team": str(home.get("name")),
            "away_team": str(away.get("name")),
            "home_goals": hgoals,
            "away_goals": agoals,
            "status": "finished",
            "provider": "API-Football",
            "source_published_at": None,
            "retrieved_at": captured_at,
            "capture_mode": "BACKFILLED_UNVERIFIED",
        })
    normalized.sort(key=lambda row: row["date"])
    if len(normalized) > limit_n:
        normalized = normalized[-limit_n:]
    return {
        "league": league_id,
        "season": season_year,
        "competition": str((rows[0].get("league") or {}).get("name") or "") if rows else "",
        "matches": normalized,
        "received": len(rows),
        "completed_imported": len(normalized),
        "skipped_not_finished_or_invalid": skipped,
        "quota": _get_quota(data),
        "capture_mode": "BACKFILLED_UNVERIFIED",
        "warnings": [
            "Se importan solo resultados finales con goles válidos; no se sustituyen valores ausentes por cero.",
            "Solo se importan resultados FT de 90 minutos; se excluyen AET, penales y resultados administrativos para no mezclar liquidaciones.",
            "Los datos históricos se descargan hoy y no prueban la hora exacta en que cada estadística se publicó. El modelo aplica además un corte de 24 horas antes de cada pronóstico, pero la retrocarga no certifica por sí sola un backtest point-in-time.",
        ],
    }
