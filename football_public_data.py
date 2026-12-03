"""No-key public football results/fixtures source based on OpenFootball's CC0 datasets.

This adapter deliberately does not call API-Football or require a sports-data key.
The upstream repository contains match schedules and full-time scores, not lineups,
injuries, xG, corners, cards, player props, or live bookmaker prices.
"""
from __future__ import annotations

import json
import re
import threading
import time
from datetime import datetime, timezone
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

_REPO = "openfootball/football.json"
_TREE_URL = f"https://api.github.com/repos/{_REPO}/git/trees/master?recursive=1"
_RAW_BASE = f"https://raw.githubusercontent.com/{_REPO}/master/"
_HEADERS = {
    "Accept": "application/vnd.github+json",
    "User-Agent": "Basketball-Football-Edge-Analyst/20 (public-data-reader)",
}
_CACHE: dict[str, tuple[float, Any]] = {}
_LOCK = threading.Lock()
_TREE_TTL = 6 * 60 * 60
_DATA_TTL = 6 * 60 * 60
_MAX_RESPONSE = 12 * 1024 * 1024
_MAX_SEASONS = 6
_MAX_ROWS = 5000

# Stable human labels for the common OpenFootball competition codes. Unknown codes
# remain visible instead of being silently discarded.
_LABELS = {
    "en.1": "Premier League", "en.2": "Championship", "en.3": "League One",
    "en.4": "League Two", "de.1": "Bundesliga", "de.2": "2. Bundesliga",
    "es.1": "La Liga", "es.2": "Segunda División", "it.1": "Serie A",
    "it.2": "Serie B", "fr.1": "Ligue 1", "fr.2": "Ligue 2",
    "nl.1": "Eredivisie", "be.1": "Belgian Pro League", "pt.1": "Primeira Liga",
    "sco.1": "Scottish Premiership", "at.1": "Austrian Bundesliga",
    "at.2": "2. Liga Austria", "gr.1": "Super League Greece",
    "tr.1": "Süper Lig", "ar.1": "Primera División Argentina",
    "br.1": "Brasileirão Série A", "br.2": "Brasileirão Série B",
    "co.1": "Categoría Primera A Colombia", "cn.1": "Chinese Super League",
    "jp.1": "J1 League", "mls": "Major League Soccer",
    "copa.l": "Copa Libertadores",
}


class PublicFootballDataError(Exception):
    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.status = status


def _cached_json(url: str, ttl: int) -> Any:
    now = time.time()
    with _LOCK:
        cached = _CACHE.get(url)
        if cached and cached[0] > now:
            return cached[1]
    request = Request(url, headers=_HEADERS)
    try:
        with urlopen(request, timeout=16) as response:
            raw = response.read(_MAX_RESPONSE + 1)
            if len(raw) > _MAX_RESPONSE:
                raise PublicFootballDataError("La fuente pública devolvió un archivo demasiado grande.", 413)
            payload = json.loads(raw.decode("utf-8"))
    except HTTPError as exc:
        if exc.code == 404:
            raise PublicFootballDataError("Ese archivo o temporada no está publicado en OpenFootball.", 404) from exc
        if exc.code == 403 or exc.code == 429:
            raise PublicFootballDataError("GitHub limitó temporalmente las consultas a los datos públicos. Probá más tarde.", 429) from exc
        raise PublicFootballDataError(f"GitHub respondió HTTP {exc.code} al consultar la fuente pública.") from exc
    except (URLError, TimeoutError):
        raise PublicFootballDataError("No se pudo conectar con el repositorio público OpenFootball.") from None
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise PublicFootballDataError("OpenFootball devolvió JSON inválido.") from None
    with _LOCK:
        _CACHE[url] = (time.time() + max(0, ttl), payload)
    return payload


def _tree() -> list[dict]:
    payload = _cached_json(_TREE_URL, _TREE_TTL)
    if not isinstance(payload, dict) or not isinstance(payload.get("tree"), list):
        raise PublicFootballDataError("El índice público de temporadas tiene un formato inesperado.")
    if payload.get("truncated"):
        raise PublicFootballDataError("El índice público está truncado; no se importó una cobertura parcial.", 503)
    return [item for item in payload["tree"] if isinstance(item, dict) and item.get("type") == "blob"]


def _season_code(path: str) -> str | None:
    parts = str(path or "").split("/")
    if len(parts) != 2:
        return None
    season, filename = parts
    if not re.fullmatch(r"20\d{2}(?:-\d{2})?", season):
        return None
    if not re.fullmatch(r"[a-z0-9]+(?:\.[a-z0-9]+)?\.json", filename):
        return None
    code = filename[:-5]
    if code.endswith("-full"):
        return None
    return code


def _season_year(value: str) -> int:
    match = re.match(r"^(\d{4})", value)
    return int(match.group(1)) if match else 0


def _tree_rows(season: str | None = None) -> list[dict]:
    rows = []
    for item in _tree():
        path = str(item.get("path") or "")
        code = _season_code(path)
        if not code:
            continue
        folder = path.split("/", 1)[0]
        if season and folder != season:
            continue
        rows.append({
            "dataset": path,
            "code": code,
            "season": folder,
            "size": int(item.get("size") or 0),
        })
    return rows


def _label(code: str) -> str:
    return _LABELS.get(code, f"Competición {code.upper()}")


def catalog(season: str = "2026-27", search: str | None = None) -> dict:
    season = str(season or "").strip()
    if not re.fullmatch(r"20\d{2}(?:-\d{2})?", season):
        raise PublicFootballDataError("La temporada debe tener formato 2026-27 o 2026.", 422)
    query = re.sub(r"[^a-z0-9]+", "", str(search or "").casefold())
    rows = _tree_rows(season)
    items = []
    for row in rows:
        label = _label(row["code"])
        key = re.sub(r"[^a-z0-9]+", "", (label + row["code"]).casefold())
        if query and query not in key:
            continue
        items.append({
            "code": row["code"],
            "name": label,
            "season": row["season"],
            "dataset": row["dataset"],
            "source": "OpenFootball",
            "license": "CC0-1.0",
            "data_types": ["fixtures", "full_time_results"],
            "has_xg": False,
            "has_lineups": False,
            "has_player_stats": False,
            "has_odds": False,
        })
    items.sort(key=lambda item: (item["name"].casefold(), item["code"]))
    return {
        "provider": "OpenFootball",
        "api_key_required": False,
        "season": season,
        "count": len(items),
        "leagues": items,
        "source_url": "https://github.com/openfootball/football.json",
        "license": "CC0-1.0",
        "warning": "Cobertura comunitaria; el índice generado se refresca a diario, pero la actualización de los archivos upstream no es necesariamente en tiempo real. Contiene fixtures/resultados, no xG, alineaciones, lesiones, estadísticas de jugadores ni cuotas.",
    }


def status() -> dict:
    rows = _tree_rows()
    seasons = sorted({row["season"] for row in rows}, key=_season_year, reverse=True)
    return {
        "configured": True,
        "connected": True,
        "provider": "OpenFootball",
        "api_key_required": False,
        "license": "CC0-1.0",
        "latest_seasons": seasons[:8],
        "datasets_available": len(rows),
        "source_url": "https://github.com/openfootball/football.json",
        "message": "Fuente pública sin clave. Solo resultados y fixtures; la disponibilidad depende de cada competición y temporada.",
    }


def _parse_score(match: dict) -> tuple[int, int] | None:
    score = match.get("score")
    if not isinstance(score, dict):
        return None
    ft = score.get("ft")
    if not isinstance(ft, (list, tuple)) or len(ft) < 2:
        return None
    values = []
    for value in ft[:2]:
        if isinstance(value, bool):
            return None
        try:
            numeric = float(value)
        except (TypeError, ValueError):
            return None
        if not numeric.is_integer() or numeric < 0 or numeric > 30:
            return None
        values.append(int(numeric))
    return values[0], values[1]


def _safe_date(value: Any) -> str | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        if len(raw) == 10:
            parsed = datetime.strptime(raw, "%Y-%m-%d").date()
        else:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00")).date()
        return parsed.isoformat()
    except ValueError:
        return None


def _load_dataset(path: str) -> dict:
    if not re.fullmatch(r"20\d{2}(?:-\d{2})?/[a-z0-9]+(?:\.[a-z0-9]+)?\.json", path):
        raise PublicFootballDataError("Identificador de dataset inválido.", 422)
    payload = _cached_json(_RAW_BASE + path, _DATA_TTL)
    if not isinstance(payload, dict) or not isinstance(payload.get("matches"), list):
        raise PublicFootballDataError("El dataset seleccionado no contiene una lista de partidos.")
    return payload


def import_competition(code: str, selected_season: str | None = None,
                       max_seasons: int = _MAX_SEASONS) -> dict:
    code = str(code or "").strip()
    if not re.fullmatch(r"[a-z0-9]+(?:\.[a-z0-9]+)?", code):
        raise PublicFootballDataError("Código de competición inválido.", 422)
    try:
        season_limit = int(max_seasons)
    except (TypeError, ValueError):
        raise PublicFootballDataError("Cantidad de temporadas inválida.", 422)
    if not 1 <= season_limit <= _MAX_SEASONS:
        raise PublicFootballDataError(f"La importación permite entre 1 y {_MAX_SEASONS} temporadas.", 422)
    if selected_season and not re.fullmatch(r"20\d{2}(?:-\d{2})?", str(selected_season)):
        raise PublicFootballDataError("Temporada seleccionada inválida.", 422)

    available = [row for row in _tree_rows() if row["code"] == code]
    available.sort(key=lambda row: _season_year(row["season"]), reverse=True)
    if selected_season:
        selected = [row for row in available if row["season"] == selected_season]
        if not selected:
            raise PublicFootballDataError("La competición no está publicada para esa temporada.", 404)
    else:
        selected = available
    selected = selected[:season_limit]
    if not selected:
        raise PublicFootballDataError("No hay temporadas públicas para esa competición.", 404)

    captured_at = datetime.now(timezone.utc).isoformat()
    normalized: list[dict] = []
    skipped = 0
    future_unscored = 0
    season_results = []
    competition_name = _label(code)
    for item in selected:
        payload = _load_dataset(item["dataset"])
        source_name = str(payload.get("name") or "").strip()
        if source_name:
            cleaned = re.sub(r"\s+20\d{2}(?:[-/]\d{2})?$", "", source_name).strip()
            if cleaned and competition_name.startswith("Competición "):
                competition_name = cleaned
        matches = payload.get("matches") or []
        accepted = 0
        for index, match in enumerate(matches):
            if not isinstance(match, dict):
                skipped += 1
                continue
            home = str(match.get("team1") or "").strip()
            away = str(match.get("team2") or "").strip()
            played_date = _safe_date(match.get("date"))
            if not home or not away or home.casefold() == away.casefold() or not played_date:
                skipped += 1
                continue
            score = _parse_score(match)
            if score is None:
                future_unscored += 1
                continue
            # OpenFootball commonly gives a calendar date, not kickoff or publication
            # time. Set the event marker at end-of-day, then football_engine applies an
            # additional 24-hour availability buffer to avoid using a result too early.
            event_time = played_date + "T23:59:59+00:00"
            event_id = f"openfootball:{item['dataset']}:{index}"
            normalized.append({
                "event_id": event_id,
                "competition": competition_name,
                "season": item["season"],
                "date": event_time,
                "home_team": home,
                "away_team": away,
                "home_goals": score[0],
                "away_goals": score[1],
                "status": "finished",
                "provider": "OpenFootball",
                "source": "https://github.com/openfootball/football.json",
                "source_license": "CC0-1.0",
                "source_published_at": None,
                "retrieved_at": captured_at,
                "capture_mode": "PUBLIC_DATASET_RETRO_IMPORT",
                "source_date_precision": "calendar_day_only",
                "source_match_index": index,
            })
            accepted += 1
            if len(normalized) >= _MAX_ROWS:
                break
        season_results.append({
            "season": item["season"],
            "dataset": item["dataset"],
            "matches_in_dataset": len(matches),
            "completed_imported": accepted,
        })
        if len(normalized) >= _MAX_ROWS:
            break

    if not normalized:
        raise PublicFootballDataError("La fuente no devolvió resultados finalizados válidos para esta competición.", 422)
    # Stable IDs are used by the browser's IndexedDB key so repeat imports only
    # update the same source rows; they never clear basketball or previous football data.
    return {
        "provider": "OpenFootball",
        "source_license": "CC0-1.0",
        "competition": competition_name,
        "code": code,
        "seasons": season_results,
        "games": normalized,
        "games_received": len(normalized),
        "completed_games": len(normalized),
        "unscored_fixtures_skipped": future_unscored,
        "invalid_rows_skipped": skipped,
        "retrieved_at": captured_at,
        "capture_mode": "PUBLIC_DATASET_RETRO_IMPORT",
        "warnings": [
            "OpenFootball publica resultados y fixtures, no estadísticas detalladas: el modelo actual de fútbol utiliza goles, no xG, remates, alineaciones, lesiones, córners, tarjetas ni datos de jugadores.",
            "En muchos registros solo existe la fecha calendario. Se marca el partido al final del día y se aplica un buffer adicional de 24 horas para reducir el riesgo de fuga temporal.",
            "Importación retroactiva sin marca temporal histórica de publicación; sirve para construir historial exploratorio, pero no prueba qué información estaba disponible antes de cada partido.",
            "Los archivos de OpenFootball son comunitarios, la cobertura varía por liga/temporada y la actualización upstream no garantiza resultados en tiempo real.",
        ],
    }
