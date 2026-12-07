import asyncio
import csv
import io
import re
import unicodedata
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from difflib import SequenceMatcher
from typing import Any

import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

APP_VERSION = "1.2.0"
OPEN_MATCHDAY_TREE = "https://api.github.com/repos/oladeeayo/open-matchday/git/trees/master?recursive=1"
OPEN_MATCHDAY_RAW = "https://raw.githubusercontent.com/oladeeayo/open-matchday/master/"
FOOTBALL_CHARTS_CSV = "https://zenodo.org/records/23348754/files/football_charts_matches.csv?download=1"
FOOTBALL_DATA_BASE = "https://www.football-data.co.uk/mmz4281/{season}/{league}.csv"

app = FastAPI(title="Football Edge API", version=APP_VERSION)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)

HTTP = httpx.AsyncClient(
    timeout=httpx.Timeout(40.0, connect=15.0),
    follow_redirects=True,
    headers={"User-Agent": "FootballEdgePersonalResearch/1.0"},
)
CACHE: dict[str, tuple[datetime, Any]] = {}
CACHE_LOCK = asyncio.Lock()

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
    {"manchester united", "man utd", "man united"},
    {"manchester city", "man city"},
    {"tottenham hotspur", "tottenham", "spurs"},
    {"newcastle united", "newcastle"},
    {"wolverhampton wanderers", "wolves"},
    {"west ham united", "west ham"},
    {"brighton and hove albion", "brighton"},
    {"nottingham forest", "nott'm forest"},
    {"paris saint germain", "paris sg", "psg"},
    {"atletico madrid", "atletico de madrid", "atletico"},
    {"inter", "inter milan", "internazionale"},
    {"ac milan", "milan"},
    {"fc bayern munchen", "bayern munich", "bayern"},
    {"borussia dortmund", "dortmund"},
    {"real sociedad", "sociedad"},
    {"athletic club", "athletic bilbao"},
    {"river plate", "river"},
    {"boca juniors", "boca"},
    {"sevilla", "sevilla fc", "sevilla futbol club", "sevilla futbol club s a d"},
    {"malaga", "malaga cf", "malaga club de futbol", "malaga club de futbol s a d"},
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

def parse_int(value: Any) -> int | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.lower() in {"nan", "none", "null", "-"}:
        return None
    try:
        return int(float(text))
    except (ValueError, TypeError):
        return None

def parse_date(value: Any) -> str | None:
    text = str(value or "").strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d/%m/%y", "%Y/%m/%d"):
        try:
            return datetime.strptime(text[:10], fmt).date().isoformat()
        except ValueError:
            pass
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        return None

async def get_text(url: str, ttl_hours: int = 12) -> str:
    now = datetime.now(timezone.utc)
    cached = CACHE.get(url)
    if cached and cached[0] > now:
        return cached[1]
    response = await HTTP.get(url)
    response.raise_for_status()
    body = response.text
    CACHE[url] = (now + timedelta(hours=ttl_hours), body)
    return body

async def bounded_fetch(url: str, semaphore: asyncio.Semaphore) -> tuple[str, str | None]:
    async with semaphore:
        try:
            return url, await get_text(url, ttl_hours=12)
        except Exception:
            return url, None

def csv_rows(text: str) -> list[dict[str, str]]:
    if not text:
        return []
    try:
        return list(csv.DictReader(io.StringIO(text.lstrip("\ufeff"))))
    except Exception:
        return []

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

async def load_open_matchday() -> list[dict[str, Any]]:
    tree_text = await get_text(OPEN_MATCHDAY_TREE, ttl_hours=12)
    tree = __import__("json").loads(tree_text)
    entries = tree.get("tree", [])
    results = [x["path"] for x in entries if x.get("type") == "blob" and re.search(r"/results_2627\.csv$", x.get("path", ""))]
    goals = [x["path"] for x in entries if x.get("type") == "blob" and re.search(r"/goals_2627\.csv$", x.get("path", ""))]
    sem = asyncio.Semaphore(12)
    tasks = [bounded_fetch(OPEN_MATCHDAY_RAW + p, sem) for p in results + goals]
    fetched = await asyncio.gather(*tasks)
    contents = {url.replace(OPEN_MATCHDAY_RAW, ""): content for url, content in fetched if content is not None}
    all_goals = []
    for path in goals:
        all_goals.extend(csv_rows(contents.get(path, "")))
    goals_map = first_goal_map(all_goals)
    output = []
    for path in results:
        parts = path.split("/")
        competition = parts[1].replace("_", " ").replace("-", " ") if len(parts) > 2 else "2026/27"
        for row in csv_rows(contents.get(path, "")):
            key = (parse_date(row.get("date")) or "", norm(row.get("home")), norm(row.get("away")))
            first_known = key in goals_map or (parse_int(row.get("ft_home")) == 0 and parse_int(row.get("ft_away")) == 0)
            match = make_match(
                date_value=row.get("date"), home=row.get("home"), away=row.get("away"),
                gh=row.get("ft_home"), ga=row.get("ft_away"),
                hth=row.get("ht_home"), hta=row.get("ht_away"),
                competition=competition, source="Open-Matchday 2026/27",
                shots_h=row.get("home_shots"), shots_a=row.get("away_shots"),
                sot_h=row.get("home_target"), sot_a=row.get("away_target"),
                corners_h=row.get("home_corners"), corners_a=row.get("away_corners"),
                yellow_h=row.get("home_yellow"), yellow_a=row.get("away_yellow"),
                red_h=row.get("home_red"), red_a=row.get("away_red"),
                first_goal_side=goals_map.get(key), first_goal_known=first_known,
            )
            if match:
                output.append(match)
    return output

async def load_football_charts() -> list[dict[str, Any]]:
    text = await get_text(FOOTBALL_CHARTS_CSV, ttl_hours=24)
    output = []
    for row in csv_rows(text):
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

async def load_football_data(codes: set[str]) -> list[dict[str, Any]]:
    if not codes:
        return []
    urls = [
        (code, season, FOOTBALL_DATA_BASE.format(season=season, league=code))
        for code in sorted(codes) for season in SEASONS_FD
    ]
    sem = asyncio.Semaphore(10)
    fetched = await asyncio.gather(*(bounded_fetch(url, sem) for _, _, url in urls))
    by_url = {url: text for url, text in fetched if text}
    output = []
    for code, season, url in urls:
        for row in csv_rows(by_url.get(url, "")):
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
    return output

def merge_matches(groups: list[list[dict[str, Any]]]) -> list[dict[str, Any]]:
    merged: dict[tuple[str, str, str], dict[str, Any]] = {}
    priority = {
        "Open-Matchday 2026/27": 3,
        "football-data.co.uk 2021–2026": 2,
        "Football Charts 2023–2026": 1,
    }
    for group in groups:
        for row in group:
            key = match_key(row)
            if key not in merged:
                merged[key] = row.copy()
                continue
            old = merged[key]
            old_score = (old.get("home_goals"), old.get("away_goals"))
            new_score = (row.get("home_goals"), row.get("away_goals"))
            if old_score != new_score:
                old["data_conflict"] = True
                conflicts = old.setdefault("score_conflicts", [])
                conflict = {
                    "score": f'{new_score[0]}-{new_score[1]}',
                    "sources": list(row.get("sources", [])),
                }
                if conflict not in conflicts:
                    conflicts.append(conflict)
            old_priority = max((priority.get(s, 0) for s in old["sources"]), default=0)
            new_priority = max((priority.get(s, 0) for s in row["sources"]), default=0)
            for field, value in row.items():
                if field in {"sources", "date", "home", "away", "data_conflict", "score_conflicts"}:
                    continue
                if value is None:
                    continue
                if old.get(field) is None or new_priority > old_priority:
                    old[field] = value
            old["sources"] = sorted(set(old["sources"] + row["sources"]))
            if old.get("competition") == "Competición no identificada":
                old["competition"] = row.get("competition")
    return sorted(merged.values(), key=lambda x: (x["date"], x.get("home", ""), x.get("away", "")), reverse=True)

def best_team_name(query: str, rows: list[dict[str, Any]]) -> tuple[str | None, list[str]]:
    counts = Counter()
    for row in rows:
        counts[row["home"]] += 1
        counts[row["away"]] += 1
    names = list(counts.keys())
    q = norm(query)

    # Accept only exact team names or an explicit alias. Similar spellings
    # are suggestions, never an automatic club selection.
    exact = [n for n in names if same_team(query, n)]
    if exact:
        exact.sort(key=lambda n: (counts[n], len(n)), reverse=True)
        return exact[0], exact[:5]

    known_names = {
        "sevilla": "Sevilla FC", "sevilla fc": "Sevilla FC",
        "malaga": "Malaga CF", "malaga cf": "Malaga CF",
    }
    if q in known_names:
        return known_names[q], [known_names[q]]

    ranked = sorted(
        ((SequenceMatcher(None, q, norm(n)).ratio(), counts[n], n) for n in names),
        reverse=True,
    )
    suggestions = [n for score, _, n in ranked[:5] if score >= 0.50]
    return None, suggestions

def team_rows(rows: list[dict[str, Any]], team: str) -> list[dict[str, Any]]:
    today = date.today().isoformat()
    return [
        r for r in rows
        if r.get("date") and r["date"] <= today
        and not r.get("data_conflict", False)
        and (same_team(team, r["home"]) or same_team(team, r["away"]))
    ]

def team_view(row: dict[str, Any], team: str) -> dict[str, Any]:
    is_home = same_team(team, row["home"])
    gf = row["home_goals"] if is_home else row["away_goals"]
    ga = row["away_goals"] if is_home else row["home_goals"]
    first_side = row.get("first_goal_side")
    first_known = bool(row.get("first_goal_known"))
    first_for = (first_side == ("home" if is_home else "away")) if first_side else False
    first_against = (first_side == ("away" if is_home else "home")) if first_side else False
    def pair(home_key, away_key):
        return (row.get(home_key), row.get(away_key)) if is_home else (row.get(away_key), row.get(home_key))
    shots, opp_shots = pair("shots_home", "shots_away")
    sot, opp_sot = pair("sot_home", "sot_away")
    corners, opp_corners = pair("corners_home", "corners_away")
    yellow, opp_yellow = pair("yellow_home", "yellow_away")
    red, opp_red = pair("red_home", "red_away")
    def total(a, b):
        return a + b if a is not None and b is not None else None
    if gf > ga:
        result = "V"
    elif gf == ga:
        result = "E"
    else:
        result = "D"
    return {
        "date": row["date"], "team": team,
        "opponent": row["away"] if is_home else row["home"],
        "home": row["home"], "away": row["away"],
        "home_goals": row["home_goals"], "away_goals": row["away_goals"],
        "team_side": "home" if is_home else "away",
        "team_goals": gf, "opponent_goals": ga, "total_goals": gf + ga,
        "result": result,
        "team_shots": shots, "opponent_shots": opp_shots,
        "total_shots": total(shots, opp_shots),
        "team_sot": sot, "opponent_sot": opp_sot,
        "total_sot": total(sot, opp_sot),
        "team_corners": corners, "opponent_corners": opp_corners,
        "total_corners": total(corners, opp_corners),
        "team_yellow": yellow, "opponent_yellow": opp_yellow,
        "total_yellow": total(yellow, opp_yellow),
        "team_red": red, "opponent_red": opp_red,
        "total_red": total(red, opp_red),
        "team_first_to_score": first_for if first_known else None,
        "team_first_to_concede": first_against if first_known else None,
        "first_goal_known": first_known,
        "clean_sheet": ga == 0,
        "conceded_goal": ga > 0,
        "both_teams_scored": gf > 0 and ga > 0,
        "competition": row.get("competition"),
        "sources": row.get("sources", []),
    }

class AnalyzeRequest(BaseModel):
    home: str = Field(min_length=2, max_length=100)
    away: str = Field(min_length=2, max_length=100)

@app.get("/api/health")
async def health():
    return {"ok": True, "name": "Football Edge API", "version": APP_VERSION}

@app.post("/api/analyze")
async def analyze(body: AnalyzeRequest):
    if norm(body.home) == norm(body.away):
        return {"ok": False, "error": "Los dos equipos no pueden ser el mismo."}
    source_errors = []
    # Load sources independently: one outage must not discard successful providers.
    current_result, history_result = await asyncio.gather(
        load_open_matchday(), load_football_charts(), return_exceptions=True
    )
    if isinstance(current_result, Exception):
        current_rows = []
        source_errors.append(f"Open-Matchday: {type(current_result).__name__}")
    else:
        current_rows = current_result
    if isinstance(history_result, Exception):
        history_rows = []
        source_errors.append(f"Football Charts: {type(history_result).__name__}")
    else:
        history_rows = history_result
    seed_rows = current_rows + history_rows
    home_name, home_suggestions = best_team_name(body.home, seed_rows)
    away_name, away_suggestions = best_team_name(body.away, seed_rows)
    if not home_name or not away_name:
        return {
            "ok": False,
            "error": "No se pudo identificar con seguridad uno o ambos nombres en las bases consultadas.",
            "home_suggestions": home_suggestions,
            "away_suggestions": away_suggestions,
            "sources": ["Open-Matchday 2026/27", "Football Charts 2023–2026"],
            "source_errors": source_errors,
        }

    codes = league_codes_for_team(history_rows, home_name) | league_codes_for_team(history_rows, away_name)
    try:
        football_data_rows = await load_football_data(codes)
    except Exception as exc:
        football_data_rows = []
        source_errors.append(f"Football-data.co.uk: {type(exc).__name__}")

    all_rows = merge_matches([history_rows, football_data_rows, current_rows])
    home_all = team_rows(all_rows, home_name)
    away_all = team_rows(all_rows, away_name)
    home_last = home_all[:10]
    away_last = away_all[:10]
    today = date.today()
    try:
        cutoff_date = today.replace(year=today.year - 3)
    except ValueError:
        # Ajuste para el 29 de febrero en años bisiestos.
        cutoff_date = today.replace(year=today.year - 3, day=28)
    cutoff = cutoff_date.isoformat()
    h2h = [
        r for r in all_rows
        if r["date"] >= cutoff and r["date"] <= today.isoformat()
        and not r.get("data_conflict", False)
        and ((same_team(r["home"], home_name) and same_team(r["away"], away_name))
             or (same_team(r["home"], away_name) and same_team(r["away"], home_name)))
    ]
    unique_sources = sorted({s for row in all_rows for s in row["sources"]})
    return {
        "ok": True,
        "home_name": home_name,
        "away_name": away_name,
        "home_matches_found": len(home_all),
        "away_matches_found": len(away_all),
        "history_status": {
            "home_last10_complete": len(home_last) == 10,
            "away_last10_complete": len(away_last) == 10,
            "excluded_score_conflicts": sum(1 for row in all_rows if row.get("data_conflict")),
        },
        "home_last10": [team_view(r, home_name) for r in home_last],
        "away_last10": [team_view(r, away_name) for r in away_last],
        "h2h": h2h,
        "h2h_home": [team_view(r, home_name) for r in h2h],
        "h2h_away": [team_view(r, away_name) for r in h2h],
        "h2h_period": {"from": cutoff, "to": today.isoformat(), "years": 3},
        "data_totals": {
            "open_matchday_rows": len(current_rows),
            "football_charts_rows": len(history_rows),
            "football_data_rows": len(football_data_rows),
            "merged_rows": len(all_rows),
        },
        "sources": unique_sources,
        "source_errors": source_errors,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "coverage_note": (
            "Se fusionan los datos de las fuentes disponibles. El archivo Football Charts cubre resultados de 92 ligas entre 2023 y julio de 2026; "
            "Open-Matchday publica la temporada 2026/27 de 75 competiciones; football-data.co.uk aporta estadísticas históricas para varias ligas europeas. "
            "Los nombres de equipos se resuelven solo por coincidencia exacta o alias explícito; las similitudes de escritura son sugerencias, nunca selecciones automáticas. "
            "Los duplicados entre fuentes se fusionan por fecha y equipos normalizados. Si dos fuentes discrepan en el marcador, el encuentro se excluye del historial. "
            "El informe toma los diez registros más recientes localizados y sin conflictos en las fuentes disponibles; esto no garantiza que las fuentes cubran todos los torneos disputados por cada club. Si no se encuentran diez registros para ambos, no publica coincidencias como si la muestra estuviera completa. "
            "Las estadísticas de tiros, córners, tarjetas y primer gol dependen de la cobertura de cada proveedor."
        ),
    }

@app.on_event("shutdown")
async def shutdown_event():
    await HTTP.aclose()
