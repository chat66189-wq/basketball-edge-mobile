import os, json, sqlite3, asyncio, hashlib, math
from datetime import datetime, timezone
from contextlib import contextmanager
from urllib.parse import urlparse
from typing import Any
import httpx
from fastapi import FastAPI, HTTPException, Header
from fastapi.responses import HTMLResponse, FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

DB_PATH = os.getenv("VIRTUAL_EDGE_DB", "/var/data/virtual_edge.sqlite3" if os.path.isdir("/var/data") else "virtual_edge.sqlite3")
FEEDS = [x.strip() for x in os.getenv("VIRTUAL_FEEDS", "").split(",") if x.strip()]
POLL_SECONDS = max(10, int(os.getenv("VIRTUAL_POLL_SECONDS", "15")))
MAX_QUOTE_AGE_SECONDS = max(10, int(os.getenv("VIRTUAL_MAX_QUOTE_AGE_SECONDS", "60")))
INGEST_TOKEN = os.getenv("VIRTUAL_INGEST_TOKEN", "")
TRUSTED_PROVIDERS = {x.strip() for x in os.getenv("VIRTUAL_TRUSTED_PROVIDERS", "").split(",") if x.strip()}
APP_VERSION = "0.7.0"
app = FastAPI(title="VIRTUAL EDGE", version=APP_VERSION)

@contextmanager
def db():
    con = sqlite3.connect(DB_PATH, timeout=20)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    con.execute("PRAGMA busy_timeout=20000")
    con.execute("PRAGMA journal_mode=WAL")
    try:
        yield con
        con.commit()
    finally:
        con.close()

def now_iso():
    return datetime.now(timezone.utc).isoformat()

def parse_dt(value):
    if not value:
        return None
    try:
        d = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None

def normalize(value):
    return " ".join(str(value or "").casefold().split())

def event_fingerprint(d):
    keys = ("sport", "competition", "event_time", "home_or_runner", "away_or_field")
    raw = "|".join(normalize(d.get(k)) for k in keys)
    return hashlib.sha256(raw.encode()).hexdigest()

def init_db():
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS team_history(
          id INTEGER PRIMARY KEY, team TEXT NOT NULL, opponent TEXT NOT NULL,
          team_score INTEGER NOT NULL, opponent_score INTEGER NOT NULL,
          result TEXT NOT NULL, match_date TEXT NOT NULL, match_time TEXT NOT NULL,
          match_datetime TEXT NOT NULL, fingerprint TEXT NOT NULL UNIQUE,
          imported_at TEXT NOT NULL, raw_text TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_team_history_team_time ON team_history(team,match_datetime);
        CREATE TABLE IF NOT EXISTS sources(
          id INTEGER PRIMARY KEY, name TEXT NOT NULL, feed_url TEXT UNIQUE,
          status TEXT NOT NULL DEFAULT 'unverified', last_checked TEXT,
          last_success TEXT, last_error TEXT, last_event_count INTEGER DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS events(
          id INTEGER PRIMARY KEY, sport TEXT NOT NULL, competition TEXT,
          event_time TEXT, home_or_runner TEXT NOT NULL, away_or_field TEXT,
          provider TEXT NOT NULL, provider_event_id TEXT,
          status TEXT NOT NULL DEFAULT 'scheduled', result_json TEXT,
          raw_json TEXT NOT NULL, source_url TEXT, observed_at TEXT NOT NULL,
          event_hash TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_events_hash ON events(event_hash);
        CREATE INDEX IF NOT EXISTS idx_events_provider ON events(provider, provider_event_id);
        CREATE TABLE IF NOT EXISTS market_snapshots(
          id INTEGER PRIMARY KEY, event_id INTEGER NOT NULL, market TEXT NOT NULL,
          selection TEXT NOT NULL, line TEXT, odds REAL, outcome TEXT,
          observed_at TEXT NOT NULL, last_seen_at TEXT, source TEXT NOT NULL,
          FOREIGN KEY(event_id) REFERENCES events(id)
        );
        CREATE INDEX IF NOT EXISTS idx_market_event ON market_snapshots(event_id,market,selection,observed_at);
        CREATE TABLE IF NOT EXISTS source_observations(
          id INTEGER PRIMARY KEY, source TEXT NOT NULL, source_event_id TEXT,
          payload_json TEXT NOT NULL, observed_at TEXT NOT NULL, match_status TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_source_observations_event ON source_observations(source,source_event_id,id);
        """)
        cols = {r["name"] for r in c.execute("PRAGMA table_info(market_snapshots)")}
        if "outcome" not in cols:
            c.execute("ALTER TABLE market_snapshots ADD COLUMN outcome TEXT")
        if "line" not in cols:
            c.execute("ALTER TABLE market_snapshots ADD COLUMN line TEXT")
        if "last_seen_at" not in cols:
            c.execute("ALTER TABLE market_snapshots ADD COLUMN last_seen_at TEXT")
        source_cols = {r["name"] for r in c.execute("PRAGMA table_info(sources)")}
        for name, decl in (("last_success", "TEXT"), ("last_event_count", "INTEGER DEFAULT 0")):
            if name not in source_cols:
                c.execute("ALTER TABLE sources ADD COLUMN " + name + " " + decl)

class HistoryImportIn(BaseModel):
    text: str = Field(min_length=1, max_length=100000)


class MatchAnalysisIn(BaseModel):
    team1: str = Field(min_length=2, max_length=3)
    team2: str = Field(min_length=2, max_length=3)
    history1: str = Field(min_length=1, max_length=20000)
    history2: str = Field(min_length=1, max_length=20000)

    @field_validator("team1", "team2")
    @classmethod
    def team_code(cls, value):
        v = value.strip().upper()
        if not v.isalpha() or not 2 <= len(v) <= 3:
            raise ValueError("El código del equipo debe tener 2 o 3 letras.")
        return v

    @field_validator("team2")
    @classmethod
    def distinct_teams(cls, value, info):
        if info.data.get("team1") == value:
            raise ValueError("Los dos equipos deben ser diferentes.")
        return value

def poisson_probs(lam, max_goals=12):
    probs = [math.exp(-lam)]
    for k in range(1, max_goals + 1):
        probs.append(probs[-1] * lam / k)
    tail = max(0.0, 1.0 - sum(probs))
    probs[-1] += tail
    return probs

def orient_history_for_team(raw_text: str, requested_code: str):
    """
    Convierte cada resultado a la perspectiva del equipo solicitado.
    GanamosVIP puede mostrar al equipo del historial como local o visitante.
    """
    parsed, warnings = parse_team_history_text(raw_text)
    code = requested_code.strip().upper()
    oriented = []
    for row in parsed:
        first = row["team"].upper()
        second = row["opponent"].upper()
        if first == code:
            team_score = row["team_score"]
            opponent_score = row["opponent_score"]
            opponent = second
        elif second == code:
            team_score = row["opponent_score"]
            opponent_score = row["team_score"]
            opponent = first
        else:
            raise HTTPException(
                status_code=422,
                detail=f"El cuadro de {code} contiene un partido ({first} vs {second}) en el que no aparece ese equipo. Revisá que hayas pegado el historial correcto."
            )
        result = "W" if team_score > opponent_score else "L" if team_score < opponent_score else "D"
        key = "|".join((code, normalize(opponent), str(team_score), str(opponent_score),
                        row["match_date"], row["match_time"]))
        oriented.append({
            **row,
            "team": code,
            "opponent": opponent,
            "team_score": team_score,
            "opponent_score": opponent_score,
            "result": result,
            "fingerprint": hashlib.sha256(key.encode()).hexdigest()
        })
    return oriented, warnings


def analyze_match_histories(payload: MatchAnalysisIn):
    h1, w1 = orient_history_for_team(payload.history1, payload.team1)
    h2, w2 = orient_history_for_team(payload.history2, payload.team2)
    for code, rows in ((payload.team1, h1), (payload.team2, h2)):
        if len(rows) != 5:
            raise HTTPException(status_code=422, detail=f"El historial de {code} debe contener exactamente 5 partidos reconocibles; se detectaron {len(rows)}.")
    history_inserted = 0
    with db() as conn:
        for item in h1 + h2:
            raw = payload.history1 if item in h1 else payload.history2
            cur = conn.execute("""INSERT OR IGNORE INTO team_history
                (team,opponent,team_score,opponent_score,result,match_date,match_time,
                 match_datetime,fingerprint,imported_at,raw_text)
                VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (item["team"],item["opponent"],item["team_score"],item["opponent_score"],
                 item["result"],item["match_date"],item["match_time"],item["match_datetime"],
                 item["fingerprint"],now_iso(),raw))
            history_inserted += cur.rowcount
    avg1_for = sum(x["team_score"] for x in h1) / 5
    avg1_against = sum(x["opponent_score"] for x in h1) / 5
    avg2_for = sum(x["team_score"] for x in h2) / 5
    avg2_against = sum(x["opponent_score"] for x in h2) / 5
    prior = (avg1_for + avg1_against + avg2_for + avg2_against) / 4
    lam1 = max(0.05, 0.70 * ((avg1_for + avg2_against) / 2) + 0.30 * prior)
    lam2 = max(0.05, 0.70 * ((avg2_for + avg1_against) / 2) + 0.30 * prior)
    p1, p2 = poisson_probs(lam1), poisson_probs(lam2)
    score = [[a*b for b in p2] for a in p1]
    def sum_score(fn):
        return sum(score[i][j] for i in range(len(score)) for j in range(len(score[i])) if fn(i,j))
    def total_prob(fn):
        return sum_score(lambda i,j: fn(i+j))
    home_win = sum_score(lambda i,j: i>j)
    draw = sum_score(lambda i,j: i==j)
    away_win = sum_score(lambda i,j: i<j)
    btts = (1-p1[0])*(1-p2[0])
    candidates = []
    def add(market, selection, probability, line=None, **extra):
        candidates.append({"market":market,"selection":selection,
                           "probability":max(0.0,min(1.0,float(probability))),
                           **({"line":str(line)} if line is not None else {}),**extra})
    add("Resultado", payload.team1+" gana", home_win)
    add("Resultado", "Empate", draw)
    add("Resultado", payload.team2+" gana", away_win)
    add("Doble oportunidad", payload.team1+" o empate (1X)", home_win+draw)
    add("Doble oportunidad", payload.team1+" o "+payload.team2+" (12)", home_win+away_win)
    add("Doble oportunidad", "Empate o "+payload.team2+" (X2)", draw+away_win)
    non_draw = home_win + away_win
    add("Apuesta sin empate", payload.team1+" (empate = apuesta anulada)",
        home_win/non_draw if non_draw else 0.0, void_on_draw=True)
    add("Apuesta sin empate", payload.team2+" (empate = apuesta anulada)",
        away_win/non_draw if non_draw else 0.0, void_on_draw=True)
    add("Ambos equipos anotarán", "Sí", btts)
    add("Ambos equipos anotarán", "No", 1-btts)

    # Handicap: se calculan líneas enteras de medio gol a partir de la matriz
    # de marcadores. Se muestran ambos lados y no se inventan líneas de la casa.
    handicap_lines = (-3.5,-2.5,-1.5,-0.5,0.5,1.5,2.5,3.5)
    for code, other, is_first in ((payload.team1,payload.team2,True),(payload.team2,payload.team1,False)):
        for handicap in handicap_lines:
            prob = sum_score(
                (lambda i,j,h=handicap: (i-j)+h>0) if is_first
                else (lambda i,j,h=handicap: (j-i)+h>0)
            )
            sign = "+" if handicap > 0 else ""
            add("Handicap", f"{code} {sign}{handicap}", prob, line=f"{sign}{handicap}")

    # Total partido: líneas habituales 5.5 en adelante; 4.5 solo se añade
    # cuando la proyección muestra una diferencia importante entre equipos.
    total_lines = [5.5,6.5,7.5]
    very_uneven = abs(lam1-lam2) >= 1.5 and max(lam1,lam2) >= 2.0
    if very_uneven:
        total_lines.insert(0,4.5)
    for line in total_lines:
        threshold = int(line + 0.5)
        add("Total", f"Más de {line}", total_prob(lambda n,t=threshold:n>=t), line=line)
        add("Total", f"Menos de {line}", total_prob(lambda n,t=threshold:n<t), line=line)

    # Totales de cada equipo (CRS/KAY): base hasta 1.5; 2.5 y 3.5
    # solo para el equipo proyectado con mayor producción en un cruce desigual.
    for code, dist, lam in ((payload.team1,p1,lam1),(payload.team2,p2,lam2)):
        lines = [0.5,1.5]
        if very_uneven and lam == max(lam1,lam2):
            lines += [2.5,3.5]
        for line in lines:
            threshold = int(line + 0.5)
            add(f"Total {code}", f"Más de {line}", sum(dist[threshold:]), line=line)
            add(f"Total {code}", f"Menos de {line}", sum(dist[:threshold]), line=line)

    # Primer gol: estimación simplificada con tasas de gol Poisson; el historial
    # no contiene minuto ni secuencia de goles, por lo que no se afirma que sea
    # una reconstrucción observada del primer anotador.
    combined = lam1 + lam2
    any_goal = 1.0 - math.exp(-combined)
    first1 = any_goal * lam1/combined if combined else 0.0
    first2 = any_goal * lam2/combined if combined else 0.0
    no_goal = math.exp(-combined)
    add("1er Gol", payload.team1+" marca primero", first1, assumption="Tasas Poisson; no hay secuencia temporal observada")
    add("1er Gol", payload.team2+" marca primero", first2, assumption="Tasas Poisson; no hay secuencia temporal observada")
    add("1er Gol", "No hay goles", no_goal, assumption="Probabilidad de 0 goles del modelo")

    # Resultado exacto, con una grilla más amplia que la versión anterior.
    for g1 in range(0,9):
        for g2 in range(0,9):
            add("Resultado Exacto", f"{payload.team1} {g1}-{g2} {payload.team2}", score[g1][g2])

    candidates.sort(key=lambda x:x["probability"], reverse=True)
    best = next((x for x in candidates if x["probability"] >= 0.65), None)
    sample = {
        "team1":{"code":payload.team1,"matches":5,"avg_for":round(avg1_for,2),"avg_against":round(avg1_against,2),"wins":sum(x["result"]=="W" for x in h1),"draws":sum(x["result"]=="D" for x in h1),"losses":sum(x["result"]=="L" for x in h1)},
        "team2":{"code":payload.team2,"matches":5,"avg_for":round(avg2_for,2),"avg_against":round(avg2_against,2),"wins":sum(x["result"]=="W" for x in h2),"draws":sum(x["result"]=="D" for x in h2),"losses":sum(x["result"]=="L" for x in h2)}
    }
    return {
        "status":"EXPLORATORY_MODEL",
        "history_records_saved":history_inserted,
        "model":"Poisson independiente con ajuste ataque/defensa y contracción a prior empírico de los diez historiales",
        "best_pick":best,
        "top_candidates":candidates[:12],
        "market_candidates":candidates,
        "available_markets":["Resultado","Doble oportunidad","Apuesta sin empate","Handicap","Total",f"Total {payload.team1}",f"Total {payload.team2}","Ambos equipos anotarán","1er Gol","Resultado Exacto"],
        "excluded_markets":["1era Mitad: Resultado","1era Mitad: Handicap","1era Mitad Total","1era Mitad: Total "+payload.team1,"1era Mitad: Total "+payload.team2,"Todos los mercados de segunda mitad"],
        "expected_goals":{"team1":round(lam1,3),"team2":round(lam2,3),"total":round(lam1+lam2,3)},
        "total_line_policy":{"match_standard":[5.5,6.5,7.5],"match_low_line_added_when_uneven":4.5,"team_standard":[0.5,1.5],"team_high_lines_added_for_projected_stronger_team_when_uneven":[2.5,3.5],"very_uneven_rule":"diferencia de goles esperados >= 1.5 y máximo esperado >= 2.0"},
        "sample":sample,
        "warnings":w1+w2+[
            "Solo hay cinco partidos por equipo: la muestra es pequeña y no permite validar probabilidades con rigor.",
            "No se recibieron cuotas actuales; el orden es por probabilidad estimada, no por valor esperado ni rentabilidad.",
            "El prior neutral es provisional y no está calibrado contra el proveedor específico de GanamosVIP.",
            "El mercado 1er Gol es una aproximación por tasas Poisson; los historiales no muestran el orden ni el minuto de los goles.",
            "Las líneas mostradas son líneas analizadas por el modelo; deben contrastarse con las líneas realmente ofrecidas por GanamosVIP.",
            "La estimación no garantiza que una apuesta se cumpla."
        ],
        "not_estimable_from_score_history":[
            "Mercados de primera mitad y segunda mitad: excluidos porque el historial no separa períodos.",
            "Tarjetas, penales, goleadores individuales, tiros, córners y estadísticas de jugadores.",
            "Ganador del torneo y equipo con menos goles del torneo."
        ]
    }

@app.post("/api/analyze-match")
def analyze_match(payload: MatchAnalysisIn):
    return analyze_match_histories(payload)

class MarketIn(BaseModel):
    market: str = Field(min_length=1, max_length=120)
    selection: str = Field(min_length=1, max_length=120)
    odds: float | None = Field(default=None, gt=1.0, le=10000)
    line: str | None = Field(default=None, max_length=80)
    outcome: str | None = None

    @field_validator("outcome")
    @classmethod
    def valid_outcome(cls, value):
        if value is None:
            return None
        v = value.casefold()
        aliases = {"won":"win", "lost":"loss", "voided":"void", "push":"void"}
        v = aliases.get(v, v)
        if v not in {"win", "loss", "void", "pending"}:
            raise ValueError("outcome must be win, loss, void or pending")
        return v

class EventIn(BaseModel):
    sport: str = Field(min_length=1, max_length=80)
    competition: str | None = None
    event_time: str = Field(min_length=10, max_length=50)
    home_or_runner: str = Field(min_length=1, max_length=160)
    away_or_field: str | None = None
    provider: str = Field(min_length=1, max_length=120)
    provider_event_id: str = Field(min_length=1, max_length=180)
    status: str = Field(default="scheduled", max_length=40)
    result: dict | None = None
    markets: list[MarketIn] = Field(default_factory=list)
    raw: dict = Field(default_factory=dict)
    source_url: str | None = None

    @field_validator("event_time")
    @classmethod
    def valid_event_time(cls, value):
        try:
            raw = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except (TypeError, ValueError):
            raise ValueError("event_time must be ISO 8601 with timezone")
        if raw.tzinfo is None or raw.utcoffset() is None:
            raise ValueError("event_time must include UTC offset or Z")
        return raw.astimezone(timezone.utc).isoformat()

    @field_validator("status")
    @classmethod
    def normalize_status(cls, value):
        v = value.casefold().strip().replace(" ", "_")
        allowed = {"scheduled","open","not_started","prematch","live","in_progress","finished","completed","settled","cancelled","void"}
        if v not in allowed:
            raise ValueError("unsupported event status")
        return v

def insert_event(d: dict, source_url=None):
    now = now_iso()
    fp = event_fingerprint(d)
    with db() as c:
        row = None
        if d.get("provider_event_id"):
            row = c.execute(
                "SELECT id FROM events WHERE provider=? AND provider_event_id=? ORDER BY id LIMIT 1",
                (d["provider"], str(d["provider_event_id"]))
            ).fetchone()
        if row:
            event_id = row["id"]
            c.execute("""UPDATE events SET sport=?,competition=?,event_time=?,home_or_runner=?,
                away_or_field=?,status=?,result_json=COALESCE(?,result_json),raw_json=?,
                source_url=?,observed_at=?,event_hash=? WHERE id=?""",
                (d["sport"], d.get("competition"), d.get("event_time"), d["home_or_runner"],
                 d.get("away_or_field"), d.get("status", "scheduled"),
                 json.dumps(d.get("result")) if d.get("result") is not None else None,
                 json.dumps(d.get("raw", {})), source_url or d.get("source_url"), now, fp, event_id))
        else:
            cur = c.execute("""INSERT INTO events
                (sport,competition,event_time,home_or_runner,away_or_field,provider,provider_event_id,
                 status,result_json,raw_json,source_url,observed_at,event_hash)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (d["sport"], d.get("competition"), d.get("event_time"), d["home_or_runner"],
                 d.get("away_or_field"), d["provider"], d.get("provider_event_id"),
                 d.get("status", "scheduled"),
                 json.dumps(d.get("result")) if d.get("result") is not None else None,
                 json.dumps(d.get("raw", {})), source_url or d.get("source_url"), now, fp))
            event_id = cur.lastrowid

        for m in d.get("markets", []):
            market = m.get("market")
            selection = m.get("selection")
            odds = m.get("odds")
            outcome = m.get("outcome")
            line = m.get("line")
            if odds is None and outcome not in ("win", "loss", "void"):
                continue
            last = c.execute("""SELECT id,odds,outcome,last_seen_at FROM market_snapshots
                WHERE event_id=? AND market=? AND selection=? AND IFNULL(line,'')=IFNULL(?,'')
                ORDER BY id DESC LIMIT 1""",
                (event_id, market, selection, line)).fetchone()
            settled_outcome = outcome if outcome in ("win", "loss", "void") else (last["outcome"] if last else None)
            changed = (last is None or last["odds"] != odds or
                       (settled_outcome is not None and last["outcome"] != settled_outcome))
            if changed:
                c.execute("""INSERT INTO market_snapshots
                    (event_id,market,selection,line,odds,outcome,observed_at,last_seen_at,source)
                    VALUES (?,?,?,?,?,?,?,?,?)""",
                    (event_id, market, selection, line, odds, settled_outcome, now, now, d["provider"]))
            elif last is not None:
                event_start = parse_dt(d.get("event_time"))
                if event_start and event_start > datetime.now(timezone.utc) and d.get("status") in ("scheduled","open","not_started","prematch"):
                    c.execute("UPDATE market_snapshots SET last_seen_at=? WHERE id=?", (now, last["id"]))
        observation = json.dumps({
            "raw": d.get("raw", {}),
            "markets": d.get("markets", []),
            "status": d.get("status"),
            "result": d.get("result")
        }, sort_keys=True, separators=(",", ":"))
        source_event_id = str(d["provider_event_id"])
        previous = c.execute("""SELECT payload_json FROM source_observations
            WHERE source=? AND source_event_id=? ORDER BY id DESC LIMIT 1""",
            (d["provider"], source_event_id)).fetchone()
        if previous is None or previous["payload_json"] != observation:
            c.execute("""INSERT INTO source_observations
                (source,source_event_id,payload_json,observed_at,match_status)
                VALUES (?,?,?,?,?)""",
                (d["provider"], source_event_id, observation, now, "provider_id"))
        return event_id

def source_health():
    with db() as c:
        rows = [dict(r) for r in c.execute("""SELECT name,status,last_checked,last_success,
            last_error,last_event_count FROM sources ORDER BY name""")]
    for row in rows:
        error = row.get("last_error")
        if error:
            row["last_error"] = str(error).split("?", 1)[0][:240]
    return rows

def wilson_lower(wins, total, z=1.96):
    if total <= 0:
        return 0.0
    p = wins / total
    den = 1 + z*z/total
    centre = p + z*z/(2*total)
    margin = z * math.sqrt((p*(1-p) + z*z/(4*total))/total)
    return max(0.0, (centre-margin)/den)

def odds_bucket(odds):
    bands = [(1.01,1.30,"1.01–1.30"),(1.30,1.60,"1.30–1.60"),
             (1.60,2.00,"1.60–2.00"),(2.00,2.50,"2.00–2.50"),
             (2.50,3.50,"2.50–3.50"),(3.50,5.00,"3.50–5.00"),
             (5.00,10.00,"5.00–10.00"),(10.00,10000.01,"10.00+")]
    for low, high, label in bands:
        if low <= odds < high:
            return label
    return None

def evaluated_pick():
    # A historical edge is only actionable when the exact market/selection/odds band
    # is currently offered on a future event from the explicitly trusted provider.
    with db() as c:
        evs = {r["id"]: dict(r) for r in c.execute("SELECT * FROM events WHERE event_time IS NOT NULL")}
        rows = c.execute("""SELECT * FROM market_snapshots
            ORDER BY event_id,market,selection,id""").fetchall()
    grouped = {}
    for r in rows:
        e = evs.get(r["event_id"])
        if not e:
            continue
        start = parse_dt(e.get("event_time"))
        observed = parse_dt(r["observed_at"])
        if not start or not observed:
            continue
        key = (r["event_id"], r["market"], r["selection"], r["line"])
        item = grouped.setdefault(key, {"event":e,"market":r["market"],"selection":r["selection"],"line":r["line"],
                                        "odds":None,"outcome":None,"price_time":None,"last_seen_at":None})
        if observed < start and r["odds"] is not None:
            # Keep the latest pre-start price while preserving each historical price change.
            item["odds"] = float(r["odds"])
            item["price_time"] = r["observed_at"]
            item["last_seen_at"] = r["last_seen_at"] or r["observed_at"]
        if r["outcome"] in ("win","loss","void"):
            item["outcome"] = r["outcome"]

    now = datetime.now(timezone.utc)
    buckets = {}
    upcoming = {}
    for item in grouped.values():
        e = item["event"]
        if not TRUSTED_PROVIDERS or e.get("provider") not in TRUSTED_PROVIDERS or not e.get("provider_event_id"):
            continue
        if not item["odds"] or item["odds"] <= 1:
            continue
        bucket = odds_bucket(item["odds"])
        if not bucket:
            continue
        key = (normalize(e["sport"]), normalize(e.get("competition")), normalize(item["market"]),
               normalize(item["selection"]), normalize(item.get("line")), bucket)
        start = parse_dt(e.get("event_time"))
        quote_time = parse_dt(item.get("last_seen_at") or item.get("price_time"))
        quote_age = (now - quote_time).total_seconds() if quote_time else float("inf")
        if (start and start > now and item["outcome"] is None
            and normalize(e.get("status")) in ("scheduled","open","not_started","prematch")
            and 0 <= quote_age <= MAX_QUOTE_AGE_SECONDS):
            item["quote_age_seconds"] = int(quote_age)
            upcoming.setdefault(key, []).append(item)
        if item["outcome"] in ("win","loss"):
            buckets.setdefault(key, []).append(item)

    candidates = []
    for key, items in buckets.items():
        items.sort(key=lambda x: parse_dt(x["event"].get("event_time")) or datetime.min.replace(tzinfo=timezone.utc))
        cut = int(len(items) * 2 / 3)
        train, valid = items[:cut], items[cut:]
        if len(train) < 200 or len(valid) < 100:
            continue
        wins = sum(x["outcome"] == "win" for x in valid)
        n = len(valid)
        conservative_p = wilson_lower(wins, n)
        avg_odds = sum(x["odds"] for x in valid) / n
        edge = conservative_p * avg_odds - 1
        if edge <= 0.03:
            continue
        for fixture in upcoming.get(key, []):
            current_edge = conservative_p * fixture["odds"] - 1
            if current_edge <= 0.03:
                continue
            candidates.append({"sport":key[0],"competition":key[1],
                "event":fixture["event"]["home_or_runner"] + ((" vs " + fixture["event"]["away_or_field"]) if fixture["event"].get("away_or_field") else ""),
                "event_time":fixture["event"]["event_time"],
                "provider_event_id":fixture["event"]["provider_event_id"],
                "market":fixture["market"],"selection":fixture["selection"],"line":fixture.get("line"),
                "odds":round(fixture["odds"],3),"quote_age_seconds":fixture.get("quote_age_seconds"),"odds_band":key[5],
                "validation_bets":n,"validation_wins":wins,
                "validation_hit_rate":round(wins/n,4),
                "conservative_probability":round(conservative_p,4),
                "validation_average_odds":round(avg_odds,3),
                "conservative_roi_estimate":round(current_edge,4),
                "training_bets":len(train),"sample_total":len(train)+n})
    if not candidates:
        if not TRUSTED_PROVIDERS:
            reason = "No hay ningún proveedor configurado y verificado expresamente para GanamosVIP. No se usarán datos de otras casas como si fueran los mismos eventos."
        else:
            reason = "No hay un evento futuro con mercado y cuota disponibles que coincida con un patrón rentable validado fuera de muestra. También puede faltar historial suficiente: se exigen 200 casos de desarrollo y 100 de validación por grupo."
        return {"pick":None,"status":"NO_VERIFIED_PICK","reason":reason}
    best = max(candidates, key=lambda x: (x["conservative_roi_estimate"],x["conservative_probability"],x["validation_bets"]))
    return {"pick":best,"status":"VALIDATED_HISTORICAL_EDGE",
            "reason":"Este mercado está disponible en un evento futuro y su patrón superó una validación cronológica reservada. La estimación es conservadora, histórica y no garantiza el resultado."}

@app.on_event("startup")
async def startup():
    init_db()
    if FEEDS:
        asyncio.create_task(feed_loop())

async def feed_loop():
    async with httpx.AsyncClient(timeout=20, follow_redirects=True) as client:
        while True:
            for url in FEEDS:
                parsed = urlparse(url)
                if parsed.scheme != "https" or not parsed.hostname:
                    with db() as c:
                        c.execute("""INSERT INTO sources(name,feed_url,status,last_checked,last_error)
                            VALUES(?,?,?,?,?) ON CONFLICT(feed_url) DO UPDATE SET status='blocked',
                            last_checked=excluded.last_checked,last_error=excluded.last_error""",
                            (parsed.hostname or "invalid feed",url,"blocked",now_iso(),"Only public HTTPS feed URLs are accepted."))
                    continue
                try:
                    response = await client.get(url, headers={"User-Agent":"VirtualEdge/0.2 public-feed-reader"})
                    response.raise_for_status()
                    payload = response.json()
                    items = payload if isinstance(payload, list) else payload.get("events", [])
                    if not isinstance(items, list):
                        raise ValueError("Feed JSON must be an array or contain an events array.")
                    stored = 0
                    invalid = 0
                    for item in items:
                        if not isinstance(item, dict):
                            invalid += 1
                            continue
                        required = ("sport","home_or_runner","provider","provider_event_id","event_time")
                        if not all(item.get(k) for k in required):
                            invalid += 1
                            continue
                        try:
                            parsed_event = EventIn.model_validate(item)
                            insert_event(parsed_event.model_dump(), url)
                            stored += 1
                        except Exception:
                            invalid += 1
                            continue
                    host = parsed.hostname or "public feed"
                    state = "reachable_unverified" if stored else "reachable_no_valid_events"
                    with db() as c:
                        c.execute("""INSERT INTO sources(name,feed_url,status,last_checked,last_success,
                            last_error,last_event_count) VALUES(?,?,?,?,?,?,?)
                            ON CONFLICT(feed_url) DO UPDATE SET status=excluded.status,
                            last_checked=excluded.last_checked,last_success=excluded.last_success,
                            last_error=excluded.last_error,last_event_count=excluded.last_event_count""",
                            (host,url,state,now_iso(),now_iso(),f"Invalid/skipped events: {invalid}" if invalid else None,stored))
                except Exception as exc:
                    with db() as c:
                        c.execute("""INSERT INTO sources(name,feed_url,status,last_checked,last_error)
                            VALUES(?,?,?,?,?) ON CONFLICT(feed_url) DO UPDATE SET status='error',
                            last_checked=excluded.last_checked,last_error=excluded.last_error""",
                            (parsed.hostname or "public feed",url,"error",now_iso(),str(exc)[:500]))
            await asyncio.sleep(POLL_SECONDS)

@app.get("/api/health")
def health():
    return {"ok":True,"app":"VIRTUAL EDGE","version":APP_VERSION,
        "feeds_configured":len(FEEDS),"database":DB_PATH,
        "database_persistence":"persistent" if DB_PATH.startswith("/var/data/") else "local_filesystem_may_be_ephemeral",
        "feeds_reachable":sum(s["status"] in ("reachable_unverified","reachable_no_valid_events") for s in source_health()),
        "trusted_providers_configured":len(TRUSTED_PROVIDERS),
        "provider_verified":False,
        "note":"A reachable feed is not proof that it belongs to GanamosVIP; trusted provider IDs and event IDs must be explicitly verified."}

@app.get("/api/summary")
def summary():
    with db() as c:
        counts = {r["sport"]:r["n"] for r in c.execute("SELECT sport,COUNT(*) n FROM events GROUP BY sport")}
        total = c.execute("SELECT COUNT(*) n FROM events").fetchone()["n"]
        results = c.execute("SELECT COUNT(*) n FROM events WHERE result_json IS NOT NULL").fetchone()["n"]
        markets = c.execute("SELECT COUNT(DISTINCT event_id || '|' || market || '|' || selection || '|' || IFNULL(line,'')) n FROM market_snapshots").fetchone()["n"]
        settled = c.execute("SELECT COUNT(*) n FROM market_snapshots WHERE outcome IN ('win','loss','void')").fetchone()["n"]
        trusted_events = 0
        trusted_settled = 0
        if TRUSTED_PROVIDERS:
            marks = ",".join("?" for _ in TRUSTED_PROVIDERS)
            params = tuple(sorted(TRUSTED_PROVIDERS))
            trusted_events = c.execute(f"SELECT COUNT(*) n FROM events WHERE provider IN ({marks}) AND provider_event_id IS NOT NULL", params).fetchone()["n"]
            trusted_settled = c.execute(f"""SELECT COUNT(*) n FROM market_snapshots m JOIN events e ON e.id=m.event_id
                WHERE e.provider IN ({marks}) AND e.provider_event_id IS NOT NULL
                AND m.outcome IN ('win','loss','void')""", params).fetchone()["n"]
    sources = source_health()
    reachable = sum(s["status"] in ("reachable_unverified","reachable_no_valid_events") for s in sources)
    return {"events":total,"completed_with_result":results,"market_snapshots":markets,
        "settled_market_records":settled,"by_sport":counts,"sources":sources,
        "connected_sources":reachable,"feeds_reachable":reachable,"verified_provider":False,
        "trusted_providers_configured":len(TRUSTED_PROVIDERS),
        "trusted_provider_events":trusted_events,"trusted_provider_settlements":trusted_settled,
        "prediction_status":"TRUSTED_HISTORY_COLLECTED" if trusted_settled >= 300 else "BLOCKED_NO_VERIFIED_PROVIDER_OR_SETTLED_MARKET_DATA"}

@app.get("/api/sources")
def sources():
    return {"configured_feeds":len(FEEDS),"sources":source_health(),
            "status":"not_configured" if not FEEDS else "polling",
            "message":"No feed is assumed to belong to GanamosVIP without verified shared event identifiers."}

@app.get("/api/integration-status")
def integration_status():
    # Public research status only. No provider identity is inferred from unrelated
    # slots providers or from product similarity.
    return {
        "app_version": APP_VERSION,
        "target": "https://ganamosvip.org/sport",
        "target_access": "public_page_not_readable_by_this_runtime",
        "provider_identity": "unverified",
        "automatic_collection": "blocked_pending_authorized_event_feed_or_browser_capture",
        "free_official_feed": "not_found",
        "evidence": [
            {
                "finding": "GanamosVIP public provider listing identifies EGT Digital in its slots catalog only.",
                "scope": "slots",
                "usable_for_virtual_sports_attribution": False
            },
            {
                "finding": "Sportradar documents virtual football and virtual dog racing feeds, but requires an access token.",
                "scope": "third_party_virtual_sports",
                "usable_without_credentials": False
            },
            {
                "finding": "No exact provider ID, event ID namespace, or authorized public feed was verified for GanamosVIP sports.",
                "scope": "GanamosVIP_sports",
                "usable_for_event_matching": False
            }
        ],
        "next_requirement": "An authorized view of the actual virtual event page or a public event feed is required before enabling collection."
    }



def parse_team_history_text(raw_text: str):
    import re
    pattern = re.compile(
        r"(?<![A-Za-z0-9_-])([A-Za-z0-9_-]{2,16})\s+"
        r"(\d{1,2})\s+([A-Za-z0-9_-]{2,16})\s+(\d{1,2})\s+"
        r"([WDL])\s+(\d{1,2}\.\d{2})\s+(\d{2}:\d{2})(?!\d)",
        re.IGNORECASE
    )
    matches = list(pattern.finditer(raw_text))
    if not matches:
        raise HTTPException(status_code=422, detail="No se reconocieron resultados. Pegá el historial completo: equipo, goles, rival, goles, W/D/L, fecha y hora.")
    parsed, warnings = [], []
    year = datetime.now(timezone.utc).year
    for m in matches:
        team, a, opponent, b, shown, date_part, time_part = m.groups()
        a, b = int(a), int(b)
        day, month = map(int, date_part.split("."))
        hour, minute = map(int, time_part.split(":"))
        try:
            dt = datetime(year, month, day, hour, minute, tzinfo=timezone.utc)
        except ValueError:
            warnings.append("Se omitió un registro con fecha u hora inválida.")
            continue
        derived = "W" if a > b else "L" if a < b else "D"
        if derived != shown.upper():
            warnings.append(f"El marcador de {team} vs {opponent} no coincide con W/D/L; se tomó el marcador.")
        key = "|".join((normalize(team), normalize(opponent), str(a), str(b), date_part, time_part))
        parsed.append({"team":team.upper(),"opponent":opponent.upper(),"team_score":a,
            "opponent_score":b,"result":derived,"match_date":date_part,"match_time":time_part,
            "match_datetime":dt.isoformat(),"fingerprint":hashlib.sha256(key.encode()).hexdigest()})
    if not parsed:
        raise HTTPException(status_code=422, detail="No se pudieron interpretar fechas y horarios del historial.")
    return parsed, warnings

@app.post("/api/history/import")
def import_team_history(payload: HistoryImportIn):
    parsed, warnings = parse_team_history_text(payload.text)
    inserted = duplicates = 0
    with db() as c:
        for x in parsed:
            cur = c.execute("""INSERT OR IGNORE INTO team_history
                (team,opponent,team_score,opponent_score,result,match_date,match_time,
                 match_datetime,fingerprint,imported_at,raw_text)
                VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (x["team"],x["opponent"],x["team_score"],x["opponent_score"],x["result"],
                 x["match_date"],x["match_time"],x["match_datetime"],x["fingerprint"],now_iso(),payload.text))
            if cur.rowcount: inserted += 1
            else: duplicates += 1
        teams = sorted({x["team"] for x in parsed})
        counts = {t:c.execute("SELECT COUNT(*) n FROM team_history WHERE team=?",(t,)).fetchone()["n"] for t in teams}
    return {"ok":True,"recognized":len(parsed),"inserted":inserted,"duplicates":duplicates,
            "teams":teams,"saved_by_team":counts,"warnings":warnings}

@app.get("/api/history")
def team_history(team: str | None = None, limit: int = 200):
    limit = min(max(limit,1),1000)
    with db() as c:
        if team:
            rows = c.execute("""SELECT team,opponent,team_score,opponent_score,result,
                match_date,match_time,match_datetime,imported_at FROM team_history
                WHERE team=? ORDER BY match_datetime DESC,id DESC LIMIT ?""",(team.strip().upper(),limit)).fetchall()
        else:
            rows = c.execute("""SELECT team,opponent,team_score,opponent_score,result,
                match_date,match_time,match_datetime,imported_at FROM team_history
                ORDER BY match_datetime DESC,id DESC LIMIT ?""",(limit,)).fetchall()
        stats = c.execute("""SELECT team,COUNT(*) matches,
            SUM(CASE WHEN result='W' THEN 1 ELSE 0 END) wins,
            SUM(CASE WHEN result='D' THEN 1 ELSE 0 END) draws,
            SUM(CASE WHEN result='L' THEN 1 ELSE 0 END) losses,
            SUM(team_score) goals_for,SUM(opponent_score) goals_against
            FROM team_history GROUP BY team ORDER BY team""").fetchall()
    return {"matches":[dict(x) for x in rows],"teams":[dict(x) for x in stats]}

@app.get("/api/backup")
def backup():
    # Portable backup: exclude raw payloads and source URLs, which may contain
    # provider-specific or sensitive metadata. Keep event IDs and every quote/outcome.
    with db() as c:
        event_rows = c.execute("""SELECT id,sport,competition,event_time,home_or_runner,
            away_or_field,provider,provider_event_id,status,result_json,observed_at,event_hash
            FROM events ORDER BY id""").fetchall()
        market_rows = c.execute("""SELECT id,event_id,market,selection,line,odds,outcome,
            observed_at,last_seen_at,source FROM market_snapshots ORDER BY id""").fetchall()
        history_rows = c.execute("""SELECT team,opponent,team_score,opponent_score,result,
            match_date,match_time,match_datetime,fingerprint,imported_at
            FROM team_history ORDER BY id""").fetchall()
    events_out = []
    for row in event_rows:
        item = dict(row)
        item["result"] = json.loads(item.pop("result_json")) if item.get("result_json") else None
        events_out.append(item)
    payload = {
        "format": "virtual-edge-backup",
        "version": 1,
        "created_at": now_iso(),
        "events": events_out,
        "market_snapshots": [dict(row) for row in market_rows],
        "team_history": [dict(row) for row in history_rows],
    }
    filename = "virtual-edge-backup-" + datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S") + ".json"
    return JSONResponse(payload, headers={"Content-Disposition": f'attachment; filename="{filename}"'})

@app.get("/api/events")
def events(limit:int=100):
    with db() as c:
        rows=c.execute("SELECT * FROM events ORDER BY id DESC LIMIT ?",(min(max(limit,1),500),)).fetchall()
    out=[]
    for row in rows:
        d=dict(row)
        d["result"]=json.loads(d.pop("result_json")) if d.get("result_json") else None
        d.pop("raw_json",None)
        d.pop("source_url",None)
        out.append(d)
    return out

@app.post("/api/events")
def add_event(event:EventIn, x_ingest_token:str|None=Header(default=None)):
    if not INGEST_TOKEN or x_ingest_token != INGEST_TOKEN:
        raise HTTPException(status_code=403,detail="External ingestion is disabled until VIRTUAL_INGEST_TOKEN is configured.")
    d=event.model_dump()
    eid=insert_event(d,d.get("source_url"))
    return {"stored":True,"event_id":eid,"note":"Stored under the supplied provider identity; cross-provider matching is never inferred from names alone."}

@app.get("/api/analysis")
def analysis():
    result=evaluated_pick()
    with db() as c:
        events=c.execute("SELECT COUNT(*) n FROM events").fetchone()["n"]
        settled=c.execute("SELECT COUNT(*) n FROM market_snapshots WHERE outcome IN ('win','loss','void')").fetchone()["n"]
    return {"events":events,"settled_market_records":settled,"evaluation":result,
            "method":"Chronological 2/3 development and 1/3 holdout; minimum 200 development and 100 validation outcomes per sport/competition/market/selection/line/odds band; Wilson 95% lower confidence bound; conservative ROI threshold >3%; upcoming quote age <= configured limit."}

@app.get("/api/pick")
def pick():
    return evaluated_pick()

@app.get("/",response_class=HTMLResponse)
def home():
    with open("static/index.html",encoding="utf-8") as f:
        return f.read()

@app.head("/")
def home_head():
    return HTMLResponse(content="", status_code=200)

@app.get("/sw.js")
def service_worker():
    return FileResponse("static/sw.js", media_type="application/javascript",
                        headers={"Service-Worker-Allowed": "/"})

app.mount("/static",StaticFiles(directory="static"),name="static")
