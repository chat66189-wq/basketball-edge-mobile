"""Keyless public football data from the open-matchday CSV compilation.

The feed is intended for personal, non-commercial use with attribution. It does
not require API-Football or a sports-data API key. Its providers' underlying
terms still apply; see the warnings returned to the client.
"""
from __future__ import annotations

import csv
import io
import json
import re
import threading
import time
import unicodedata
from datetime import datetime
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

_REPO = "oladeeayo/open-matchday"
_TREE_URL = f"https://api.github.com/repos/{_REPO}/git/trees/master?recursive=1"
_INDEX_URL = f"https://raw.githubusercontent.com/{_REPO}/master/LEAGUE_INDEX.md"
_RAW_BASE = f"https://raw.githubusercontent.com/{_REPO}/master/"
_HEADERS = {
    "Accept": "application/vnd.github+json",
    "User-Agent": "Basketball-Football-Edge-Analyst/20 (public-football-data-reader)",
}
_CACHE: dict[str, tuple[float, Any]] = {}
_LOCK = threading.Lock()
_CACHE_TTL = 6 * 60 * 60
_MAX_RESPONSE = 12 * 1024 * 1024
_MAX_GAMES = 12000
_PROVIDER_WARNINGS = [
    "open-matchday se ofrece para uso personal/no comercial y requiere atribución. No redistribuyas sus datos ni los uses como feed comercial.",
    "La compilación agrega fuentes externas cuyos propios términos siguen aplicando. Los datos pueden contener errores, retrasos o campos faltantes; verificá la información antes de apostar.",
    "La actualización publicada es diaria, no en vivo. No contiene cuotas actuales, xG, alineaciones ni lesiones.",
    "El motor también estima algunos totales FT de córners, remates, tiros al arco, faltas y tarjetas cuando hay al menos 40 partidos de liga y 8 observaciones por equipo para esa estadística; si no, se abstiene.",
    "La cobertura estadística es irregular: los campos vacíos significan dato no disponible, nunca cero. Los mercados de primer/segundo tiempo, córners por mitad, secuencias y jugadores siguen sujetos a requisitos adicionales.",
]


class OpenMatchdayDataError(Exception):
    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.status = status


def _cached(url: str, *, json_mode: bool = False) -> Any:
    now = time.time()
    with _LOCK:
        cached = _CACHE.get(url)
        if cached and cached[0] > now:
            return cached[1]
    request = Request(url, headers=_HEADERS)
    try:
        with urlopen(request, timeout=24) as response:
            raw = response.read(_MAX_RESPONSE + 1)
            if len(raw) > _MAX_RESPONSE:
                raise OpenMatchdayDataError("La fuente pública devolvió un archivo demasiado grande.", 413)
    except HTTPError as exc:
        if exc.code == 404:
            raise OpenMatchdayDataError("El archivo no está publicado para esa temporada.", 404) from exc
        if exc.code in (403, 429):
            raise OpenMatchdayDataError("GitHub limitó temporalmente la consulta a la fuente pública. Probá más tarde.", 429) from exc
        raise OpenMatchdayDataError(f"GitHub respondió HTTP {exc.code} al consultar open-matchday.") from exc
    except (URLError, TimeoutError):
        raise OpenMatchdayDataError("No se pudo conectar con el repositorio público open-matchday.") from None
    try:
        value = json.loads(raw.decode("utf-8")) if json_mode else raw.decode("utf-8-sig")
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise OpenMatchdayDataError("open-matchday devolvió datos con formato inválido.") from None
    with _LOCK:
        _CACHE[url] = (time.time() + _CACHE_TTL, value)
    return value


def _tree() -> list[dict]:
    payload = _cached(_TREE_URL, json_mode=True)
    if not isinstance(payload, dict) or not isinstance(payload.get("tree"), list):
        raise OpenMatchdayDataError("El índice de competiciones de open-matchday tiene un formato inesperado.")
    if payload.get("truncated"):
        raise OpenMatchdayDataError("El índice de competiciones está truncado; no se importó una cobertura parcial.", 503)
    return [row for row in payload["tree"] if isinstance(row, dict) and row.get("type") == "blob"]


def _season_code(season: str) -> str:
    value = str(season or "").strip()
    match = re.fullmatch(r"(20\d{2})(?:-(\d{2}))?", value)
    if not match:
        raise OpenMatchdayDataError("Usá una temporada como 2026-27 o 2026.", 422)
    start = int(match.group(1))
    end = int(match.group(2)) if match.group(2) else (start + 1) % 100
    if match.group(2) and end != (start + 1) % 100:
        raise OpenMatchdayDataError("El rango de temporada no es válido.", 422)
    return f"{start % 100:02d}{end:02d}"


def _league_index() -> dict[str, dict[str, str]]:
    text = _cached(_INDEX_URL)
    result: dict[str, dict[str, str]] = {}
    for line in str(text).splitlines():
        match = re.match(r"^\|\s*`([^`]+)`\s*\|\s*([^|]+)\|\s*([^|]+)\|", line)
        if not match:
            continue
        folder, name, country = (part.strip() for part in match.groups())
        if folder and name and name.lower() != "league":
            result[folder] = {"name": name, "country": country}
    return result


def _normalise_search(value: str) -> str:
    folded = unicodedata.normalize("NFKD", str(value or "").casefold())
    ascii_value = "".join(char for char in folded if not unicodedata.combining(char))
    return re.sub(r"[^a-z0-9]+", "", ascii_value)


def _result_files(season: str) -> list[dict]:
    code = _season_code(season)
    suffix = f"/results_{code}.csv"
    return [
        row for row in _tree()
        if str(row.get("path") or "").startswith("data/")
        and str(row.get("path") or "").endswith(suffix)
        and int(row.get("size") or 0) <= 8 * 1024 * 1024
    ]


def catalog(season: str = "2026-27", search: str | None = None) -> dict:
    code = _season_code(season)
    index = _league_index()
    query = _normalise_search(search or "")
    items = []
    for row in _result_files(season):
        path = str(row.get("path") or "")
        folder = path.split("/")[1] if len(path.split("/")) > 2 else ""
        meta = index.get(folder, {})
        name = meta.get("name") or re.sub(r"[_-]+", " ", folder).strip().title()
        country = meta.get("country") or ""
        searchable = _normalise_search(f"{name} {country} {folder}")
        if query and query not in searchable:
            continue
        items.append({
            "code": f"openmatchday:{folder}:{code}",
            "name": name,
            "country": country,
            "season": season,
            "dataset": path,
            "source": "open-matchday",
            "license": "personal_non_commercial_with_attribution",
            "data_types": ["fixtures", "full_time_results", "match_statistics_when_available"],
            "has_shots": True,
            "has_corners": True,
            "has_cards": True,
            "has_half_time_scores": True,
            "match_stat_coverage_is_sparse": True,
            "has_xg": False,
            "has_lineups": False,
            "has_odds": False,
        })
    items.sort(key=lambda item: (item["country"].casefold(), item["name"].casefold()))
    return {
        "provider": "open-matchday",
        "api_key_required": False,
        "license": "Personal/no comercial; atribución obligatoria. Aplican además los términos de cada proveedor original.",
        "season": season,
        "season_code": code,
        "count": len(items),
        "leagues": items,
        "source_url": f"https://github.com/{_REPO}",
        "warning": "La cobertura depende de la disponibilidad de cada archivo. La compilación se actualiza diariamente, no en tiempo real.",
    }


def status() -> dict:
    tree = _tree()
    counts: dict[str, int] = {}
    for row in tree:
        path = str(row.get("path") or "")
        match = re.fullmatch(r"data/[^/]+/results_(\d{4})\.csv", path)
        if match:
            counts[match.group(1)] = counts.get(match.group(1), 0) + 1
    return {
        "configured": True,
        "connected": True,
        "provider": "open-matchday",
        "api_key_required": False,
        "license": "personal_non_commercial_with_attribution",
        "published_result_files_by_season_code": counts,
        "source_url": f"https://github.com/{_REPO}",
        "message": "CSV públicos sin clave. Uso personal/no comercial con atribución; la actualización no es en vivo.",
    }


def _optional_int(row: dict, key: str, maximum: int = 300) -> int | None:
    raw = str(row.get(key) or "").strip()
    if not raw:
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    if not value.is_integer() or value < 0 or value > maximum:
        return None
    return int(value)


def _normalise_csv_rows(text: str, folder: str, season: str, season_code: str) -> tuple[list[dict], int]:
    reader = csv.DictReader(io.StringIO(text))
    required = {"date", "home", "away", "ft_home", "ft_away"}
    if not reader.fieldnames or not required.issubset(set(reader.fieldnames)):
        raise OpenMatchdayDataError("El CSV seleccionado no contiene las columnas de resultados requeridas.", 422)
    games: list[dict] = []
    skipped = 0
    meta = _league_index().get(folder, {})
    competition = meta.get("name") or re.sub(r"[_-]+", " ", folder).title()
    country = meta.get("country") or ""
    for index, row in enumerate(reader):
        if index >= _MAX_GAMES:
            break
        home = str(row.get("home") or "").strip()
        away = str(row.get("away") or "").strip()
        raw_date = str(row.get("date") or "").strip()
        home_goals = _optional_int(row, "ft_home", 30)
        away_goals = _optional_int(row, "ft_away", 30)
        try:
            played_date = datetime.strptime(raw_date, "%Y-%m-%d").date()
        except ValueError:
            played_date = None
        if not home or not away or home.casefold() == away.casefold() or played_date is None or home_goals is None or away_goals is None:
            skipped += 1
            continue
        # The feed's published kickoff-time convention is not uniform across
        # providers. End-of-day plus the engine's 24h history buffer is conservative.
        event_time = played_date.isoformat() + "T23:59:59+00:00"
        event_id = f"open-matchday:{folder}:{season_code}:{index}"
        game = {
            "event_id": event_id,
            "competition": competition,
            "competition_country": country,
            "season": season,
            "date": event_time,
            "home_team": home,
            "away_team": away,
            "home_goals": home_goals,
            "away_goals": away_goals,
            "status": "finished",
            "provider": "open-matchday",
            "source": f"https://github.com/{_REPO}",
            "source_license": "personal_non_commercial_with_attribution",
            "source_published_at": None,
            "retrieved_at": datetime.utcnow().isoformat(timespec="seconds") + "Z",
            "capture_mode": "PUBLIC_DATASET_RETRO_IMPORT",
            "source_date_precision": "calendar_day_only",
            "source_match_index": index,
            "source_provider": str(row.get("source") or "").strip() or None,
        }
        for key in (
            "ht_home", "ht_away", "home_shots", "away_shots", "home_target",
            "away_target", "home_fouls", "away_fouls", "home_corners",
            "away_corners", "home_corners_1h", "away_corners_1h",
            "home_corners_2h", "away_corners_2h", "home_yellow",
            "away_yellow", "home_red", "away_red",
        ):
            value = _optional_int(row, key)
            if value is not None:
                game[key] = value
        ht_home = game.get("ht_home")
        ht_away = game.get("ht_away")
        if ht_home is not None and ht_away is not None and ht_home <= home_goals and ht_away <= away_goals:
            game["second_half_home_goals"] = home_goals - ht_home
            game["second_half_away_goals"] = away_goals - ht_away
        raw_goal_minutes = str(row.get("goal_minutes") or "").strip()
        if raw_goal_minutes and len(raw_goal_minutes) <= 500:
            try:
                minutes = [int(part.strip()) for part in raw_goal_minutes.split(",")]
            except ValueError:
                minutes = []
            if minutes and len(minutes) <= 20 and all(1 <= minute <= 130 for minute in minutes):
                if minutes == sorted(minutes):
                    game["goal_minutes"] = ",".join(str(minute) for minute in minutes)
        games.append(game)
    return games, skipped


def import_competition(code: str) -> dict:
    value = str(code or "").strip()
    match = re.fullmatch(r"openmatchday:([A-Za-z0-9_-]+):(\d{4})", value)
    if not match:
        raise OpenMatchdayDataError("Identificador de competición open-matchday inválido.", 422)
    folder, season_code = match.groups()
    if int(season_code[:2]) > 99:
        raise OpenMatchdayDataError("Código de temporada inválido.", 422)
    path = f"data/{folder}/results_{season_code}.csv"
    if not re.fullmatch(r"data/[A-Za-z0-9_-]+/results_\d{4}\.csv", path):
        raise OpenMatchdayDataError("Ruta de dataset inválida.", 422)
    text = _cached(_RAW_BASE + path)
    # Recover the UI label from the selected season code. 2627 is the 2026/27
    # football season; calendar-year leagues use the same dataset code.
    year_start = 2000 + int(season_code[:2])
    calendar_year_codes = {"ARG", "BRA", "BOL", "CHI", "COL", "CHN", "JPN", "MEX", "USA"}
    season = str(year_start) if folder.split("_", 1)[0] in calendar_year_codes else f"{year_start}-{season_code[2:]}"
    games, skipped = _normalise_csv_rows(text, folder, season, season_code)
    if not games:
        raise OpenMatchdayDataError("El archivo publicado no contiene resultados finalizados válidos.", 422)
    league = _league_index().get(folder, {})
    name = league.get("name") or re.sub(r"[_-]+", " ", folder).title()
    stat_pairs = {
        "half_time_scores": ("ht_home", "ht_away"),
        "second_half_goals": ("second_half_home_goals", "second_half_away_goals"),
        "corners": ("home_corners", "away_corners"),
        "shots": ("home_shots", "away_shots"),
        "shots_on_target": ("home_target", "away_target"),
        "fouls": ("home_fouls", "away_fouls"),
        "yellow_cards": ("home_yellow", "away_yellow"),
        "red_cards": ("home_red", "away_red"),
        "first_half_corners": ("home_corners_1h", "away_corners_1h"),
        "second_half_corners": ("home_corners_2h", "away_corners_2h"),
    }
    stat_coverage = {}
    for metric, fields in stat_pairs.items():
        available = sum(
            1 for game in games
            if all(field in game for field in fields)
        )
        stat_coverage[metric] = {
            "matches_with_both_team_values": available,
            "percentage_of_imported_matches": round(available / len(games) * 100.0, 1),
        }
    return {
        "provider": "open-matchday",
        "source_license": "personal_non_commercial_with_attribution",
        "competition": name,
        "competition_country": league.get("country") or "",
        "code": value,
        "seasons": [{
            "season": season,
            "dataset": path,
            "completed_imported": len(games),
        }],
        "games": games,
        "games_received": len(games),
        "completed_games": len(games),
        "stat_coverage": stat_coverage,
        "unscored_fixtures_skipped": 0,
        "invalid_rows_skipped": skipped,
        "retrieved_at": datetime.utcnow().isoformat(timespec="seconds") + "Z",
        "capture_mode": "PUBLIC_DATASET_RETRO_IMPORT",
        "warnings": list(_PROVIDER_WARNINGS),
        "source_url": f"https://github.com/{_REPO}",
    }
