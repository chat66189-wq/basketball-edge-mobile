import asyncio
import base64
import csv
import io
import json
import os
import re
import unicodedata
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from difflib import SequenceMatcher
from html.parser import HTMLParser
from typing import Any
from urllib.parse import parse_qs, quote, quote_plus, unquote, urljoin, urlparse
from zoneinfo import ZoneInfo

import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

APP_VERSION = "1.20.0"
FOOTBALL_CHARTS_CSV = "https://zenodo.org/records/23348754/files/football_charts_matches.csv?download=1"
FOOTBALL_DATA_BASE = "https://www.football-data.co.uk/mmz4281/{season}/{league}.csv"
OPEN_MATCHDAY_INDEX_URL = "https://raw.githubusercontent.com/oladeeayo/open-matchday/master/LEAGUE_INDEX.md"
OPEN_MATCHDAY_RAW_BASE = "https://raw.githubusercontent.com/oladeeayo/open-matchday/master"
OPEN_MATCHDAY_SEASON = "2627"
OPEN_MATCHDAY_CODE_FOLDERS = {
    "E0": "data/ENG_1_premier-league",
    "E1": "data/ENG_2_championship",
    "E2": "data/ENG_3_league-one",
    "E3": "data/ENG_4_league-two",
    "SP1": "data/ESP_1_la-liga",
    "SP2": "data/ESP_2_segunda-division",
    "I1": "data/ITA_1_serie-a",
    "I2": "data/ITA_2_serie-b",
    "D1": "data/GER_1_bundesliga",
    "D2": "data/GER_2_2-bundesliga",
    "F1": "data/FRA_1_ligue-1",
    "F2": "data/FRA_2_ligue-2",
    "N1": "data/NED_1_eredivisie",
    "B1": "data/BEL_1_pro-league",
    "P1": "data/POR_1_primeira-liga",
    "SC0": "data/SCO_1_premiership",
    "SC1": "data/SCO_2_championship",
    "SC2": "data/SCO_3_league-one",
    "SC3": "data/SCO_4_league-two",
    "T1": "data/TUR_1_super-lig",
    "G1": "data/GRE_1_super-league",
}
OPEN_MATCHDAY_EXTRA_FOLDERS = {
    "uefa champions league": "data/UEFA_1_champions-league",
    "champions league": "data/UEFA_1_champions-league",
    "uefa europa league": "data/UEFA_1_europa-league",
    "europa league": "data/UEFA_1_europa-league",
    "uefa conference league": "data/UEFA_1_conference-league",
    "conference league": "data/UEFA_1_conference-league",
    "fa cup": "data/ENG_CUP_fa-cup",
    "efl cup": "data/ENG_CUP_efl-cup",
    "carabao cup": "data/ENG_CUP_efl-cup",
    "copa del rey": "data/ESP_CUP_copa-del-rey",
    "coppa italia": "data/ITA_CUP_coppa-italia",
    "dfb pokal": "data/GER_CUP_dfb-pokal",
}

OPEN_MATCHDAY_CODE_EXTRA_FOLDERS = {
    "E0": {
        "data/ENG_CUP_fa-cup",
        "data/ENG_CUP_efl-cup",
        "data/UEFA_1_champions-league",
        "data/UEFA_1_europa-league",
        "data/UEFA_1_conference-league",
    },
    "E1": {"data/ENG_CUP_fa-cup", "data/ENG_CUP_efl-cup"},
    "E2": {"data/ENG_CUP_fa-cup", "data/ENG_CUP_efl-cup"},
    "E3": {"data/ENG_CUP_fa-cup", "data/ENG_CUP_efl-cup"},
    "SP1": {
        "data/ESP_CUP_copa-del-rey",
        "data/UEFA_1_champions-league",
        "data/UEFA_1_europa-league",
        "data/UEFA_1_conference-league",
    },
    "SP2": {"data/ESP_CUP_copa-del-rey"},
    "I1": {
        "data/ITA_CUP_coppa-italia",
        "data/UEFA_1_champions-league",
        "data/UEFA_1_europa-league",
        "data/UEFA_1_conference-league",
    },
    "I2": {"data/ITA_CUP_coppa-italia"},
    "D1": {
        "data/GER_CUP_dfb-pokal",
        "data/UEFA_1_champions-league",
        "data/UEFA_1_europa-league",
        "data/UEFA_1_conference-league",
    },
    "D2": {"data/GER_CUP_dfb-pokal"},
    "P1": {
        "data/UEFA_1_champions-league",
        "data/UEFA_1_europa-league",
        "data/UEFA_1_conference-league",
    },
    "N1": {
        "data/UEFA_1_champions-league",
        "data/UEFA_1_europa-league",
        "data/UEFA_1_conference-league",
    },
    "B1": {
        "data/UEFA_1_champions-league",
        "data/UEFA_1_europa-league",
        "data/UEFA_1_conference-league",
    },
    "T1": {
        "data/UEFA_1_champions-league",
        "data/UEFA_1_europa-league",
        "data/UEFA_1_conference-league",
    },
    "G1": {
        "data/UEFA_1_champions-league",
        "data/UEFA_1_europa-league",
        "data/UEFA_1_conference-league",
    },
}

app = FastAPI(title="Football Edge API", version=APP_VERSION)

HTTP = httpx.AsyncClient(
    timeout=httpx.Timeout(18.0, connect=8.0),
    follow_redirects=True,
    headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/json,text/csv,*/*"},
)
CACHE: dict[str, tuple[datetime, str]] = {}
CACHE_LOCK = asyncio.Lock()
CACHE_MAX_BYTES = 6 * 1024 * 1024
CACHE_MAX_ENTRY_BYTES = 512 * 1024
CACHE_BYTES = 0

SEASONS_FD = ["2122", "2223", "2324", "2425", "2526", "2627"]
FD_MAP = {
    ("england", "premier league"): "E0",
    ("england", "championship"): "E1",
    ("england", "league one"): "E2",
    ("england", "league two"): "E3",
    ("spain", "la liga"): "SP1",
    ("spain", "laliga"): "SP1",
    ("spain", "la liga2"): "SP2",
    ("spain", "segunda division"): "SP2",
    ("italy", "serie a"): "I1",
    ("italy", "serie b"): "I2",
    ("germany", "bundesliga"): "D1",
    ("germany", "2. bundesliga"): "D2",
    ("france", "ligue 1"): "F1",
    ("france", "ligue 2"): "F2",
    ("netherlands", "eredivisie"): "N1",
    ("belgium", "jupiler pro league"): "B1",
    ("portugal", "liga portugal"): "P1",
    ("portugal", "primeira liga"): "P1",
    ("scotland", "premiership"): "SC0",
    ("scotland", "championship"): "SC1",
    ("scotland", "league one"): "SC2",
    ("scotland", "league two"): "SC3",
    ("turkey", "super lig"): "T1",
    ("turkey", "super liga"): "T1",
    ("greece", "super league"): "G1",
}
ALIASES = [
    {"manchester united", "manchester united fc", "manchester utd", "manchester utd fc", "man utd", "man united", "man u"},
    {"guadalajara", "guadalajara chivas", "chivas", "cd guadalajara", "club deportivo guadalajara"},
    {"monterrey", "cf monterrey", "club de futbol monterrey", "rayados", "monterrey fc"},
    {"rb leipzig", "leipzig", "rasenballsport leipzig", "rasenballsport leipzig e v", "red bull leipzig"},
    {"manchester city", "man city"},
    {"sc freiburg", "freiburg"},
    {"bayer leverkusen", "b leverkusen", "leverkusen"},
    {"fc augsburg", "augsburg"},
    {"fc schalke 04", "schalke"},
    {"sv elversberg", "elversberg"},
    {"mainz 05", "mainz"},
    {"sporting club lisbon", "sporting", "sporting cp"},
    {"coventry city", "coventry"},
    {"werder bremen", "w bremen", "bremen"},
    {"borussia monchengladbach", "b mgladbach", "monchengladbach"},
    {"tottenham hotspur", "tottenham", "spurs"},
    {"newcastle united", "newcastle"},
    {"wolverhampton wanderers", "wolves"},
    {"west ham united", "west ham"},
    {"brighton and hove albion", "brighton"},
    {"nottingham forest", "nott'm forest"},
    {"paris saint germain", "paris sg", "psg"},
    {"como", "como 1907", "como 1907 fc"},
    {"real betis", "betis", "real betis balompie", "real betis balompie fc"},
    {"aston villa", "aston villa fc", "aston villa football club"},
    {"atletico madrid", "atletico de madrid", "atletico"},
    {"inter", "inter milan", "internazionale"},
    {"ac milan", "milan"},
    {"fc bayern munchen", "bayern munich", "bayern"},
    {"borussia dortmund", "dortmund"},
    {"real sociedad", "sociedad"},
    {"athletic club", "athletic bilbao"},
    {"barcelona", "fc barcelona", "barca", "barça", "fc barca", "barcelona fc"},
    {"river plate", "river"},
    {"boca juniors", "boca"},
    {"sevilla", "sevilla fc", "sevilla futbol club", "sevilla futbol club s a d"},
    {"malaga", "malaga cf", "malaga club de futbol", "malaga club de futbol s a d"},
    {"molynes united", "molynes", "molynes united fc"},
    {"humble lions", "humble lion", "humble lion fc", "humble lions fc"},
    {"mount pleasant", "mount pleasant academy", "mount pleasant fa"},
    {"chapelton", "chapelton maroons", "phoenix chapelton maroons"},
    {"treasure beach", "treasure beach fc"},
    {"tru juice", "tru-juice", "tru juice fc"},
    {"portmore", "portmore united", "portmore united fc"},
    {"montego bay", "montego bay united", "montego bay utd", "montego bay united fc"},
    {"waterhouse", "waterhouse fc"},
    {"cavalier", "cavalier fc"},
    {"arnett gardens", "arnett gardens fc"},
    {"dunbeholden", "dunbeholden fc"},
    {"tivoli gardens", "tivoli gardens fc", "tivoli"},
    {"racing united", "racing united fc"},

    {"mount pleasant", "mount pleasant academy", "mount pleasant fa"},
    {"chapelton", "chapelton maroons", "phoenix chapelton maroons"},
    {"treasure beach", "treasure beach fc"},
    {"tru juice", "tru-juice", "tru juice fc"},
    {"portmore", "portmore united", "portmore united fc"},
    {"montego bay", "montego bay united", "montego bay united fc"},
    {"waterhouse", "waterhouse fc"},
    {"cavalier", "cavalier fc"},
    {"arnett gardens", "arnett gardens fc"},
    {"dunbeholden", "dunbeholden fc"},
    {"tivoli", "tivoli gardens"},
]

def norm(value: Any) -> str:
    value = unicodedata.normalize("NFKD", str(value or ""))
    value = "".join(ch for ch in value if not unicodedata.combining(ch))
    value = value.casefold().replace("&", " and ")
    value = re.sub(r"[^a-z0-9]+", " ", value).strip()
    return re.sub(r"\s+", " ", value)

ALIAS_LOOKUP = {}
for group in ALIASES:
    for alias in group:
        ALIAS_LOOKUP[norm(alias)] = frozenset(norm(x) for x in group)

def same_team(a: Any, b: Any) -> bool:
    na, nb = norm(a), norm(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    aa, ab = ALIAS_LOOKUP.get(na), ALIAS_LOOKUP.get(nb)
    if aa and nb in aa:
        return True
    if ab and na in ab:
        return True
    return False

def parse_stat_number(value: Any) -> int | float | None:
    """Parse a published count or percentage without losing decimals or thousands."""
    if value is None:
        return None
    text = str(value).strip().replace("%", "").replace("％", "")
    if not text or text.casefold() in {"nan", "none", "null", "-", "--"}:
        return None
    if "," in text and "." in text:
        # The last separator is the decimal separator; the other is grouping.
        if text.rfind(",") > text.rfind("."):
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    elif "," in text:
        parts = text.split(",")
        text = "".join(parts) if len(parts[-1]) == 3 else ".".join(parts)
    elif "." in text:
        parts = text.split(".")
        text = "".join(parts) if len(parts[-1]) == 3 else ".".join(parts)
    try:
        number = float(text)
    except (ValueError, TypeError):
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return int(number) if number.is_integer() else round(number, 2)


def parse_percentage(value: Any) -> int | float | None:
    number = parse_stat_number(value)
    if number is None or not 0 <= number <= 100:
        return None
    return number


def parse_int(value: Any) -> int | None:
    number = parse_stat_number(value)
    if number is None:
        return None
    return int(number)

def parse_date(value: Any) -> str | None:
    text = str(value or "").strip()
    if not text:
        return None

    # Soccerbase repeats a sortable ISO date inside the visible anchor text.
    iso_match = re.search("[0-9]{4}-[0-9]{2}-[0-9]{2}", text)
    if iso_match:
        try:
            return date.fromisoformat(iso_match.group(0)).isoformat()
        except ValueError:
            pass

    # Soccerbase uses two-letter weekday prefixes ("Sa", "Su", "We", etc.).
    first, separator, rest = text.partition(" ")
    if separator and first.rstrip(".").casefold() in {
        "mo", "mon", "tu", "tue", "we", "wed", "th", "thu",
        "fr", "fri", "sa", "sat", "su", "sun",
    }:
        text = rest.strip()

    # Some sources omit a space between day and month (e.g. 22Aug).
    text = re.sub(r"(?<=\d)(?=[A-Za-z])", " ", text)
    candidate = text[:10] if re.match(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}", text) else text
    for fmt in (
        "%Y-%m-%d", "%d/%m/%Y", "%d/%m/%y", "%d-%m-%Y",
        "%Y/%m/%d", "%d.%m.%Y", "%d %b %Y", "%d %B %Y",
        "%b %d, %Y", "%B %d, %Y",
    ):
        try:
            return datetime.strptime(candidate, fmt).date().isoformat()
        except ValueError:
            pass
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        return None

async def get_text(url: str, ttl_hours: int = 12) -> str:
    """Fetch public pages with a bounded LRU-style cache; large CSVs are not cached."""
    global CACHE_BYTES
    now = datetime.now(timezone.utc)
    async with CACHE_LOCK:
        cached = CACHE.pop(url, None)
        if cached and cached[0] > now:
            CACHE[url] = cached
            return cached[1]
        if cached:
            CACHE_BYTES = max(0, CACHE_BYTES - len(cached[1].encode("utf-8")))

    response = await HTTP.get(url)
    response.raise_for_status()
    body = response.text
    body_size = len(response.content)
    if ttl_hours > 0 and body_size <= CACHE_MAX_ENTRY_BYTES:
        async with CACHE_LOCK:
            expired = [key for key, (expires, _) in CACHE.items() if expires <= now]
            for key in expired:
                old = CACHE.pop(key, None)
                if old:
                    CACHE_BYTES = max(0, CACHE_BYTES - len(old[1].encode("utf-8")))
            previous = CACHE.pop(url, None)
            if previous:
                CACHE_BYTES = max(0, CACHE_BYTES - len(previous[1].encode("utf-8")))
            while CACHE and CACHE_BYTES + body_size > CACHE_MAX_BYTES:
                oldest = CACHE.pop(next(iter(CACHE)))
                CACHE_BYTES = max(0, CACHE_BYTES - len(oldest[1].encode("utf-8")))
            if body_size <= CACHE_MAX_BYTES:
                CACHE[url] = (now + timedelta(hours=ttl_hours), body)
                CACHE_BYTES += body_size
    return body

async def bounded_fetch(url: str, semaphore: asyncio.Semaphore) -> tuple[str, str | None]:
    async with semaphore:
        try:
            return url, await get_text(url, ttl_hours=12)
        except Exception:
            return url, None

def iter_csv_rows(text: str):
    """Yield CSV records one at a time instead of materializing an extra list."""
    if not text:
        return
    try:
        for row in csv.DictReader(io.StringIO(text.lstrip("\ufeff"))):
            yield row
    except Exception:
        return


def csv_rows(text: str) -> list[dict[str, str]]:
    return list(iter_csv_rows(text))


def fixture_in_requested_teams(row: dict[str, Any], teams: tuple[str, ...] | list[str] | None) -> bool:
    """Keep only fixtures involving requested clubs, when a filter is supplied."""
    if not teams:
        return True
    return any(
        same_team(team, row.get("home")) or same_team(team, row.get("away"))
        for team in teams
    )

def canonical_team_key(value: Any) -> str:
    normalized = norm(value)
    aliases = ALIAS_LOOKUP.get(normalized)
    return min(aliases) if aliases else normalized

def match_key(row: dict[str, Any]) -> tuple[str, str, str]:
    return (
        str(row.get("date") or ""),
        canonical_team_key(row.get("home")),
        canonical_team_key(row.get("away")),
    )


def merge_matches(groups: list[list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """Merge duplicate fixtures from different datasets without hiding score conflicts.

    Input order defines metric precedence: earlier sources win when two providers
    publish different non-null values. Missing values are filled from later sources.
    A conflicting final score is retained as an explicit data conflict so callers
    can exclude the fixture from head-to-head calculations.
    """
    merged: dict[tuple[str, str, str], dict[str, Any]] = {}
    metric_fields = (
        "ht_home", "ht_away",
        "shots_home", "shots_away",
        "sot_home", "sot_away",
        "corners_home", "corners_away",
        "yellow_home", "yellow_away",
        "red_home", "red_away", "cards_home", "cards_away",
        "fouls_home", "fouls_away", "offsides_home", "offsides_away",
        "saves_home", "saves_away", "tackles_home", "tackles_away",
        "possession_home", "possession_away", "passes_home", "passes_away",
        "accurate_passes_home", "accurate_passes_away",
        "goal_kicks_home", "goal_kicks_away", "throw_ins_home", "throw_ins_away",
        "crosses_home", "crosses_away", "free_kicks_home", "free_kicks_away",
    )

    for group in groups or []:
        for incoming in group or []:
            if not isinstance(incoming, dict):
                continue
            if not incoming.get("date") or not incoming.get("home") or not incoming.get("away"):
                continue
            key = match_key(incoming)
            if not all(key):
                continue

            current = merged.get(key)
            if current is None:
                current = dict(incoming)
                for list_field in ("sources", "source_checks", "source_urls", "score_conflicts", "stat_conflicts"):
                    value = current.get(list_field) or []
                    current[list_field] = list(value) if isinstance(value, (list, tuple, set)) else [str(value)]
                current["data_conflict"] = bool(current.get("data_conflict", False))
                current["first_goal_known"] = bool(current.get("first_goal_known", False))
                merged[key] = current
                continue

            # Keep the first score as the working value, but never silently merge
            # two providers that disagree about the final result.
            first_score = (current.get("home_goals"), current.get("away_goals"))
            next_score = (incoming.get("home_goals"), incoming.get("away_goals"))
            if None not in first_score and None not in next_score and first_score != next_score:
                current["data_conflict"] = True
                conflict = {
                    "score": f"{next_score[0]}-{next_score[1]}",
                    "source": ", ".join(incoming.get("sources") or incoming.get("source_checks") or ["fuente no identificada"]),
                }
                if conflict not in current["score_conflicts"]:
                    current["score_conflicts"].append(conflict)
            if incoming.get("data_conflict"):
                current["data_conflict"] = True
            for conflict in incoming.get("score_conflicts") or []:
                if conflict not in current["score_conflicts"]:
                    current["score_conflicts"].append(conflict)

            conflicted_fields = {
                item.get("field") for item in current.get("stat_conflicts", [])
                if isinstance(item, dict)
            }
            for field in metric_fields:
                if field in conflicted_fields:
                    current[field] = None
                    continue
                old_value = current.get(field)
                new_value = incoming.get(field)
                if old_value is None and new_value is not None:
                    current[field] = new_value
                elif old_value is not None and new_value is not None and old_value != new_value:
                    # A disagreement is unknown; never keep an arbitrary provider value.
                    current[field] = None
                    conflict = {"field": field, "values": sorted({old_value, new_value})}
                    if conflict not in current["stat_conflicts"]:
                        current["stat_conflicts"].append(conflict)

            old_first = current.get("first_goal_side")
            new_first = incoming.get("first_goal_side")
            if not current.get("first_goal_known") and incoming.get("first_goal_known"):
                current["first_goal_side"] = new_first
                current["first_goal_known"] = True
            elif current.get("first_goal_known") and incoming.get("first_goal_known") and old_first != new_first:
                current.setdefault("stat_conflicts", []).append({
                    "field": "first_goal_side", "kept": old_first, "other": new_first,
                })

            if not current.get("competition") or current.get("competition") == "Competición no identificada":
                current["competition"] = incoming.get("competition") or current.get("competition")

            for list_field in ("sources", "source_checks", "source_urls"):
                values = current.setdefault(list_field, [])
                for value in incoming.get(list_field) or []:
                    if value not in values:
                        values.append(value)

            if current.get("verification_level") in (None, "", "single-public-source") and incoming.get("verification_level"):
                current["verification_level"] = incoming["verification_level"]

    # The combined-card metric is safely derivable only when a provider
    # published both yellow and red counts for that team. Never assume a
    # missing red-card value means zero.
    for row in merged.values():
        conflicts = {
            item.get("field") for item in row.get("stat_conflicts", [])
            if isinstance(item, dict)
        }
        if "cards_home" not in conflicts and row.get("cards_home") is None:
            yellow, red = row.get("yellow_home"), row.get("red_home")
            if yellow is not None and red is not None:
                row["cards_home"] = yellow + red
        if "cards_away" not in conflicts and row.get("cards_away") is None:
            yellow, red = row.get("yellow_away"), row.get("red_away")
            if yellow is not None and red is not None:
                row["cards_away"] = yellow + red

    return sorted(merged.values(), key=lambda row: row.get("date") or "", reverse=True)


def match_day_distance(first: Any, second: Any) -> int | None:
    try:
        return abs((date.fromisoformat(str(first)) - date.fromisoformat(str(second))).days)
    except (TypeError, ValueError):
        return None


STAT_PAIR_FIELDS = (
    "shots_home", "shots_away", "sot_home", "sot_away",
    "corners_home", "corners_away", "yellow_home", "yellow_away",
    "red_home", "red_away", "cards_home", "cards_away",
    "fouls_home", "fouls_away", "offsides_home", "offsides_away",
    "saves_home", "saves_away", "tackles_home", "tackles_away",
    "possession_home", "possession_away", "passes_home", "passes_away",
    "accurate_passes_home", "accurate_passes_away",
    "goal_kicks_home", "goal_kicks_away", "throw_ins_home", "throw_ins_away",
    "crosses_home", "crosses_away", "free_kicks_home", "free_kicks_away",
)
STAT_CATEGORY_FIELDS = {
    "shots": ("shots_home", "shots_away"),
    "shots_on_target": ("sot_home", "sot_away"),
    "corners": ("corners_home", "corners_away"),
    "yellow_cards": ("yellow_home", "yellow_away"),
    "red_cards": ("red_home", "red_away"),
    "total_cards": ("cards_home", "cards_away"),
    "fouls": ("fouls_home", "fouls_away"),
    "offsides": ("offsides_home", "offsides_away"),
    "saves": ("saves_home", "saves_away"),
    "tackles": ("tackles_home", "tackles_away"),
    "possession": ("possession_home", "possession_away"),
    "passes": ("passes_home", "passes_away"),
    "accurate_passes": ("accurate_passes_home", "accurate_passes_away"),
    "goal_kicks": ("goal_kicks_home", "goal_kicks_away"),
    "throw_ins": ("throw_ins_home", "throw_ins_away"),
    "crosses": ("crosses_home", "crosses_away"),
    "free_kicks": ("free_kicks_home", "free_kicks_away"),
}


def same_fixture_teams_and_date(
    first: dict[str, Any], second: dict[str, Any], max_days: int = 1
) -> bool:
    """Match a fixture identity independent of the published score."""
    if not (
        same_team(first.get("home"), second.get("home"))
        and same_team(first.get("away"), second.get("away"))
    ):
        return False
    delta = match_day_distance(first.get("date"), second.get("date"))
    return delta is not None and delta <= max_days


def same_fixture_result(first: dict[str, Any], second: dict[str, Any], max_days: int = 1) -> bool:
    """Match two provider rows only when oriented teams and final score agree."""
    if not (
        same_team(first.get("home"), second.get("home"))
        and same_team(first.get("away"), second.get("away"))
        and first.get("home_goals") == second.get("home_goals")
        and first.get("away_goals") == second.get("away_goals")
    ):
        return False
    delta = match_day_distance(first.get("date"), second.get("date"))
    return delta is not None and delta <= max_days


def enrich_matches_from_pool(
    targets: list[dict[str, Any]],
    pool: list[dict[str, Any]],
    max_days: int = 1,
) -> list[dict[str, Any]]:
    """Attach stats only from a unique fixture with identical teams and score."""
    output = []
    for target in targets or []:
        base = dict(target)
        candidates = [
            row for row in pool or []
            if row is not target
            and not row.get("data_conflict", False)
            and same_fixture_result(base, row, max_days=max_days)
            and any(row.get(field) is not None for field in STAT_PAIR_FIELDS)
        ]
        if candidates:
            distances = [
                match_day_distance(base.get("date"), row.get("date"))
                for row in candidates
            ]
            nearest = min(value for value in distances if value is not None)
            selected = [
                row for row, distance in zip(candidates, distances)
                if distance == nearest
            ]
            aligned = []
            for candidate in selected:
                copy = dict(candidate)
                copy["date"] = base["date"]
                aligned.append(copy)
            base = merge_matches([[base], aligned])[0]
        output.append(base)
    return sorted(output, key=lambda row: row.get("date") or "", reverse=True)


def stats_categories_coverage(rows: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    """Counts matches where both team values are available for each category."""
    total = len(rows or [])
    coverage = {}
    for category, fields in STAT_CATEGORY_FIELDS.items():
        available = sum(
            1 for row in rows or []
            if row.get(fields[0]) is not None and row.get(fields[1]) is not None
        )
        coverage[category] = {"available": available, "total": total}
    return coverage


def public_match_stats_needed(row: dict[str, Any]) -> bool:
    available = sum(
        1 for fields in STAT_CATEGORY_FIELDS.values()
        if row.get(fields[0]) is not None and row.get(fields[1]) is not None
    )
    return available < len(STAT_CATEGORY_FIELDS)


def team_rows(rows: list[dict[str, Any]], team: str) -> list[dict[str, Any]]:
    """Return the non-conflicting fixtures involving a team, newest first."""
    selected = [
        row for row in rows or []
        if isinstance(row, dict)
        and not row.get("data_conflict", False)
        and (same_team(team, row.get("home")) or same_team(team, row.get("away")))
    ]
    return sorted(selected, key=lambda row: row.get("date") or "", reverse=True)


def team_view(row: dict[str, Any], team: str) -> dict[str, Any]:
    """Orient a raw home/away fixture from the requested team's perspective.

    A total statistic is only exposed when both sides have a value; missing
    opponent statistics are never treated as zero.
    """
    is_home = same_team(team, row.get("home"))
    is_away = same_team(team, row.get("away"))
    if not is_home and not is_away:
        raise ValueError(f"{team!r} does not participate in this fixture.")

    own_side = "home" if is_home else "away"
    opponent_side = "away" if is_home else "home"
    own_goals = row["home_goals"] if is_home else row["away_goals"]
    opponent_goals = row["away_goals"] if is_home else row["home_goals"]
    if own_goals > opponent_goals:
        result = "V"
    elif own_goals < opponent_goals:
        result = "D"
    else:
        result = "E"

    def side_value(stat: str, side: str):
        return row.get(f"{stat}_{side}")

    def total_value(stat: str):
        home_value = row.get(f"{stat}_home")
        away_value = row.get(f"{stat}_away")
        if home_value is None or away_value is None:
            return None
        return home_value + away_value

    first_goal_known = bool(row.get("first_goal_known", False))
    first_goal_side = row.get("first_goal_side")
    return {
        **row,
        "team_side": own_side,
        "opponent": row["away"] if is_home else row["home"],
        "team_goals": own_goals,
        "opponent_goals": opponent_goals,
        "total_goals": own_goals + opponent_goals,
        "result": result,
        "both_teams_scored": own_goals > 0 and opponent_goals > 0,
        "clean_sheet": opponent_goals == 0,
        "conceded_goal": opponent_goals > 0,
        "team_first_to_score": (
            first_goal_side == own_side if first_goal_known else None
        ),
        "team_first_to_concede": (
            first_goal_side == opponent_side if first_goal_known else None
        ),
        "team_shots": side_value("shots", own_side),
        "opponent_shots": side_value("shots", opponent_side),
        "total_shots": total_value("shots"),
        "team_sot": side_value("sot", own_side),
        "opponent_sot": side_value("sot", opponent_side),
        "total_sot": total_value("sot"),
        "team_corners": side_value("corners", own_side),
        "opponent_corners": side_value("corners", opponent_side),
        "total_corners": total_value("corners"),
        "team_yellow": side_value("yellow", own_side),
        "opponent_yellow": side_value("yellow", opponent_side),
        "total_yellow": total_value("yellow"),
        "team_red": side_value("red", own_side),
        "opponent_red": side_value("red", opponent_side),
        "total_red": total_value("red"),
        "team_cards": side_value("cards", own_side),
        "opponent_cards": side_value("cards", opponent_side),
        "total_cards": total_value("cards"),
        "team_fouls": side_value("fouls", own_side),
        "opponent_fouls": side_value("fouls", opponent_side),
        "total_fouls": total_value("fouls"),
        "team_offsides": side_value("offsides", own_side),
        "opponent_offsides": side_value("offsides", opponent_side),
        "total_offsides": total_value("offsides"),
        "team_saves": side_value("saves", own_side),
        "opponent_saves": side_value("saves", opponent_side),
        "total_saves": total_value("saves"),
        "team_tackles": side_value("tackles", own_side),
        "opponent_tackles": side_value("tackles", opponent_side),
        "total_tackles": total_value("tackles"),
        "team_possession": side_value("possession", own_side),
        "opponent_possession": side_value("possession", opponent_side),
        "team_passes": side_value("passes", own_side),
        "opponent_passes": side_value("passes", opponent_side),
        "total_passes": total_value("passes"),
        "team_accurate_passes": side_value("accurate_passes", own_side),
        "opponent_accurate_passes": side_value("accurate_passes", opponent_side),
        "total_accurate_passes": total_value("accurate_passes"),
        "team_goal_kicks": side_value("goal_kicks", own_side),
        "opponent_goal_kicks": side_value("goal_kicks", opponent_side),
        "total_goal_kicks": total_value("goal_kicks"),
        "team_throw_ins": side_value("throw_ins", own_side),
        "opponent_throw_ins": side_value("throw_ins", opponent_side),
        "total_throw_ins": total_value("throw_ins"),
        "team_crosses": side_value("crosses", own_side),
        "opponent_crosses": side_value("crosses", opponent_side),
        "total_crosses": total_value("crosses"),
        "team_free_kicks": side_value("free_kicks", own_side),
        "opponent_free_kicks": side_value("free_kicks", opponent_side),
        "total_free_kicks": total_value("free_kicks"),
    }


def stats_coverage_requires_broad_fallback(rows: list[dict[str, Any]], team: str) -> bool:
    """Return True when core recent-form statistics are too sparse for a report."""
    sample = team_rows(rows or [], team)[:10]
    if len(sample) < 5:
        return False
    coverage = stats_categories_coverage([team_view(row, team) for row in sample])
    required = max(3, (len(sample) * 7 + 9) // 10)
    # Red cards are uncommon and frequently omitted. Trigger on volume metrics.
    return any(
        int((coverage.get(category) or {}).get("available") or 0) < required
        for category in ("shots", "shots_on_target", "corners", "yellow_cards")
    )


def _h2h_metric_row(group: str, label: str, rows: list[dict[str, Any]], getter, predicate) -> dict[str, Any]:
    """Summarize a H2H event without treating unpublished values as failures."""
    ordered = sorted(rows or [], key=lambda row: row.get("date") or "", reverse=True)
    values = []
    for row in ordered:
        value = getter(row)
        if value is not None:
            values.append(bool(predicate(value)))
    hits, available = sum(values), len(values)
    streak = None
    if ordered:
        streak = 0
        for index, row in enumerate(ordered):
            value = getter(row)
            if value is None:
                if index == 0:
                    streak = None
                break
            if predicate(value):
                streak += 1
            else:
                break
    return {
        "group": group, "label": label, "hits": hits, "available": available,
        "total": len(ordered),
        "percentage": round(hits / available * 100, 1) if available else None,
        "current_streak": streak, "streak_unit": "partidos",
    }


def build_h2h_summary(home_name: str, away_name: str, h2h_rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Create three-year H2H frequencies, current streaks and averages."""
    rows = sorted(
        [row for row in (h2h_rows or []) if not row.get("data_conflict", False)],
        key=lambda row: row.get("date") or "", reverse=True,
    )
    home_views = {match_key(row): team_view(row, home_name) for row in rows}
    away_views = {match_key(row): team_view(row, away_name) for row in rows}
    metrics: list[dict[str, Any]] = []

    def add(group: str, label: str, getter, predicate=lambda value: bool(value)):
        metrics.append(_h2h_metric_row(group, label, rows, getter, predicate))

    add("Goles", "Más de 0,5 goles", lambda row: row["home_goals"] + row["away_goals"], lambda value: value > 0)
    add("Goles", "Más de 1,5 goles", lambda row: row["home_goals"] + row["away_goals"], lambda value: value > 1)
    add("Goles", "Más de 2,5 goles", lambda row: row["home_goals"] + row["away_goals"], lambda value: value > 2)
    add("Goles", "Más de 3,5 goles", lambda row: row["home_goals"] + row["away_goals"], lambda value: value > 3)
    add("Goles", "Menos de 3,5 goles", lambda row: row["home_goals"] + row["away_goals"], lambda value: value < 4)
    add("Goles", "Menos de 4,5 goles", lambda row: row["home_goals"] + row["away_goals"], lambda value: value < 5)
    add("Ambos equipos", "Ambos equipos marcan", lambda row: row["home_goals"] > 0 and row["away_goals"] > 0)
    add("Ambos equipos", "Ambos equipos no marcan", lambda row: row["home_goals"] == 0 or row["away_goals"] == 0)

    for team_name, view_map in ((home_name, home_views), (away_name, away_views)):
        add("Rendimiento por equipo", f"{team_name}: marca +0,5 goles",
            lambda row, mapping=view_map: mapping[match_key(row)]["team_goals"], lambda value: value > 0)
        add("Rendimiento por equipo", f"{team_name}: no deja su portería a cero",
            lambda row, mapping=view_map: mapping[match_key(row)]["conceded_goal"])
        add("Rendimiento por equipo", f"{team_name}: deja su portería a cero",
            lambda row, mapping=view_map: mapping[match_key(row)]["clean_sheet"])
        add("Primer gol", f"{team_name}: marca primero",
            lambda row, mapping=view_map: (
                mapping[match_key(row)]["team_first_to_score"]
                if row.get("first_goal_known")
                and row.get("first_goal_side") in {"home", "away"}
                and row.get("home_goals", 0) + row.get("away_goals", 0) > 0
                else None
            ))

    add("Resultado", f"{home_name} gana", lambda row: home_views[match_key(row)]["result"], lambda value: value == "V")
    add("Resultado", "Empate", lambda row: home_views[match_key(row)]["result"], lambda value: value == "E")
    add("Resultado", f"{away_name} gana", lambda row: away_views[match_key(row)]["result"], lambda value: value == "V")
    add("Resultado", f"{home_name} o empate (1X)", lambda row: home_views[match_key(row)]["result"], lambda value: value in {"V", "E"})
    add("Resultado", f"{away_name} o empate (X2)", lambda row: away_views[match_key(row)]["result"], lambda value: value in {"V", "E"})

    def total_stat(stat: str):
        def getter(row):
            first, second = row.get(f"{stat}_home"), row.get(f"{stat}_away")
            return first + second if first is not None and second is not None else None
        return getter

    for threshold in (2.5, 3.5, 4.5, 5.5):
        add("Tarjetas", f"Más de {str(threshold).replace('.', ',')} amarillas",
            total_stat("yellow"), lambda value, line=threshold: value > line)
    add("Tarjetas", "Al menos una tarjeta roja", total_stat("red"), lambda value: value > 0)
    for threshold in (2.5, 3.5, 4.5, 5.5, 6.5):
        add("Tarjetas", f"Más de {str(threshold).replace('.', ',')} tarjetas totales",
            total_stat("cards"), lambda value, line=threshold: value > line)
    for threshold in (6.5, 7.5, 8.5, 9.5, 10.5):
        add("Córners", f"Más de {str(threshold).replace('.', ',')} córners",
            total_stat("corners"), lambda value, line=threshold: value > line)
    for threshold in (15.5, 17.5, 19.5, 21.5, 23.5):
        add("Tiros", f"Más de {str(threshold).replace('.', ',')} tiros totales",
            total_stat("shots"), lambda value, line=threshold: value > line)
    for threshold in (3.5, 5.5, 7.5, 9.5):
        add("Tiros a puerta", f"Más de {str(threshold).replace('.', ',')} tiros a puerta totales",
            total_stat("sot"), lambda value, line=threshold: value > line)

    def halftime_result(row, team_name):
        first, second = row.get("ht_home"), row.get("ht_away")
        if first is None or second is None:
            return None
        own, opponent = (first, second) if same_team(team_name, row.get("home")) else (second, first)
        return "V" if own > opponent else "D" if own < opponent else "E"

    add("Primer tiempo", f"{home_name} gana el primer tiempo",
        lambda row: halftime_result(row, home_name), lambda value: value == "V")
    add("Primer tiempo", "Empate al descanso",
        lambda row: halftime_result(row, home_name), lambda value: value == "E")
    add("Primer tiempo", f"{away_name} gana el primer tiempo",
        lambda row: halftime_result(row, away_name), lambda value: value == "V")

    def average_row(label: str, getter):
        values = [getter(row) for row in rows]
        values = [value for value in values if value is not None]
        return {
            "label": label,
            "average": round(sum(values) / len(values), 2) if values else None,
            "available": len(values), "total": len(rows),
        }

    averages = [
        average_row("Goles totales", lambda row: row["home_goals"] + row["away_goals"]),
        average_row("Córners totales", total_stat("corners")),
        average_row("Amarillas totales", total_stat("yellow")),
        average_row("Rojas totales", total_stat("red")),
        average_row("Tarjetas totales", total_stat("cards")),
        average_row("Tiros totales", total_stat("shots")),
        average_row("Tiros a puerta totales", total_stat("sot")),
        average_row("Faltas totales", total_stat("fouls")),
        average_row("Fuera de juego total", total_stat("offsides")),
        average_row("Atajadas totales", total_stat("saves")),
        average_row("Entradas totales", total_stat("tackles")),
        average_row("Pases totales", total_stat("passes")),
        average_row("Pases precisos totales", total_stat("accurate_passes")),
        average_row("Saques de meta totales", total_stat("goal_kicks")),
        average_row("Saques de banda totales", total_stat("throw_ins")),
        average_row("Centros totales", total_stat("crosses")),
        average_row("Tiros libres totales", total_stat("free_kicks")),
        average_row("Posesión media del local", lambda row: row.get("possession_home")),
        average_row("Posesión media del visitante", lambda row: row.get("possession_away")),
    ]
    return {
        "match_count": len(rows), "metrics": metrics, "averages": averages,
        "stats_coverage": stats_categories_coverage(rows),
        "first_match_date": rows[-1]["date"] if rows else None,
        "latest_match_date": rows[0]["date"] if rows else None,
    }


def _wilson_lower_percent(hits: int, total: int, z: float = 1.2815515655446004) -> float | None:
    """80% Wilson lower confidence bound for a historical hit rate."""
    if total <= 0:
        return None
    proportion = hits / total
    z2 = z * z
    denominator = 1 + z2 / total
    centre = proportion + z2 / (2 * total)
    margin = z * ((proportion * (1 - proportion) / total) + (z2 / (4 * total * total))) ** 0.5
    return max(0.0, min(100.0, (centre - margin) / denominator * 100))


def build_best_picks(
    home_name: str,
    away_name: str,
    home_last: list[dict[str, Any]],
    away_last: list[dict[str, Any]],
    h2h_rows: list[dict[str, Any]],
    max_picks: int = 5,
) -> list[dict[str, Any]]:
    """Rank markets by cross-evidence: team output vs opponent resistance + H2H.

    fit_index_percent is an interpretable evidence score, not a calibrated
    probability. Unpublished statistics are excluded from each sample.
    """
    if len(home_last or []) < 5 or len(away_last or []) < 5:
        return []

    home_views = [team_view(row, home_name) for row in home_last if not row.get("data_conflict", False)]
    away_views = [team_view(row, away_name) for row in away_last if not row.get("data_conflict", False)]
    h2h_home = [team_view(row, home_name) for row in h2h_rows or [] if not row.get("data_conflict", False)]
    h2h_away = [team_view(row, away_name) for row in h2h_rows or [] if not row.get("data_conflict", False)]
    candidates: list[dict[str, Any]] = []

    def component(name, rows, getter, predicate, weight, scope, minimum=5):
        observations = []
        for row in rows or []:
            value = getter(row)
            if value is not None:
                observations.append((str(row.get("date") or ""), bool(predicate(value))))
        observations.sort(key=lambda item: item[0], reverse=True)
        if len(observations) < minimum:
            return None
        time_weights = [0.94 ** index for index in range(len(observations))]
        total_weight = sum(time_weights)
        weighted_hits = sum(
            time_weights[index] for index, (_day, success) in enumerate(observations) if success
        )
        hits = sum(1 for _day, success in observations if success)
        sample_size = len(observations)
        adjusted = (weighted_hits + 2.0) / (total_weight + 4.0) * 100
        return {
            "name": name,
            "hits": hits,
            "sample_size": sample_size,
            "observed_percent": round(hits / sample_size * 100, 1),
            "adjusted_percent": round(adjusted, 1),
            "weight": weight,
            "reliability": round(min(1.0, sample_size / 8.0), 3),
            "scope": scope,
        }

    def selected_venue(rows, venue):
        venue_rows = [row for row in rows if row.get("team_side") == venue]
        if len(venue_rows) >= 5:
            return venue_rows, "solo partidos como " + ("local" if venue == "home" else "visitante")
        return rows, "últimos partidos disponibles (todas las sedes)"

    home_attack_rows, home_attack_scope = selected_venue(home_views, "home")
    away_attack_rows, away_attack_scope = selected_venue(away_views, "away")
    away_defence_rows, away_defence_scope = selected_venue(away_views, "away")
    home_defence_rows, home_defence_scope = selected_venue(home_views, "home")

    def make_candidate(family, market, components, required, reason, hard_counter=None):
        included = [item for item in components if item is not None]
        by_name = {item["name"]: item for item in included}
        if any(name not in by_name for name in required):
            return
        if hard_counter:
            opposing_signal = by_name.get(hard_counter[0])
            if opposing_signal and opposing_signal["adjusted_percent"] < hard_counter[1]:
                return
        weights = [item["weight"] * item["reliability"] for item in included]
        weight_total = sum(weights)
        if weight_total <= 0:
            return
        fit_index = sum(
            item["adjusted_percent"] * weights[index]
            for index, item in enumerate(included)
        ) / weight_total
        if fit_index < 60:
            return
        supporting = [
            item for item in included if item["adjusted_percent"] >= 60
        ]
        counter = [
            item for item in included if item["adjusted_percent"] < 45
        ]
        if not supporting:
            return
        avg_n = sum(item["sample_size"] for item in included) / len(included)
        quality = "Alta" if len(included) >= 3 and avg_n >= 8 else "Media"
        support_text = [
            f'{item["name"]}: {item["hits"]}/{item["sample_size"]} ({item["observed_percent"]}%)'
            for item in supporting
        ]
        counter_text = [
            f'{item["name"]}: {item["hits"]}/{item["sample_size"]} ({item["observed_percent"]}%)'
            for item in counter
        ]
        explanation = [reason]
        if support_text:
            explanation.append("A favor: " + "; ".join(support_text) + ".")
        if counter_text:
            explanation.append("En contra: " + "; ".join(counter_text) + ".")
        if any(item["name"].startswith("Defensa rival ") for item in counter):
            explanation.append(
                "La defensa rival contradice la tendencia ofensiva y penaliza el índice."
            )
        if not any(item["name"].startswith("H2H") for item in included):
            explanation.append("No se recuperó una muestra H2H verificable suficiente para este mercado.")
        recent_sizes = [
            item["sample_size"] for item in included if not item["name"].startswith("H2H")
        ]
        h2h_sizes = [
            item["sample_size"] for item in included if item["name"].startswith("H2H")
        ]
        candidates.append({
            "family": family,
            "market": market,
            "fit_index_percent": round(fit_index),
            "fit_label": "Muy consistente" if fit_index >= 75 else "Favorable" if fit_index >= 68 else "Mixto",
            "evidence_quality": quality,
            "sample_size": min(recent_sizes, default=0),
            "components": included,
            "supporting_evidence": support_text,
            "counter_evidence": counter_text,
            "explanation": " ".join(explanation),
            "recent_matches_used": sum(recent_sizes),
            "h2h_matches_used": max(h2h_sizes, default=0),
            "method": "Índice de ajuste ponderado: rendimiento propio, resistencia del rival y H2H; los partidos más recientes pesan más.",
            "availability_note": "Mercado habitual; confirmar que la línea exacta esté disponible en tu casa de apuestas.",
        })

    # Team goals: the attack rate alone is insufficient. The rival must also
    # concede the same number of goals often enough to support that line.
    for team_name, opponent_name, own_rows, opponent_rows, own_h2h, own_venue, opp_venue in (
        (home_name, away_name, home_views, away_views, h2h_home, "home", "away"),
        (away_name, home_name, away_views, home_views, h2h_away, "away", "home"),
    ):
        own_selected, own_scope = selected_venue(own_rows, own_venue)
        opp_selected, opp_scope = selected_venue(opponent_rows, opp_venue)
        for line_name, predicate in (
            ("más de 0,5", lambda value: value >= 1),
            ("más de 1,5", lambda value: value >= 2),
            ("más de 2,5", lambda value: value >= 3),
            ("menos de 2,5", lambda value: value <= 2),
            ("menos de 3,5", lambda value: value <= 3),
        ):
            attack_name = f"Ataque {team_name}"
            defence_name = f"Defensa rival {opponent_name} (goles concedidos)"
            components = [
                component(attack_name, own_selected,
                    lambda row: row.get("team_goals"), predicate, 0.45, own_scope),
                component(defence_name, opp_selected,
                    lambda row: row.get("opponent_goals"), predicate, 0.40, opp_scope),
                component(f"H2H {team_name}", own_h2h,
                    lambda row: row.get("team_goals"), predicate, 0.15,
                    "enfrentamientos directos de los últimos tres años", minimum=1),
            ]
            make_candidate(
                f"goles_equipo_{norm(team_name)}",
                f"{team_name} {line_name} goles",
                components,
                (attack_name, defence_name),
                f"Se contrasta la frecuencia con la que {team_name} alcanza esta línea con la frecuencia con la que {opponent_name} concede esos goles; se prioriza la sede comparable cuando hay cinco partidos.",
                (defence_name, 35.0) if line_name.startswith("más de") else None,
            )

    # Both teams to score: compare each side's attack with the opponent's concessions.
    btts_yes = [
        component("Ataque local marca", home_views, lambda row: row.get("team_goals"), lambda value: value >= 1, .20, "últimos partidos del local"),
        component("Defensa visitante concede", away_defence_rows, lambda row: row.get("opponent_goals"), lambda value: value >= 1, .20, away_defence_scope),
        component("Ataque visitante marca", away_views, lambda row: row.get("team_goals"), lambda value: value >= 1, .20, "últimos partidos del visitante"),
        component("Defensa local concede", home_defence_rows, lambda row: row.get("opponent_goals"), lambda value: value >= 1, .20, home_defence_scope),
        component("H2H ambos marcan", h2h_rows, lambda row: row.get("home_goals", 0) > 0 and row.get("away_goals", 0) > 0, bool, .20, "H2H de los últimos tres años", minimum=1),
    ]
    make_candidate(
        "ambos", "Ambos equipos marcan: Sí", btts_yes,
        ("Ataque local marca", "Defensa visitante concede", "Ataque visitante marca", "Defensa local concede"),
        "Se contrastan los dos ataques con las concesiones de ambas defensas y se revisa el H2H.",
    )
    btts_no = [
        component("Ataque local no marca", home_views, lambda row: row.get("team_goals"), lambda value: value == 0, .20, "últimos partidos del local"),
        component("Defensa visitante deja portería a cero", away_defence_rows, lambda row: row.get("opponent_goals"), lambda value: value == 0, .20, away_defence_scope),
        component("Ataque visitante no marca", away_views, lambda row: row.get("team_goals"), lambda value: value == 0, .20, "últimos partidos del visitante"),
        component("Defensa local deja portería a cero", home_defence_rows, lambda row: row.get("opponent_goals"), lambda value: value == 0, .20, home_defence_scope),
        component("H2H ambos no marcan", h2h_rows, lambda row: row.get("home_goals", 0) == 0 or row.get("away_goals", 0) == 0, bool, .20, "H2H de los últimos tres años", minimum=1),
    ]
    make_candidate(
        "ambos", "Ambos equipos marcan: No", btts_no,
        ("Ataque local no marca", "Defensa visitante deja portería a cero", "Ataque visitante no marca", "Defensa local deja portería a cero"),
        "Se comprueba si ambos equipos fallan al marcar y si las defensas suelen mantener la portería a cero.",
    )

    # Match goals: both teams' total-goal profiles are compared with H2H totals.
    for market, predicate in (
        ("Más de 0,5 goles", lambda value: value >= 1),
        ("Más de 1,5 goles", lambda value: value >= 2),
        ("Más de 2,5 goles", lambda value: value >= 3),
        ("Más de 3,5 goles", lambda value: value >= 4),
        ("Menos de 3,5 goles", lambda value: value <= 3),
        ("Menos de 4,5 goles", lambda value: value <= 4),
    ):
        home_name_key = "Partidos del local · goles totales"
        away_name_key = "Partidos del visitante · goles totales"
        components = [
            component(home_name_key, home_views, lambda row: row.get("total_goals"), predicate, .40, "últimos partidos del local"),
            component(away_name_key, away_views, lambda row: row.get("total_goals"), predicate, .40, "últimos partidos del visitante"),
            component("H2H · goles totales", h2h_rows,
                lambda row: row.get("home_goals", 0) + row.get("away_goals", 0), predicate, .20,
                "H2H de los últimos tres años", minimum=1),
        ]
        make_candidate(
            "goles_totales", market, components, (home_name_key, away_name_key),
            "La línea se contrasta con los totales de ambos equipos y los enfrentamientos directos.",
        )

    # Double chance: the selected team should avoid defeats while the opponent
    # has a meaningful recent loss rate.
    for team_name, opponent_name, own_rows, opponent_rows, own_h2h, market in (
        (home_name, away_name, home_views, away_views, h2h_home, f"1X · {home_name} o empate"),
        (away_name, home_name, away_views, home_views, h2h_away, f"X2 · {away_name} o empate"),
    ):
        own_key, opp_key = f"{team_name} evita perder", f"{opponent_name} pierde"
        components = [
            component(own_key, own_rows, lambda row: row.get("result"), lambda value: value in {"V", "E"}, .45, "últimos partidos del equipo"),
            component(opp_key, opponent_rows, lambda row: row.get("result"), lambda value: value == "D", .40, "últimos partidos del rival"),
            component(f"H2H {team_name} no pierde", own_h2h, lambda row: row.get("result"), lambda value: value in {"V", "E"}, .15, "H2H de los últimos tres años", minimum=1),
        ]
        make_candidate(
            f"doble_chance_{norm(team_name)}", market, components, (own_key, opp_key),
            "Se compara la capacidad del equipo para evitar derrotas con la frecuencia con la que el rival pierde; el H2H sirve como contraste.",
        )

    # First-goal markets: unknown first-scorer events and 0-0 are not losses.
    for team_name, opponent_name, own_rows, opponent_rows, own_h2h in (
        (home_name, away_name, home_views, away_views, h2h_home),
        (away_name, home_name, away_views, home_views, h2h_away),
    ):
        own_known = [row for row in own_rows if row.get("team_first_to_score") is not None]
        opp_known = [row for row in opponent_rows if row.get("team_first_to_concede") is not None]
        h2h_known = [row for row in own_h2h if row.get("team_first_to_score") is not None]
        own_key, opp_key = f"{team_name} marca primero", f"{opponent_name} concede primero"
        components = [
            component(own_key, own_known, lambda row: row.get("team_first_to_score"), bool, .45, "partidos con primer gol conocido"),
            component(opp_key, opp_known, lambda row: row.get("team_first_to_concede"), bool, .40, "partidos con primer gol conocido del rival"),
            component(f"H2H {team_name} marca primero", h2h_known, lambda row: row.get("team_first_to_score"), bool, .15, "H2H de los últimos tres años", minimum=1),
        ]
        make_candidate(
            f"primer_gol_{norm(team_name)}", f"{team_name} marca primero",
            components, (own_key, opp_key),
            "Solo se usan partidos con primer gol identificable; los 0-0 y los eventos sin registro se excluyen.",
        )

    # Aggregate markets must also account for the opponent's resistance.
    stat_markets = (
        ("córners", "Córners", "total_corners", "team_corners", "opponent_corners", (6.5, 7.5, 8.5, 9.5, 10.5)),
        ("tarjetas", "Amarillas", "total_yellow", "team_yellow", None, (1.5, 2.5, 3.5, 4.5, 5.5)),
        ("tarjetas_totales", "Tarjetas totales", "total_cards", "team_cards", None, (2.5, 3.5, 4.5, 5.5, 6.5)),
        ("tiros", "Tiros", "total_shots", "team_shots", "opponent_shots", (15.5, 17.5, 19.5, 21.5, 23.5)),
        ("tiros a puerta", "Tiros a puerta", "total_sot", "team_sot", "opponent_sot", (3.5, 5.5, 7.5, 9.5)),
    )
    stat_raw_fields = {
        "total_corners": ("corners_home", "corners_away"),
        "total_yellow": ("yellow_home", "yellow_away"),
        "total_cards": ("cards_home", "cards_away"),
        "total_shots": ("shots_home", "shots_away"),
        "total_sot": ("sot_home", "sot_away"),
    }
    def raw_total(row, field):
        home_field, away_field = stat_raw_fields[field]
        first, second = row.get(home_field), row.get(away_field)
        return first + second if first is not None and second is not None else None

    for family, label, field, attack_field, conceded_field, thresholds in stat_markets:
        for threshold in thresholds:
            h2h_component = component(
                f"H2H · {label}", h2h_rows,
                lambda row, key=field: raw_total(row, key),
                lambda value, line=threshold: value > line,
                .20, "H2H de los últimos tres años", minimum=1,
            )
            if conceded_field:
                half_line = threshold / 2
                attack_home = f"Ataque del local · {label}"
                defence_away = f"Defensa visitante · {label} concedidos"
                attack_away = f"Ataque del visitante · {label}"
                defence_home = f"Defensa local · {label} concedidos"
                components = [
                    component(attack_home, home_views,
                        lambda row, key=attack_field: row.get(key),
                        lambda value, line=half_line: value > line,
                        .20, "ataque reciente del local"),
                    component(defence_away, away_views,
                        lambda row, key=conceded_field: row.get(key),
                        lambda value, line=half_line: value > line,
                        .20, "lo que concede el visitante"),
                    component(attack_away, away_views,
                        lambda row, key=attack_field: row.get(key),
                        lambda value, line=half_line: value > line,
                        .20, "ataque reciente del visitante"),
                    component(defence_home, home_views,
                        lambda row, key=conceded_field: row.get(key),
                        lambda value, line=half_line: value > line,
                        .20, "lo que concede el local"),
                    h2h_component,
                ]
                required = (attack_home, defence_away, attack_away, defence_home)
            else:
                home_key = f"{label} del local"
                away_key = f"{label} del visitante"
                half_line = threshold / 2
                components = [
                    component(home_key, home_views,
                        lambda row, key=attack_field: row.get(key),
                        lambda value, line=half_line: value > line,
                        .40, "frecuencia reciente del local"),
                    component(away_key, away_views,
                        lambda row, key=attack_field: row.get(key),
                        lambda value, line=half_line: value > line,
                        .40, "frecuencia reciente del visitante"),
                    h2h_component,
                ]
                required = (home_key, away_key)
            make_candidate(
                family, f"Más de {str(threshold).replace('.', ',')} {label.lower()} totales",
                components, required,
                f"Se contrasta la producción de ambos equipos con lo que cada rival suele conceder. "
                "El H2H se incorpora cuando existe una estadística publicada para el enfrentamiento.",
            )

    # Under lines are evaluated separately with the same attack/defence/H2H
    # evidence requirement; missing match stats are excluded, never coerced to zero.
    under_stat_markets = (
        ("córners", "Córners", "total_corners", (9.5, 10.5, 11.5, 12.5, 13.5)),
        ("tarjetas", "Amarillas", "total_yellow", (3.5, 4.5, 5.5, 6.5)),
        ("tarjetas_totales", "Tarjetas totales", "total_cards", (3.5, 4.5, 5.5, 6.5, 7.5)),
        ("tiros", "Tiros", "total_shots", (19.5, 21.5, 23.5, 25.5, 27.5)),
        ("tiros a puerta", "Tiros a puerta", "total_sot", (5.5, 7.5, 9.5, 11.5)),
    )
    for family, label, field, thresholds in under_stat_markets:
        for threshold in thresholds:
            h2h_component = component(
                f"H2H · {label}", h2h_rows,
                lambda row, key=field: raw_total(row, key),
                lambda value, line=threshold: value < line,
                .20, "H2H de los últimos tres años", minimum=1,
            )
            home_key = f"Partidos del local · {label}"
            away_key = f"Partidos del visitante · {label}"
            components = [
                component(home_key, home_views,
                    lambda row, key=field: row.get(key),
                    lambda value, line=threshold: value < line,
                    .40, "últimos partidos del local"),
                component(away_key, away_views,
                    lambda row, key=field: row.get(key),
                    lambda value, line=threshold: value < line,
                    .40, "últimos partidos del visitante"),
                h2h_component,
            ]
            make_candidate(
                family, f"Menos de {str(threshold).replace('.', ',')} {label.lower()} totales",
                components, (home_key, away_key),
                "Se comparan las frecuencias por separado de ambos equipos y se exige que el H2H disponible no contradiga la línea.",
            )


    # Team-specific shots/corners markets must pass BOTH the team's attacking
    # frequency and the opponent's defensive concession frequency. A 9/10
    # attack trend is rejected when the opponent rarely allows that threshold.
    team_stat_markets = (
        ("córners", "team_corners", "opponent_corners", (2.5, 3.5, 4.5, 5.5)),
        ("tiros", "team_shots", "opponent_shots", (7.5, 9.5, 11.5, 13.5)),
        ("tiros a puerta", "team_sot", "opponent_sot", (1.5, 2.5, 3.5, 4.5)),
    )
    for team_name, opponent_name, own_rows, opponent_rows, own_h2h, own_venue, opp_venue in (
        (home_name, away_name, home_views, away_views, h2h_home, "home", "away"),
        (away_name, home_name, away_views, home_views, h2h_away, "away", "home"),
    ):
        own_selected, own_scope = selected_venue(own_rows, own_venue)
        opponent_selected, opponent_scope = selected_venue(opponent_rows, opp_venue)
        for label, attack_field, conceded_field, thresholds in team_stat_markets:
            attack_key = f"Ataque {team_name} · {label}"
            defence_key = f"Defensa rival {opponent_name} · {label} concedidos"
            h2h_key = f"H2H {team_name} · {label}"
            for threshold in thresholds:
                components = [
                    component(
                        attack_key, own_selected,
                        lambda row, key=attack_field: row.get(key),
                        lambda value, line=threshold: value > line,
                        .42, own_scope,
                    ),
                    component(
                        defence_key, opponent_selected,
                        lambda row, key=conceded_field: row.get(key),
                        lambda value, line=threshold: value > line,
                        .38, opponent_scope,
                    ),
                    component(
                        h2h_key, own_h2h,
                        lambda row, key=attack_field: row.get(key),
                        lambda value, line=threshold: value > line,
                        .20, "H2H de los últimos tres años",
                        minimum=1,
                    ),
                ]
                make_candidate(
                    f"{label}_equipo_{norm(team_name)}",
                    f"{team_name} más de {str(threshold).replace('.', ',')} {label}",
                    components,
                    (attack_key, defence_key),
                    f"Se exige que {team_name} supere esta línea con frecuencia y que {opponent_name} también la conceda. "
                    "El H2H aporta un tercer contraste cuando hay datos publicados.",
                    (defence_key, 35.0),
                )

    # Yellow-card props and team discipline are checked from both sides:
    # the team's own card rate versus the opponent's tendency to concede cards.
    for team_name, opponent_name, own_rows, opponent_rows, own_h2h, own_venue, opp_venue in (
        (home_name, away_name, home_views, away_views, h2h_home, "home", "away"),
        (away_name, home_name, away_views, home_views, h2h_away, "away", "home"),
    ):
        own_selected, own_scope = selected_venue(own_rows, own_venue)
        opponent_selected, opponent_scope = selected_venue(opponent_rows, opp_venue)
        yellow_attack = f"Tarjetas de {team_name} · amarillas"
        yellow_conceded = f"Tarjetas que concede {opponent_name} · amarillas"
        for threshold in (0.5, 1.5, 2.5, 3.5):
            components = [
                component(
                    yellow_attack, own_selected,
                    lambda row: row.get("team_yellow"),
                    lambda value, line=threshold: value > line,
                    .42, own_scope,
                ),
                component(
                    yellow_conceded, opponent_selected,
                    lambda row: row.get("opponent_yellow"),
                    lambda value, line=threshold: value > line,
                    .38, opponent_scope,
                ),
                component(
                    f"H2H {team_name} · amarillas",
                    own_h2h, lambda row: row.get("team_yellow"),
                    lambda value, line=threshold: value > line,
                    .20, "H2H de los últimos tres años", minimum=1,
                ),
            ]
            make_candidate(
                f"amarillas_equipo_{norm(team_name)}",
                f"{team_name} más de {str(threshold).replace('.', ',')} tarjetas amarillas",
                components,
                (yellow_attack, yellow_conceded),
                f"Se compara la frecuencia de amarillas de {team_name} con las tarjetas que suelen recibir los rivales de {opponent_name}; el H2H aporta un contraste de baja ponderación si hay partidos disponibles.",
                (yellow_conceded, 35.0),
            )

        no_red_key = f"{team_name} no recibe roja"
        opponent_red_key = f"{opponent_name} no provoca rojas"
        no_red_components = [
            component(
                no_red_key, own_selected,
                lambda row: row.get("team_red"),
                lambda value: value == 0,
                .45, own_scope,
            ),
            component(
                opponent_red_key, opponent_selected,
                lambda row: row.get("opponent_red"),
                lambda value: value == 0,
                .40, opponent_scope,
            ),
            component(
                f"H2H {team_name} sin roja", own_h2h,
                lambda row: row.get("team_red"),
                lambda value: value == 0,
                .15, "H2H de los últimos tres años", minimum=1,
            ),
        ]
        make_candidate(
            f"sin_roja_equipo_{norm(team_name)}",
            f"{team_name} no recibe tarjeta roja",
            no_red_components,
            (no_red_key, opponent_red_key),
            "Se contrasta la disciplina reciente del equipo con la frecuencia con la que el rival genera expulsiones a sus adversarios.",
        )

    red_components = [
        component("Sin roja en partidos del local", home_views, lambda row: row.get("total_red"), lambda value: value == 0, .40, "últimos partidos del local"),
        component("Sin roja en partidos del visitante", away_views, lambda row: row.get("total_red"), lambda value: value == 0, .40, "últimos partidos del visitante"),
        component("H2H sin rojas", h2h_rows, lambda row: raw_total(row, "total_red") if "total_red" in stat_raw_fields else (
            row.get("red_home") + row.get("red_away")
            if row.get("red_home") is not None and row.get("red_away") is not None else None
        ), lambda value: value == 0, .20, "H2H de los últimos tres años", minimum=1),
    ]
    make_candidate(
        "tarjetas", "No habrá tarjeta roja", red_components,
        ("Sin roja en partidos del local", "Sin roja en partidos del visitante"),
        "La ausencia de rojas se calcula únicamente con partidos que sí publican el registro de tarjetas.",
    )

    best_by_family = {}
    for candidate in candidates:
        current = best_by_family.get(candidate["family"])
        key = (
            candidate["fit_index_percent"],
            candidate["evidence_quality"] == "Alta",
            candidate["recent_matches_used"] + candidate["h2h_matches_used"],
        )
        current_key = (
            current["fit_index_percent"], current["evidence_quality"] == "Alta",
            current["recent_matches_used"] + current["h2h_matches_used"],
        ) if current else None
        if current is None or key > current_key:
            best_by_family[candidate["family"]] = candidate
    ranked = sorted(
        best_by_family.values(),
        key=lambda item: (
            -item["fit_index_percent"],
            0 if item["evidence_quality"] == "Alta" else 1,
            -(item["recent_matches_used"] + item["h2h_matches_used"]),
            item["market"],
        ),
    )[:max(0, min(20, int(max_picks)))]
    for index, pick in enumerate(ranked, start=1):
        pick["rank"] = index
    return ranked

def make_match(
    *,
    date_value: Any,
    home: Any,
    away: Any,
    gh: Any,
    ga: Any,
    hth: Any = None,
    hta: Any = None,
    competition: str = "",
    source: str = "",
    shots_h: Any = None,
    shots_a: Any = None,
    sot_h: Any = None,
    sot_a: Any = None,
    corners_h: Any = None,
    corners_a: Any = None,
    yellow_h: Any = None,
    yellow_a: Any = None,
    red_h: Any = None,
    red_a: Any = None,
    cards_h: Any = None,
    cards_a: Any = None,
    fouls_h: Any = None,
    fouls_a: Any = None,
    offsides_h: Any = None,
    offsides_a: Any = None,
    saves_h: Any = None,
    saves_a: Any = None,
    tackles_h: Any = None,
    tackles_a: Any = None,
    possession_h: Any = None,
    possession_a: Any = None,
    passes_h: Any = None,
    passes_a: Any = None,
    accurate_passes_h: Any = None,
    accurate_passes_a: Any = None,
    goal_kicks_h: Any = None,
    goal_kicks_a: Any = None,
    throw_ins_h: Any = None,
    throw_ins_a: Any = None,
    crosses_h: Any = None,
    crosses_a: Any = None,
    free_kicks_h: Any = None,
    free_kicks_a: Any = None,
    first_goal_side: str | None = None,
    first_goal_known: bool = False,
) -> dict[str, Any] | None:
    d = parse_date(date_value)
    h, a = str(home or "").strip(), str(away or "").strip()
    home_goals, away_goals = parse_int(gh), parse_int(ga)
    if not d or not h or not a or home_goals is None or away_goals is None:
        return None
    return {
        "date": d, "home": h, "away": a,
        "home_goals": home_goals, "away_goals": away_goals,
        "ht_home": parse_int(hth), "ht_away": parse_int(hta),
        "shots_home": parse_int(shots_h), "shots_away": parse_int(shots_a),
        "sot_home": parse_int(sot_h), "sot_away": parse_int(sot_a),
        "corners_home": parse_int(corners_h), "corners_away": parse_int(corners_a),
        "yellow_home": parse_int(yellow_h), "yellow_away": parse_int(yellow_a),
        "red_home": parse_int(red_h), "red_away": parse_int(red_a),
        "cards_home": parse_int(cards_h), "cards_away": parse_int(cards_a),
        "fouls_home": parse_int(fouls_h), "fouls_away": parse_int(fouls_a),
        "offsides_home": parse_int(offsides_h), "offsides_away": parse_int(offsides_a),
        "saves_home": parse_int(saves_h), "saves_away": parse_int(saves_a),
        "tackles_home": parse_int(tackles_h), "tackles_away": parse_int(tackles_a),
        "possession_home": parse_percentage(possession_h), "possession_away": parse_percentage(possession_a),
        "passes_home": parse_int(passes_h), "passes_away": parse_int(passes_a),
        "accurate_passes_home": parse_int(accurate_passes_h), "accurate_passes_away": parse_int(accurate_passes_a),
        "goal_kicks_home": parse_int(goal_kicks_h), "goal_kicks_away": parse_int(goal_kicks_a),
        "throw_ins_home": parse_int(throw_ins_h), "throw_ins_away": parse_int(throw_ins_a),
        "crosses_home": parse_int(crosses_h), "crosses_away": parse_int(crosses_a),
        "free_kicks_home": parse_int(free_kicks_h), "free_kicks_away": parse_int(free_kicks_a),
        "first_goal_side": first_goal_side,
        "first_goal_known": bool(first_goal_known),
        "competition": competition or "Competición no identificada",
        "sources": [source] if source else [],
        "data_conflict": False,
        "score_conflicts": [],
    }

def first_goal_map(goal_rows: list[dict[str, str]]) -> dict[tuple[str, str, str], str | None]:
    buckets: dict[tuple[str, str, str], list[dict[str, str]]] = defaultdict(list)
    for row in goal_rows:
        key = (parse_date(row.get("date")) or "", norm(row.get("home")), norm(row.get("away")))
        if key[0]:
            buckets[key].append(row)
    out: dict[tuple[str, str, str], str | None] = {}
    for key, rows in buckets.items():
        def minute(row):
            try:
                return float(row.get("minute") or 9999)
            except ValueError:
                return 9999
        rows.sort(key=minute)
        first = rows[0]
        sh, sa = parse_int(first.get("score_home")), parse_int(first.get("score_away"))
        if sh is not None and sa is not None:
            if sh > sa:
                out[key] = "home"
            elif sa > sh:
                out[key] = "away"
            else:
                out[key] = None
    return out

async def load_football_charts(
    teams: tuple[str, ...] | list[str] | None = None,
) -> list[dict[str, Any]]:
    """Load historical fixtures, retaining only clubs needed for this report."""
    text = await get_text(FOOTBALL_CHARTS_CSV, ttl_hours=24)
    output = []
    for row in iter_csv_rows(text):
        if not fixture_in_requested_teams(
            {"home": row.get("home_team"), "away": row.get("away_team")}, teams
        ):
            continue
        result = row.get("ft_result") or ""
        if ":" in result:
            try:
                gh, ga = [int(x) for x in result.split(":", 1)]
            except ValueError:
                gh, ga = parse_int(row.get("home_goals")), parse_int(row.get("away_goals"))
        else:
            gh, ga = parse_int(row.get("home_goals")), parse_int(row.get("away_goals"))
        halftime = row.get("ht_result") or ""
        hth = halftime.split(":")[0] if ":" in halftime else None
        hta = halftime.split(":")[1] if ":" in halftime else None
        match = make_match(
            date_value=row.get("match_date"), home=row.get("home_team"), away=row.get("away_team"),
            gh=gh, ga=ga, hth=hth, hta=hta,
            competition=f'{row.get("country") or ""} · {row.get("league_name") or row.get("league") or ""}',
            source="Football Charts 2023–2026",
            first_goal_known=(gh == 0 and ga == 0),
        )
        if match:
            match["_country"] = row.get("country") or ""
            match["_league_name"] = row.get("league_name") or ""
            output.append(match)
    return output

def league_codes_for_team(history_rows: list[dict[str, Any]], team: str) -> set[str]:
    codes = set()
    for row in history_rows:
        if same_team(team, row["home"]) or same_team(team, row["away"]):
            key = (norm(row.get("_country")), norm(row.get("_league_name")))
            code = FD_MAP.get(key)
            if code:
                codes.add(code)
    # Fallback league routing for well-known clubs missing from the seed provider.
    if norm(team) in {"sevilla", "sevilla fc"}:
        codes.add("SP1")
    if norm(team) in {"malaga", "malaga cf"}:
        codes.add("SP2")
    return codes

async def load_football_data(
    codes: set[str],
    teams: tuple[str, ...] | list[str] | None = None,
) -> list[dict[str, Any]]:
    """Read public league CSVs concurrently but retain only requested clubs."""
    if not codes:
        return []
    urls = [
        (code, season, FOOTBALL_DATA_BASE.format(season=season, league=code))
        for code in sorted(codes) for season in SEASONS_FD
    ]
    sem = asyncio.Semaphore(4)

    async def fetch_one(code: str, season: str, url: str):
        async with sem:
            try:
                return code, season, url, await get_text(url, ttl_hours=24), None
            except Exception as exc:
                return code, season, url, None, type(exc).__name__

    tasks = [
        asyncio.create_task(fetch_one(code, season, url))
        for code, season, url in urls
    ]
    output = []
    for task in asyncio.as_completed(tasks):
        code, season, url, body, error = await task
        if not body:
            continue
        for row in iter_csv_rows(body):
            if not fixture_in_requested_teams(
                {"home": row.get("HomeTeam"), "away": row.get("AwayTeam")}, teams
            ):
                continue
            ht = parse_int(row.get("HTHG"))
            at = parse_int(row.get("HTAG"))
            gh = parse_int(row.get("FTHG"))
            ga = parse_int(row.get("FTAG"))
            first_side = None
            first_known = False
            if gh == 0 and ga == 0:
                first_known = True
            elif ht is not None and at is not None and ((ht > 0 and at == 0) or (at > 0 and ht == 0)):
                first_side = "home" if ht > 0 else "away"
                first_known = True
            match = make_match(
                date_value=row.get("Date"), home=row.get("HomeTeam"), away=row.get("AwayTeam"),
                gh=gh, ga=ga, hth=ht, hta=at,
                competition=f"Football-data {code} {season}",
                source="football-data.co.uk 2021–2026",
                shots_h=row.get("HS"), shots_a=row.get("AS"),
                sot_h=row.get("HST"), sot_a=row.get("AST"),
                corners_h=row.get("HC"), corners_a=row.get("AC"),
                yellow_h=row.get("HY"), yellow_a=row.get("AY"),
                red_h=row.get("HR"), red_a=row.get("AR"),
                first_goal_side=first_side, first_goal_known=first_known,
            )
            if match:
                output.append(match)
        del body
    return output

def open_matchday_season_code(today: date | None = None) -> str:
    current = today or date.today()
    start_year = current.year if current.month >= 8 else current.year - 1
    return f"{str(start_year)[-2:]}{str(start_year + 1)[-2:]}"


def open_matchday_folders_for_analysis(
    league_codes: set[str],
    team_matches: list[dict[str, Any]],
) -> list[str]:
    selected_codes = set(league_codes or set())
    folders = {
        OPEN_MATCHDAY_CODE_FOLDERS[code]
        for code in selected_codes
        if code in OPEN_MATCHDAY_CODE_FOLDERS
    }
    for code in selected_codes:
        folders.update(OPEN_MATCHDAY_CODE_EXTRA_FOLDERS.get(code, set()))
    for row in team_matches or []:
        competition = norm(row.get("competition"))
        for name, folder in OPEN_MATCHDAY_EXTRA_FOLDERS.items():
            if name in competition:
                folders.add(folder)
    return sorted(folders)


async def load_open_matchday_current_season(
    league_codes: set[str],
    team_matches: list[dict[str, Any]],
    teams: tuple[str, ...] | list[str] | None = None,
) -> tuple[list[dict[str, Any]], list[str], dict[str, Any]]:
    """Load relevant current-season CSVs and discard unrelated clubs immediately."""
    season = open_matchday_season_code()
    folders = open_matchday_folders_for_analysis(league_codes, team_matches)
    if not folders:
        return [], [], {"season": season, "files_requested": 0, "files_loaded": 0, "rows": 0}
    semaphore = asyncio.Semaphore(4)

    async def fetch(folder: str):
        url = f"{OPEN_MATCHDAY_RAW_BASE}/{folder}/results_{season}.csv"
        async with semaphore:
            try:
                return folder, url, await get_text(url, ttl_hours=12), None
            except Exception as exc:
                return folder, url, None, type(exc).__name__

    tasks = [asyncio.create_task(fetch(folder)) for folder in folders]
    output: list[dict[str, Any]] = []
    errors: list[str] = []
    loaded = 0
    for task in asyncio.as_completed(tasks):
        folder, url, body, error = await task
        if not body:
            errors.append(f"open-matchday {folder}: {error or 'sin datos'}")
            continue
        loaded += 1
        source_url = (
            url.replace("raw.githubusercontent.com", "github.com")
            .replace("/master/", "/blob/master/")
        )
        for source_row in iter_csv_rows(body):
            if not fixture_in_requested_teams(source_row, teams):
                continue
            match = make_match(
                date_value=source_row.get("date"),
                home=source_row.get("home"),
                away=source_row.get("away"),
                gh=source_row.get("ft_home"),
                ga=source_row.get("ft_away"),
                hth=source_row.get("ht_home"),
                hta=source_row.get("ht_away"),
                competition=folder.split("/", 1)[-1].replace("_", " "),
                source=f'open-matchday ({source_row.get("source") or "public CSV"})',
                shots_h=source_row.get("home_shots"),
                shots_a=source_row.get("away_shots"),
                sot_h=source_row.get("home_target"),
                sot_a=source_row.get("away_target"),
                corners_h=source_row.get("home_corners"),
                corners_a=source_row.get("away_corners"),
                yellow_h=source_row.get("home_yellow"),
                yellow_a=source_row.get("away_yellow"),
                red_h=source_row.get("home_red"),
                red_a=source_row.get("away_red"),
            )
            if not match:
                continue
            match["source_urls"] = [source_url]
            match["source_checks"] = ["open-matchday CSV · temporada actual"]
            match["verification_level"] = "open-matchday current-season result"
            match["stats_provider"] = source_row.get("source") or "open-matchday"
            output.append(match)
        del body

    details = {
        "season": season,
        "folders": folders,
        "files_requested": len(folders),
        "files_loaded": loaded,
        "files_failed": len(errors),
        "rows": len(output),
        "scope": "requested teams only" if teams else "selected current-season competitions",
    }
    return sorted(output, key=lambda row: row["date"], reverse=True), errors, details


async def load_open_matchday_all_current_season(
    teams: tuple[str, ...] | list[str] | None = None,
) -> tuple[list[dict[str, Any]], list[str], dict[str, Any]]:
    """Stream the public season index; retain only requested clubs, not 75 full leagues."""
    season = open_matchday_season_code()
    errors: list[str] = []
    try:
        index_text = await get_text(OPEN_MATCHDAY_INDEX_URL, ttl_hours=12)
    except Exception as exc:
        return [], [f"open-matchday index: {type(exc).__name__}"], {
            "season": season, "files_requested": 0, "files_loaded": 0, "rows": 0,
        }
    folders = sorted(set(re.findall(
        r"(?m)^\|\s*\x60([^\x60]+)\x60\s*\|\s*",
        index_text or "",
    )))
    if not folders:
        errors.append("open-matchday: no se pudieron leer las carpetas del índice de competiciones.")
        return [], errors, {
            "season": season, "files_requested": 0, "files_loaded": 0, "rows": 0,
        }

    semaphore = asyncio.Semaphore(4)

    async def fetch(folder: str):
        url = f"{OPEN_MATCHDAY_RAW_BASE}/data/{folder}/results_{season}.csv"
        async with semaphore:
            try:
                return folder, url, await get_text(url, ttl_hours=12), None
            except Exception as exc:
                return folder, url, None, type(exc).__name__

    tasks = [asyncio.create_task(fetch(folder)) for folder in folders]
    output: list[dict[str, Any]] = []
    loaded = 0
    failed = []
    for task in asyncio.as_completed(tasks):
        folder, url, body, error = await task
        if not body:
            failed.append(f"{folder}: {error or 'sin respuesta'}")
            continue
        loaded += 1
        source_url = (
            url.replace("raw.githubusercontent.com", "github.com")
            .replace("/master/", "/blob/master/")
        )
        for source_row in iter_csv_rows(body):
            if not fixture_in_requested_teams(source_row, teams):
                continue
            match = make_match(
                date_value=source_row.get("date"),
                home=source_row.get("home"),
                away=source_row.get("away"),
                gh=source_row.get("ft_home"),
                ga=source_row.get("ft_away"),
                hth=source_row.get("ht_home"),
                hta=source_row.get("ht_away"),
                competition=folder.replace("_", " "),
                source=f'open-matchday ({source_row.get("source") or "public CSV"})',
                shots_h=source_row.get("home_shots"),
                shots_a=source_row.get("away_shots"),
                sot_h=source_row.get("home_target"),
                sot_a=source_row.get("away_target"),
                corners_h=source_row.get("home_corners"),
                corners_a=source_row.get("away_corners"),
                yellow_h=source_row.get("home_yellow"),
                yellow_a=source_row.get("away_yellow"),
                red_h=source_row.get("home_red"),
                red_a=source_row.get("away_red"),
            )
            if not match:
                continue
            match["source_urls"] = [source_url]
            match["source_checks"] = ["open-matchday current-season registry CSV"]
            match["verification_level"] = "public current-season results CSV"
            match["stats_provider"] = source_row.get("source") or "open-matchday"
            output.append(match)
        del body

    if failed:
        errors.append(
            f"open-matchday: {len(failed)}/{len(folders)} archivos no disponibles; "
            + "; ".join(failed[:8])
        )
    details = {
        "season": season,
        "files_requested": len(folders),
        "files_loaded": loaded,
        "files_failed": len(failed),
        "rows": len(output),
        "scope": "requested teams only" if teams else "all indexed current-season competitions",
    }
    return sorted(output, key=lambda row: row["date"] or "", reverse=True), errors, details

def current_official_team_rows(
    rows: list[dict[str, Any]],
    team: str,
    limit: int = 10,
) -> list[dict[str, Any]]:
    """Selects the newest verified current-season official match rows for a club."""
    team_matches = []
    for row in rows or []:
        if row.get("data_conflict", False):
            continue
        if not (same_team(row.get("home"), team) or same_team(row.get("away"), team)):
            continue
        competition = norm(row.get("competition"))
        if any(word in competition for word in ("friendly", "amistoso", "club friendly")):
            continue
        if not row.get("date") or not row.get("home") or not row.get("away"):
            continue
        if row.get("home_goals") is None or row.get("away_goals") is None:
            continue
        team_matches.append(row)
    merged = merge_matches([team_matches])
    return sorted(merged, key=lambda row: row.get("date") or "", reverse=True)[:limit]




class HTMLTableCollector(HTMLParser):
    """Extracts simple HTML tables without adding a third-party dependency."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tables = []
        self.depth = 0
        self.table = None
        self.row = None
        self.cell = None
        self.skip_depth = 0

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in {"script", "style", "noscript"}:
            self.skip_depth += 1
            return
        if self.skip_depth:
            return
        if tag == "table":
            self.depth += 1
            if self.depth == 1:
                self.table = []
        elif self.depth == 1 and tag == "tr":
            self.row = []
        elif self.depth == 1 and tag in {"td", "th"}:
            self.cell = []
        elif self.depth == 1 and tag == "br" and self.cell is not None:
            self.cell.append(" ")
        elif self.depth == 1 and tag == "img" and self.cell is not None:
            values = dict(attrs)
            label = values.get("alt") or values.get("title")
            if label:
                self.cell.append(label + " ")

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in {"script", "style", "noscript"} and self.skip_depth:
            self.skip_depth -= 1
            return
        if self.skip_depth:
            return
        if self.depth == 1 and tag in {"td", "th"} and self.cell is not None:
            value = re.sub(r"\s+", " ", "".join(self.cell)).strip()
            if self.row is not None:
                self.row.append(value)
            self.cell = None
        elif self.depth == 1 and tag == "tr":
            if self.row and self.table is not None:
                self.table.append(self.row)
            self.row = None
        elif tag == "table" and self.depth:
            self.depth -= 1
            if self.depth == 0 and self.table is not None:
                if self.table:
                    self.tables.append(self.table)
                self.table = None

    def handle_data(self, data):
        if not self.skip_depth and self.cell is not None:
            self.cell.append(data)


def extract_html_tables(page: str) -> list[list[list[str]]]:
    parser = HTMLTableCollector()
    parser.feed(page or "")
    return parser.tables


def find_game_table(tables: list[list[list[str]]]):
    for table in tables:
        for header_index, row in enumerate(table[:12]):
            heads = [norm(value) for value in row]
            date_index = next((i for i, h in enumerate(heads) if h in {"date", "match date"}), None)
            opponent_index = next((i for i, h in enumerate(heads) if h in {"opponent", "opposition"}), None)
            score_index = next((i for i, h in enumerate(heads) if h in {"score", "result"}), None)
            if date_index is not None and opponent_index is not None and score_index is not None:
                return table, header_index, heads, date_index, opponent_index, score_index
    return None


def parse_score_pair(value: Any) -> tuple[int | None, int | None]:
    match = re.search(r"(?<!\d)(\d+)\s*[-–:]\s*(\d+)(?!\d)", str(value or ""))
    if not match:
        return None, None
    return int(match.group(1)), int(match.group(2))


def statz_slug(team: str) -> str:
    overrides = {
        "abha saudi club": "abha",
        "al kholood saudi club": "al-kholood",
        "al draih": "al-diraiyah",
        "al qadsiah": "al-qadsiah",
        "al taawon": "al-taawoun",
        "al taee": "al-taee",
        "al orobah": "al-orobah",
        "neom": "neom-sc",
        "barcelona": "fc-barcelona",
        "fc barcelona": "fc-barcelona",
        "barca": "fc-barcelona",
    }
    normalized = norm(team)
    return overrides.get(normalized, normalized.replace(" ", "-"))


def statz_side_and_opponent(value: str) -> tuple[str | None, str]:
    raw = str(value or "").strip()
    match = re.search(r"\(([HA])\)\s*$", raw, re.IGNORECASE)
    if not match:
        return None, raw
    side = match.group(1).upper()
    opponent = re.sub(r"\s*\([HA]\)\s*$", "", raw, flags=re.IGNORECASE).strip()
    return side, opponent


class HTMLTextCollector(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "noscript", "svg"}:
            self.skip += 1

    def handle_endtag(self, tag):
        if tag in {"script", "style", "noscript", "svg"} and self.skip:
            self.skip -= 1

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def html_text(page: str) -> str:
    parser = HTMLTextCollector()
    parser.feed(page or "")
    return re.sub(r"\s+", " ", " ".join(parser.parts)).strip()


def extract_statz_page_meta(team: str, page: str) -> dict[str, Any]:
    plain = html_text(page)
    updated_date = None
    updated = re.search(r"\bUpdated\s+(\d{1,2}\s+[A-Za-z]+\s+\d{4})", plain, re.IGNORECASE)
    if updated:
        updated_date = parse_date(updated.group(1))

    fixture = re.search(
        r"\bplay\s+(.+?)\s+on\s+(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)\s+"
        r"(\d{1,2}\s+[A-Za-z]+\s+\d{4})(?:\s+at\s+(\d{1,2}:\d{2}))?",
        plain,
        re.IGNORECASE,
    )
    next_fixture = None
    if fixture:
        opponent_text = fixture.group(1).strip(" ,.")
        fixture_date = parse_date(fixture.group(2))
        venue_text = norm(opponent_text)
        is_home = "home" in venue_text or "at home" in venue_text
        is_away = "away" in venue_text
        opponent = re.sub(
            r"\b(?:at home|home|away|at)\b", " ", opponent_text, flags=re.IGNORECASE
        )
        opponent = re.sub(r"\s+", " ", opponent).strip(" ,.")
        if fixture_date and opponent:
            fixture_links = re.findall(r"""href=["']([^"']*/h2h/[^"']+)["']""", page, re.IGNORECASE)
            fixture_url = None
            for link in fixture_links:
                absolute = link if link.startswith("http") else "https://statz.ai" + link
                slug = urlparse(absolute).path.lower()
                if statz_slug(team) in slug and statz_slug(opponent) in slug:
                    fixture_url = absolute
                    break
            if not fixture_url and fixture_links:
                link = fixture_links[0]
                fixture_url = link if link.startswith("http") else "https://statz.ai" + link
            next_fixture = {
                "date": fixture_date,
                "opponent": opponent,
                "is_home": is_home and not is_away,
                "team": team,
                "kickoff_uk": fixture.group(3),
                "url": fixture_url,
            }
            if next_fixture["is_home"]:
                next_fixture["home"], next_fixture["away"] = team, opponent
            else:
                next_fixture["home"], next_fixture["away"] = opponent, team
    return {"updated_date": updated_date, "next_fixture": next_fixture}


def unwrap_search_url(href: str) -> str:
    try:
        value = str(href or "").strip()
        if value.startswith("//"):
            value = "https:" + value
        elif value.startswith("/l/?") or value.startswith("/l/??"):
            value = "https://duckduckgo.com" + value
        elif value.startswith("/ck/a?"):
            value = "https://www.bing.com" + value

        parsed = urlparse(value)
        params = parse_qs(parsed.query)
        host = (parsed.hostname or "").lower()
        if "duckduckgo.com" in host and params.get("uddg"):
            return unquote(params["uddg"][0])
        if "google." in host and params.get("q"):
            return unquote(params["q"][0])
        if "bing.com" in host and params.get("u"):
            token = params["u"][0]
            if token.startswith("a1"):
                token = token[2:]
            try:
                padding = "=" * (-len(token) % 4)
                decoded = base64.urlsafe_b64decode(token + padding).decode("utf-8", "ignore")
                if decoded.startswith("http"):
                    return decoded
            except Exception:
                pass
        return value
    except Exception:
        return href


def flexible_team_pattern(team: str) -> str:
    aliases = set(ALIAS_LOOKUP.get(norm(team), frozenset({norm(team)})))
    aliases.add(norm(team))
    patterns = []
    for alias in sorted((value for value in aliases if value), key=len, reverse=True):
        tokens = alias.split()
        patterns.append(
            r"(?<![A-Za-z0-9])"
            + r"[\s\-_]+".join(re.escape(token) for token in tokens)
            + r"(?![A-Za-z0-9])"
        )
    return "(?:" + "|".join(patterns) + ")" if patterns else r"(?!)"


class PublicSearchResultsParser(HTMLParser):
    """Reads ordinary Bing/ DuckDuckGo HTML search-result pages; no API or key."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.entries = []
        self.current = None
        self.item_tag = None
        self.depth = 0
        self.capture = None
        self.capture_tag = None
        self.title_parts = []
        self.snippet_parts = []

    def _finish_capture(self):
        if self.current is None or self.capture is None:
            return
        value = re.sub(r"\s+", " ", " ".join(
            self.title_parts if self.capture == "title" else self.snippet_parts
        )).strip()
        if value:
            key = "title" if self.capture == "title" else "snippet"
            self.current[key] = value
        self.capture = None
        self.capture_tag = None
        self.title_parts = []
        self.snippet_parts = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = set((attrs.get("class") or "").split())
        if self.current is None:
            if (tag == "li" and "b_algo" in classes) or (tag == "div" and "result" in classes):
                self.current = {"url": "", "title": "", "snippet": ""}
                self.item_tag = tag
                self.depth = 1
            return

        if tag in {"div", "li", "article"}:
            self.depth += 1
        if tag == "a":
            href = attrs.get("href", "")
            resolved_href = unwrap_search_url(href) if href.startswith("http") else href
            if resolved_href.startswith("http") and not self.current["url"]:
                self.current["url"] = resolved_href
            if "result__a" in classes and not self.current["title"]:
                self.capture, self.capture_tag = "title", "a"
                self.title_parts = []
            elif "result__snippet" in classes:
                self.capture, self.capture_tag = "snippet", "a"
                self.snippet_parts = []
        if tag == "h2" and not self.current["title"]:
            self.capture, self.capture_tag = "title", "h2"
            self.title_parts = []
        if tag == "p" and not self.current["snippet"]:
            self.capture, self.capture_tag = "snippet", "p"
            self.snippet_parts = []

    def handle_endtag(self, tag):
        if self.current is None:
            return
        if self.capture_tag == tag:
            self._finish_capture()
        if tag in {"div", "li", "article"}:
            self.depth -= 1
            if self.depth <= 0:
                if self.current.get("url") and self.current.get("title"):
                    self.entries.append(self.current)
                self.current = None
                self.item_tag = None
                self.depth = 0

    def handle_data(self, data):
        if self.capture == "title":
            self.title_parts.append(data)
        elif self.capture == "snippet":
            self.snippet_parts.append(data)


def parse_search_results(page: str) -> list[dict[str, str]]:
    parser = PublicSearchResultsParser()
    parser.feed(page or "")
    return parser.entries


def date_mentioned(text: str, date_value: str) -> bool:
    try:
        d = datetime.strptime(date_value, "%Y-%m-%d").date()
    except ValueError:
        return False
    variants = []
    for offset in (-1, 0, 1):
        candidate = d + timedelta(days=offset)
        variants.extend([
            candidate.isoformat(),
            f"{candidate.day} {candidate.strftime('%B %Y')}",
            f"{candidate.day} {candidate.strftime('%b %Y')}",
            f"{candidate.strftime('%B')} {candidate.day}, {candidate.year}",
            f"{candidate.strftime('%b')} {candidate.day}, {candidate.year}",
            f"{candidate.day} {candidate.strftime('%B')}, {candidate.year}",
            candidate.strftime("%d/%m/%Y"),
            candidate.strftime("%d/%m/%y"),
            f"{candidate.day}/{candidate.month}/{candidate.year}",
            f"{candidate.month}/{candidate.day}/{candidate.year}",
            candidate.strftime("%Y/%m/%d"),
        ])
    spanish_months = (
        ("enero", "ene"), ("febrero", "feb"), ("marzo", "mar"),
        ("abril", "abr"), ("mayo", "may"), ("junio", "jun"),
        ("julio", "jul"), ("agosto", "ago"), ("septiembre", "sept"),
        ("octubre", "oct"), ("noviembre", "nov"), ("diciembre", "dic"),
    )
    for offset in (-1, 0, 1):
        candidate = d + timedelta(days=offset)
        for full_name, short_name in spanish_months:
            day, year = candidate.day, candidate.year
            variants.extend([
                f"{day} de {full_name} de {year}",
                f"{day} {full_name} {year}",
                f"{day} {short_name} {year}",
                f"{day} de {full_name}",
                f"{day} {short_name}",
                f"{full_name} {day} de {year}",
            ])
    ntext = norm(text)
    ntext = re.sub(r"\b(\d{1,2})(?:st|nd|rd|th)\b", r"\1", ntext)
    return any(norm(item) in ntext for item in variants)


def extract_oriented_score(text: str, home: str, away: str) -> tuple[int, int] | None:
    """Resolve score in team-score-team and ordered-team-team-score page layouts."""
    raw = re.sub(r"\s+", " ", html_text(text))
    if not raw:
        return None
    h = flexible_team_pattern(home)
    a = flexible_team_pattern(away)
    # A colon pair such as 23:07 is a kick-off time, not a football score.
    # Match separators accepted here are the score-style hyphens only.
    score_matches = list(re.finditer(r"(?<!\d)(\d{1,2})\s*[-–]\s*(\d{1,2})(?!\d)", raw))
    for score in score_matches:
        left = raw[max(0, score.start() - 120):score.start()]
        right = raw[score.end():min(len(raw), score.end() + 120)]
        home_left = list(re.finditer(h, left, re.IGNORECASE))
        away_left = list(re.finditer(a, left, re.IGNORECASE))
        home_right = list(re.finditer(h, right, re.IGNORECASE))
        away_right = list(re.finditer(a, right, re.IGNORECASE))
        if home_left and away_right:
            return int(score.group(1)), int(score.group(2))
        if away_left and home_right:
            return int(score.group(2)), int(score.group(1))
        # Official reports often put both teams before the score:
        # "Real Betis - Como 1907 2-3". Use their order only close to the score.
        if home_left and away_left:
            if home_left[-1].start() < away_left[-1].start():
                return int(score.group(1)), int(score.group(2))
            return int(score.group(2)), int(score.group(1))
        if home_right and away_right:
            if home_right[0].start() < away_right[0].start():
                return int(score.group(1)), int(score.group(2))
            return int(score.group(2)), int(score.group(1))
    labelled = re.search(
        r"(?:full\s*time|fulltime|final\s*score|match\s*finished|finished\s*result|result)\s*[:\-]?\s*"
        r"(\d{1,2})\s*[-–:]\s*(\d{1,2})",
        raw,
        re.IGNORECASE,
    )
    if labelled and re.search(h, raw, re.IGNORECASE) and re.search(a, raw, re.IGNORECASE):
        hpos = re.search(h, raw, re.IGNORECASE).start()
        apos = re.search(a, raw, re.IGNORECASE).start()
        pair = (int(labelled.group(1)), int(labelled.group(2)))
        return pair if hpos < apos else (pair[1], pair[0])
    return None


async def verify_public_fixture(home: str, away: str, match_date: str) -> dict[str, Any]:
    """Requires two independent public HTML sources to agree on a completed result."""
    try:
        d = datetime.strptime(match_date, "%Y-%m-%d").date()
    except ValueError:
        return {"ok": False, "error": "Fecha de partido inválida."}
    date_label = f"{d.day} {d.strftime('%B %Y')}"
    query = f'"{home}" "{away}" "{date_label}" football final score'
    search_urls = [
        "https://www.bing.com/search?q=" + quote_plus(query) + "&count=10",
        "https://html.duckduckgo.com/html/?q=" + quote_plus(query),
    ]
    semaphore = asyncio.Semaphore(4)

    async def fetch(url: str):
        async with semaphore:
            try:
                return url, await get_text(url, ttl_hours=0)
            except Exception:
                return url, None

    search_pages = await asyncio.gather(*(fetch(url) for url in search_urls))
    entries = []
    for _, page in search_pages:
        if page:
            entries.extend(parse_search_results(page))
    unique = {}
    for entry in entries:
        url = entry.get("url", "")
        domain = (urlparse(url).hostname or "").lower()
        if not url.startswith("http") or not domain:
            continue
        if any(x in domain for x in ("bing.com", "duckduckgo.com", "google.com", "statz.ai")):
            continue
        unique[url] = entry

    candidates = list(unique.values())[:10]
    pages_to_fetch = []
    for entry in candidates:
        result_text = entry.get("title", "") + " " + entry.get("snippet", "")
        if date_mentioned(result_text, match_date):
            score = extract_oriented_score(result_text, home, away)
            if score:
                domain = (urlparse(entry["url"]).hostname or "").lower().removeprefix("www.")
                pages_to_fetch.append({
                    "score": score, "domain": domain, "url": entry["url"],
                })

    async def fetch_candidate(entry):
        async with semaphore:
            try:
                return entry, await get_text(entry["url"], ttl_hours=2)
            except Exception:
                return entry, None

    need_page_fetch = [
        item for item in candidates
        if not any(x["url"] == item["url"] for x in pages_to_fetch)
    ][:6]
    fetched_pages = await asyncio.gather(*(fetch_candidate(item) for item in need_page_fetch))
    for entry, page in fetched_pages:
        if not page or not date_mentioned(page, match_date):
            continue
        score = extract_oriented_score(page, home, away)
        if not score:
            continue
        domain = (urlparse(entry["url"]).hostname or "").lower().removeprefix("www.")
        pages_to_fetch.append({"score": score, "domain": domain, "url": entry["url"]})

    by_score: dict[tuple[int, int], dict[str, set[str]]] = {}
    for item in pages_to_fetch:
        bucket = by_score.setdefault(item["score"], {"domains": set(), "urls": set()})
        bucket["domains"].add(item["domain"])
        bucket["urls"].add(item["url"])

    winners = [
        (score, data) for score, data in by_score.items()
        if len(data["domains"]) >= 2
    ]
    if len(winners) == 1:
        score, data = winners[0]
        return {
            "ok": True, "home_goals": score[0], "away_goals": score[1],
            "domains": sorted(data["domains"]), "urls": sorted(data["urls"]),
            "statz_url": None,
        }
    return {
        "ok": False,
        "error": (
            "No se logró consenso entre dos fuentes públicas independientes."
            if not winners else "Las fuentes públicas discrepan entre sí."
        ),
        "reports": [
            {"score": f"{score[0]}-{score[1]}", "domains": sorted(data["domains"])}
            for score, data in by_score.items()
        ],
    }


class MetaDescriptionCollector(HTMLParser):
    """Collects public metadata descriptions that some match pages server-render."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.values = []

    def handle_starttag(self, tag, attrs):
        if tag.lower() != "meta":
            return
        values = {str(key).lower(): str(value or "") for key, value in attrs}
        key = (values.get("name") or values.get("property") or "").lower()
        content = values.get("content", "")
        if content and key in {"description", "og:description", "twitter:description"}:
            self.values.append(content)


def public_match_page_text(page: str) -> str:
    parser = MetaDescriptionCollector()
    try:
        parser.feed(page or "")
    except Exception:
        pass
    visible = html_text(page or "")
    return re.sub(r"\s+", " ", " ".join([visible, *parser.values])).strip()


def extract_labelled_stat_pair(
    text_value: str,
    labels: tuple[str, ...],
 ) -> tuple[int | float, int | float] | None:
    """Finds two values immediately after a statistic label.

    It deliberately does not read number pairs before a label: the preceding
    number can be the away value of the previous statistic (e.g. total shots
    followed immediately by shots on target).
    """
    raw = re.sub(r"\s+", " ", str(text_value or ""))
    matches = []
    for priority, label in enumerate(labels):
        pattern = re.compile(
            rf"(?:^|[^A-Za-z])(?:{label})"
            rf"(?:\s*[:\-]\s*|\s+)"
            rf"((?:\d{{1,3}}(?:[.,]\d{{3}})+|\d{{1,5}}(?:[.,]\d{{1,2}})?))\s*%?"
            rf"(?:\s*[-–:]\s*|\s+)"
            rf"((?:\d{{1,3}}(?:[.,]\d{{3}})+|\d{{1,5}}(?:[.,]\d{{1,2}})?))\s*%?(?!\d)",
            re.IGNORECASE,
        )
        found = pattern.search(raw)
        if found:
            first_value = parse_stat_number(found.group(1))
            second_value = parse_stat_number(found.group(2))
            if first_value is not None and second_value is not None:
                matches.append((found.start(), priority, first_value, second_value))
    if not matches:
        return None
    _, _, first_value, second_value = min(matches, key=lambda item: (item[0], item[1]))
    return first_value, second_value



def extract_stat_pair_near_label(
    text_value: str, labels: tuple[str, ...]
) -> tuple[int | float, int | float] | None:
    """Extract home/away values from either 'Label H A' or 'H | Label | A'."""
    raw = re.sub(r"\s+", " ", str(text_value or ""))
    # Prefer the unambiguous label-first form. A preceding number often belongs
    # to the previous row/metric when an HTML page flattens adjacent cells.
    labelled = extract_labelled_stat_pair(raw, labels)
    if labelled:
        return labelled
    # Some scorecards render three cells as Label | Home | Away.
    # Because this is a single isolated table row, that ordering is unambiguous.
    for label in labels:
        pattern = re.compile(
            rf"(?:^|\|\s*)(?:{label})\s*\|\s*"
            rf"((?:\d{{1,3}}(?:[.,]\d{{3}})+|\d{{1,5}}(?:[.,]\d{{1,2}})?))\s*%?\s*\|\s*"
            rf"((?:\d{{1,3}}(?:[.,]\d{{3}})+|\d{{1,5}}(?:[.,]\d{{1,2}})?))\s*%?(?!\d)",
            re.IGNORECASE,
        )
        found = pattern.search(raw)
        if found:
            first_value = parse_stat_number(found.group(1))
            second_value = parse_stat_number(found.group(2))
            if first_value is not None and second_value is not None:
                return first_value, second_value

    # Other scorecards publish cells in Home | Label | Away order.
    for label in labels:
        pattern = re.compile(
            rf"(?<!\d)((?:\d{{1,3}}(?:[.,]\d{{3}})+|\d{{1,5}}(?:[.,]\d{{1,2}})?))\s*%?"
            rf"(?:\s*\|\s*|\s+)(?:{label})(?:\s*\|\s*|\s+)"
            rf"((?:\d{{1,3}}(?:[.,]\d{{3}})+|\d{{1,5}}(?:[.,]\d{{1,2}})?))\s*%?(?!\d)",
            re.IGNORECASE,
        )
        found = pattern.search(raw)
        if found:
            first_value = parse_stat_number(found.group(1))
            second_value = parse_stat_number(found.group(2))
            if first_value is not None and second_value is not None:
                return first_value, second_value
    return None


def team_mentioned_in_text(team: str, text_value: str) -> bool:
    pattern = flexible_team_pattern(team)
    return bool(pattern and re.search(pattern, text_value or "", re.IGNORECASE))



class StatBlockTextCollector(HTMLParser):
    """Retain individual stat rows so adjacent labels cannot steal each other's numbers."""
    ROW_CLASS = re.compile(
        r"(?:^|[-_ ])(?:stat|stats|metric|row|item|detail)(?:[-_ ]|$)",
        re.IGNORECASE,
    )

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.active = []
        self.stack = []
        self.blocks = []

    def handle_starttag(self, tag, attrs):
        values = {str(key).lower(): str(value or "") for key, value in attrs}
        classes = values.get("class", "")
        capture = (
            tag.lower() in {"tr", "p", "li"}
            or (
                tag.lower() in {"div", "span"}
                and bool(self.ROW_CLASS.search(classes))
            )
        )
        node = {"tag": tag.lower(), "parts": []} if capture else None
        if node is not None:
            self.active.append(node)
        self.stack.append((tag.lower(), node))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_data(self, data):
        for node in self.active:
            node["parts"].append(data)

    def handle_endtag(self, tag):
        tag = tag.lower()
        position = next(
            (index for index in range(len(self.stack) - 1, -1, -1)
             if self.stack[index][0] == tag),
            None,
        )
        if position is None:
            return
        closed = self.stack[position:]
        self.stack = self.stack[:position]
        for _, node in reversed(closed):
            if node is None:
                continue
            if node in self.active:
                self.active.remove(node)
            value = re.sub(r"\s+", " ", " ".join(node["parts"])).strip()
            if value:
                self.blocks.append(value)


def extract_stat_blocks(page: str) -> list[str]:
    parser = StatBlockTextCollector()
    try:
        parser.feed(page or "")
        parser.close()
    except Exception:
        return []
    # Prefer the smallest isolated rows and remove duplicate text snippets.
    ordered = sorted(parser.blocks, key=lambda value: (len(value), value))
    return list(dict.fromkeys(ordered))


def extract_stat_pair_from_public_page(
    page: str, plain_text: str, labels: tuple[str, ...]
) -> tuple[int, int] | None:
    """Read isolated table/HTML rows before considering any flattened page text."""
    for table in extract_html_tables(page or ""):
        for row in table or []:
            row_text = " | ".join(str(cell or "").strip() for cell in row)
            if not row_text.strip():
                continue
            pair = extract_stat_pair_near_label(row_text, labels)
            if pair is not None:
                return pair
    blocks = extract_stat_blocks(page or "")
    for block in blocks:
        pair = extract_stat_pair_near_label(block, labels)
        if pair is not None:
            return pair
    # A page with explicit rows must not be flattened again: doing so can pair
    # the away value from one statistic with the label of the next one.
    if blocks:
        return None
    return extract_stat_pair_near_label(plain_text, labels)


def parse_public_match_stats_page(
    fixture: dict[str, Any],
    page: str,
    source_url: str,
) -> dict[str, Any] | None:
    """Accept public match stats only after teams, date and full-time score match."""
    plain = public_match_page_text(page)
    if not plain:
        return None
    if not team_mentioned_in_text(fixture["home"], plain):
        return None
    if not team_mentioned_in_text(fixture["away"], plain):
        return None
    if not (
        date_mentioned(plain, fixture["date"])
        or date_mentioned(source_url, fixture["date"])
    ):
        return None

    score = extract_oriented_score(plain, fixture["home"], fixture["away"])
    expected = (fixture["home_goals"], fixture["away_goals"])
    if score != expected:
        return None

    pairs = {
        "shots": extract_stat_pair_from_public_page(page, plain, (
            r"total\s+shots?", r"shots?\s+total", r"shots?(?!\s+(?:on\s+target|on\s+goal|off\s+target|blocked))",
            r"total\s+remates?", r"remates?\s+totales?", r"total\s+tiros", r"tiros\s+totales?", r"\btiros\b(?!\s+(?:a\s+puerta|de\s+esquina|de\s+meta|libres))",
            r"tembakan(?!\s+tepat)", r"total\s+attempts?", r"goal\s+attempts?",
            r"tirs?\s+totaux?", r"tirs?(?!\s+cadr[ée]s?)", r"tiri\s+totali", r"tiri(?!\s+in\s+porta)",
            r"remates?(?!\s+(?:a\s+puerta|al\s+arco|a\s+baliza))",
            r"finaliza[cç][aã]o(?:es)?\s+totais?", r"sch[uü]sse(?!\s+aufs?\s+tor)", r"torsch[uü]sse",
        )),
        "sot": extract_stat_pair_from_public_page(page, plain, (
            r"shots?\s+on\s+target", r"shots?\s+on\s+goal", r"on\s+target",
            r"remates?\s+a\s+puerta", r"remates?\s+al\s+arco", r"tiros\s+a\s+puerta",
            r"tembakan\s+tepat\s+sasaran", r"tirs?\s+cadr[ée]s?", r"tiri\s+in\s+porta",
            r"finaliza[cç][aã]o(?:es)?\s+no\s+alvo", r"chutes?\s+no\s+gol",
            r"remates?\s+(?:a\s+baliza|na\s+baliza)", r"sch[uü]sse\s+aufs?\s+tor",
            r"sch[uü]sse\s+auf\s+das\s+tor",
        )),
        "corners": extract_stat_pair_from_public_page(page, plain, (
            r"corners?", r"c[oó]rners?", r"corner\s+kicks?", r"saques?\s+de\s+esquina", r"tiros?\s+de\s+esquina",
            r"sepakan\s+penjuru", r"tendangan\s+penjuru", r"escanteios?", r"pontap[eé]s?\s+de\s+canto",
            r"calci\s+d['’]angolo", r"eckb[aä]lle", r"hoekschoppen",
        )),
        "yellow": extract_stat_pair_from_public_page(page, plain, (
            r"yellow\s+cards?", r"yellowcards?", r"tarjetas\s+amarillas?", r"amarillas?", r"kartu\s+kuning",
            r"cartons?\s+jaunes?", r"cartellini\s+gialli", r"cart[oõ]es?\s+amarelos?", r"gelbe\s+karten?",
            r"sari\s+kart",
        )),
        "red": extract_stat_pair_from_public_page(page, plain, (
            r"red\s+cards?", r"redcards?", r"tarjetas\s+rojas?", r"rojas?", r"kartu\s+merah",
            r"cartons?\s+rouges?", r"cartellini\s+rossi", r"cart[oõ]es?\s+vermelhos?", r"rote\s+karten?",
            r"kirmizi\s+kart",
        )),
        "cards": extract_stat_pair_from_public_page(page, plain, (
            r"total\s+cards?", r"cards?\s+total", r"tarjetas?\s+totales?",
            r"total\s+cart[oõ]es?", r"cart[oõ]es?\s+totais?", r"cartons?\s+au\s+total",
            r"cartellini\s+totali", r"gesamtkarten", r"karten\s+insgesamt",
        )),
        "fouls": extract_stat_pair_from_public_page(page, plain, (
            r"fouls?", r"faltas(?:\s+cometidas)?", r"faute?s?", r"falli",
        )),
        "offsides": extract_stat_pair_from_public_page(page, plain, (
            r"offsides?", r"fuera\s+de\s+juego", r"posiciones?\s+adelantadas?",
            r"impedimentos?",
        )),
        "saves": extract_stat_pair_from_public_page(page, plain, (
            r"saves?", r"atajadas?", r"paradas?", r"arr[eê]ts?", r"parate?",
        )),
        "tackles": extract_stat_pair_from_public_page(page, plain, (
            r"tackles?", r"entradas?", r"tacles?", r"contrasti",
        )),
        "possession": extract_stat_pair_from_public_page(page, plain, (
            r"ball\s+possession\s*%?", r"possession\s*%?", r"posesi[oó]n\s*%?",
            r"posse\s+de\s+bola\s*%?", r"possesso\s+palla\s*%?",
        )),
        "passes": extract_stat_pair_from_public_page(page, plain, (
            r"(?<!accurate\s)passes?", r"(?<!successful\s)passes?", r"pases?", r"passaggi",
        )),
        "accurate_passes": extract_stat_pair_from_public_page(page, plain, (
            r"accurate\s+passes?", r"successful\s+passes?", r"pases\s+precisos?",
            r"passes\s+precisos?", r"passes\s+certos?",
        )),
        "goal_kicks": extract_stat_pair_from_public_page(page, plain, (
            r"goal\s+kicks?", r"saques?\s+de\s+meta", r"tiros?\s+de\s+meta",
        )),
        "throw_ins": extract_stat_pair_from_public_page(page, plain, (
            r"throw[\s-]*ins?", r"saques?\s+de\s+banda", r"lanzamientos?\s+de\s+banda",
        )),
        "crosses": extract_stat_pair_from_public_page(page, plain, (
            r"crosses?", r"centros?",
        )),
        "free_kicks": extract_stat_pair_from_public_page(page, plain, (
            r"free\s+kicks?", r"tiros?\s+libres?", r"cobran[cç]as?\s+de\s+falta",
        )),
    }
    if not any(value is not None for value in pairs.values()):
        return None

    host = (urlparse(source_url).hostname or "fuente pública").lower().removeprefix("www.")
    row = make_match(
        date_value=fixture["date"],
        home=fixture["home"],
        away=fixture["away"],
        gh=fixture["home_goals"],
        ga=fixture["away_goals"],
        competition=fixture.get("competition") or "Enfrentamiento directo",
        source=f"estadísticas públicas de partido ({host})",
        shots_h=pairs["shots"][0] if pairs["shots"] else None,
        shots_a=pairs["shots"][1] if pairs["shots"] else None,
        sot_h=pairs["sot"][0] if pairs["sot"] else None,
        sot_a=pairs["sot"][1] if pairs["sot"] else None,
        corners_h=pairs["corners"][0] if pairs["corners"] else None,
        corners_a=pairs["corners"][1] if pairs["corners"] else None,
        yellow_h=pairs["yellow"][0] if pairs["yellow"] else None,
        yellow_a=pairs["yellow"][1] if pairs["yellow"] else None,
        red_h=pairs["red"][0] if pairs["red"] else None,
        red_a=pairs["red"][1] if pairs["red"] else None,
        cards_h=(
            pairs["yellow"][0] + pairs["red"][0]
            if pairs["yellow"] is not None and pairs["red"] is not None
            else pairs["cards"][0] if pairs["cards"] is not None else None
        ),
        cards_a=(
            pairs["yellow"][1] + pairs["red"][1]
            if pairs["yellow"] is not None and pairs["red"] is not None
            else pairs["cards"][1] if pairs["cards"] is not None else None
        ),
        fouls_h=pairs["fouls"][0] if pairs["fouls"] else None,
        fouls_a=pairs["fouls"][1] if pairs["fouls"] else None,
        offsides_h=pairs["offsides"][0] if pairs["offsides"] else None,
        offsides_a=pairs["offsides"][1] if pairs["offsides"] else None,
        saves_h=pairs["saves"][0] if pairs["saves"] else None,
        saves_a=pairs["saves"][1] if pairs["saves"] else None,
        tackles_h=pairs["tackles"][0] if pairs["tackles"] else None,
        tackles_a=pairs["tackles"][1] if pairs["tackles"] else None,
        possession_h=pairs["possession"][0] if pairs["possession"] else None,
        possession_a=pairs["possession"][1] if pairs["possession"] else None,
        passes_h=pairs["passes"][0] if pairs["passes"] else None,
        passes_a=pairs["passes"][1] if pairs["passes"] else None,
        accurate_passes_h=pairs["accurate_passes"][0] if pairs["accurate_passes"] else None,
        accurate_passes_a=pairs["accurate_passes"][1] if pairs["accurate_passes"] else None,
        goal_kicks_h=pairs["goal_kicks"][0] if pairs["goal_kicks"] else None,
        goal_kicks_a=pairs["goal_kicks"][1] if pairs["goal_kicks"] else None,
        throw_ins_h=pairs["throw_ins"][0] if pairs["throw_ins"] else None,
        throw_ins_a=pairs["throw_ins"][1] if pairs["throw_ins"] else None,
        crosses_h=pairs["crosses"][0] if pairs["crosses"] else None,
        crosses_a=pairs["crosses"][1] if pairs["crosses"] else None,
        free_kicks_h=pairs["free_kicks"][0] if pairs["free_kicks"] else None,
        free_kicks_a=pairs["free_kicks"][1] if pairs["free_kicks"] else None,
    )
    if not row:
        return None
    row["source_urls"] = [source_url]
    row["source_checks"] = [host]
    row["verification_level"] = "public match report · teams/date/score checked"
    return row


MATCH_STATS_DOMAINS = {
    "sportinglife.com", "espn.com", "skysports.com", "tribuna.com",
    "playmakerstats.com", "soccerzz.com", "orcascore.com",
    "totalcorner.com", "iddaakolik.com", "nb-bet.com",
    "soccerway.com", "worldfootball.net", "flashscore.com", "sofascore.com",
    "fotmob.com", "livescore.com", "365scores.com", "besoccer.com", "11v11.com",
    "aiscore.com", "fctables.com", "footystats.org", "scores24.live", "scorebing.com",
    "sportsmole.co.uk", "globalsportsarchive.com", "goal.com", "the-afc.com",
    "statz.ai", "stadiro.com", "pacysports.com", "vjstats.com", "scoutpicks.app",
    "playerstats.football", "footballfallout.com", "bettingodds.com", "footydatalab.com",
    "offsidescores.com", "badiscore.com", "ca2011.com", "ruzeta.com",
    "archivorojiblanco.com", "madridfutebol.com",
}


def is_supported_match_stats_url(url: str) -> bool:
    """Allow only known match-report paths; team/profile pages are not match evidence."""
    parsed = urlparse(str(url or ""))
    host = (parsed.hostname or "").lower().removeprefix("www.")
    path = parsed.path.rstrip("/")
    if parsed.scheme not in {"http", "https"}:
        return False
    if not any(host == domain or host.endswith("." + domain) for domain in MATCH_STATS_DOMAINS):
        return False
    if host == "sportinglife.com" and "/football/live/" not in path:
        return False
    if host == "tribuna.com" and not path.startswith("/match/"):
        return False
    if host == "statz.ai" and not (path.startswith("/h2h/") and path.endswith("/match-report")):
        return False
    if host in {"stadiro.com", "vjstats.com"} and not path.startswith("/matches/"):
        return False
    if host == "pacysports.com" and not path.startswith("/football/match/"):
        return False
    if host == "scoutpicks.app" and not path.startswith("/matches/"):
        return False
    return True


class SearchLinkCollector(HTMLParser):
    """Collects outbound anchors from search HTML even when SERP wrappers change."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links = []
        self.current = None

    def handle_starttag(self, tag, attrs):
        if tag.lower() == "a":
            values = dict(attrs)
            href = values.get("href", "")
            if href:
                self.current = {"url": unwrap_search_url(href), "parts": []}

    def handle_data(self, data):
        if self.current is not None:
            self.current["parts"].append(data)

    def handle_endtag(self, tag):
        if tag.lower() == "a" and self.current is not None:
            label = re.sub(r"\s+", " ", " ".join(self.current["parts"])).strip()
            self.links.append({"url": self.current["url"], "title": label, "snippet": ""})
            self.current = None


def extract_public_search_links(page: str) -> list[dict[str, str]]:
    parser = SearchLinkCollector()
    try:
        parser.feed(page or "")
    except Exception:
        pass
    results = list(parser.links)
    seen = {item.get("url") for item in results}

    # Some SERPs embed external result URLs in script/config JSON rather than anchors.
    for raw_url in re.findall(r"https?://[^\s\"'<>]+", page or ""):
        url = unwrap_search_url(raw_url.rstrip("),.;"))
        if url not in seen:
            results.append({"url": url, "title": "", "snippet": ""})
            seen.add(url)
    return results


async def find_sporting_life_match_url(
    fixture: dict[str, Any],
) -> tuple[str | None, list[str]]:
    """Resolve a match URL from Sporting Life's public date fixtures pages."""
    try:
        match_day = date.fromisoformat(fixture["date"])
    except (KeyError, ValueError):
        return None, ["Sporting Life: fecha inválida para buscar el encuentro."]

    days = [match_day + timedelta(days=offset) for offset in (-1, 0, 1)]
    urls = [
        f"https://www.sportinglife.com/football/fixtures-results/{day.isoformat()}"
        for day in days
    ]
    semaphore = asyncio.Semaphore(3)

    async def fetch_day(url: str):
        async with semaphore:
            try:
                return url, await get_text(url, ttl_hours=12), None
            except Exception as exc:
                return url, None, type(exc).__name__

    pages = await asyncio.gather(*(fetch_day(url) for url in urls))
    errors = []
    matches = []
    for page_url, page, error in pages:
        if not page:
            if error:
                errors.append(f"Sporting Life {page_url.rsplit('/', 1)[-1]}: {error}")
            continue
        parser = MatchAnchorCollector()
        try:
            parser.feed(page)
        except Exception:
            continue
        for link in parser.links:
            href = urljoin("https://www.sportinglife.com", link.get("url") or "")
            parsed = urlparse(href)
            if parsed.hostname not in {"www.sportinglife.com", "sportinglife.com"}:
                continue
            if "/football/live/" not in parsed.path:
                continue
            identity = f'{link.get("text", "")} {parsed.path}'
            if not team_mentioned_in_text(fixture["home"], identity):
                continue
            if not team_mentioned_in_text(fixture["away"], identity):
                continue
            matches.append(href)

    unique = list(dict.fromkeys(matches))
    if len(unique) == 1:
        return unique[0], errors
    if len(unique) > 1:
        # Fixture date pages may link both the live score page and its stats page.
        base_urls = {}
        for url in unique:
            path_value = urlparse(url).path.rstrip("/")
            base = path_value.removesuffix("/stats")
            base_urls[base] = url
        if len(base_urls) == 1:
            return next(iter(base_urls.values())), errors
        return None, errors + [
            f"Sporting Life: se encontraron {len(unique)} enlaces candidatos y no se pudo elegir uno sin ambigüedad."
        ]
    return None, errors


async def fetch_sporting_life_match_stats(
    fixture: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[str]]:
    """Resolve a dated fixture page, then parse the server-rendered detailed stats."""
    match_url, errors = await find_sporting_life_match_url(fixture)
    if not match_url:
        return [], errors
    parsed = urlparse(match_url)
    path_value = parsed.path.rstrip("/")
    stats_path = path_value if path_value.endswith("/stats") else path_value + "/stats"
    stats_url = parsed._replace(path=stats_path).geturl()
    try:
        page = await get_text(stats_url, ttl_hours=24)
    except Exception as exc:
        return [], errors + [f"Sporting Life {stats_url}: {type(exc).__name__}"]
    row = parse_public_match_stats_page(fixture, page, stats_url)
    if not row:
        return [], errors + [
            f"Sporting Life {stats_url}: la ficha no coincidió en equipos, fecha y marcador, o no expuso las estadísticas."
        ]
    return [row], errors


async def find_public_match_stats(
    fixture: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[str]]:
    """Finds a public match report; accepts stats only after score/team/date checks."""
    try:
        d = date.fromisoformat(fixture["date"])
    except (KeyError, ValueError):
        return [], ["Estadísticas de partido: fecha inválida."]

    date_labels = [
        f"{d.day} {d.strftime('%B %Y')}",
        f"{(d + timedelta(days=1)).day} {(d + timedelta(days=1)).strftime('%B %Y')}",
    ]
    names = f'{fixture["home"]} {fixture["away"]}'
    # First use the date-indexed Sporting Life match centre; this avoids relying
    # on search engines for matches whose report pages have numeric-only IDs.
    resolved_rows, resolved_errors = await fetch_sporting_life_match_stats(fixture)
    # Keep partial first-source data, but continue checking independent public
    # pages for the missing metrics.
    accumulated_rows = list(resolved_rows or [])
    errors = list(resolved_errors or [])
    # Use a small set of high-recall searches. The previous 27-request fan-out
    # per fixture could keep the Render Free instance busy for several minutes.
    score_label = f'{fixture["home_goals"]}-{fixture["away_goals"]}'
    query_templates = (
        (
            f'"{fixture["home"]}" "{fixture["away"]}" "{date_labels[0]}" "{score_label}" '
            f'("match statistics" OR "match stats" OR "total shots" OR "shots on target" '
            f'OR corners OR "yellow cards" OR "red cards")'
        ),
        (
            f'"{fixture["home"]}" "{fixture["away"]}" "{date_labels[0]}" "{score_label}" '
            f'(tirs OR tiri OR remates OR finalizações OR escanteios OR "cartons jaunes" '
            f'OR "cartellini gialli" OR "cartões amarelos" OR "gelbe Karten" OR "corner kicks" '
            f'OR "total cards" OR "tarjetas totales" OR site:statz.ai '
            f'OR site:stadiro.com OR site:pacysports.com OR site:vjstats.com OR site:scoutpicks.app '
            f'OR site:playerstats.football OR site:footballfallout.com OR site:bettingodds.com '
            f'OR site:ca2011.com OR site:badiscore.com OR site:ruzeta.com)'
        ),
    )
    search_urls = []
    for query in query_templates:
        encoded = quote_plus(query)
        search_urls.extend([
            "https://www.bing.com/search?q=" + encoded + "&count=10",
            "https://html.duckduckgo.com/html/?q=" + encoded,
        ])

    semaphore = asyncio.Semaphore(4)

    async def fetch_search(url: str):
        async with semaphore:
            try:
                return url, await get_text(url, ttl_hours=6), None
            except Exception as exc:
                return url, None, type(exc).__name__

    search_results = await asyncio.gather(*(fetch_search(url) for url in search_urls))
    entries = []
    engines_ok = 0
    for search_url, page, error in search_results:
        if error:
            errors.append(f"buscador {urlparse(search_url).hostname}: {error}")
            continue
        engines_ok += 1
        entries.extend(parse_search_results(page))
        entries.extend(extract_public_search_links(page))

    candidates = []
    seen = set()
    for entry in entries:
        url = entry.get("url", "")
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower().removeprefix("www.")
        if not url.startswith("http") or url in seen:
            continue
        if not is_supported_match_stats_url(url):
            continue
        seen.add(url)

        # Sporting Life stores the detailed statistics on a /stats sub-page.
        if host == "sportinglife.com" and not parsed.path.rstrip("/").endswith("/stats"):
            url = parsed._replace(path=parsed.path.rstrip("/") + "/stats").geturl()
        candidates.append({"url": url, "title": entry.get("title", ""), "snippet": entry.get("snippet", "")})

    # Prefer Sporting Life and Tribuna candidates, which expose the complete
    # statistics table in server-rendered HTML.
    preferred_domains = (
        "sportinglife.com", "espn.com", "statz.ai", "stadiro.com", "vjstats.com",
        "pacysports.com", "scoutpicks.app", "playerstats.football", "footballfallout.com",
        "bettingodds.com", "ca2011.com",
        "badiscore.com", "ruzeta.com", "tribuna.com",
    )
    def source_rank(item):
        host = (urlparse(item["url"]).hostname or "").lower().removeprefix("www.")
        return next((rank for rank, domain in enumerate(preferred_domains)
                     if host == domain or host.endswith("." + domain)), len(preferred_domains))
    candidates.sort(key=source_rank)
    candidates = candidates[:12]

    async def fetch_candidate(item):
        try:
            page = await get_text(item["url"], ttl_hours=24)
        except Exception as exc:
            return None, f'{urlparse(item["url"]).hostname}: {type(exc).__name__}'
        row = parse_public_match_stats_page(fixture, page, item["url"])
        return row, None if row else f'{urlparse(item["url"]).hostname}: página recibida pero no validada'

    fetched = await asyncio.gather(*(fetch_candidate(item) for item in candidates))
    rows = [row for row, _ in fetched if row]
    accumulated_rows.extend(rows)
    errors.extend(error for _, error in fetched if error)
    if not accumulated_rows:
        search_hosts = sorted({
            (urlparse(item.get("url", "")).hostname or "").lower().removeprefix("www.")
            for item in entries
            if item.get("url", "").startswith("http")
        })
        errors.append(
            f'Estadísticas públicas no verificadas para {fixture["home"]} vs {fixture["away"]} '
            f'({fixture["date"]}); buscadores disponibles {engines_ok}/{len(search_urls)}, '
            f'enlaces inspeccionados {len(entries)}, dominios detectados '
            f'{", ".join(search_hosts[:12]) or "ninguno"}, candidatos válidos {len(candidates)}. '
            "No se inventaron valores."
        )
    return merge_matches([accumulated_rows]) if accumulated_rows else [], errors


async def enrich_public_match_stats(
    matches: list[dict[str, Any]],
    max_fixtures: int = 28,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Complements missing metrics only for a bounded number of actual fixtures."""
    unique = {}
    for row in matches or []:
        if public_match_stats_needed(row):
            unique.setdefault(match_key(row), row)
    def missing_metric_count(row):
        return sum(
            1 for fields in STAT_CATEGORY_FIELDS.values()
            if row.get(fields[0]) is None or row.get(fields[1]) is None
        )
    # Search the fixtures with the largest verified information gaps first;
    # recency breaks ties and the input covers both recent form and H2H.
    ordered = sorted(
        unique.values(),
        key=lambda row: (missing_metric_count(row), str(row.get("date") or "")),
        reverse=True,
    )
    targets = ordered[:max(0, min(40, int(max_fixtures)))]
    if not targets:
        return matches or [], []

    semaphore = asyncio.Semaphore(3)

    async def bounded_lookup(row):
        async with semaphore:
            return await find_public_match_stats(row)

    results = await asyncio.gather(*(bounded_lookup(row) for row in targets))
    public_rows = []
    errors = []
    for rows, row_errors in results:
        public_rows.extend(rows)
        errors.extend(row_errors)
    return enrich_matches_from_pool(matches or [], public_rows), errors





ESPN_LEAGUE_PREFIXES = {
    "eng": "eng.1", "esp": "esp.1", "ita": "ita.1", "ger": "ger.1",
    "fra": "fra.1", "ned": "ned.1", "bel": "bel.1", "por": "por.1",
    "sco": "sco.1", "tur": "tur.1", "gre": "gre.1", "mex": "mex.1",
    "arg": "arg.1", "bra": "bra.1", "usa": "usa.1", "jpn": "jpn.1",
    "kor": "kor.1", "aus": "aus.1",
}
ESPN_LEAGUE_NAMES = {
    "premier league": "eng.1", "championship": "eng.2", "la liga": "esp.1",
    "laliga": "esp.1", "serie a": "ita.1", "serie b": "ita.2",
    "bundesliga": "ger.1", "2 bundesliga": "ger.2", "ligue 1": "fra.1",
    "ligue 2": "fra.2", "eredivisie": "ned.1", "primeira liga": "por.1",
    "liga mx": "mex.1", "liga profesional": "arg.1", "brasileirao": "bra.1",
    "major league soccer": "usa.1", "j1 league": "jpn.1",
}


def espn_league_slug_for_match(row: dict[str, Any]) -> str | None:
    competition = norm(row.get("competition"))
    for name, slug in ESPN_LEAGUE_NAMES.items():
        if name in competition:
            return slug
    return ESPN_LEAGUE_PREFIXES.get(competition.split(" ", 1)[0] if competition else "")


def _espn_competitors(event: dict[str, Any]):
    for competition in event.get("competitions") or []:
        competitors = competition.get("competitors") or []
        home = next((item for item in competitors if str(item.get("homeAway") or "").lower() == "home"), None)
        away = next((item for item in competitors if str(item.get("homeAway") or "").lower() == "away"), None)
        if home and away:
            return home, away
    return None, None


def _espn_score(value: Any) -> int | None:
    if isinstance(value, dict):
        value = value.get("displayValue") or value.get("value")
    return parse_int(value)


def _espn_statistics(entry: dict[str, Any]) -> dict[str, int | float | None]:
    """Normalize ESPN team boxscores without requiring every stat to be present."""
    data = {}
    for key, value in entry.items():
        if isinstance(value, (str, int, float)):
            data[norm(key).replace(" ", "_")] = value
    for stat in entry.get("statistics") or []:
        if isinstance(stat, dict):
            key = norm(stat.get("name") or stat.get("label") or "").replace(" ", "_")
            value = stat.get("displayValue", stat.get("value"))
            if key and value is not None:
                data[key] = value
    aliases = {
        "shots": ("total_shots", "totalshots", "shots", "total_attempts", "attempts"),
        "sot": ("shots_on_target", "shotsontarget", "shots_on_goal", "on_target"),
        "corners": ("won_corners", "woncorners", "corners", "corner_kicks"),
        "yellow": ("yellow_cards", "yellowcards", "yellow_card"),
        "red": ("red_cards", "redcards", "red_card"),
        "fouls": ("fouls_committed", "foulscommitted", "total_fouls", "fouls"),
        "offsides": ("offsides", "offside"),
        "saves": ("goalkeeper_saves", "goalkeepersaves", "saves"),
        "tackles": ("total_tackles", "totaltackles", "tackles"),
        "possession": ("possession_pct", "possessionpct", "possession_percentage", "possession", "ball_possession"),
        "passes": ("total_passes", "totalpasses", "passes"),
        "accurate_passes": ("accurate_passes", "accuratepasses", "completed_passes", "completedpasses"),
        "goal_kicks": ("goal_kicks", "goalkicks"),
        "throw_ins": ("throw_ins", "throwins"),
        "crosses": ("total_crosses", "totalcrosses", "crosses"),
        "free_kicks": ("free_kicks", "freekicks"),
    }
    normalized = {}
    for key, names in aliases.items():
        raw = next((data[name] for name in names if data.get(name) is not None), None)
        normalized[key] = parse_percentage(raw) if key == "possession" else parse_int(raw)
    return normalized


def parse_espn_summary_match_stats(fixture: dict[str, Any], payload: dict[str, Any], source_url: str):
    entries = payload.get("team_stats")
    if not isinstance(entries, list) or not entries:
        entries = (payload.get("boxscore") or {}).get("teams") or []
    by_side = {}
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        name = entry.get("team_name") or entry.get("team") or entry.get("displayName")
        if isinstance(name, dict):
            name = name.get("displayName") or name.get("name")
        side = str(entry.get("home_away") or entry.get("homeAway") or "").lower()
        if same_team(name, fixture["home"]):
            side = "home"
        elif same_team(name, fixture["away"]):
            side = "away"
        if side in {"home", "away"}:
            by_side[side] = _espn_statistics(entry)
    if not by_side or not any(
        value is not None for stats in by_side.values() for value in stats.values()
    ):
        return None
    h, a = by_side.get("home", {}), by_side.get("away", {})
    result = make_match(
        date_value=fixture["date"], home=fixture["home"], away=fixture["away"],
        gh=fixture["home_goals"], ga=fixture["away_goals"],
        competition=fixture.get("competition") or "ESPN", source="ESPN · estadísticas de partido",
        shots_h=h.get("shots"), shots_a=a.get("shots"), sot_h=h.get("sot"), sot_a=a.get("sot"),
        corners_h=h.get("corners"), corners_a=a.get("corners"),
        yellow_h=h.get("yellow"), yellow_a=a.get("yellow"),
        red_h=h.get("red"), red_a=a.get("red"),
        cards_h=(h["yellow"] + h["red"] if h.get("yellow") is not None and h.get("red") is not None else None),
        cards_a=(a["yellow"] + a["red"] if a.get("yellow") is not None and a.get("red") is not None else None),
        fouls_h=h.get("fouls"), fouls_a=a.get("fouls"),
        offsides_h=h.get("offsides"), offsides_a=a.get("offsides"),
        saves_h=h.get("saves"), saves_a=a.get("saves"),
        tackles_h=h.get("tackles"), tackles_a=a.get("tackles"),
        possession_h=h.get("possession"), possession_a=a.get("possession"),
        passes_h=h.get("passes"), passes_a=a.get("passes"),
        accurate_passes_h=h.get("accurate_passes"), accurate_passes_a=a.get("accurate_passes"),
        goal_kicks_h=h.get("goal_kicks"), goal_kicks_a=a.get("goal_kicks"),
        throw_ins_h=h.get("throw_ins"), throw_ins_a=a.get("throw_ins"),
        crosses_h=h.get("crosses"), crosses_a=a.get("crosses"),
        free_kicks_h=h.get("free_kicks"), free_kicks_a=a.get("free_kicks"),
    )
    if result:
        result["source_urls"] = [source_url]
        result["source_checks"] = ["ESPN scoreboard + resumen · fecha, equipos y marcador"]
        result["verification_level"] = "ESPN event summary · fixture checked"
    return result


async def enrich_matches_from_espn(matches: list[dict[str, Any]], max_fixtures: int = 32):
    """Fetch ESPN year scoreboards once per league, then exact-match summaries."""
    targets, seen = [], set()
    for row in matches or []:
        if not isinstance(row, dict) or row.get("data_conflict") or not public_match_stats_needed(row):
            continue
        slug = espn_league_slug_for_match(row)
        key = match_key(row)
        if slug and key not in seen:
            seen.add(key)
            targets.append((row, slug))
    targets = targets[:max(0, min(40, int(max_fixtures)))]
    if not targets:
        return [], [], {"targets": 0, "scoreboards": 0, "summaries": 0}
    groups = defaultdict(list)
    for row, slug in targets:
        groups[(slug, int(row["date"][:4]))].append(row)
    semaphore = asyncio.Semaphore(4)
    async def scoreboard(key):
        slug, year = key
        url = f"https://site.api.espn.com/apis/site/v2/sports/soccer/{slug}/scoreboard?dates={year}&limit=1000"
        async with semaphore:
            try:
                data = json.loads(await get_text(url, ttl_hours=12))
            except Exception as exc:
                return key, [], f"ESPN scoreboard {slug}/{year}: {type(exc).__name__}"
        return key, data.get("events") or [], None
    boards, errors = {}, []
    results = await asyncio.gather(*(scoreboard(k) for k in groups))
    for key, events, error in results:
        boards[key] = events
        if error:
            errors.append(error)
    selected = {}
    for row, slug in targets:
        target_day = date.fromisoformat(row["date"])
        candidates = []
        for event in boards.get((slug, target_day.year), []):
            home, away = _espn_competitors(event)
            if not home or not away:
                continue
            home_name = (home.get("team") or {}).get("displayName") or (home.get("team") or {}).get("name")
            away_name = (away.get("team") or {}).get("displayName") or (away.get("team") or {}).get("name")
            if not same_team(home_name, row["home"]) or not same_team(away_name, row["away"]):
                continue
            if _espn_score(home.get("score")) != row["home_goals"] or _espn_score(away.get("score")) != row["away_goals"]:
                continue
            event_day = parse_date(str(event.get("date") or "")[:10])
            if not event_day or abs((date.fromisoformat(event_day)-target_day).days) > 1:
                continue
            event_id = str(event.get("id") or "")
            if event_id:
                delta = abs((date.fromisoformat(event_day)-target_day).days)
                candidates.append((delta, event_id))
        if candidates:
            candidates.sort()
            selected.setdefault((slug, candidates[0][1]), row)
    async def summary(key, fixture):
        slug, event_id = key
        url = f"https://site.api.espn.com/apis/site/v2/sports/soccer/{slug}/summary?event={event_id}"
        async with semaphore:
            try:
                data = json.loads(await get_text(url, ttl_hours=24))
            except Exception as exc:
                return None, f"ESPN summary {event_id}: {type(exc).__name__}"
        row = parse_espn_summary_match_stats(fixture, data, url)
        return row, None if row else None
    summary_results = await asyncio.gather(*(summary(k, r) for k, r in selected.items()))
    output = []
    for row, error in summary_results:
        if row:
            output.append(row)
        elif error:
            errors.append(error)
    return merge_matches([output]) if output else [], errors, {
        "targets": len(targets), "scoreboards": len(groups), "summaries": len(selected)
    }


FUTBOL24_COUNTRY_PREFIXES = {
    "eng": "England", "esp": "Spain", "ita": "Italy", "ger": "Germany",
    "fra": "France", "ned": "Netherlands", "bel": "Belgium", "por": "Portugal",
    "sco": "Scotland", "tur": "Türkiye", "gre": "Greece", "aut": "Austria",
    "sui": "Switzerland", "den": "Denmark", "swe": "Sweden", "nor": "Norway",
    "pol": "Poland", "cze": "Czech Republic", "cro": "Croatia", "ser": "Serbia",
    "ukr": "Ukraine", "rou": "Romania", "hun": "Hungary", "usa": "USA",
    "mex": "Mexico", "bra": "Brazil", "arg": "Argentina", "chi": "Chile",
    "col": "Colombia", "jpn": "Japan", "kor": "South Korea", "aus": "Australia",
    "idn": "Indonesia", "ina": "Indonesia", "indonesia": "Indonesia",
    "mys": "Malaysia", "mas": "Malaysia", "tha": "Thailand", "vnm": "Vietnam",
    "vie": "Vietnam", "sgp": "Singapore", "sin": "Singapore",
    "phl": "Philippines", "philippines": "Philippines", "ind": "India",
    "chn": "China", "hkg": "Hong Kong", "qat": "Qatar", "sau": "Saudi Arabia",
    "uae": "United Arab Emirates", "irn": "Iran", "irq": "Iraq",
    "isl": "Iceland", "irl": "Ireland", "wal": "Wales", "nir": "Northern Ireland",
    "fin": "Finland", "isr": "Israel", "egy": "Egypt", "rsa": "South Africa",
    "nga": "Nigeria", "mar": "Morocco", "tun": "Tunisia", "par": "Paraguay",
    "uru": "Uruguay", "ecu": "Ecuador", "per": "Peru", "bol": "Bolivia",
    "crc": "Costa Rica", "jam": "Jamaica", "can": "Canada",
}


def infer_futbol24_country(team: str, rows: list[dict[str, Any]]) -> str | None:
    """Infer a club's country from its current-season domestic competition rows."""
    counts: dict[str, int] = {}
    for row in rows or []:
        if not (same_team(row.get("home"), team) or same_team(row.get("away"), team)):
            continue
        competition = norm(row.get("competition"))
        if any(token in competition for token in (
            "uefa", "champions league", "europa league", "conference league",
            "world cup", "international", "friendly", "amistoso", "copa libertadores",
        )):
            continue
        raw = str(row.get("competition") or "").strip()
        normalized_competition = norm(raw).replace("/", " ").replace("_", " ")
        tokens = normalized_competition.split()
        country = None
        # Recognize current-season registry labels such as IDN_1_liga-1.
        for token in tokens[:3]:
            country = FUTBOL24_COUNTRY_PREFIXES.get(token)
            if country:
                break
        if not country:
            for code, candidate in FUTBOL24_COUNTRY_PREFIXES.items():
                if len(code) > 3 and norm(candidate) in normalized_competition:
                    country = candidate
                    break
        if country:
            counts[country] = counts.get(country, 0) + 1
    if counts:
        return max(counts, key=counts.get)
    # Some clubs are searched through continental H2H pages and have no domestic
    # competition row in the current sample. Use only explicit club-country aliases.
    country_hints = {
        "paris saint germain": "France", "paris sg": "France", "psg": "France",
        "aston villa": "England", "aston villa fc": "England",
        "manchester united": "England", "manchester united fc": "England",
        "manchester utd": "England", "man utd": "England",
        "manchester city": "England", "man city": "England",
        "liverpool": "England", "arsenal": "England", "chelsea": "England",
        "tottenham": "England", "tottenham hotspur": "England",
        "real madrid": "Spain", "barcelona": "Spain", "fc barcelona": "Spain",
        "atletico madrid": "Spain", "atletico": "Spain",
        "bayern munich": "Germany", "borussia dortmund": "Germany",
        "inter milan": "Italy", "ac milan": "Italy", "juventus": "Italy",
    }
    aliases = ALIAS_LOOKUP.get(norm(team), frozenset({norm(team)}))
    return next((country_hints[key] for key in aliases if key in country_hints), None)


def infer_public_team_label(team: str, rows: list[dict[str, Any]]) -> str:
    """Use the team's most frequent public display name when building a source URL."""
    counts: dict[str, int] = {}
    for row in rows or []:
        for field in ("home", "away"):
            value = str(row.get(field) or "").strip()
            if value and same_team(value, team):
                counts[value] = counts.get(value, 0) + 1
    return max(counts, key=counts.get) if counts else team.strip()


def futbol24_slug(team: str) -> str:
    aliases = {
        "barcelona": "FC Barcelona",
        "fc barcelona": "FC Barcelona",
        "barca": "FC Barcelona",
        "manchester city": "Manchester City",
        "man city": "Manchester City",
        "manchester united": "Manchester United",
        "man utd": "Manchester United",
        "real madrid": "Real Madrid",
        "atletico madrid": "Atletico Madrid",
        "paris saint germain": "Paris Saint-Germain",
        "paris sg": "Paris Saint-Germain",
        "psg": "Paris Saint-Germain",
        "aston villa": "Aston Villa",
        "aston villa fc": "Aston Villa",
        "psg": "Paris Saint-Germain",
        "bayern munich": "Bayern Munich",
        "bayern munchen": "Bayern Munich",
        "inter milan": "Inter Milan",
        "ac milan": "AC Milan",
        "tottenham": "Tottenham Hotspur",
        "tottenham hotspur": "Tottenham Hotspur",
        "west ham": "West Ham United",
        "west ham united": "West Ham United",
    }
    display = aliases.get(norm(team), str(team or "").strip())
    value = unicodedata.normalize("NFKD", display)
    value = "".join(ch for ch in value if not unicodedata.combining(ch))
    value = re.sub(r"[^A-Za-z0-9]+", "-", value).strip("-")
    return value


def parse_futbol24_h2h_page(
    home_team: str,
    away_team: str,
    page: str,
    source_url: str,
    cutoff: str,
    end_date: str,
) -> list[dict[str, Any]]:
    """Extract completed H2H result rows from Futbol24's non-tabular text layout."""
    plain = public_match_page_text(page or "")
    start_match = re.search(r"head\s+to\s+head\s+matches", plain, re.IGNORECASE)
    if not start_match:
        return []
    section = plain[start_match.end():]

    stop_positions = []
    for team in (home_team, away_team):
        pattern = flexible_team_pattern(team) + r"\s+results\b"
        found = re.search(pattern, section, re.IGNORECASE)
        if found:
            stop_positions.append(found.start())
    if stop_positions:
        section = section[:min(stop_positions)]

    date_matches = list(re.finditer(r"(?<!\d)(\d{2}\.\d{2}\.\d{4})(?!\d)", section))
    home_pattern = re.compile(flexible_team_pattern(home_team), re.IGNORECASE)
    away_pattern = re.compile(flexible_team_pattern(away_team), re.IGNORECASE)
    output = []
    seen = set()

    for index, date_match in enumerate(date_matches):
        match_date = parse_date(date_match.group(1))
        if not match_date or not cutoff <= match_date <= end_date:
            continue
        record_end = date_matches[index + 1].start() if index + 1 < len(date_matches) else len(section)
        record = section[date_match.end():record_end]

        home_found = home_pattern.search(record)
        away_found = away_pattern.search(record)
        if not home_found or not away_found:
            continue
        if home_found.start() < away_found.start():
            actual_home, actual_away = home_team, away_team
            score_text = record[home_found.end():away_found.start()]
        else:
            actual_home, actual_away = away_team, home_team
            score_text = record[away_found.end():home_found.start()]
        # The public page always prints actual home first, then actual away.
        # Preserve that orientation even when the user entered the teams reversed.
        score_home, score_away = parse_numeric_pair(score_text) or (None, None)
        if score_home is None or score_away is None:
            continue

        prefix = record[:min(home_found.start(), away_found.start())]
        competition = re.sub(r"\s+", " ", prefix).strip(" -|·") or "Enfrentamiento directo"
        competition = re.sub(r"^\d{2}\.\d{4}\s*", "", competition)

        key = (match_date, canonical_team_key(actual_home), canonical_team_key(actual_away))
        if key in seen:
            continue
        seen.add(key)
        result = make_match(
            date_value=match_date,
            home=actual_home,
            away=actual_away,
            gh=score_home,
            ga=score_away,
            competition=competition,
            source="Futbol24 · historial H2H público",
        )
        if not result:
            continue
        result["source_urls"] = [source_url]
        result["source_checks"] = ["Futbol24 H2H · equipos, fecha y marcador"]
        result["verification_level"] = "public H2H comparison page"
        output.append(result)

    return sorted(output, key=lambda row: row["date"], reverse=True)


async def discover_public_h2h_urls(
    home_team: str, away_team: str, domain: str, path_hint: str
) -> tuple[list[str], list[str]]:
    """Discover public H2H pages when a provider's guessed club slug is wrong."""
    query = (
        f'site:{domain}/{path_hint} "{home_team}" "{away_team}" '
        '"head to head" OR "h2h" football'
    )
    search_urls = [
        "https://www.bing.com/search?q=" + quote_plus(query) + "&count=10",
        "https://html.duckduckgo.com/html/?q=" + quote_plus(query),
    ]
    pages = await asyncio.gather(
        *(get_text(url, ttl_hours=6) for url in search_urls),
        return_exceptions=True,
    )
    found, errors = [], []
    for page in pages:
        if isinstance(page, Exception):
            errors.append(f"{domain} H2H search: {type(page).__name__}")
            continue
        entries = parse_search_results(page) + extract_public_search_links(page)
        for entry in entries:
            url = str(entry.get("url") or "")
            parsed = urlparse(url)
            host = (parsed.hostname or "").lower().removeprefix("www.")
            if host != domain or not parsed.path.startswith("/" + path_hint.strip("/")):
                continue
            if url not in found:
                found.append(url)
    return found[:5], errors


async def load_futbol24_h2h(
    home_team: str,
    away_team: str,
    recent_rows: list[dict[str, Any]],
    cutoff: str,
    end_date: str,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Collect both H2H page orientations and merge complementary public results."""
    home_label = infer_public_team_label(home_team, recent_rows)
    away_label = infer_public_team_label(away_team, recent_rows)
    home_country = infer_futbol24_country(home_team, recent_rows)
    away_country = infer_futbol24_country(away_team, recent_rows)
    if not home_country or not away_country:
        return [], [
            f"Futbol24 H2H: no se pudo inferir el país de {home_team} o {away_team} "
            "desde los registros actuales ni desde los alias geográficos conocidos."
        ]

    urls = [
        "https://www.futbol24.com/team-compare/"
        f"{quote_plus(home_country).replace('+', '-')}/{futbol24_slug(home_label)}"
        f"/vs/{quote_plus(away_country).replace('+', '-')}/{futbol24_slug(away_label)}",
        "https://www.futbol24.com/team-compare/"
        f"{quote_plus(away_country).replace('+', '-')}/{futbol24_slug(away_label)}"
        f"/vs/{quote_plus(home_country).replace('+', '-')}/{futbol24_slug(home_label)}",
    ]
    errors: list[str] = []
    collected: list[dict[str, Any]] = []

    async def fetch_page(url: str, source_label: str):
        try:
            page = await get_text(url, ttl_hours=8)
        except Exception as exc:
            errors.append(f"{source_label}: {type(exc).__name__}")
            return
        rows = parse_futbol24_h2h_page(
            home_team, away_team, page, url, cutoff, end_date
        )
        if rows:
            collected.extend(rows)
        else:
            errors.append(f"{source_label}: página recibida sin resultados H2H que coincidan.")

    for url in dict.fromkeys(urls):
        await fetch_page(url, f"Futbol24 {url}")

    if len(collected) < 3:
        discovered, search_errors = await discover_public_h2h_urls(
            home_label, away_label, "futbol24.com", "team-compare"
        )
        errors.extend(search_errors)
        for url in discovered:
            if url not in urls:
                await fetch_page(url, "Futbol24 H2H descubierto")

    merged = merge_matches([collected]) if collected else []
    return merged, errors





def extract_h2h_dates(
    text: str,
    cutoff: str,
    end_date: str,
    source_html: str | None = None,
) -> list[tuple[str, int]]:
    """Find an explicit match date; use article metadata only for a same-day report."""
    raw = re.sub(r"\s+", " ", str(text or ""))
    pattern = re.compile(
        r"(?<!\d)(?:\d{4}-\d{1,2}-\d{1,2}|\d{1,2}[./-]\d{1,2}[./-]\d{2,4}|"
        r"\d{1,2}\s+[A-Za-zÀ-ÿ]{3,12}\s+\d{4}|[A-Za-zÀ-ÿ]{3,12}\s+\d{1,2},?\s+\d{4})(?!\d)",
        re.IGNORECASE,
    )
    found: dict[str, int] = {}
    for item in pattern.finditer(raw):
        value = parse_date(item.group(0))
        if value and cutoff <= value <= end_date:
            found[value] = min(found.get(value, item.start()), item.start())
    if found:
        return sorted(((day, pos) for day, pos in found.items()), key=lambda item: item[1])

    # Some official recaps say "played today" but only publish their date in
    # article:published_time / datePublished metadata (the Betis recap does this).
    if source_html and re.search(
        r"\b(?:today|hoy|oggi|this evening|disputado hoy|played today)\b",
        raw, re.IGNORECASE,
    ):
        metadata_date = re.search(
            r"(?:article:published_time|og:published_time|datePublished|dateCreated|parsely-pub-date)"
            r"[^>]{0,240}?(20\d{2}-\d{1,2}-\d{1,2})",
            str(source_html),
            re.IGNORECASE,
        )
        if metadata_date:
            value = parse_date(metadata_date.group(1))
            if value and cutoff <= value <= end_date:
                return [(value, 0)]
    return []


def parse_public_h2h_result_page(
    home_team: str,
    away_team: str,
    page: str,
    source_url: str,
    cutoff: str,
    end_date: str,
) -> list[dict[str, Any]]:
    """Parse a match report only when both clubs, a dated score and orientation agree."""
    plain = public_match_page_text(page or "")
    if not plain or not team_mentioned_in_text(home_team, plain) or not team_mentioned_in_text(away_team, plain):
        return []
    dates = extract_h2h_dates(plain, cutoff, end_date, source_html=page)
    if not dates:
        return []

    home_pattern = flexible_team_pattern(home_team)
    away_pattern = flexible_team_pattern(away_team)
    scores = list(re.finditer(r"(?<!\d)(\d{1,2})\s*[-–:]\s*(\d{1,2})(?!\d)", plain))
    if not scores:
        return []

    candidates = []
    for score in scores:
        score_start, score_end = score.start(), score.end()
        left_start = max(0, score_start - 160)
        right_end = min(len(plain), score_end + 160)
        left = plain[left_start:score_start]
        right = plain[score_end:right_end]
        home_left = [left_start + m.start() for m in re.finditer(home_pattern, left, re.IGNORECASE)]
        away_left = [left_start + m.start() for m in re.finditer(away_pattern, left, re.IGNORECASE)]
        home_right = [score_end + m.start() for m in re.finditer(home_pattern, right, re.IGNORECASE)]
        away_right = [score_end + m.start() for m in re.finditer(away_pattern, right, re.IGNORECASE)]
        pair = None
        priority = 99
        distance = 9999

        # Prefer a compact team-team-score or score-team-team sequence; do not
        # let a headline with only one club near its score override the actual
        # match-result sentence elsewhere on the same page.
        if home_left and away_left:
            hpos, apos = home_left[-1], away_left[-1]
            if abs(hpos - apos) <= 120:
                pair = (
                    (int(score.group(1)), int(score.group(2)))
                    if hpos < apos else (int(score.group(2)), int(score.group(1)))
                )
                priority = 0
                distance = score_start - min(hpos, apos)
        elif home_right and away_right:
            hpos, apos = home_right[0], away_right[0]
            if abs(hpos - apos) <= 120:
                pair = (
                    (int(score.group(1)), int(score.group(2)))
                    if hpos < apos else (int(score.group(2)), int(score.group(1)))
                )
                priority = 0
                distance = max(hpos, apos) - score_end
        elif home_left and away_right:
            hpos, apos = home_left[-1], away_right[0]
            if score_start - hpos <= 100 and apos - score_end <= 100:
                pair = (int(score.group(1)), int(score.group(2)))
                priority = 1
                distance = score_start - hpos + apos - score_end
        elif away_left and home_right:
            apos, hpos = away_left[-1], home_right[0]
            if score_start - apos <= 100 and hpos - score_end <= 100:
                pair = (int(score.group(2)), int(score.group(1)))
                priority = 1
                distance = score_start - apos + hpos - score_end

        if pair:
            candidates.append((priority, distance, score_start, pair))

    if not candidates:
        return []
    _, _, score_position, pair = min(candidates, key=lambda item: (item[0], item[1], item[2]))
    match_date, _ = min(dates, key=lambda item: abs(item[1] - score_position))
    competition = "Amistoso" if re.search(
        r"friendly|amistoso|amichevole|club friendlies", plain, re.IGNORECASE
    ) else "Enfrentamiento directo"
    host = (urlparse(source_url).hostname or "").lower().removeprefix("www.")
    row = make_match(
        date_value=match_date, home=home_team, away=away_team,
        gh=pair[0], ga=pair[1], competition=competition,
        source=f"H2H público ({host})",
    )
    if not row:
        return []
    row["source_urls"] = [source_url]
    row["source_checks"] = [host]
    row["verification_level"] = "public H2H report · teams/date/score checked"
    return [row]


def parse_public_h2h_table_page(
    home_team: str,
    away_team: str,
    page: str,
    source_url: str,
    cutoff: str,
    end_date: str,
) -> list[dict[str, Any]]:
    """Extract every dated H2H row from public comparison tables, preserving venue order."""
    output, seen = [], set()
    home_pattern = re.compile(flexible_team_pattern(home_team), re.IGNORECASE)
    away_pattern = re.compile(flexible_team_pattern(away_team), re.IGNORECASE)
    host = (urlparse(source_url).hostname or "fuente pública").lower().removeprefix("www.")

    for table in extract_html_tables(page or ""):
        for row in table:
            cells = [clean_team_cell(str(cell or "")).strip() for cell in row]
            row_text = " | ".join(cell for cell in cells if cell)
            dates = extract_h2h_dates(row_text, cutoff, end_date, source_html=page)
            if not dates:
                continue
            home_match = home_pattern.search(row_text)
            away_match = away_pattern.search(row_text)
            if not home_match or not away_match:
                continue

            actual_home_first = home_match.start() < away_match.start()
            actual_home = home_team if actual_home_first else away_team
            actual_away = away_team if actual_home_first else home_team

            score = None
            # Prefer a labelled full-time score column when the table has headers.
            score_index = None
            for header_row in table[:3]:
                normalized_headers = [norm(value) for value in header_row]
                score_index = next(
                    (i for i, value in enumerate(normalized_headers)
                     if value in {"score", "ft score", "full time", "result"}),
                    None,
                )
                if score_index is not None:
                    break
            if score_index is not None and score_index < len(cells):
                candidate = parse_numeric_pair(cells[score_index])
                if candidate and max(candidate) <= 10:
                    score = candidate

            if score is None:
                candidates = []
                for cell in cells:
                    if not cell or extract_h2h_dates(cell, cutoff, end_date):
                        continue
                    candidate = parse_numeric_pair(cell)
                    if candidate and max(candidate) <= 10:
                        candidates.append(candidate)
                if candidates:
                    score = candidates[-1]

            if score is None:
                left, right = sorted((home_match.end(), away_match.end()))
                between = row_text[left:right]
                candidate = parse_numeric_pair(between)
                if candidate and max(candidate) <= 10:
                    score = candidate
            if score is None:
                continue

            match_date = dates[0][0]
            if match_date in seen:
                continue
            seen.add(match_date)
            competition = next(
                (
                    cell for cell in cells
                    if re.search(
                        r"champions league|europa league|conference league|super cup|"
                        r"premier league|friendly|amistoso|cup|liga|league",
                        cell, re.IGNORECASE,
                    )
                ),
                "Enfrentamiento directo",
            )
            result = make_match(
                date_value=match_date,
                home=actual_home,
                away=actual_away,
                gh=score[0],
                ga=score[1],
                competition=competition,
                source=f"H2H público ({host})",
            )
            if result:
                result["source_urls"] = [source_url]
                result["source_checks"] = [host, "equipos, fecha, marcador y localía"]
                result["verification_level"] = "public H2H table · teams/date/score/venue checked"
                output.append(result)

    # Some reliable H2H archives publish a plain-text "Previous meetings"
    # list instead of an HTML table (for example, Sports Mole). Parse each
    # dated line independently so one page can contribute every meeting.
    if not output:
        plain = public_match_page_text(page or "")
        section_match = re.search(
            r"(?:previous meetings|head to head matches|all matches)\s*",
            plain, re.IGNORECASE,
        )
        section = plain[section_match.end():] if section_match else ""
        date_items = extract_h2h_dates(section, cutoff, end_date, source_html=page)
        for index, (match_date, position) in enumerate(date_items):
            next_position = date_items[index + 1][1] if index + 1 < len(date_items) else len(section)
            record = section[position:next_position]
            home_match = home_pattern.search(record)
            away_match = away_pattern.search(record)
            if not home_match or not away_match:
                continue
            first, second = sorted((home_match, away_match), key=lambda match: match.start())
            score = parse_numeric_pair(record[first.end():second.start()])
            if not score or max(score) > 10 or match_date in seen:
                continue
            actual_home = home_team if home_match.start() < away_match.start() else away_team
            actual_away = away_team if home_match.start() < away_match.start() else home_team
            competition = "Amistoso" if re.search(
                r"friendly|amistoso|amichevole|club friendlies", record, re.IGNORECASE
            ) else "Enfrentamiento directo"
            result = make_match(
                date_value=match_date,
                home=actual_home,
                away=actual_away,
                gh=score[0],
                ga=score[1],
                competition=competition,
                source=f"H2H público ({host})",
            )
            if result:
                result["source_urls"] = [source_url]
                result["source_checks"] = [host, "equipos, fecha, marcador y localía"]
                result["verification_level"] = "public H2H text archive · teams/date/score/venue checked"
                output.append(result)
                seen.add(match_date)

    return sorted(output, key=lambda row: row["date"], reverse=True)


def public_h2h_directory_urls(
    home_team: str, away_team: str, recent_rows: list[dict[str, Any]]
) -> list[str]:
    """Build generic public H2H directory URLs for broad club coverage."""
    def slug(value: str) -> str:
        value = unicodedata.normalize("NFKD", str(value or ""))
        value = "".join(ch for ch in value if not unicodedata.combining(ch))
        return re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", value.casefold())).strip("-")

    def labels(team: str) -> list[str]:
        normalized = norm(team)
        if normalized in {"psg", "paris sg", "paris saint germain", "paris saint-germain"}:
            return ["Paris Saint-Germain", "Paris St Germain"]
        return list(dict.fromkeys([infer_public_team_label(team, recent_rows), team]))

    home_labels, away_labels = labels(home_team), labels(away_team)
    home_label = home_labels[0]
    away_label = away_labels[0]
    eleven_home = home_labels[-1]
    eleven_away = away_labels[-1]
    home_slug, away_slug = slug(home_label), slug(away_label)
    urls = []
    if home_slug and away_slug:
        urls.extend([
            f"https://datencenter.dfb.de/en/data-center/team-comparison/{home_slug}/{away_slug}",
            f"https://datencenter.dfb.de/en/data-center/team-comparison/{away_slug}/{home_slug}",
            "https://www.11v11.com/teams/"
            f"{slug(eleven_home)}/tab/opposingTeams/opposition/{quote(eleven_away, safe='')}/",
            "https://www.11v11.com/teams/"
            f"{slug(eleven_away)}/tab/opposingTeams/opposition/{quote(eleven_home, safe='')}/",
        ])
    return list(dict.fromkeys(urls))


async def load_general_public_h2h(
    home_team: str,
    away_team: str,
    cutoff: str,
    end_date: str,
) -> tuple[list[dict[str, Any]], list[str], dict[str, Any]]:
    """Search broad public match reports and keep only results confirmed by independent domains."""
    queries = (
        f'"{home_team}" "{away_team}" football head to head results',
        f'"{home_team}" "{away_team}" friendly OR amistoso OR amichevole result score',
        f'"{home_team}" "{away_team}" match report final score',
        f'site:fbref.com/en/stathead/matchup/teams "{home_team}" "{away_team}" history',
        f'site:sportsmole.co.uk/football/ "{home_team}" "{away_team}" head-to-head previous meetings',
        f'site:worldfootball.net "{home_team}" "{away_team}" head to head results',
    )
    search_urls = []
    for query in queries:
        encoded = quote_plus(query)
        search_urls.extend([
            "https://www.bing.com/search?q=" + encoded + "&count=10",
            "https://html.duckduckgo.com/html/?q=" + encoded,
        ])
    semaphore = asyncio.Semaphore(4)

    async def fetch_search(url: str):
        async with semaphore:
            try:
                return url, await get_text(url, ttl_hours=6), None
            except Exception as exc:
                return url, None, type(exc).__name__

    search_results = await asyncio.gather(*(fetch_search(url) for url in search_urls))
    errors: list[str] = []
    entries: dict[str, dict[str, str]] = {
        url: {"url": url, "title": "Direct public H2H comparison", "snippet": ""}
        for url in public_h2h_directory_urls(home_team, away_team, [])
    }
    successful_searches = 0
    for search_url, page, error in search_results:
        if not page:
            errors.append(f"buscador H2H {urlparse(search_url).hostname}: {error or 'sin respuesta'}")
            continue
        successful_searches += 1
        for entry in parse_search_results(page) + extract_public_search_links(page):
            url = unwrap_search_url(str(entry.get("url") or ""))
            parsed = urlparse(url)
            host = (parsed.hostname or "").lower().removeprefix("www.")
            if parsed.scheme not in {"http", "https"} or not host:
                continue
            if any(part in host for part in ("bing.com", "duckduckgo.com", "google.com", "statz.ai")):
                continue
            if url not in entries:
                entries[url] = {
                    "url": url,
                    "title": str(entry.get("title") or ""),
                    "snippet": str(entry.get("snippet") or ""),
                }
    candidates = list(entries.values())[:24]

    async def fetch_candidate(entry: dict[str, str]):
        async with semaphore:
            try:
                return entry, await get_text(entry["url"], ttl_hours=8), None
            except Exception as exc:
                return entry, None, type(exc).__name__

    fetched = await asyncio.gather(*(fetch_candidate(item) for item in candidates))
    parsed_rows: list[dict[str, Any]] = []
    for entry, page, error in fetched:
        if not page:
            continue
        table_rows = parse_public_h2h_table_page(
            home_team, away_team, page, entry["url"], cutoff, end_date
        )
        if table_rows:
            parsed_rows.extend(table_rows)
        else:
            parsed_rows.extend(parse_public_h2h_result_page(
                home_team, away_team, page, entry["url"], cutoff, end_date
            ))

    grouped: dict[tuple[str, int, int], dict[str, Any]] = {}
    for row in parsed_rows:
        host = (urlparse((row.get("source_urls") or [""])[0]).hostname or "").lower().removeprefix("www.")
        parts = host.split(".")
        independent_domain = ".".join(parts[-2:]) if len(parts) >= 2 else host
        key = (row["date"], row["home_goals"], row["away_goals"])
        bucket = grouped.setdefault(key, {"domains": set(), "urls": set(), "row": row})
        bucket["domains"].add(independent_domain)
        bucket["urls"].update(row.get("source_urls") or [])
    verified = []
    for bucket in grouped.values():
        if len(bucket["domains"]) < 2:
            continue
        row = dict(bucket["row"])
        row["sources"] = [f"H2H público ({domain})" for domain in sorted(bucket["domains"])]
        row["source_checks"] = sorted(bucket["domains"])
        row["source_urls"] = sorted(bucket["urls"])
        row["verification_level"] = "two-independent-public-domains"
        verified.append(row)
    verified = merge_matches([verified]) if verified else []
    details = {
        "matches": len(verified),
        "candidate_pages": len(candidates),
        "parsed_pages": len(parsed_rows),
        "independent_domains_required": 2,
        "searches_succeeded": successful_searches,
        "errors": errors,
    }
    return verified, errors, details


TOTALCORNER_TEAM_SLUGS = {
    "barcelona": ("barcelona",),
    "fc barcelona": ("barcelona",),
    "guadalajara": ("chivas-guadalajara", "guadalajara", "guadalajara-chivas"),
    "guadalajara chivas": ("chivas-guadalajara", "guadalajara", "guadalajara-chivas"),
    "chivas": ("chivas-guadalajara", "guadalajara"),
    "monterrey": ("monterrey",),
    "manchester city": ("man-city", "manchester-city"),
    "man city": ("man-city", "manchester-city"),
    "manchester united": ("man-utd", "manchester-united"),
    "man utd": ("man-utd", "manchester-united"),
    "real madrid": ("real-madrid",),
    "atletico madrid": ("atletico-madrid",),
    "paris saint germain": ("psg", "paris-saint-germain"),
    "psg": ("psg", "paris-saint-germain"),
    "paris sg": ("psg", "paris-saint-germain"),
    "aston villa": ("aston-villa", "aston-villa-fc"),
    "aston villa fc": ("aston-villa", "aston-villa-fc"),
    "bayern munich": ("bayern-munich",),
    "bayern munchen": ("bayern-munich",),
    "inter milan": ("inter-milan", "inter"),
    "ac milan": ("ac-milan",),
    "tottenham": ("tottenham", "tottenham-hotspur"),
    "tottenham hotspur": ("tottenham", "tottenham-hotspur"),
    "west ham": ("west-ham", "west-ham-united"),
    "west ham united": ("west-ham", "west-ham-united"),
}


def totalcorner_team_slug_options(team: str) -> tuple[str, ...]:
    normalized = norm(team)
    known = TOTALCORNER_TEAM_SLUGS.get(normalized)
    if known:
        return known
    tokens = [
        token for token in normalized.split()
        if token not in {"fc", "cf", "afc", "sc", "club", "the"}
    ]
    slug = "-".join(tokens)
    return (slug,) if slug else ()


def parse_numeric_pair(value: Any) -> tuple[int, int] | None:
    text_value = str(value or "").strip()
    match = re.search(r"(?<!\d)(\d{1,2})\s*[-–:]\s*(\d{1,2})(?!\d)", text_value)
    if not match:
        return None
    return int(match.group(1)), int(match.group(2))


def parse_totalcorner_h2h_page(
    home_team: str,
    away_team: str,
    page: str,
    source_url: str,
    cutoff: str,
    end_date: str,
) -> list[dict[str, Any]]:
    """Reads completed H2H rows after validating teams, date and final score."""
    output = []
    seen = set()
    for table in extract_html_tables(page or ""):
        header_index = None
        indexes = {}
        for index, row in enumerate(table[:10]):
            heads = [norm(value) for value in row]
            date_index = next((i for i, value in enumerate(heads) if value in {"date", "time", "match date"}), None)
            home_index = next((i for i, value in enumerate(heads) if value in {"home", "home team"}), None)
            away_index = next((i for i, value in enumerate(heads) if value in {"away", "away team"}), None)
            score_index = next((i for i, value in enumerate(heads) if value in {"score", "ft score", "full time"}), None)
            if None not in (date_index, home_index, away_index, score_index):
                header_index = index
                indexes = {
                    "date": date_index,
                    "home": home_index,
                    "away": away_index,
                    "score": score_index,
                    "league": next((i for i, value in enumerate(heads) if value in {"league", "competition"}), None),
                    "corners": next((i for i, value in enumerate(heads) if value in {"corners", "corner"}), None),
                    "half": next((i for i, value in enumerate(heads) if value in {"half", "ht", "half time"}), None),
                }
                break
        if header_index is None:
            continue

        for row in table[header_index + 1:]:
            required_max = max(indexes[key] for key in ("date", "home", "away", "score"))
            if len(row) <= required_max:
                continue
            match_date = parse_date(row[indexes["date"]])
            if not match_date or not cutoff <= match_date <= end_date:
                continue
            home_name = re.sub(r"^\d+\s+", "", clean_team_cell(row[indexes["home"]])).strip()
            away_name = re.sub(r"^\d+\s+", "", clean_team_cell(row[indexes["away"]])).strip()
            if not (
                same_team(home_name, home_team) and same_team(away_name, away_team)
                or same_team(home_name, away_team) and same_team(away_name, home_team)
            ):
                continue
            score = parse_numeric_pair(row[indexes["score"]])
            if not score:
                continue
            corners = (
                parse_numeric_pair(row[indexes["corners"]])
                if indexes["corners"] is not None and indexes["corners"] < len(row)
                else None
            )
            halftime = (
                parse_numeric_pair(row[indexes["half"]])
                if indexes["half"] is not None and indexes["half"] < len(row)
                else None
            )
            competition = (
                row[indexes["league"]]
                if indexes["league"] is not None and indexes["league"] < len(row)
                else "Enfrentamiento directo"
            )
            key = (match_date, canonical_team_key(home_name), canonical_team_key(away_name))
            if key in seen:
                continue
            seen.add(key)
            result = make_match(
                date_value=match_date,
                home=home_name,
                away=away_name,
                gh=score[0],
                ga=score[1],
                hth=halftime[0] if halftime else None,
                hta=halftime[1] if halftime else None,
                competition=competition,
                source="TotalCorner · H2H público",
                corners_h=corners[0] if corners else None,
                corners_a=corners[1] if corners else None,
            )
            if not result:
                continue
            result["source_urls"] = [source_url]
            result["source_checks"] = ["TotalCorner H2H · equipos, fecha y marcador"]
            result["verification_level"] = "public H2H history table"
            output.append(result)
    return sorted(output, key=lambda row: row["date"], reverse=True)


async def load_totalcorner_h2h(
    home_team: str,
    away_team: str,
    cutoff: str,
    end_date: str,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Collect all verifiable pages/slug variants rather than stopping at the first partial H2H."""
    home_slugs = totalcorner_team_slug_options(home_team)
    away_slugs = totalcorner_team_slug_options(away_team)
    urls = []
    # The Spanish TotalCorner path contains the most complete Liga MX archive;
    # keep the language route ahead of the older English route.
    for home_slug in home_slugs:
        for away_slug in away_slugs:
            urls.append(f"https://www.totalcorner.com/es/h2h/{home_slug}-vs-{away_slug}")
    for away_slug in away_slugs:
        for home_slug in home_slugs:
            urls.append(f"https://www.totalcorner.com/es/h2h/{away_slug}-vs-{home_slug}")
    for home_slug in home_slugs:
        for away_slug in away_slugs:
            urls.append(f"https://www.totalcorner.com/h2h/{home_slug}-vs-{away_slug}")
    for away_slug in away_slugs:
        for home_slug in home_slugs:
            urls.append(f"https://www.totalcorner.com/h2h/{away_slug}-vs-{home_slug}")
    urls = list(dict.fromkeys(urls))[:12]
    errors: list[str] = []
    collected: list[dict[str, Any]] = []

    async def fetch_page(url: str, source_label: str):
        try:
            page = await get_text(url, ttl_hours=8)
        except Exception as exc:
            errors.append(f"{source_label} {url}: {type(exc).__name__}")
            return
        rows = parse_totalcorner_h2h_page(
            home_team, away_team, page, url, cutoff, end_date
        )
        if rows:
            collected.extend(rows)
        else:
            errors.append(f"{source_label} {url}: no se encontró una tabla H2H verificable para ambos equipos.")

    for url in urls:
        await fetch_page(url, "TotalCorner")

    # Search the public index as well when known slugs returned no result or
    # only a partial history; this can recover alternative club-name variants.
    if len(collected) < 3:
        discovered, search_errors = await discover_public_h2h_urls(
            home_team, away_team, "totalcorner.com", "h2h"
        )
        errors.extend(search_errors)
        for url in discovered:
            if url not in urls:
                await fetch_page(url, "TotalCorner H2H descubierto")

    merged = merge_matches([collected]) if collected else []
    return merged, errors



STATAREA_TEAM_LABELS = {
    "guadalajara": "Guadalajara-Chivas",
    "guadalajara chivas": "Guadalajara-Chivas",
    "chivas": "Guadalajara-Chivas",
    "monterrey": "Monterrey",
}


def statarea_team_label(team: str) -> str:
    normalized = norm(team)
    if normalized in STATAREA_TEAM_LABELS:
        return STATAREA_TEAM_LABELS[normalized]
    value = unicodedata.normalize("NFKD", str(team or "").strip())
    value = "".join(ch for ch in value if not unicodedata.combining(ch))
    return re.sub(r"\s+", "-", value)


def parse_statarea_h2h_page(
    home_team: str, away_team: str, page: str, source_url: str,
    cutoff: str, end_date: str,
) -> list[dict[str, Any]]:
    """Parse the dated Statarea all-matches table; no score is inferred."""
    output, seen = [], set()
    home_pattern = re.compile(flexible_team_pattern(home_team), re.IGNORECASE)
    away_pattern = re.compile(flexible_team_pattern(away_team), re.IGNORECASE)
    for table in extract_html_tables(page or ""):
        for row in table:
            row_text = re.sub(r"\s+", " ", " ".join(str(cell or "") for cell in row)).strip()
            date_match = re.search(r"(?<!\d)(\d{2}[./-]\d{2}[./-]20\d{2})(?!\d)", row_text)
            if not date_match:
                continue
            match_date = parse_date(date_match.group(1))
            if not match_date or not cutoff <= match_date <= end_date:
                continue
            home_found, away_found = home_pattern.search(row_text), away_pattern.search(row_text)
            if not home_found or not away_found:
                continue
            if home_found.start() < away_found.start():
                actual_home, actual_away = home_team, away_team
                score_text = row_text[home_found.end():away_found.start()]
            else:
                actual_home, actual_away = away_team, home_team
                score_text = row_text[away_found.end():home_found.start()]
            scores = re.findall(r"(?<!\d)(\d{1,2})(?!\d)", score_text)
            # Statarea displays the two full-time goal counts as separate cells.
            # Any extra number in this segment means the row layout was not
            # parsed unambiguously; reject it instead of inventing a score.
            if len(scores) != 2:
                continue
            score = (int(scores[0]), int(scores[1]))
            if max(score) > 10:
                continue
            key = (match_date, canonical_team_key(actual_home), canonical_team_key(actual_away))
            if key in seen:
                continue
            seen.add(key)
            result = make_match(
                date_value=match_date, home=actual_home, away=actual_away,
                gh=score[0], ga=score[1], competition="Enfrentamiento directo",
                source="Statarea · historial H2H público",
            )
            if result:
                result["source_urls"] = [source_url]
                result["source_checks"] = ["Statarea · fecha, equipos y marcador"]
                result["verification_level"] = "public H2H results table"
                output.append(result)
    return sorted(output, key=lambda row: row["date"], reverse=True)


async def load_statarea_h2h(
    home_team: str, away_team: str, recent_rows: list[dict[str, Any]],
    cutoff: str, end_date: str,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Load all direct match results from Statarea, in both home/away URL orders."""
    mexico_clubs = {"guadalajara", "guadalajara chivas", "chivas", "monterrey", "cf monterrey"}
    if norm(home_team) in mexico_clubs and norm(away_team) in mexico_clubs:
        home_country = away_country = "Mexico"
    else:
        home_country = infer_futbol24_country(home_team, recent_rows)
        away_country = infer_futbol24_country(away_team, recent_rows)
    if not home_country or not away_country or norm(home_country) != norm(away_country):
        return [], ["Statarea H2H: no se pudo identificar el país de ambos clubes."]
    h, a = statarea_team_label(infer_public_team_label(home_team, recent_rows)), statarea_team_label(infer_public_team_label(away_team, recent_rows))
    urls = [
        "https://old.statarea.com/results.php?team_guest=" + quote_plus(f"{a} ({away_country})")
        + "&team_host=" + quote_plus(f"{h} ({home_country})"),
        "https://old.statarea.com/results.php?team_guest=" + quote_plus(f"{h} ({home_country})")
        + "&team_host=" + quote_plus(f"{a} ({away_country})"),
    ]
    async def fetch(url):
        try:
            page = await get_text(url, ttl_hours=8)
        except Exception as exc:
            return [], f"Statarea {type(exc).__name__}"
        rows = parse_statarea_h2h_page(home_team, away_team, page, url, cutoff, end_date)
        return rows, None if rows else "Statarea: la página no devolvió filas H2H verificables."
    results = await asyncio.gather(*(fetch(url) for url in urls))
    rows, errors = [], []
    for found, error in results:
        rows.extend(found)
        if error:
            errors.append(error)
    return merge_matches([rows]) if rows else [], errors




def align_public_h2h_rows(
    public_rows: list[dict[str, Any]], existing_results: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Deduplicate the same H2H event when providers report adjacent local/UTC dates.

    A match is aligned only if both oriented clubs and the full-time score agree
    and the dates differ by at most one day. The nearest known result date wins.
    """
    aligned: list[dict[str, Any]] = []
    for source_row in public_rows or []:
        row = dict(source_row)
        comparison_rows = [
            item for item in (existing_results or []) + aligned
            if isinstance(item, dict) and not item.get("data_conflict", False)
            and same_fixture_teams_and_date(row, item, max_days=1)
        ]
        # A public row on the same fixture/date but with a different score is a
        # provider conflict. Do not keep it as a second H2H event.
        contradictory = [
            item for item in comparison_rows
            if not same_fixture_result(row, item, max_days=1)
        ]
        if contradictory:
            continue
        if comparison_rows:
            nearest = min(
                comparison_rows,
                key=lambda item: (
                    match_day_distance(row.get("date"), item.get("date"))
                    if match_day_distance(row.get("date"), item.get("date")) is not None
                    else 999
                ),
            )
            row["date"] = nearest["date"]
        aligned.append(row)
    return merge_matches([aligned]) if aligned else []


def parse_spanish_public_date(value: Any) -> str | None:
    raw = re.sub(r"\s+", " ", str(value or "").strip().lower())
    months = {
        "ene": 1, "enero": 1, "feb": 2, "febrero": 2, "mar": 3, "marzo": 3,
        "abr": 4, "abril": 4, "may": 5, "mayo": 5, "jun": 6, "junio": 6,
        "jul": 7, "julio": 7, "ago": 8, "agosto": 8, "sept": 9, "sep": 9,
        "set": 9, "septiembre": 9, "setiembre": 9, "oct": 10, "octubre": 10,
        "nov": 11, "noviembre": 11, "dic": 12, "diciembre": 12,
    }
    match = re.search(r"(?<!\d)(\d{1,2})\s+([a-z.]+)\s+(20\d{2})(?!\d)", raw)
    if not match:
        return parse_date(value)
    month_name = match.group(2).rstrip(".")
    month = months.get(month_name) or months.get(month_name[:4]) or months.get(month_name[:3])
    if not month:
        return None
    try:
        return date(int(match.group(3)), month, int(match.group(1))).isoformat()
    except ValueError:
        return None


def scoutpicks_team_slug(team: str) -> str:
    aliases = {
        "guadalajara": "guadalajara", "guadalajara chivas": "guadalajara",
        "chivas": "guadalajara", "monterrey": "monterrey", "cf monterrey": "monterrey",
    }
    normalized = norm(team)
    return aliases.get(normalized, "-".join(normalized.split()))


def scoutpicks_competition_slug(rows: list[dict[str, Any]]) -> str | None:
    labels = [norm(row.get("competition")) for row in rows or []]
    if any("liga mx" in label or re.search(r"\bmex\s+1\b", label) for label in labels):
        return "liga-mx"
    return None


def parse_scoutpicks_h2h_page(
    home_team: str, away_team: str, page: str, source_url: str,
    cutoff: str, end_date: str,
) -> list[dict[str, Any]]:
    """Parse the public H2H table; aggregated cards stay distinct from yellow cards."""
    output, seen = [], set()
    home_pattern = re.compile(flexible_team_pattern(home_team), re.IGNORECASE)
    away_pattern = re.compile(flexible_team_pattern(away_team), re.IGNORECASE)
    for table in extract_html_tables(page or ""):
        header_index, indexes = None, {}
        for idx, row in enumerate(table[:10]):
            heads = [norm(cell) for cell in row]
            date_idx = next((i for i, value in enumerate(heads) if value in {"fecha", "date"}), None)
            match_idx = next((i for i, value in enumerate(heads) if "partido" in value or value in {"match", "fixture"}), None)
            corners_idx = next((i for i, value in enumerate(heads) if "corner" in value), None)
            cards_idx = next((i for i, value in enumerate(heads) if "tarjeta" in value or "card" in value), None)
            if date_idx is not None and match_idx is not None:
                header_index = idx
                indexes = {
                    "date": date_idx, "match": match_idx, "corners": corners_idx, "cards": cards_idx,
                    "competition": next((i for i, value in enumerate(heads) if "torneo" in value or "competition" in value), None),
                }
                break
        if header_index is None:
            continue
        for row in table[header_index + 1:]:
            if max(indexes["date"], indexes["match"]) >= len(row):
                continue
            match_date = parse_spanish_public_date(row[indexes["date"]])
            if not match_date or not cutoff <= match_date <= end_date:
                continue
            match_text = str(row[indexes["match"]] or "")
            home_found, away_found = home_pattern.search(match_text), away_pattern.search(match_text)
            if not home_found or not away_found:
                continue
            if home_found.start() < away_found.start():
                actual_home, actual_away = home_team, away_team
            else:
                actual_home, actual_away = away_team, home_team
            score = parse_numeric_pair(match_text)
            if not score:
                continue
            corners = parse_numeric_pair(row[indexes["corners"]]) if indexes["corners"] is not None and indexes["corners"] < len(row) else None
            cards = parse_numeric_pair(row[indexes["cards"]]) if indexes["cards"] is not None and indexes["cards"] < len(row) else None
            competition = row[indexes["competition"]] if indexes["competition"] is not None and indexes["competition"] < len(row) else "Liga MX"
            key = (match_date, canonical_team_key(actual_home), canonical_team_key(actual_away))
            if key in seen:
                continue
            seen.add(key)
            result = make_match(
                date_value=match_date, home=actual_home, away=actual_away,
                gh=score[0], ga=score[1], competition=competition,
                source="ScoutPicks · historial H2H público",
                corners_h=corners[0] if corners else None,
                corners_a=corners[1] if corners else None,
                cards_h=cards[0] if cards else None,
                cards_a=cards[1] if cards else None,
            )
            if result:
                result["source_urls"] = [source_url]
                result["source_checks"] = ["ScoutPicks · fecha, equipos, marcador y estadísticas publicadas"]
                result["verification_level"] = "public H2H table with corners and total cards"
                output.append(result)
    return sorted(output, key=lambda row: row["date"], reverse=True)



def parse_scoutpicks_day_month(value: Any) -> tuple[int, int] | None:
    raw = norm(value)
    match = re.search(r"(?<!\d)(\d{1,2})\s+([a-z]+)", raw)
    if not match:
        return None
    months = {
        "ene": 1, "enero": 1, "feb": 2, "febrero": 2, "mar": 3, "marzo": 3,
        "abr": 4, "abril": 4, "may": 5, "mayo": 5, "jun": 6, "junio": 6,
        "jul": 7, "julio": 7, "ago": 8, "agosto": 8, "sept": 9, "sep": 9,
        "set": 9, "septiembre": 9, "setiembre": 9, "oct": 10, "octubre": 10,
        "nov": 11, "noviembre": 11, "dic": 12, "diciembre": 12,
    }
    month_name = match.group(2)
    month = months.get(month_name) or months.get(month_name[:4]) or months.get(month_name[:3])
    day = parse_int(match.group(1))
    return (day, month) if day and month else None


def parse_scoutpicks_team_match_stats(
    team_name: str, page: str, fixtures: list[dict[str, Any]], source_url: str
) -> list[dict[str, Any]]:
    """Enrich known finished fixtures from ScoutPicks' team results table.

    The source lists scores from that team's perspective and corners/cards as
    team first, opponent second. We orient the values back to home/away only
    after matching rival, venue, score and a one-day local/UTC date window.
    """
    output = []
    target_fixtures = [
        row for row in fixtures or []
        if isinstance(row, dict) and not row.get("data_conflict", False)
        and (same_team(team_name, row.get("home")) or same_team(team_name, row.get("away")))
    ]
    tables = extract_html_tables(page or "")
    for table in tables:
        header_index, indexes = None, {}
        for idx, row in enumerate(table[:12]):
            heads = [norm(cell) for cell in row]
            fields = {
                "date": next((i for i, value in enumerate(heads) if value in {"fecha", "date"}), None),
                "opponent": next((i for i, value in enumerate(heads) if value in {"rival", "opponent"}), None),
                "venue": next((i for i, value in enumerate(heads) if value in {"l v", "local visitante", "venue"}), None),
                "score": next((i for i, value in enumerate(heads) if value in {"resultado", "result", "score"}), None),
                "corners": next((i for i, value in enumerate(heads) if "corner" in value), None),
                "cards": next((i for i, value in enumerate(heads) if "tarjeta" in value or "card" in value), None),
            }
            if all(fields[key] is not None for key in ("date", "opponent", "venue", "score")):
                header_index, indexes = idx, fields
                break
        if header_index is None:
            continue
        for raw_row in table[header_index + 1:]:
            needed = [indexes[key] for key in ("date", "opponent", "venue", "score")]
            if max(needed) >= len(raw_row):
                continue
            day_month = parse_scoutpicks_day_month(raw_row[indexes["date"]])
            if not day_month:
                continue
            venue_label = norm(raw_row[indexes["venue"]])
            if venue_label in {"l", "local", "home"}:
                expected_side = "home"
            elif venue_label in {"v", "visitante", "away"}:
                expected_side = "away"
            else:
                continue
            score = parse_numeric_pair(raw_row[indexes["score"]])
            if not score:
                continue
            corners = (
                parse_numeric_pair(raw_row[indexes["corners"]])
                if indexes["corners"] is not None and indexes["corners"] < len(raw_row) else None
            )
            cards = (
                parse_numeric_pair(raw_row[indexes["cards"]])
                if indexes["cards"] is not None and indexes["cards"] < len(raw_row) else None
            )
            if not corners and not cards:
                continue
            opponent_text = raw_row[indexes["opponent"]]
            candidates = []
            for fixture in target_fixtures:
                team_is_home = same_team(team_name, fixture.get("home"))
                team_side = "home" if team_is_home else "away"
                if team_side != expected_side:
                    continue
                opponent = fixture.get("away") if team_is_home else fixture.get("home")
                if not same_team(opponent_text, opponent):
                    continue
                team_goals = fixture.get("home_goals") if team_is_home else fixture.get("away_goals")
                opponent_goals = fixture.get("away_goals") if team_is_home else fixture.get("home_goals")
                if (team_goals, opponent_goals) != score:
                    continue
                try:
                    fixture_day = date.fromisoformat(str(fixture.get("date")))
                    listed_day = date(fixture_day.year, day_month[1], day_month[0])
                except (TypeError, ValueError):
                    continue
                distance = abs((listed_day - fixture_day).days)
                if distance <= 1:
                    candidates.append((distance, fixture))
            if not candidates:
                continue
            candidates.sort(key=lambda item: item[0])
            fixture = candidates[0][1]
            team_is_home = same_team(team_name, fixture.get("home"))
            corners_h = corners[0] if corners and team_is_home else corners[1] if corners else None
            corners_a = corners[1] if corners and team_is_home else corners[0] if corners else None
            cards_h = cards[0] if cards and team_is_home else cards[1] if cards else None
            cards_a = cards[1] if cards and team_is_home else cards[0] if cards else None
            row = make_match(
                date_value=fixture["date"], home=fixture["home"], away=fixture["away"],
                gh=fixture["home_goals"], ga=fixture["away_goals"],
                competition=fixture.get("competition") or "Liga MX",
                source="ScoutPicks · estadísticas del equipo",
                corners_h=corners_h, corners_a=corners_a,
                cards_h=cards_h, cards_a=cards_a,
            )
            if row:
                row["source_urls"] = [source_url]
                row["source_checks"] = ["ScoutPicks · rival, sede, marcador y fecha cotejados"]
                row["verification_level"] = "team results table · exact fixture matched"
                output.append(row)
        if output:
            break
    return merge_matches([output]) if output else []



def extract_scoutpicks_match_detail_urls(page: str, source_url: str) -> list[str]:
    parser = SearchLinkCollector()
    parser.feed(page or "")
    urls = []
    for item in parser.links:
        raw = str(item.get("url") or "").strip()
        if not raw:
            continue
        if raw.startswith("/"):
            raw = "https://scoutpicks.app" + raw
        elif raw.startswith("//"):
            raw = "https:" + raw
        parsed = urlparse(raw)
        host = (parsed.hostname or "").lower().removeprefix("www.")
        if host == "scoutpicks.app" and "/es/partidos/" in parsed.path and raw not in urls:
            urls.append(raw)
    return urls


async def load_scoutpicks_match_detail_stats(
    urls: list[str], fixtures: list[dict[str, Any]], max_pages: int = 32
) -> tuple[list[dict[str, Any]], list[str], int]:
    """Fetch linked ScoutPicks match reports; require exact teams/date/score."""
    unique_urls = list(dict.fromkeys(urls or []))[:max(0, min(40, int(max_pages)))]
    semaphore = asyncio.Semaphore(4)
    async def fetch(url):
        async with semaphore:
            try:
                return url, await get_text(url, ttl_hours=24), None
            except Exception as exc:
                return url, "", f"ScoutPicks match details {type(exc).__name__}"
    responses = await asyncio.gather(*(fetch(url) for url in unique_urls))
    output, errors = [], []
    for url, page, error in responses:
        if error:
            errors.append(error)
            continue
        for fixture in fixtures or []:
            row = parse_public_match_stats_page(fixture, page, url)
            if not row:
                continue
            row["source_checks"] = list(row.get("source_checks") or []) + [
                "ScoutPicks · fecha ±1 día, equipos y marcador exactos"
            ]
            row["verification_level"] = "ScoutPicks match detail · exact fixture matched"
            output.append(row)
            break
    return merge_matches([output]) if output else [], errors, len(responses)


async def load_scoutpicks_team_match_stats(
    home_name: str, away_name: str,
    home_rows: list[dict[str, Any]], away_rows: list[dict[str, Any]],
    h2h_rows: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[str], dict[str, int]]:
    """Import recent-form corners/cards from both ScoutPicks team result tables."""
    competition_slug = scoutpicks_competition_slug(
        merge_matches([home_rows or [], away_rows or [], h2h_rows or []])
    )
    if not competition_slug:
        return [], ["ScoutPicks team stats: no se identificó una competición compatible."], {"pages": 0, "matches": 0}
    fixtures = merge_matches([home_rows or [], away_rows or [], h2h_rows or []])
    teams = [home_name, away_name]
    team_urls = [
        f"https://scoutpicks.app/es/equipos/{competition_slug}/{scoutpicks_team_slug(team)}"
        for team in teams
    ]
    h2h_urls = [
        f"https://scoutpicks.app/es/enfrentamientos/{competition_slug}/{scoutpicks_team_slug(home_name)}-vs-{scoutpicks_team_slug(away_name)}"
    ]
    urls = team_urls + h2h_urls
    async def fetch(url):
        try:
            return url, await get_text(url, ttl_hours=8), None
        except Exception as exc:
            return url, "", f"ScoutPicks team stats {url}: {type(exc).__name__}"
    responses = await asyncio.gather(*(fetch(url) for url in urls))
    rows, errors = [], []
    detail_urls = []
    for url, page, error in responses:
        if error:
            errors.append(error)
            continue
        detail_urls.extend(extract_scoutpicks_match_detail_urls(page, url))
        if url in team_urls:
            team_slug = url.rstrip("/").split("/")[-1]
            team = home_name if team_slug == scoutpicks_team_slug(home_name) else away_name
            rows.extend(parse_scoutpicks_team_match_stats(team, page, fixtures, url))
    detail_rows, detail_errors, detail_count = await load_scoutpicks_match_detail_stats(
        detail_urls, fixtures, max_pages=32
    )
    errors.extend(detail_errors)
    combined = merge_matches([rows, detail_rows]) if rows or detail_rows else []
    return combined, errors, {
        "pages": sum(1 for _, page, error in responses if page and not error),
        "detail_pages": detail_count,
        "detail_urls": len(set(detail_urls)),
        "matches": len(combined),
    }


async def load_scoutpicks_h2h(
    home_team: str, away_team: str, recent_rows: list[dict[str, Any]],
    cutoff: str, end_date: str,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Fetch the competition-specific ScoutPicks H2H archive."""
    competition_slug = scoutpicks_competition_slug(recent_rows)
    if not competition_slug:
        return [], ["ScoutPicks H2H: no se identificó una competición compatible."]
    h, a = scoutpicks_team_slug(home_team), scoutpicks_team_slug(away_team)
    urls = [
        f"https://scoutpicks.app/es/enfrentamientos/{competition_slug}/{h}-vs-{a}",
        f"https://scoutpicks.app/es/enfrentamientos/{competition_slug}/{a}-vs-{h}",
    ]
    async def fetch(url):
        try:
            page = await get_text(url, ttl_hours=8)
        except Exception as exc:
            return [], f"ScoutPicks H2H: {type(exc).__name__}"
        rows = parse_scoutpicks_h2h_page(home_team, away_team, page, url, cutoff, end_date)
        return rows, None if rows else "ScoutPicks H2H: no se encontraron filas verificables."
    results = await asyncio.gather(*(fetch(url) for url in urls))
    output, errors = [], []
    for rows, error in results:
        output.extend(rows)
        if error:
            errors.append(error)
    return merge_matches([output]) if output else [], errors


def fixture_is_finished(fixture: dict[str, Any]) -> bool:
    match_date = fixture.get("date")
    if not match_date:
        return False
    today = datetime.now(timezone.utc).date().isoformat()
    if match_date < today:
        return True
    if match_date > today:
        return False
    kickoff = fixture.get("kickoff_uk")
    if not kickoff:
        return False
    try:
        local_date = datetime.strptime(match_date + " " + kickoff, "%Y-%m-%d %H:%M")
        local_date = local_date.replace(tzinfo=ZoneInfo("Europe/London"))
        return datetime.now(timezone.utc) >= local_date.astimezone(timezone.utc) + timedelta(hours=3)
    except Exception:
        return False


def parse_statz_profile(team: str, page: str) -> list[dict[str, Any]]:
    found = find_game_table(extract_html_tables(page))
    if not found:
        return []
    table, header_index, headers, date_index, opponent_index, score_index = found
    competition_index = next((i for i, h in enumerate(headers) if h in {"competition", "league"}), None)
    side_index = next((i for i, h in enumerate(headers) if h in {"h a", "venue", "home away", "side"}), None)
    today = date.today().isoformat()
    output = []
    seen = set()
    for cells in table[header_index + 1:]:
        if max(date_index, opponent_index, score_index) >= len(cells):
            continue
        match_date = parse_date(cells[date_index])
        if not match_date or match_date > today:
            continue
        side, opponent = statz_side_and_opponent(cells[opponent_index])
        if side is None and side_index is not None and side_index < len(cells):
            venue = norm(cells[side_index])
            side = "H" if venue in {"h", "home"} else "A" if venue in {"a", "away"} else None
        if side not in {"H", "A"} or not opponent:
            continue
        team_goals, opponent_goals = parse_score_pair(cells[score_index])
        if team_goals is None or opponent_goals is None:
            continue
        if side == "H":
            home, away = team, opponent
            goals_home, goals_away = team_goals, opponent_goals
        else:
            home, away = opponent, team
            goals_home, goals_away = opponent_goals, team_goals
        key = (match_date, canonical_team_key(home), canonical_team_key(away))
        if key in seen:
            continue
        seen.add(key)
        competition = cells[competition_index] if competition_index is not None and competition_index < len(cells) else "Temporada actual"
        row = make_match(
            date_value=match_date, home=home, away=away,
            gh=goals_home, ga=goals_away,
            competition=competition or "Temporada actual",
            source="Statz 2026/27",
        )
        if row:
            row["verification_level"] = "Statz team history"
            row["source_checks"] = ["Statz team history"]
            output.append(row)
    return sorted(output, key=lambda item: item["date"], reverse=True)


async def load_statz_team(team: str) -> tuple[list[dict[str, Any]], list[str], dict[str, Any]]:
    """Loads the team's current public Statz results page; no API key is used."""
    url = f"https://statz.ai/team/{statz_slug(team)}"
    errors: list[str] = []
    try:
        # Keep the cache short so newly completed fixtures do not remain stale for a day.
        page = await get_text(url, ttl_hours=1)
    except Exception as exc:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        if status:
            errors.append(f"Statz: HTTP {status} al consultar el perfil público de {team}.")
        else:
            errors.append(f"Statz: {type(exc).__name__} al consultar el perfil público de {team}.")
        return [], errors, {}

    meta = extract_statz_page_meta(team, page)
    rows = parse_statz_profile(team, page)
    if not rows:
        errors.append(
            f"Statz: la página de {team} respondió, pero no se pudo interpretar su tabla de partidos."
        )
    elif len(rows) < 10:
        errors.append(f"Statz: solo se pudieron extraer {len(rows)}/10 partidos del perfil actual de {team}.")
    return rows, errors, meta


def apply_statz_metric(
    team: str,
    matches: list[dict[str, Any]],
    page: str,
    team_field: str,
    opponent_field: str,
    source_name: str,
) -> int:
    found = find_game_table(extract_html_tables(page))
    if not found:
        return 0
    table, header_index, headers, date_index, opponent_index, score_index = found
    team_header = norm(team)
    own_index = next((i for i, h in enumerate(headers) if i > score_index and h == team_header), None)
    opponent_stat_index = next(
        (i for i, h in enumerate(headers) if own_index is not None and i > own_index and h in {"opponent", "opposition"}),
        None,
    )
    if own_index is None or opponent_stat_index is None:
        return 0
    updated = 0
    for cells in table[header_index + 1:]:
        if max(date_index, opponent_index, score_index, own_index, opponent_stat_index) >= len(cells):
            continue
        match_date = parse_date(cells[date_index])
        if not match_date:
            continue
        side, opponent = statz_side_and_opponent(cells[opponent_index])
        if side not in {"H", "A"}:
            continue
        team_value = parse_int(cells[own_index])
        opponent_value = parse_int(cells[opponent_stat_index])
        score_home, score_away = parse_score_pair(cells[score_index])
        if team_value is None or opponent_value is None or score_home is None:
            continue
        for match in matches:
            if match["date"] != match_date:
                continue
            team_is_home = same_team(team, match["home"])
            recorded_opponent = match["away"] if team_is_home else match["home"]
            expected_side = "H" if team_is_home else "A"
            if side != expected_side or not same_team(recorded_opponent, opponent):
                continue
            if (score_home, score_away) != (match["home_goals"], match["away_goals"]):
                match["data_conflict"] = True
                match.setdefault("score_conflicts", []).append({
                    "score": f"{score_home}-{score_away}", "source": source_name,
                })
                break
            if team_is_home:
                match[team_field] = team_value
                match[opponent_field] = opponent_value
            else:
                match[team_field] = opponent_value
                match[opponent_field] = team_value
            match["sources"] = sorted(set(match.get("sources", []) + [source_name]))
            match.setdefault("source_checks", []).append(source_name)
            updated += 1
            break
    return updated


class MatchAnchorCollector(HTMLParser):
    """Collects public match links and their visible text from ordinary HTML pages."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links = []
        self.current = None

    def handle_starttag(self, tag, attrs):
        if tag == "a" and self.current is None:
            self.current = {"url": dict(attrs).get("href", ""), "parts": []}

    def handle_endtag(self, tag):
        if tag == "a" and self.current is not None:
            text_value = re.sub(r"\s+", " ", " ".join(self.current["parts"])).strip()
            if text_value:
                self.links.append({"url": self.current["url"], "text": text_value})
            self.current = None

    def handle_data(self, data):
        if self.current is not None:
            self.current["parts"].append(data)

BETEXPLORER_TEAM_URLS = {
    "molynes united": "https://www.betexplorer.com/football/team/molynes-united/EqamFmnd/results/",
    "humble lions": "https://www.betexplorer.com/football/team/humble-lions/lGr4z8rK/results/results/",
}


PUBLIC_TEAM_PAGES = {
    "molynes united": {
        "oleball": "https://oleball.com/team/molynes-united",
        "gsa": "https://globalsportsarchive.com/en/soccer/team/molynes-united-fc/10526/matches",
        "besoccer": "https://www.besoccer.com/team/matches/molynes-united",
        "orcascore": "https://orcascore.com/en/team/molynes-united-fc?tab=results",
    },
    "humble lions": {
        "oleball": "https://oleball.com/team/humble-lions",
        "gsa": "https://globalsportsarchive.com/en/soccer/team/humble-lion-fc/15496/matches",
        "besoccer": "https://www.besoccer.com/team/matches/humble-lions",
        "orcascore": "https://orcascore.com/en/team/humble-lions-fc?tab=results",
    },
    "barcelona": {
        "besoccer": "https://www.besoccer.com/team/matches/barcelona",
        "orcascore": "https://orcascore.com/en/team/fc-barcelona?tab=results",
    },
    "manchester united": {
        "soccerbase": "https://www.soccerbase.com/teams/team.sd?teamTabs=results&team_id=1724",
        "mufcinfo": "https://www.mufcinfo.com/manupag/season/2026-2027",
    },
    "rb leipzig": {
        "soccerbase": "https://www.soccerbase.com/teams/team.sd?season_id=159&teamTabs=results&team_id=5709",
        "footballwebpages": "https://www.footballwebpages.co.uk/rb-leipzig/fixtures-results",
    },
}


def clean_team_cell(value: Any) -> str:
    text_value = re.sub(r"\s+", " ", str(value or "")).strip()
    text_value = re.sub(r"^(?:image|img)\s+", "", text_value, flags=re.IGNORECASE)
    return text_value.strip(" \t\r\n-|")


def attach_public_source(row: dict[str, Any], source: str, url: str) -> dict[str, Any]:
    row["source_urls"] = [url]
    row["source_checks"] = [source]
    row["verification_level"] = "single-public-source"
    return row


def parse_oleball_profile(team: str, page: str, source_url: str) -> list[dict[str, Any]]:
    """Parses Oleball's public HTML results table."""
    output = []
    seen = set()
    for table in extract_html_tables(page):
        header_index = None
        indexes = {}
        for i, cells in enumerate(table[:5]):
            heads = [norm(x) for x in cells]
            if "date" in heads and "score" in heads:
                header_index = i
                indexes = {
                    "date": heads.index("date"),
                    "score": heads.index("score"),
                    "home": next((j for j, h in enumerate(heads) if h in {"home", "home team"}), None),
                    "away": next((j for j, h in enumerate(heads) if h in {"away", "away team"}), None),
                }
                break
        if header_index is None:
            continue
        for cells in table[header_index + 1:]:
            date_idx, score_idx = indexes["date"], indexes["score"]
            if max(date_idx, score_idx) >= len(cells):
                continue
            home_idx = indexes["home"]
            away_idx = indexes["away"]
            if home_idx is None or away_idx is None:
                home_idx, away_idx = score_idx - 1, score_idx + 1
            if min(home_idx, away_idx) < 0 or max(home_idx, away_idx) >= len(cells):
                continue
            match_date = parse_date(cells[date_idx])
            home = clean_team_cell(cells[home_idx])
            away = clean_team_cell(cells[away_idx])
            gh, ga = parse_score_pair(cells[score_idx])
            if not match_date or match_date > date.today().isoformat():
                continue
            if not home or not away or gh is None or ga is None:
                continue
            if not (same_team(team, home) or same_team(team, away)):
                continue
            row = make_match(
                date_value=match_date, home=home, away=away, gh=gh, ga=ga,
                competition="Jamaica Premier League", source="Oleball resultados",
            )
            if row:
                attach_public_source(row, "Oleball resultados", source_url)
                key = match_key(row)
                if key not in seen:
                    seen.add(key)
                    output.append(row)
    return sorted(output, key=lambda row: row["date"], reverse=True)


def parse_gsa_profile(team: str, page: str, source_url: str) -> list[dict[str, Any]]:
    """Reads GSA last-match rows from anchor text and plain visible page text."""
    output = []
    seen = set()

    def add_label(label: str):
        label = re.sub(r"[\xa0\u2007\u202f]+", " ", str(label or ""))
        label = re.sub(r"\s+", " ", label).strip()
        date_match = re.match(r"^(\d{2}\.\d{2}\.\d{4})\s+", label)
        if not date_match:
            return
        match_date = parse_date(date_match.group(1))
        if not match_date or match_date > date.today().isoformat():
            return
        body = re.sub(r"\s+[WDL]\s*$", "", label[date_match.end():].strip(), flags=re.IGNORECASE)
        score_match = re.search(r"(?<!\d)(\d{1,2})\s*:\s*(\d{1,2})(?!\d)", body)
        if not score_match:
            return
        home = clean_team_cell(body[:score_match.start()])
        away = clean_team_cell(body[score_match.end():])
        if not home or not away or not (same_team(team, home) or same_team(team, away)):
            return
        row = make_match(
            date_value=match_date, home=home, away=away,
            gh=score_match.group(1), ga=score_match.group(2),
            competition="Jamaica Premier League", source="Global Sports Archive",
        )
        if row:
            attach_public_source(row, "Global Sports Archive", source_url)
            key = match_key(row)
            if key not in seen:
                seen.add(key)
                output.append(row)

    parser = MatchAnchorCollector()
    try:
        parser.feed(page or "")
        for link in parser.links:
            add_label(link.get("text", ""))
    except Exception:
        pass

    # Some GSA responses expose visible match text outside normal anchor nodes.
    # Parse only the Last Matches section and exclude the upcoming fixtures block.
    if len(output) < 10:
        plain = html_text(page or "")
        if "Last Matches" in plain:
            section = plain.split("Last Matches", 1)[1]
            if "Next Matches" in section:
                section = section.split("Next Matches", 1)[0]
        else:
            section = plain
        date_matches = list(re.finditer(r"\b\d{2}\.\d{2}\.\d{4}\b", section))
        for index, found in enumerate(date_matches):
            end = date_matches[index + 1].start() if index + 1 < len(date_matches) else len(section)
            add_label(found.group(0) + " " + section[found.end():end])

    return sorted(output, key=lambda row: row["date"], reverse=True)


def target_at_edge(text: str, team: str) -> tuple[str, str] | None:
    """Splits two visible team labels when the searched club is at either edge."""
    value = re.sub(r"\s+", " ", str(text or "")).strip(" \t\r\n-|")
    aliases = set(ALIAS_LOOKUP.get(norm(team), frozenset({norm(team)})))
    aliases.add(norm(team))
    for alias in sorted((x for x in aliases if x), key=len, reverse=True):
        pattern = r"(?<![A-Za-z0-9])" + r"[\s\-_]+".join(re.escape(x) for x in alias.split()) + r"(?![A-Za-z0-9])"
        found = re.search(pattern, value, re.IGNORECASE)
        if not found:
            continue
        before = value[:found.start()].strip(" \t\r\n-|")
        after = value[found.end():].strip(" \t\r\n-|")
        if not before and after:
            return team, after
        if before and not after:
            return before, team
    return None


def parse_fbref_profile(team: str, page: str, source_url: str) -> list[dict[str, Any]]:
    """Reads FBref schedule tables using explicit date, venue, opponent and FT goals."""
    output = []
    seen = set()
    for table in extract_html_tables(page):
        header_index = None
        indexes: dict[str, int] = {}
        for i, cells in enumerate(table[:12]):
            heads = [norm(value) for value in cells]
            date_idx = next((j for j, h in enumerate(heads) if h in {"date", "match date"}), None)
            venue_idx = next((j for j, h in enumerate(heads) if h in {"venue", "home away"}), None)
            gf_idx = next((j for j, h in enumerate(heads) if h in {"gf", "goals for"}), None)
            ga_idx = next((j for j, h in enumerate(heads) if h in {"ga", "goals against"}), None)
            opponent_idx = next((j for j, h in enumerate(heads) if h in {"opponent", "opposition"}), None)
            if None not in (date_idx, venue_idx, gf_idx, ga_idx, opponent_idx):
                header_index = i
                indexes = {
                    "date": date_idx, "venue": venue_idx, "gf": gf_idx,
                    "ga": ga_idx, "opponent": opponent_idx,
                    "competition": next((j for j, h in enumerate(heads) if h in {"comp", "competition"}), -1),
                }
                break
        if header_index is None:
            continue
        for cells in table[header_index + 1:]:
            required = [indexes[key] for key in ("date", "venue", "gf", "ga", "opponent")]
            if max(required) >= len(cells):
                continue
            match_date = parse_date(cells[indexes["date"]])
            gf = parse_int(cells[indexes["gf"]])
            ga = parse_int(cells[indexes["ga"]])
            opponent = clean_team_cell(cells[indexes["opponent"]])
            venue = norm(cells[indexes["venue"]])
            if not match_date or match_date > date.today().isoformat():
                continue
            if gf is None or ga is None or not opponent:
                continue
            if venue in {"home", "h"}:
                home, away, gh, gaway = team, opponent, gf, ga
            elif venue in {"away", "a"}:
                home, away, gh, gaway = opponent, team, ga, gf
            else:
                continue
            competition_idx = indexes["competition"]
            competition = (
                clean_team_cell(cells[competition_idx])
                if competition_idx >= 0 and competition_idx < len(cells)
                else "Competición actual"
            )
            row = make_match(
                date_value=match_date, home=home, away=away, gh=gh, ga=gaway,
                competition=competition, source="FBref resultados",
            )
            if row:
                attach_public_source(row, "FBref resultados", source_url)
                key = match_key(row)
                if key not in seen:
                    seen.add(key)
                    output.append(row)
    return sorted(output, key=lambda row: row["date"], reverse=True)


def parse_soccerbase_profile(team: str, page: str, source_url: str) -> list[dict[str, Any]]:
    """Parses Soccerbase rows where the score sits in an unlabelled cell between Home/Away."""
    output = []
    seen = set()
    for table in extract_html_tables(page):
        header_index = None
        indexes: dict[str, int] = {}
        for i, cells in enumerate(table[:12]):
            heads = [norm(value) for value in cells]
            date_idx = next((j for j, h in enumerate(heads) if h in {"date", "match date"}), None)
            home_idx = next((j for j, h in enumerate(heads) if h in {"home", "home team"}), None)
            away_idx = next((j for j, h in enumerate(heads) if h in {"away", "away team"}), None)
            if None not in (date_idx, home_idx, away_idx):
                header_index = i
                indexes = {
                    "date": date_idx, "home": home_idx, "away": away_idx,
                    "competition": next((j for j, h in enumerate(heads) if h in {"competition", "comp", "league"}), 0),
                }
                break
        if header_index is None:
            continue
        for cells in table[header_index + 1:]:
            required = [indexes[key] for key in ("date", "home", "away")]
            if max(required) >= len(cells):
                continue
            match_date = parse_date(cells[indexes["date"]])
            def soccerbase_team(value: Any) -> str:
                cleaned = clean_team_cell(value)
                # The page appends hidden shirt-number and kickoff metadata to
                # anchor text; remove that suffix while preserving the club label.
                cleaned = re.sub(
                    " [0-9]+ [0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}.*$",
                    "",
                    cleaned,
                )
                return cleaned.strip()
            home = soccerbase_team(cells[indexes["home"]])
            away = soccerbase_team(cells[indexes["away"]])
            # Soccerbase leaves the score column header blank. It appears after
            # Home and before Away; do not mistake the later W/D/L cell for score.
            score_candidates = list(range(indexes["home"] + 1, indexes["away"]))
            score_pair = None
            for score_idx in score_candidates:
                if score_idx < len(cells):
                    candidate = parse_score_pair(cells[score_idx])
                    if candidate[0] is not None:
                        score_pair = candidate
                        break
            if not match_date or match_date > date.today().isoformat():
                continue
            gh, ga = score_pair if score_pair else (None, None)
            if not home or not away or gh is None or ga is None:
                continue
            if not (same_team(team, home) or same_team(team, away)):
                continue
            competition_idx = indexes["competition"]
            competition = clean_team_cell(cells[competition_idx]) if 0 <= competition_idx < len(cells) else "Competición actual"
            row = make_match(
                date_value=match_date, home=home, away=away, gh=gh, ga=ga,
                competition=competition, source="Soccerbase resultados",
            )
            if row:
                attach_public_source(row, "Soccerbase resultados", source_url)
                key = match_key(row)
                if key not in seen:
                    seen.add(key)
                    output.append(row)
    return sorted(output, key=lambda row: row["date"], reverse=True)



def parse_mufcinfo_profile(team: str, page: str, source_url: str) -> list[dict[str, Any]]:
    """Reads MUFCInfo's season ledger: opponent, competition, F-A and H/A."""
    output = []
    seen = set()
    for table in extract_html_tables(page):
        header_index = None
        columns: dict[str, int] = {}
        for i, cells in enumerate(table[:15]):
            heads = [norm(value) for value in cells]
            date_idx = next((j for j, h in enumerate(heads) if h in {"date", "match date"}), None)
            opponent_idx = next((j for j, h in enumerate(heads) if h in {"opponent", "opponents"}), None)
            score_idx = next((j for j, h in enumerate(heads) if h in {"f a", "fa", "for against", "score"}), None)
            venue_idx = next((j for j, h in enumerate(heads) if h in {"han", "h a", "home away", "venue"}), None)
            if None not in (date_idx, opponent_idx, score_idx, venue_idx):
                header_index = i
                columns = {
                    "date": date_idx, "opponent": opponent_idx, "score": score_idx,
                    "venue": venue_idx,
                    "competition": next((j for j, h in enumerate(heads) if h in {"comp", "competition"}), -1),
                }
                break
        if header_index is None:
            continue
        for cells in table[header_index + 1:]:
            required = [columns[key] for key in ("date", "opponent", "score", "venue")]
            if max(required) >= len(cells):
                continue
            match_date = parse_date(cells[columns["date"]])
            opponent = clean_team_cell(cells[columns["opponent"]])
            gf, ga = parse_score_pair(cells[columns["score"]])
            venue = norm(cells[columns["venue"]])
            if not match_date or match_date > date.today().isoformat():
                continue
            if not opponent or gf is None or ga is None:
                continue
            if venue in {"h", "home"}:
                home, away, gh, gaway = team, opponent, gf, ga
            elif venue in {"a", "away"}:
                home, away, gh, gaway = opponent, team, ga, gf
            else:
                continue
            comp_idx = columns["competition"]
            competition = clean_team_cell(cells[comp_idx]) if 0 <= comp_idx < len(cells) else "Competición actual"
            row = make_match(
                date_value=match_date, home=home, away=away, gh=gh, ga=gaway,
                competition=competition, source="MUFCInfo resultados",
            )
            if row:
                attach_public_source(row, "MUFCInfo resultados", source_url)
                key = match_key(row)
                if key not in seen:
                    seen.add(key)
                    output.append(row)
    return sorted(output, key=lambda row: row["date"], reverse=True)


def parse_footballwebpages_profile(team: str, page: str, source_url: str) -> list[dict[str, Any]]:
    """Reads team-perspective results from Football Web Pages, without guessing venue."""
    output = []
    seen = set()
    today = date.today()
    season_start_year = today.year if today.month >= 8 else today.year - 1
    for table in extract_html_tables(page):
        for cells in table:
            if len(cells) < 3:
                continue
            day_text = clean_team_cell(cells[0])
            # Football Web Pages includes a hidden H/A venue cell before the opponent.
            # The page also has a compact layout without that extra cell.
            venue_marker = norm(cells[1])
            if venue_marker in {"h", "a", "home", "away"} and len(cells) >= 4:
                opponent = clean_team_cell(cells[2])
                score_start = 3
            else:
                opponent = clean_team_cell(cells[1])
                score_start = 2
            score_idx = next(
                (i for i in range(score_start, len(cells)) if parse_score_pair(cells[i])[0] is not None),
                None,
            )
            if not opponent or score_idx is None:
                continue
            date_match = re.search(r"(\d{1,2})\s+([A-Za-z]{3,9})", day_text)
            if not date_match:
                continue
            day_value, month_name = date_match.groups()
            try:
                month_value = datetime.strptime(month_name[:3].title(), "%b").month
            except ValueError:
                continue
            year_value = season_start_year if month_value >= 8 else season_start_year + 1
            match_date = parse_date(f"{int(day_value):02d} {month_name[:3].title()} {year_value}")
            team_goals, opponent_goals = parse_score_pair(cells[score_idx])
            if not match_date or match_date > today.isoformat():
                continue
            if team_goals is None or opponent_goals is None:
                continue
            if norm(opponent) in {"opponent", "postponed", "cancelled", "abandoned"}:
                continue
            record = {
                "date": match_date,
                "team": team,
                "opponent": opponent,
                "team_goals": team_goals,
                "opponent_goals": opponent_goals,
                "source_urls": [source_url],
                "source_checks": ["Football Web Pages resultados"],
                "sources": ["Football Web Pages resultados"],
                "verification_level": "team-perspective-public-result",
                "perspective_only": True,
            }
            key = (record["date"], canonical_team_key(record["team"]), canonical_team_key(record["opponent"]))
            if key not in seen:
                seen.add(key)
                output.append(record)
    return sorted(output, key=lambda row: row["date"], reverse=True)


def parse_betexplorer_profile(team: str, page: str, source_url: str) -> list[dict[str, Any]]:
    """Reads played match rows from BetExplorer's public HTML results page."""
    output = []
    seen = set()

    # First try the table structure, where home, away, full-time score and date
    # normally occupy separate cells.
    for table in extract_html_tables(page):
        for cells in table:
            if not cells:
                continue
            date_index = next((i for i, value in enumerate(cells) if parse_date(value)), None)
            score_index = next((i for i, value in enumerate(cells) if parse_score_pair(value)[0] is not None), None)
            if date_index is None or score_index is None or score_index < 2:
                continue
            home = re.sub(r"^\d+\.\s*Round\s*", "", cells[score_index - 2]).strip()
            away = cells[score_index - 1].strip()
            if not home or not away or not (same_team(team, home) or same_team(team, away)):
                continue
            gh, ga = parse_score_pair(cells[score_index])
            row = make_match(
                date_value=cells[date_index], home=home, away=away, gh=gh, ga=ga,
                competition="Competición actual", source="BetExplorer resultados",
            )
            if row:
                row["source_urls"] = [source_url]
                row["source_checks"] = ["BetExplorer resultados"]
                row["verification_level"] = "single-public-source"
                key = match_key(row)
                if key not in seen:
                    seen.add(key)
                    output.append(row)

    # BetExplorer also has a div-rendered layout on some pages; read each round block.
    if len(output) < 10:
        plain = html_text(page)
        row_pattern = re.compile(
            r"\b\d{1,2}\.\s*Round\b(.*?)(?=\b\d{1,2}\.\s*Round\b|\bHelp:|\bCopyright|$)",
            re.IGNORECASE | re.DOTALL,
        )
        for match in row_pattern.finditer(plain):
            segment = match.group(1)
            date_match = re.search(r"\b\d{2}\.\d{2}\.\d{4}\b", segment)
            score_match = re.search(r"(?<!\d)(\d{1,2})\s*:\s*(\d{1,2})(?!\d)", segment)
            if not date_match or not score_match:
                continue
            sides = target_at_edge(segment[:score_match.start()], team)
            if not sides:
                continue
            home, away = sides
            row = make_match(
                date_value=date_match.group(0), home=home, away=away,
                gh=score_match.group(1), ga=score_match.group(2),
                competition="Competición actual", source="BetExplorer resultados",
            )
            if row:
                row["source_urls"] = [source_url]
                row["source_checks"] = ["BetExplorer resultados"]
                row["verification_level"] = "single-public-source"
                key = match_key(row)
                if key not in seen:
                    seen.add(key)
                    output.append(row)

    today = date.today().isoformat()
    return sorted(
        [row for row in output if row["date"] <= today],
        key=lambda row: row["date"],
        reverse=True,
    )


def parse_besoccer_profile(team: str, page: str, source_url: str) -> list[dict[str, Any]]:
    """Reads completed FT/AET/PEN match links from BeSoccer's public team history."""
    parser = MatchAnchorCollector()
    parser.feed(page or "")
    output = []
    seen = set()
    for link in parser.links:
        label = link["text"]
        if not re.match(r"^(?:FT|AET|PEN|FIN)\s+", label, re.IGNORECASE):
            continue
        date_match = re.search(r"(\d{1,2}\s+[A-Za-z]{3}\s+\d{4})$", label)
        if not date_match:
            continue
        match_date = parse_date(date_match.group(1))
        if not match_date or match_date > date.today().isoformat():
            continue
        body = label[:date_match.start()].strip()
        body = re.sub(r"^(?:FT|AET|PEN|FIN)\s+", "", body, flags=re.IGNORECASE)
        round_match = re.search(
            r"\b(?:Round|Matchday|Week|Jornada|Fecha)\s+\d+\s+",
            body,
            re.IGNORECASE,
        )
        if round_match:
            body = body[round_match.end():].strip()
        body = re.sub(
            r"^(?:LaLiga|La Liga|UEFA Champions League|Champions League|Primera División|Primera Division|"
            r"Premier League|Jamaica Premier League|Copa del Rey|FA Cup|Bundesliga|Serie A|Ligue 1)\.?\s+",
            "", body, flags=re.IGNORECASE,
        )
        score_match = re.search(r"(?<!\d)(\d{1,2})\s*[-–:]\s*(\d{1,2})(?!\d)", body)
        if not score_match:
            continue
        home = body[:score_match.start()].strip(" -|")
        away = body[score_match.end():].strip(" -|")
        if not home or not away or not (same_team(team, home) or same_team(team, away)):
            continue
        row = make_match(
            date_value=match_date, home=home, away=away,
            gh=score_match.group(1), ga=score_match.group(2),
            competition="Competición actual", source="BeSoccer resultados",
        )
        if row:
            row["source_urls"] = [source_url]
            row["source_checks"] = ["BeSoccer resultados"]
            row["verification_level"] = "single-public-source"
            key = match_key(row)
            if key not in seen:
                seen.add(key)
                output.append(row)
    return sorted(output, key=lambda row: row["date"], reverse=True)


def parse_orcascore_profile(team: str, page: str, source_url: str) -> list[dict[str, Any]]:
    """Parses completed football matches from OrcaScore's public team history."""
    plain = html_text(page or "")
    output = []
    seen = set()
    today = date.today()
    season_start_year = today.year if today.month >= 8 else today.year - 1
    season_start = date(season_start_year, 8, 1)

    pattern = re.compile(
        r"\bFT\s+(\d{1,2})\s+([A-Za-z]{3})\s+(.*?)(?=\bFT\s+\d{1,2}\s+[A-Za-z]{3}\s+|$)",
        re.IGNORECASE | re.DOTALL,
    )
    for match in pattern.finditer(plain):
        day_value, month_name, rest = match.groups()
        try:
            month_value = datetime.strptime(month_name.title(), "%b").month
        except ValueError:
            continue
        year_value = season_start_year if month_value >= 8 else season_start_year + 1
        match_date = parse_date(f"{int(day_value):02d} {month_name.title()} {year_value}")
        if not match_date or not (season_start.isoformat() <= match_date <= today.isoformat()):
            continue

        segment = re.sub(r"\s+", " ", rest).strip()
        score_match = re.search(r"(.+?)\s+(\d{1,2})\s+(\d{1,2})\s*$", segment)
        if not score_match:
            continue
        sides = target_at_edge(score_match.group(1), team)
        if not sides:
            continue
        home, away = sides
        row = make_match(
            date_value=match_date, home=home, away=away,
            gh=score_match.group(2), ga=score_match.group(3),
            competition="Competición actual", source="OrcaScore",
        )
        if row:
            attach_public_source(row, "OrcaScore", source_url)
            key = match_key(row)
            if key not in seen:
                seen.add(key)
                output.append(row)

    return sorted(output, key=lambda row: row["date"], reverse=True)


async def resolve_betexplorer_team_url(team: str) -> str | None:
    known = BETEXPLORER_TEAM_URLS.get(norm(team))
    if known:
        return known
    query = quote_plus(f'site:betexplorer.com/football/team "{team}" results fixtures')
    search_urls = [
        "https://www.bing.com/search?q=" + query + "&count=10",
        "https://html.duckduckgo.com/html/?q=" + query,
    ]
    semaphore = asyncio.Semaphore(2)
    pages = await asyncio.gather(*(bounded_fetch(url, semaphore) for url in search_urls))
    for _, page in pages:
        for entry in parse_search_results(page or ""):
            url = entry.get("url", "")
            host = (urlparse(url).hostname or "").lower()
            path = urlparse(url).path
            if "betexplorer.com" not in host or "/football/team/" not in path:
                continue
            if norm(team) not in norm(entry.get("title", "") + " " + entry.get("snippet", "")):
                continue
            base = path.rstrip("/")
            if not base.endswith("/results"):
                base += "/results"
            return "https://www.betexplorer.com" + base + "/"
    return None


async def discover_public_team_pages(team: str) -> tuple[dict[str, str], list[str]]:
    """Discover supported public team-result pages when a club is not preconfigured."""
    aliases = set(ALIAS_LOOKUP.get(norm(team), frozenset({norm(team)})))
    aliases.add(norm(team))
    # Search every result-page adapter already implemented below. Previously
    # discovery stopped as soon as two providers were found, so clubs with a
    # third/fourth useful source never got cross-checked against it.
    queries = [
        ("besoccer", f'site:besoccer.com/team/matches "{team}" football results'),
        ("orcascore", f'site:orcascore.com/en/team "{team}" football results'),
        ("gsa", f'site:globalsportsarchive.com/en/soccer/team "{team}" matches'),
        ("betexplorer", f'site:betexplorer.com/football "{team}" results team'),
        ("fbref", f'site:fbref.com/en/squads "{team}" scores fixtures'),
        ("soccerbase", f'site:soccerbase.com/teams/team.sd "{team}" results'),
        ("mufcinfo", f'site:mufcinfo.com/manupag/season "{team}" results'),
        ("footballwebpages", f'site:footballwebpages.co.uk "{team}" fixtures results'),
        ("oleball", f'site:oleball.com/team "{team}" matches results'),
    ]
    search_urls = []
    for _, query in queries:
        encoded = quote_plus(query)
        search_urls.extend([
            "https://www.bing.com/search?q=" + encoded + "&count=8",
            "https://html.duckduckgo.com/html/?q=" + encoded,
        ])

    semaphore = asyncio.Semaphore(3)

    async def fetch_search(url: str):
        async with semaphore:
            try:
                return url, await get_text(url, ttl_hours=3), None
            except Exception as exc:
                return url, None, f"{type(exc).__name__}"

    results = await asyncio.gather(*(fetch_search(url) for url in search_urls))
    discovered: dict[str, str] = {}
    errors = []
    for search_url, page, error in results:
        if not page:
            errors.append(
                f"búsqueda pública {urlparse(search_url).hostname}: {error or 'sin respuesta'}"
            )
            continue
        for entry in parse_search_results(page):
            target_url = unwrap_search_url(entry.get("url", ""))
            parsed_url = urlparse(target_url)
            host = (parsed_url.hostname or "").lower()
            title_text = norm((entry.get("title") or "") + " " + (entry.get("snippet") or ""))
            path = parsed_url.path.rstrip("/")
            if not target_url.startswith("https://"):
                continue
            if not any(alias and alias in title_text for alias in aliases):
                continue
            if host.endswith("besoccer.com") and path.startswith("/team/matches/"):
                discovered.setdefault("besoccer", target_url)
            elif host.endswith("orcascore.com") and path.startswith("/en/team/"):
                discovered.setdefault(
                    "orcascore", target_url.split("?", 1)[0] + "?tab=results"
                )
            elif host.endswith("globalsportsarchive.com") and path.startswith("/en/soccer/team/"):
                discovered.setdefault(
                    "gsa",
                    "https://www.globalsportsarchive.com" + (
                        path if path.endswith("/matches") else path + "/matches"
                    ),
                )
            elif host.endswith("betexplorer.com") and path.startswith("/football/"):
                discovered.setdefault("betexplorer", target_url)
            elif host.endswith("fbref.com") and path.startswith("/en/squads/"):
                discovered.setdefault("fbref", target_url)
            elif host.endswith("soccerbase.com") and path.startswith("/teams/team.sd"):
                discovered.setdefault("soccerbase", target_url)
            elif host.endswith("mufcinfo.com") and path.startswith("/manupag/season/"):
                discovered.setdefault("mufcinfo", target_url)
            elif host.endswith("footballwebpages.co.uk") and path.endswith("/fixtures-results"):
                discovered.setdefault("footballwebpages", target_url)
            elif host.endswith("oleball.com") and path.startswith("/team/"):
                discovered.setdefault("oleball", target_url)

    # BetExplorer's resolver is an independent fallback even when two other
    # sources were found; it can supply additional corroboration for sparse clubs.
    if "betexplorer" not in discovered:
        try:
            bet_url = await resolve_betexplorer_team_url(team)
        except Exception:
            bet_url = None
        if bet_url:
            discovered["betexplorer"] = bet_url

    if not discovered:
        errors.append(
            f"No se encontraron páginas de resultados de proveedores públicos compatibles para {team}."
        )
    return discovered, errors


async def load_crosschecked_public_history(team: str) -> tuple[list[dict[str, Any]], list[str], dict[str, Any]]:
    """Cross-check public results from two independent pages; no sports API or key."""
    pages_for_team = PUBLIC_TEAM_PAGES.get(norm(team))
    if not pages_for_team:
        aliases = ALIAS_LOOKUP.get(norm(team), frozenset())
        pages_for_team = next(
            (value for key, value in PUBLIC_TEAM_PAGES.items() if key in aliases),
            None,
        )

    route_errors = []
    if pages_for_team:
        urls = dict(pages_for_team)
    else:
        urls, route_errors = await discover_public_team_pages(team)

    bet_url = BETEXPLORER_TEAM_URLS.get(norm(team))
    if bet_url:
        urls["betexplorer"] = bet_url
    if not urls:
        return [], route_errors, {"route_discovery": {"providers_found": 0}}

    async def fetch(name: str, url: str):
        try:
            response = await HTTP.get(url, timeout=25.0)
            response.raise_for_status()
            return name, url, response.text, None, response.status_code
        except Exception as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            return name, url, None, f"{name}: {type(exc).__name__}: {str(exc)[:180]}", status

    fetched = await asyncio.gather(*(fetch(name, url) for name, url in urls.items()))
    errors = list(route_errors)
    diagnostics: dict[str, Any] = {
        "route_discovery": {"providers_found": len(urls), "dynamic": not bool(pages_for_team)}
    }
    pages = {}
    for name, url, body, error, status in fetched:
        diagnostics[name] = {"url": url, "status": status, "bytes": len(body or "")}
        if error:
            errors.append(error)
        elif body:
            pages[name] = (url, body)

    parsed = {}
    for name, (url, body) in pages.items():
        if name == "oleball":
            parsed[name] = parse_oleball_profile(team, body, url)
        elif name == "gsa":
            parsed[name] = parse_gsa_profile(team, body, url)
        elif name == "besoccer":
            parsed[name] = parse_besoccer_profile(team, body, url)
        elif name == "orcascore":
            parsed[name] = parse_orcascore_profile(team, body, url)
        elif name == "betexplorer":
            parsed[name] = parse_betexplorer_profile(team, body, url)
        elif name == "fbref":
            parsed[name] = parse_fbref_profile(team, body, url)
        elif name == "soccerbase":
            parsed[name] = parse_soccerbase_profile(team, body, url)
        elif name == "mufcinfo":
            parsed[name] = parse_mufcinfo_profile(team, body, url)
        elif name == "footballwebpages":
            parsed[name] = parse_footballwebpages_profile(team, body, url)
        diagnostics[name]["parsed_matches"] = len(parsed[name])

    source_names = {
        "oleball": "Oleball resultados",
        "gsa": "Global Sports Archive",
        "besoccer": "BeSoccer resultados",
        "orcascore": "OrcaScore resultados",
        "betexplorer": "BetExplorer resultados",
        "fbref": "FBref resultados",
        "soccerbase": "Soccerbase resultados",
        "mufcinfo": "MUFCInfo resultados",
        "footballwebpages": "Football Web Pages resultados",
    }
    for name in urls:
        if name in pages and not parsed.get(name):
            errors.append(
                f"{source_names[name]}: no se pudieron extraer resultados de {team}."
            )

    providers = list(parsed.keys())
    matched = {}
    for i, provider_a in enumerate(providers):
        for provider_b in providers[i + 1:]:
            # Join only identical completed results, allowing one day for timezone differences.
            for a in parsed[provider_a]:
                for b in parsed[provider_b]:
                    # Football Web Pages reports goals from the named club's
                    # perspective and does not publish venue. It can corroborate a
                    # Soccerbase fixture only when date, opponent and both goals agree.
                    if a.get("perspective_only") != b.get("perspective_only"):
                        perspective = a if a.get("perspective_only") else b
                        normal = b if a.get("perspective_only") else a
                        if not same_team(team, perspective.get("team")):
                            continue
                        if same_team(team, normal.get("home")):
                            actual_team_goals, actual_opp_goals = normal["home_goals"], normal["away_goals"]
                            actual_opponent = normal["away"]
                        elif same_team(team, normal.get("away")):
                            actual_team_goals, actual_opp_goals = normal["away_goals"], normal["home_goals"]
                            actual_opponent = normal["home"]
                        else:
                            continue
                        if (
                            not same_team(perspective.get("opponent"), actual_opponent)
                            or perspective.get("team_goals") != actual_team_goals
                            or perspective.get("opponent_goals") != actual_opp_goals
                        ):
                            continue
                    else:
                        if a.get("perspective_only") and b.get("perspective_only"):
                            continue
                        if not (
                            same_team(a["home"], b["home"])
                            and same_team(a["away"], b["away"])
                            and a["home_goals"] == b["home_goals"]
                            and a["away_goals"] == b["away_goals"]
                        ):
                            continue
                    try:
                        delta = abs(
                            (date.fromisoformat(a["date"]) - date.fromisoformat(b["date"])).days
                        )
                    except ValueError:
                        continue
                    if delta > 1:
                        continue
                    if a.get("perspective_only"):
                        preferred = b
                    elif b.get("perspective_only"):
                        preferred = a
                    else:
                        preferred = a if provider_a == "oleball" else b if provider_b == "oleball" else a
                    key = (
                        preferred["date"],
                        canonical_team_key(preferred["home"]),
                        canonical_team_key(preferred["away"]),
                    )
                    row = matched.get(key)
                    if row is None:
                        row = preferred.copy()
                        matched[key] = row
                    row["sources"] = sorted(set(
                        row.get("sources", []) + a.get("sources", []) + b.get("sources", [])
                    ))
                    row["source_checks"] = sorted(set(
                        row.get("source_checks", [])
                        + [source_names[provider_a], source_names[provider_b]]
                    ))
                    row["source_urls"] = sorted(set(
                        row.get("source_urls", [])
                        + a.get("source_urls", []) + b.get("source_urls", [])
                    ))
                    row["verification_level"] = "two-public-source-consensus"

    verified = sorted(matched.values(), key=lambda row: row["date"], reverse=True)
    diagnostics["consensus_matches"] = len(verified)
    diagnostics["provider_counts"] = {name: len(rows) for name, rows in parsed.items()}
    if len(verified) < 10:
        diagnostics["provider_samples"] = {
            name: [
                ({
                    "date": row.get("date"),
                    "team": row.get("team"),
                    "opponent": row.get("opponent"),
                    "team_goals": row.get("team_goals"),
                    "opponent_goals": row.get("opponent_goals"),
                    "perspective_only": True,
                } if row.get("perspective_only") else {
                    "date": row.get("date"),
                    "home": row.get("home"),
                    "away": row.get("away"),
                    "home_goals": row.get("home_goals"),
                    "away_goals": row.get("away_goals"),
                })
                for row in rows[:12]
            ]
            for name, rows in parsed.items()
        }
    diagnostics["consensus_dates"] = [row["date"] for row in verified[:12]]
    if len(verified) < 10:
        errors.append(
            f"Consenso insuficiente: {len(verified)}/10 partidos corroborados entre al menos dos fuentes públicas."
        )
    return verified, errors, diagnostics


async def load_public_team_history(team: str) -> tuple[list[dict[str, Any]], list[str]]:
    rows, errors, details = await load_crosschecked_public_history(team)
    if len(rows) < 10 and details:
        providers = []
        for name, info in details.items():
            if isinstance(info, dict) and "url" in info:
                providers.append(
                    f'{name}: HTTP {info.get("status") or "sin respuesta"}, '
                    f'{info.get("bytes", 0)} bytes, '
                    f'{info.get("parsed_matches", 0)} partidos extraídos'
                )
        providers.append(f'Consenso entre fuentes: {details.get("consensus_matches", len(rows))}/10')
        errors.append("Diagnóstico de fuentes: " + " · ".join(providers))
    return rows, errors


@app.get("/api/source-check")
async def source_check(team: str):
    rows, errors, details = await load_crosschecked_public_history(team)
    return {
        "team": team,
        "version": APP_VERSION,
        "verified_count": len(rows),
        "latest_matches": [
            {
                "date": row["date"], "home": row["home"], "away": row["away"],
                "score": f'{row["home_goals"]}-{row["away_goals"]}',
                "sources": row.get("sources", []),
            }
            for row in rows[:10]
        ],
        "source_diagnostics": details,
        "errors": errors,
    }


@app.get("/api/health")
async def health():
    return {"ok": True, "name": "Football Edge API", "version": APP_VERSION}

class AnalyzeRequest(BaseModel):
    home: str = Field(min_length=2, max_length=100)
    away: str = Field(min_length=2, max_length=100)


async def load_available_bookmaker_markets(
    home_team: str,
    away_team: str,
    history_rows: list[dict[str, Any]],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Return exact current OddsPapi markets with prices from distinct operators."""
    if not os.environ.get("ODDSPAPI_API_KEY", "").strip():
        return {
            "provider": "OddsPapi",
            "configured": False,
            "status": "odds_source_not_configured",
            "message": (
                "No se muestran picks apostables: falta ODDSPAPI_API_KEY. "
                "Las frecuencias históricas no se consideran cuotas disponibles."
            ),
        }, []

    competition_names: set[str] = set()
    code_labels = {
        "E0": "Premier League", "E1": "Championship", "E2": "League One",
        "E3": "League Two", "SP1": "La Liga", "SP2": "La Liga2",
        "I1": "Serie A", "I2": "Serie B", "D1": "Bundesliga",
        "D2": "2. Bundesliga", "F1": "Ligue 1", "F2": "Ligue 2",
        "N1": "Eredivisie", "B1": "Jupiler Pro League",
        "P1": "Primeira Liga", "SC0": "Premiership", "SC1": "Championship",
        "SC2": "League One", "SC3": "League Two", "T1": "Super Lig",
        "G1": "Super League",
    }
    for row in history_rows or []:
        label = str(row.get("competition") or "").strip()
        label_key = norm(label)
        if label and not label_key.startswith("football data") and label_key not in {
            "competicion actual", "competicion actual consenso web", "competicion no identificada"
        }:
            competition_names.add(label)
        code = FD_MAP.get((norm(row.get("_country")), norm(row.get("_league_name"))))
        if code in code_labels:
            competition_names.add(code_labels[code])

    if not competition_names:
        return {
            "provider": "OddsPapi", "configured": True,
            "status": "competition_not_identified",
            "message": "La fuente de cuotas está configurada, pero no se pudo identificar una competición compatible.",
        }, []

    now = datetime.now(timezone.utc)
    window_end = now + timedelta(days=7)
    try:
        from football_odds_provider import games as fetch_football_odds
        from oddspapi_provider import _bookmaker_identity
        feed = await asyncio.to_thread(
            fetch_football_odds, now, window_end, sorted(competition_names)
        )
    except Exception as exc:
        message = str(exc).strip() or type(exc).__name__
        return {
            "provider": "OddsPapi", "configured": True,
            "status": "odds_provider_error", "message": message[:420],
        }, []

    provider_status = str(feed.get("provider_status") or "").strip()
    if provider_status:
        return {
            "provider": "OddsPapi",
            "configured": True,
            "status": provider_status,
            "message": str(feed.get("provider_warning") or "No hay cobertura confirmada de al menos dos casas habilitadas en OddsPapi."),
        }, []

    matching = []
    for fixture in feed.get("games") or []:
        if same_team(fixture.get("home_team"), home_team) and same_team(fixture.get("away_team"), away_team):
            matching.append((fixture, False))
        elif same_team(fixture.get("home_team"), away_team) and same_team(fixture.get("away_team"), home_team):
            matching.append((fixture, True))
    matching.sort(key=lambda item: str(item[0].get("start_time") or ""))

    if not matching:
        warning = str(feed.get("provider_warning") or "").strip()
        return {
            "provider": "OddsPapi", "configured": True,
            "status": "fixture_or_odds_not_found",
            "competitions_checked": sorted(competition_names),
            "message": (
                "No se encontró el partido con cuotas publicadas para las competiciones consultadas. "
                "No se generaron picks. " + warning
            ).strip(),
        }, []

    fixture, reversed_order = matching[0]
    available = []
    outcome_reverse = {"home": "away", "away": "home", "1x": "x2", "x2": "1x"}
    for market in fixture.get("markets") or []:
        family = str(market.get("market") or "")
        metric = market.get("metric")
        if reversed_order:
            if family == "team_total_home":
                family = "team_total_away"
            elif family == "team_total_away":
                family = "team_total_home"
            if isinstance(metric, str):
                if metric.endswith("_home"):
                    metric = metric[:-5] + "_away"
                elif metric.endswith("_away"):
                    metric = metric[:-5] + "_home"

        bookmakers = []
        seen_identities = set()
        for bookmaker, prices in (market.get("bookmakers") or {}).items():
            if not isinstance(prices, dict):
                continue
            identity = _bookmaker_identity(str(bookmaker))
            if not identity or identity in seen_identities:
                continue
            outcomes = {}
            for outcome, price in prices.items():
                key = str(outcome).strip().lower()
                if reversed_order:
                    key = outcome_reverse.get(key, key)
                try:
                    value = float(price)
                except (TypeError, ValueError):
                    continue
                if 1.0001 < value < 1000:
                    outcomes[key] = value
            # The provider normalizer only emits complete two-sided market pairs.
            # Re-check that this bookmaker has both canonical outcomes.
            expected_by_family = {
                "total": {"over", "under"},
                "asian_total": {"over", "under"},
                "team_total_home": {"over", "under"},
                "team_total_away": {"over", "under"},
                "stat_total": {"over", "under"},
                "one_x_two": {"home", "draw", "away"},
                "double_chance": {"1x", "12", "x2"},
                "btts": {"yes", "no"},
                "clean_sheet_home": {"yes", "no"},
                "clean_sheet_away": {"yes", "no"},
                "win_to_nil_home": {"yes", "no"},
                "win_to_nil_away": {"yes", "no"},
                "draw_no_bet": {"home", "away"},
                "asian_handicap": {"home", "away"},
                "three_way_handicap": {"home", "draw", "away"},
            }
            required = expected_by_family.get(family)
            if required and not required.issubset(outcomes):
                continue
            if not required and len(outcomes) < 2:
                continue
            bookmakers.append({"name": str(bookmaker), "outcomes": outcomes})
            seen_identities.add(identity)

        # Operator identity comes from the bookmaker slug, not the quote value.
        # Two legitimate target houses may publish identical prices; identical
        # odds do not mean the user cannot place the bet at both brands.
        if len(bookmakers) >= 2:
            available.append({
                "market": str(market.get("market_label") or market.get("market") or ""),
                "family": family,
                "line": market.get("line"),
                "metric": metric,
                "period": str(market.get("period") or "full_time"),
                "bookmaker_count": len(bookmakers),
                "bookmakers": bookmakers,
                "captured_at": market.get("captured_at"),
                "market_identities": len(seen_identities),
            })

    distinct_bookmakers = sorted({
        bookmaker["name"] for market in available for bookmaker in market["bookmakers"]
    })
    status = {
        "provider": "OddsPapi",
        "configured": True,
        "status": "markets_found" if available else "no_supported_market_with_consensus",
        "event_id": fixture.get("event_id"),
        "home_team": home_team,
        "away_team": away_team,
        "odds_fixture_home": fixture.get("home_team"),
        "odds_fixture_away": fixture.get("away_team"),
        "start_time": fixture.get("start_time"),
        "competition": fixture.get("competition"),
        "requested_order_reversed": reversed_order,
        "market_count": len(available),
        "bookmakers": distinct_bookmakers,
        "message": (
            "Cuotas observadas para la misma línea y el mismo lado en las casas independientes indicadas. "
            "La disponibilidad puede cambiar después de la hora de captura."
            if available else
            "El partido aparece en OddsPapi, pero no hay líneas compatibles cotizadas por al menos dos casas habilitadas."
        ),
    }
    return status, available


def build_verified_bookmaker_picks(
    home_name: str,
    away_name: str,
    home_last: list[dict[str, Any]],
    away_last: list[dict[str, Any]],
    h2h_rows: list[dict[str, Any]],
    available_markets: list[dict[str, Any]],
    max_picks: int = 5,
) -> list[dict[str, Any]]:
    """Choose a historical over/under side only when that exact side has fresh two-bookmaker quotes."""
    if len(home_last or []) < 5 or len(away_last or []) < 5:
        return []

    home_views = [team_view(row, home_name) for row in home_last if not row.get("data_conflict", False)]
    away_views = [team_view(row, away_name) for row in away_last if not row.get("data_conflict", False)]
    h2h_home = [team_view(row, home_name) for row in h2h_rows or [] if not row.get("data_conflict", False)]
    h2h_away = [team_view(row, away_name) for row in h2h_rows or [] if not row.get("data_conflict", False)]

    stat_fields = {
        "corners": ("total_corners", "team_corners", "opponent_corners"),
        "shots": ("total_shots", "team_shots", "opponent_shots"),
        "shots_on_target": ("total_sot", "team_sot", "opponent_sot"),
        "yellow_cards": ("total_yellow", "team_yellow", "opponent_yellow"),
        "red_cards": ("total_red", "team_red", "opponent_red"),
    }

    def values(rows, key):
        return [row.get(key) for row in rows if row.get(key) is not None]

    def sample_stats(samples, line, side):
        reports = []
        for name, observations in samples:
            clean = []
            for value in observations:
                try:
                    number = float(value)
                except (TypeError, ValueError):
                    continue
                if number == line:
                    continue  # Integer Asian lines can push; do not count pushes as wins or losses.
                clean.append(number)
            if len(clean) < 5:
                return None
            hits = sum(1 for value in clean if value > line) if side == "over" else sum(1 for value in clean if value < line)
            rate = hits / len(clean) * 100
            reports.append({
                "sample": name,
                "hits": hits,
                "total": len(clean),
                "observed_percent": round(rate, 1),
            })
        if len(reports) < 2:
            return None
        # A pick must be supported separately by both teams' recent data.
        if any(item["observed_percent"] < 55 for item in reports):
            return None
        total_hits = sum(item["hits"] for item in reports)
        total_n = sum(item["total"] for item in reports)
        pooled = total_hits / total_n * 100 if total_n else 0
        average = sum(item["observed_percent"] for item in reports) / len(reports)
        if pooled < 65 or average < 65:
            return None
        return {
            "observed_percent": round(average, 1),
            "pooled_percent": round(pooled, 1),
            "sample_size": total_n,
            "samples": reports,
        }

    now = datetime.now(timezone.utc)
    picks = []
    for market in available_markets or []:
        family = str(market.get("family") or "")
        period = norm(market.get("period") or "full_time").replace(" ", "").replace("_", "")
        if period != "fulltime":
            continue
        try:
            line = float(market.get("line"))
        except (TypeError, ValueError):
            line = None

        captured = market.get("captured_at")
        try:
            captured_at = datetime.fromisoformat(str(captured).replace("Z", "+00:00"))
            if captured_at.tzinfo is None:
                captured_at = captured_at.replace(tzinfo=timezone.utc)
            age = (now - captured_at.astimezone(timezone.utc)).total_seconds()
            if age < -300 or age > 600:
                continue
        except (TypeError, ValueError):
            continue

        # Count only distinct operators that quote the chosen outcome itself.
        try:
            from oddspapi_provider import _bookmaker_identity
        except Exception:
            continue
        bookmaker_quotes = {}
        for bookmaker in market.get("bookmakers") or []:
            name = str(bookmaker.get("name") or "").strip()
            identity = _bookmaker_identity(name)
            outcomes = bookmaker.get("outcomes") or {}
            if not name or not identity or identity in bookmaker_quotes:
                continue
            bookmaker_quotes[identity] = {"name": name, "outcomes": outcomes}

        # Distinct canonical bookmaker identities count even when both houses
        # display the same price. Known regional aliases (e.g. bet365 variants)
        # are already collapsed by _bookmaker_identity.
        if len(bookmaker_quotes) < 2:
            continue

        if family not in {"total", "asian_total", "team_total_home", "team_total_away", "stat_total"} or line is None:
            continue

        if family in {"total", "asian_total"}:
            groups = [
                ("Últimos partidos de " + home_name, values(home_views, "total_goals")),
                ("Últimos partidos de " + away_name, values(away_views, "total_goals")),
            ]
            if len(h2h_home) >= 5:
                groups.append(("Enfrentamientos directos", values(h2h_home, "total_goals")))
            selection_base = "goles totales"
        elif family in {"team_total_home", "team_total_away"}:
            own_name, rival_name, own_rows, rival_rows, own_h2h = (
                (home_name, away_name, home_views, away_views, h2h_home)
                if family == "team_total_home"
                else (away_name, home_name, away_views, home_views, h2h_away)
            )
            groups = [
                ("Ataque de " + own_name, values(own_rows, "team_goals")),
                ("Goles que concede " + rival_name, values(rival_rows, "opponent_goals")),
            ]
            if len(own_h2h) >= 5:
                groups.append(("Enfrentamientos directos de " + own_name, values(own_h2h, "team_goals")))
            selection_base = "goles de " + own_name
        else:
            metric = str(market.get("metric") or "").lower()
            side = None
            base = metric
            if metric.endswith("_home"):
                side, base = "home", metric[:-5]
            elif metric.endswith("_away"):
                side, base = "away", metric[:-5]
            if base not in stat_fields:
                continue
            total_key, own_key, conceded_key = stat_fields[base]
            if side == "home":
                groups = [
                    ("Producción de " + home_name, values(home_views, own_key)),
                    ("Lo que permite " + away_name, values(away_views, conceded_key)),
                ]
                h2h_groups = h2h_home
                selection_base = base.replace("_", " ") + " de " + home_name
                if len(h2h_groups) >= 5:
                    groups.append(("H2H de " + home_name, values(h2h_groups, own_key)))
            elif side == "away":
                groups = [
                    ("Producción de " + away_name, values(away_views, own_key)),
                    ("Lo que permite " + home_name, values(home_views, conceded_key)),
                ]
                h2h_groups = h2h_away
                selection_base = base.replace("_", " ") + " de " + away_name
                if len(h2h_groups) >= 5:
                    groups.append(("H2H de " + away_name, values(h2h_groups, own_key)))
            else:
                groups = [
                    ("Últimos partidos de " + home_name, values(home_views, total_key)),
                    ("Últimos partidos de " + away_name, values(away_views, total_key)),
                ]
                h2h = [team_view(row, home_name) for row in h2h_rows or [] if not row.get("data_conflict", False)]
                if len(h2h) >= 2:
                    groups.append(("Enfrentamientos directos", values(h2h, total_key)))
                selection_base = base.replace("_", " ") + " totales"

        for selection in ("over", "under"):
            side_stats = sample_stats(groups, line, selection)
            if not side_stats:
                continue
            quotes = []
            for bookmaker in bookmaker_quotes.values():
                try:
                    price = float((bookmaker["outcomes"] or {}).get(selection))
                except (TypeError, ValueError):
                    continue
                if 1.0001 < price < 1000:
                    quotes.append({"name": bookmaker["name"], "price": round(price, 4)})
            if len(quotes) < 2:
                continue
            selection_label = ("Más de " if selection == "over" else "Menos de ") + str(market.get("line")) + " " + selection_base
            picks.append({
                "family": family,
                "market": market.get("market"),
                "metric": market.get("metric"),
                "line": market.get("line"),
                "period": market.get("period"),
                "selection": selection,
                "selection_label": selection_label,
                "bookmaker_count": len(quotes),
                "bookmakers": quotes,
                "captured_at": captured,
                "observed_percent": side_stats["observed_percent"],
                "pooled_percent": side_stats["pooled_percent"],
                "sample_size": side_stats["sample_size"],
                "evidence": side_stats["samples"],
                "explanation": "La selección coincide con la línea y el lado cotizados; los porcentajes son frecuencias históricas observadas, no probabilidades garantizadas.",
            })

    # Keep the strongest exact lines, avoiding multiple recommendations for the same market family/metric.
    picks.sort(key=lambda item: (-item["observed_percent"], -item["sample_size"], -item["bookmaker_count"], str(item["market"])))
    selected = []
    used = set()
    for pick in picks:
        identity = (pick["family"], pick.get("metric"))
        if identity in used:
            continue
        selected.append(pick)
        used.add(identity)
        if len(selected) >= max(0, min(10, int(max_picks))):
            break
    for index, pick in enumerate(selected, start=1):
        pick["rank"] = index
    return selected




@app.post("/api/analyze")
async def analyze(body: AnalyzeRequest):
    if norm(body.home) == norm(body.away):
        return {"ok": False, "error": "Los dos equipos no pueden ser el mismo."}

    # Do not fuzzy-map an input to another club. Query exactly what the user typed.
    home_name = " ".join(body.home.split())
    away_name = " ".join(body.away.split())
    source_errors = []

    history_result = await asyncio.gather(
        load_football_charts(teams=(home_name, away_name)),
        return_exceptions=True,
    )
    if isinstance(history_result[0], Exception):
        history_rows = []
        source_errors.append(f"Football Charts: {type(history_result[0]).__name__}")
    else:
        history_rows = history_result[0]

    codes = league_codes_for_team(history_rows, home_name) | league_codes_for_team(history_rows, away_name)
    try:
        football_data_rows = await load_football_data(
            codes, teams=(home_name, away_name)
        ) if codes else []
    except Exception as exc:
        football_data_rows = []
        source_errors.append(f"Football-data.co.uk: {type(exc).__name__}")

    statz_results = await asyncio.gather(
        load_statz_team(home_name), load_statz_team(away_name), return_exceptions=True
    )
    if isinstance(statz_results[0], Exception):
        statz_home_rows, home_errors, home_meta = [], [f"Statz {home_name}: {type(statz_results[0]).__name__}"], {}
    else:
        statz_home_rows, home_errors, home_meta = statz_results[0]
    if isinstance(statz_results[1], Exception):
        statz_away_rows, away_errors, away_meta = [], [f"Statz {away_name}: {type(statz_results[1]).__name__}"], {}
    else:
        statz_away_rows, away_errors, away_meta = statz_results[1]
    source_errors.extend(home_errors + away_errors)

    # Fallback for clubs whose Statz page is unavailable: cross-check current
    # results from two public HTML pages before adding them to the last-10 sample.
    if len(statz_home_rows) < 10:
        public_home_rows, public_home_errors = await load_public_team_history(home_name)
        source_errors.extend(public_home_errors)
        statz_home_rows = merge_matches([statz_home_rows, public_home_rows])
        statz_home_rows = [
            row for row in statz_home_rows
            if not row.get("data_conflict", False)
            and (same_team(row.get("home"), home_name) or same_team(row.get("away"), home_name))
        ][:10]
    if len(statz_away_rows) < 10:
        public_away_rows, public_away_errors = await load_public_team_history(away_name)
        source_errors.extend(public_away_errors)
        statz_away_rows = merge_matches([statz_away_rows, public_away_rows])
        statz_away_rows = [
            row for row in statz_away_rows
            if not row.get("data_conflict", False)
            and (same_team(row.get("home"), away_name) or same_team(row.get("away"), away_name))
        ][:10]

    # If Statz still lists a fixture as "next" but that fixture should already be finished,
    # require agreement from two different public websites before inserting it into either history.
    fixture_candidates = []
    for meta in (home_meta, away_meta):
        fixture = meta.get("next_fixture") if meta else None
        if fixture and fixture_is_finished(fixture):
            key = (
                fixture["date"],
                canonical_team_key(fixture["home"]),
                canonical_team_key(fixture["away"]),
            )
            if not any(x[0] == key for x in fixture_candidates):
                fixture_candidates.append((key, fixture))

    verified_new_rows = []
    for _, fixture in fixture_candidates:
        exists = any(
            row["date"] == fixture["date"]
            and same_team(row["home"], fixture["home"])
            and same_team(row["away"], fixture["away"])
            for row in statz_home_rows + statz_away_rows
        )
        if exists:
            continue
        consensus = await verify_public_fixture(
            fixture["home"], fixture["away"], fixture["date"]
        )
        if not consensus.get("ok"):
            report = consensus.get("reports") or []
            report_text = "; ".join(
                f'{item.get("score", "sin marcador")} ({", ".join(item.get("domains") or [])})'
                for item in report
            )
            source_errors.append(
                f'No se incorporó el posible resultado desactualizado de Statz '
                f'{fixture["home"]} vs {fixture["away"]} ({fixture["date"]}) porque no hubo '
                f'consenso público independiente. {consensus.get("error", "")} {report_text}'
            )
            # One unverified "next match" must not hide the other verified history.
            continue
        new_row = make_match(
            date_value=fixture["date"],
            home=fixture["home"],
            away=fixture["away"],
            gh=consensus["home_goals"],
            ga=consensus["away_goals"],
            competition="Competición actual (consenso web)",
            source="Consenso HTML público",
        )
        if new_row:
            new_row["verification_level"] = "two-source-consensus"
            new_row["source_checks"] = list(consensus["domains"])
            new_row["source_urls"] = list(consensus["urls"])
            if fixture.get("url"):
                new_row["source_urls"].append(fixture["url"])
            verified_new_rows.append(new_row)
            source_errors.append(
                f'Nuevo resultado incorporado por consenso de {len(consensus["domains"])} páginas: '
                f'{fixture["home"]} {consensus["home_goals"]}-{consensus["away_goals"]} {fixture["away"]}.'
            )

    for row in verified_new_rows:
        if same_team(home_name, row["home"]) or same_team(home_name, row["away"]):
            statz_home_rows.append(row.copy())
        if same_team(away_name, row["home"]) or same_team(away_name, row["away"]):
            statz_away_rows.append(row.copy())

    statz_home_rows = sorted(
        [r for r in statz_home_rows if not r.get("data_conflict")],
        key=lambda r: r["date"], reverse=True
    )
    statz_away_rows = sorted(
        [r for r in statz_away_rows if not r.get("data_conflict")],
        key=lambda r: r["date"], reverse=True
    )
    # Query the competitions already identified for these clubs first. This
    # avoids fetching dozens of unrelated CSVs on the normal fallback path.
    try:
        open_matchday_rows, selected_errors, open_matchday_meta = await load_open_matchday_current_season(
            codes, statz_home_rows + statz_away_rows,
            teams=(home_name, away_name),
        )
    except Exception as exc:
        open_matchday_rows, selected_errors, open_matchday_meta = [], [
            f"open-matchday selected competitions: {type(exc).__name__}"
        ], {}
    source_errors.extend(selected_errors)

    def apply_current_csv_fallback(rows: list[dict[str, Any]]) -> None:
        nonlocal statz_home_rows, statz_away_rows
        fallback_home = current_official_team_rows(rows, home_name, 10)
        fallback_away = current_official_team_rows(rows, away_name, 10)
        if len(statz_home_rows) < 10 and fallback_home:
            statz_home_rows = merge_matches([statz_home_rows, fallback_home])
            statz_home_rows = [
                row for row in statz_home_rows
                if not row.get("data_conflict", False)
                and (same_team(row.get("home"), home_name) or same_team(row.get("away"), home_name))
            ][:10]
            home_errors.append(
                f"Se combinaron resultados verificables parciales del perfil de {home_name} "
                "con el CSV público de temporada actual."
            )
        if len(statz_away_rows) < 10 and fallback_away:
            statz_away_rows = merge_matches([statz_away_rows, fallback_away])
            statz_away_rows = [
                row for row in statz_away_rows
                if not row.get("data_conflict", False)
                and (same_team(row.get("home"), away_name) or same_team(row.get("away"), away_name))
            ][:10]
            away_errors.append(
                f"Se combinaron resultados verificables parciales del perfil de {away_name} "
                "con el CSV público de temporada actual."
            )

    apply_current_csv_fallback(open_matchday_rows)

    # The all-league public index is also a statistics backfill, not only a
    # missing-results fallback. Trigger it when core statistics are sparse.
    pre_broad_pool = merge_matches([football_data_rows, open_matchday_rows])
    home_probe = enrich_matches_from_pool(statz_home_rows[:10], pre_broad_pool)
    away_probe = enrich_matches_from_pool(statz_away_rows[:10], pre_broad_pool)
    needs_broad_stats = (
        stats_coverage_requires_broad_fallback(home_probe, home_name)
        or stats_coverage_requires_broad_fallback(away_probe, away_name)
    )
    broad_fallback_reason = (
        "recent statistics coverage below 70%"
        if needs_broad_stats else "fewer than ten verified recent results"
    )
    if len(statz_home_rows) < 10 or len(statz_away_rows) < 10 or needs_broad_stats:
        try:
            broad_rows, broad_errors, broad_meta = await load_open_matchday_all_current_season(
                teams=(home_name, away_name)
            )
            source_errors.extend(broad_errors)
            if broad_rows:
                open_matchday_rows = merge_matches([open_matchday_rows, broad_rows])
                open_matchday_meta = {
                    **(open_matchday_meta or {}),
                    **broad_meta,
                    "targeted_first": True,
                    "broad_fallback_reason": broad_fallback_reason,
                }
                apply_current_csv_fallback(open_matchday_rows)
        except Exception as exc:
            source_errors.append(f"open-matchday all competitions: {type(exc).__name__}")

    # Partial verified samples remain analyzable. Missing results and statistics
    # stay missing; the response exposes the actual sample size for each team.

    # The current verified result lists provide the fixture spine; public CSV
    # history fills statistics only when teams and final score agree.
    today = date.today()
    try:
        cutoff_for_h2h = today.replace(year=today.year - 3)
    except ValueError:
        cutoff_for_h2h = today.replace(year=today.year - 3, day=28)
    h2h_recent_rows = statz_home_rows + statz_away_rows + open_matchday_rows + history_rows + football_data_rows
    totalcorner_result, futbol24_result, general_h2h_result, statarea_result, scoutpicks_result = await asyncio.gather(
        load_totalcorner_h2h(home_name, away_name, cutoff_for_h2h.isoformat(), today.isoformat()),
        load_futbol24_h2h(home_name, away_name, h2h_recent_rows, cutoff_for_h2h.isoformat(), today.isoformat()),
        load_general_public_h2h(home_name, away_name, cutoff_for_h2h.isoformat(), today.isoformat()),
        load_statarea_h2h(home_name, away_name, h2h_recent_rows, cutoff_for_h2h.isoformat(), today.isoformat()),
        load_scoutpicks_h2h(home_name, away_name, h2h_recent_rows, cutoff_for_h2h.isoformat(), today.isoformat()),
        return_exceptions=True,
    )
    if isinstance(totalcorner_result, Exception):
        totalcorner_h2h_rows, totalcorner_h2h_errors = [], [
            f"TotalCorner H2H: {type(totalcorner_result).__name__}"
        ]
    else:
        totalcorner_h2h_rows, totalcorner_h2h_errors = totalcorner_result
    if isinstance(futbol24_result, Exception):
        futbol24_h2h_rows, futbol24_h2h_errors = [], [
            f"Futbol24 H2H: {type(futbol24_result).__name__}"
        ]
    else:
        futbol24_h2h_rows, futbol24_h2h_errors = futbol24_result
    source_errors.extend(totalcorner_h2h_errors + futbol24_h2h_errors)
    if isinstance(statarea_result, Exception):
        statarea_h2h_rows, statarea_h2h_errors = [], [f"Statarea H2H: {type(statarea_result).__name__}"]
    else:
        statarea_h2h_rows, statarea_h2h_errors = statarea_result
    source_errors.extend(statarea_h2h_errors)
    if isinstance(scoutpicks_result, Exception):
        scoutpicks_h2h_rows, scoutpicks_h2h_errors = [], [f"ScoutPicks H2H: {type(scoutpicks_result).__name__}"]
    else:
        scoutpicks_h2h_rows, scoutpicks_h2h_errors = scoutpicks_result
    source_errors.extend(scoutpicks_h2h_errors)

    if isinstance(general_h2h_result, Exception):
        general_public_h2h_rows, general_h2h_errors, general_h2h_details = [], [
            f"búsqueda H2H pública: {type(general_h2h_result).__name__}"
        ], {"matches": 0, "candidate_pages": 0, "parsed_pages": 0}
    else:
        general_public_h2h_rows, general_h2h_errors, general_h2h_details = general_h2h_result
    source_errors.extend(general_h2h_errors)

    # TotalCorner and Futbol24 are combined with a wider independent web search.
    # The wider search only contributes a fixture after two domains agree.
    public_h2h_rows = merge_matches([
        scoutpicks_h2h_rows, statarea_h2h_rows, totalcorner_h2h_rows, futbol24_h2h_rows, general_public_h2h_rows
    ])

    # Normalize a one-day timezone shift only when the teams and exact score agree.
    existing_results = history_rows + football_data_rows + open_matchday_rows + statz_home_rows + statz_away_rows
    aligned_h2h_rows = align_public_h2h_rows(public_h2h_rows, existing_results)

    stats_pool = merge_matches([football_data_rows, open_matchday_rows, aligned_h2h_rows])
    home_last = enrich_matches_from_pool(statz_home_rows[:10], stats_pool)
    away_last = enrich_matches_from_pool(statz_away_rows[:10], stats_pool)
    statz_rows = home_last + away_last
    all_rows = merge_matches([
        history_rows, football_data_rows, open_matchday_rows, statz_rows, aligned_h2h_rows
    ])
    try:
        cutoff_date = today.replace(year=today.year - 3)
    except ValueError:
        cutoff_date = today.replace(year=today.year - 3, day=28)
    cutoff = cutoff_date.isoformat()
    h2h_pool = merge_matches([all_rows])
    h2h = [
        r for r in h2h_pool
        if r["date"] >= cutoff and r["date"] <= today.isoformat()
        and not r.get("data_conflict", False)
        and ((same_team(r["home"], home_name) and same_team(r["away"], away_name))
             or (same_team(r["home"], away_name) and same_team(r["away"], home_name)))
    ]
    h2h = enrich_matches_from_pool(h2h, stats_pool)

    # Public HTML reports supplement stats not found in the CSVs. Keep the
    # complete H2H result list, but cap external report lookups to a predictable
    # budget for Render Free: four newest H2H, two recent home-team matches,
    # and two recent away-team matches. Missing values stay N/D.
    scoutpicks_team_rows, scoutpicks_team_errors, scoutpicks_team_meta = await load_scoutpicks_team_match_stats(
        home_name, away_name, home_last, away_last, h2h
    )
    source_errors.extend(scoutpicks_team_errors)
    if scoutpicks_team_rows:
        home_last = enrich_matches_from_pool(home_last, scoutpicks_team_rows)
        away_last = enrich_matches_from_pool(away_last, scoutpicks_team_rows)
        h2h = enrich_matches_from_pool(h2h, scoutpicks_team_rows)
        all_rows = merge_matches([all_rows, scoutpicks_team_rows])

    espn_targets = merge_matches([home_last, away_last, h2h])
    espn_stats_rows, espn_stats_errors, espn_stats_meta = await enrich_matches_from_espn(
        espn_targets, max_fixtures=32
    )
    source_errors.extend(espn_stats_errors)
    if espn_stats_rows:
        home_last = enrich_matches_from_pool(home_last, espn_stats_rows)
        away_last = enrich_matches_from_pool(away_last, espn_stats_rows)
        h2h = enrich_matches_from_pool(h2h, espn_stats_rows)
        all_rows = merge_matches([all_rows, espn_stats_rows])

    public_stats_targets = []
    public_stats_seen = set()
    priority_rows = (
        home_last[:10]
        + away_last[:10]
        + sorted(h2h, key=lambda row: row.get("date") or "", reverse=True)[:20]
    )
    for row in priority_rows:
        if public_match_stats_needed(row):
            key = match_key(row)
            if key not in public_stats_seen:
                public_stats_seen.add(key)
                public_stats_targets.append(row)
    public_stats_budget = 28
    public_stats_rows, public_stats_errors = await enrich_public_match_stats(
        public_stats_targets, max_fixtures=public_stats_budget
    )
    source_errors.extend(public_stats_errors)
    if public_stats_rows:
        home_last = enrich_matches_from_pool(home_last, public_stats_rows)
        away_last = enrich_matches_from_pool(away_last, public_stats_rows)
        h2h = enrich_matches_from_pool(h2h, public_stats_rows)
        all_rows = merge_matches([all_rows, public_stats_rows])

    unique_sources = sorted({
        source
        for row in all_rows + home_last + away_last + h2h
        for source in row.get("sources", [])
    })
    betting_status, available_markets = await load_available_bookmaker_markets(
        home_name, away_name,
        statz_home_rows + statz_away_rows + history_rows + football_data_rows + open_matchday_rows,
    )
    verified_picks = build_verified_bookmaker_picks(
        home_name, away_name, home_last, away_last, h2h, available_markets, max_picks=5
    )
    model_picks = build_best_picks(home_name, away_name, home_last, away_last, h2h, max_picks=5)
    if available_markets and not verified_picks:
        betting_status = {
            **betting_status,
            "message": (
                "Hay líneas con cuotas actuales en al menos dos casas, pero ninguna supera "
                "los filtros históricos de ataque y resistencia del rival. No se recomienda apostar."
            ),
        }
    return {
        "ok": True,
        "home_name": home_name,
        "away_name": away_name,
        "home_matches_found": len(team_rows(all_rows, home_name)),
        "away_matches_found": len(team_rows(all_rows, away_name)),
        "history_status": {
            "home_last10_complete": len(home_last) == 10,
            "away_last10_complete": len(away_last) == 10,
            "home_sample_size": len(home_last),
            "away_sample_size": len(away_last),
            "sample_status": "COMPLETE" if len(home_last) == 10 and len(away_last) == 10 else "PARTIAL",
            "excluded_score_conflicts": sum(1 for row in all_rows if row.get("data_conflict")),
            "home_latest_date": home_last[0]["date"] if home_last else None,
            "away_latest_date": away_last[0]["date"] if away_last else None,
            "home_current_games": len(statz_home_rows),
            "away_current_games": len(statz_away_rows),
        },
        "home_last10": [team_view(r, home_name) for r in home_last],
        "away_last10": [team_view(r, away_name) for r in away_last],
        "h2h": h2h,
        "h2h_source_status": {
            "from": cutoff,
            "to": today.isoformat(),
            "totalcorner": {"matches": len(totalcorner_h2h_rows), "errors": totalcorner_h2h_errors},
            "futbol24": {"matches": len(futbol24_h2h_rows), "errors": futbol24_h2h_errors},
            "statarea": {"matches": len(statarea_h2h_rows), "errors": statarea_h2h_errors},
            "scoutpicks": {"matches": len(scoutpicks_h2h_rows), "errors": scoutpicks_h2h_errors},
            "scoutpicks_team_stats": scoutpicks_team_meta,
            "general_public": general_h2h_details,
            "merged_verified_matches": len(public_h2h_rows),
            "final_h2h_matches": len(h2h),
        },
        "h2h_trends": build_h2h_summary(home_name, away_name, h2h),
        "best_picks": verified_picks,
        "model_picks": model_picks,
        "betting_status": betting_status,
        "available_markets": available_markets,
        "pick_method": (
            "Se compara el rendimiento reciente del equipo con la resistencia del rival. "
            "Solo se muestra una selección Más/Menos cuando el mismo mercado, línea y lado tienen "
            "cuota capturada por al menos dos casas independientes habilitadas en OddsPapi."
        ),
        "h2h_home": [team_view(r, home_name) for r in h2h],
        "h2h_away": [team_view(r, away_name) for r in h2h],
        "stats_coverage": {
            "home_last10": stats_categories_coverage([team_view(r, home_name) for r in home_last]),
            "away_last10": stats_categories_coverage([team_view(r, away_name) for r in away_last]),
            "h2h_home": stats_categories_coverage([team_view(r, home_name) for r in h2h]),
            "h2h_away": stats_categories_coverage([team_view(r, away_name) for r in h2h]),
        },
        "h2h_period": {"from": cutoff, "to": today.isoformat(), "years": 3},
        "data_totals": {
            "football_charts_rows": len(history_rows),
            "football_data_rows": len(football_data_rows),
            "open_matchday_rows": len(open_matchday_rows),
            "totalcorner_h2h_rows": len(totalcorner_h2h_rows),
            "futbol24_h2h_rows": len(futbol24_h2h_rows),
            "statarea_h2h_rows": len(statarea_h2h_rows),
            "scoutpicks_h2h_rows": len(scoutpicks_h2h_rows),
            "scoutpicks_team_stats_rows": len(scoutpicks_team_rows),
            "general_public_h2h_rows": len(general_public_h2h_rows),
            "statz_rows": len(statz_rows),
            "public_match_stats_rows": len(public_stats_rows),
            "espn_stats_rows": len(espn_stats_rows),
            "espn_stats_lookup": espn_stats_meta,
            "public_stats_lookup_budget": public_stats_budget,
            "public_stats_lookup_targets": len(public_stats_targets),
            "public_stats_lookup_attempted": min(len(public_stats_targets), public_stats_budget),
            "public_stats_lookup_policy": "Búsqueda pública por partido en varios idiomas, ScoutPicks, ESPN y CSV abiertos; los datos se incorporan solo tras validar equipos, fecha y marcador.",

            "independent_public_result_rows": len(verified_new_rows),
            "merged_rows": len(all_rows),
            "open_matchday": open_matchday_meta,
        },
        "sources": unique_sources,
        "source_errors": source_errors,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "coverage_note": (
            "Se combinan registros públicos de Statz, Football Charts, football-data.co.uk, open-matchday, ESPN, Statarea, ScoutPicks, TotalCorner y Futbol24. "
            "Cuando una fuente devuelve menos de diez partidos, se conservan y combinan las filas verificadas disponibles; el informe no se bloquea "
            "por una muestra parcial. Los partidos sin marcador final verificable no se inventan y se identifican como faltantes. "
            "Las estadísticas de ESPN se incorporan solo cuando coinciden equipos, fecha y marcador; los campos no publicados se mantienen como dato no publicado. "
            "El H2H reúne resultados públicos de ScoutPicks, Statarea, TotalCorner, Futbol24 y búsquedas web independientes; "
            "estas últimas exigen dos dominios coincidentes. Se incluyen amistosos si su fecha y marcador "
            "se pueden verificar. "
            "Los picks apostables no se generan por frecuencia histórica: solo se muestran mercados y líneas si una fuente de cuotas los confirma "
            "en al menos dos casas independientes. La cobertura de tiros, tiros a puerta, córners y tarjetas se muestra por separado."
        ),
    }


@app.on_event("shutdown")
async def shutdown_event():
    await HTTP.aclose()


# Wrap the complete FastAPI application so CORS headers are also present on
# unhandled 500 responses. This lets Safari distinguish server errors from
# genuine network/CORS connection failures.
app = CORSMiddleware(
    app,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)
