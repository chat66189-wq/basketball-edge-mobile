import os, json, sqlite3, asyncio, hashlib
from datetime import datetime, timezone
from contextlib import contextmanager
from typing import Any
import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

DB_PATH = os.getenv("VIRTUAL_EDGE_DB", "virtual_edge.sqlite3")
FEEDS = [x.strip() for x in os.getenv("VIRTUAL_FEEDS", "").split(",") if x.strip()]
POLL_SECONDS = max(30, int(os.getenv("VIRTUAL_POLL_SECONDS", "90")))
app = FastAPI(title="VIRTUAL EDGE", version="0.1.0")

@contextmanager
def db():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    try:
        yield con
        con.commit()
    finally:
        con.close()

def init_db():
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS sources(
          id INTEGER PRIMARY KEY, name TEXT NOT NULL, feed_url TEXT UNIQUE,
          status TEXT NOT NULL DEFAULT 'unverified', last_checked TEXT, last_error TEXT
        );
        CREATE TABLE IF NOT EXISTS events(
          id INTEGER PRIMARY KEY, sport TEXT NOT NULL, competition TEXT,
          event_time TEXT, home_or_runner TEXT NOT NULL, away_or_field TEXT,
          provider TEXT NOT NULL, provider_event_id TEXT, status TEXT NOT NULL DEFAULT 'scheduled',
          result_json TEXT, raw_json TEXT NOT NULL, source_url TEXT, observed_at TEXT NOT NULL,
          event_hash TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_events_hash ON events(event_hash);
        CREATE INDEX IF NOT EXISTS idx_events_provider ON events(provider, provider_event_id);
        CREATE TABLE IF NOT EXISTS market_snapshots(
          id INTEGER PRIMARY KEY, event_id INTEGER NOT NULL, market TEXT NOT NULL,
          selection TEXT NOT NULL, odds REAL, observed_at TEXT NOT NULL,
          source TEXT NOT NULL, FOREIGN KEY(event_id) REFERENCES events(id)
        );
        CREATE TABLE IF NOT EXISTS source_observations(
          id INTEGER PRIMARY KEY, source TEXT NOT NULL, source_event_id TEXT,
          payload_json TEXT NOT NULL, observed_at TEXT NOT NULL, match_status TEXT NOT NULL
        );
        """)

def normalize(s: str) -> str:
    return " ".join((s or "").casefold().split())

def event_fingerprint(d: dict) -> str:
    parts = [normalize(str(d.get(k) or "")) for k in ("sport","competition","event_time","home_or_runner","away_or_field")]
    return hashlib.sha256("|".join(parts).encode()).hexdigest()

class EventIn(BaseModel):
    sport: str
    competition: str | None = None
    event_time: str | None = None
    home_or_runner: str
    away_or_field: str | None = None
    provider: str
    provider_event_id: str | None = None
    status: str = "scheduled"
    result: dict | None = None
    markets: list[dict] = Field(default_factory=list)
    raw: dict = Field(default_factory=dict)
    source_url: str | None = None

def insert_event(d: dict, source_url: str | None = None):
    now = datetime.now(timezone.utc).isoformat()
    fp = event_fingerprint(d)
    with db() as c:
        # Same provider event ID is definitive. Cross-provider data is not merged
        # merely because names look similar; it remains an independent observation.
        row = None
        if d.get("provider_event_id"):
            row = c.execute("SELECT id FROM events WHERE provider=? AND provider_event_id=?",
                            (d["provider"], d["provider_event_id"])).fetchone()
        if row:
            event_id = row["id"]
            c.execute("""UPDATE events SET status=?, result_json=COALESCE(?,result_json),
                       raw_json=?, source_url=?, observed_at=? WHERE id=?""",
                      (d.get("status","scheduled"), json.dumps(d.get("result")) if d.get("result") is not None else None,
                       json.dumps(d.get("raw",{})), source_url or d.get("source_url"), now, event_id))
        else:
            cur = c.execute("""INSERT INTO events
              (sport,competition,event_time,home_or_runner,away_or_field,provider,provider_event_id,
               status,result_json,raw_json,source_url,observed_at,event_hash)
              VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
              (d["sport"],d.get("competition"),d.get("event_time"),d["home_or_runner"],d.get("away_or_field"),
               d["provider"],d.get("provider_event_id"),d.get("status","scheduled"),
               json.dumps(d.get("result")) if d.get("result") is not None else None,
               json.dumps(d.get("raw",{})),source_url or d.get("source_url"),now,fp))
            event_id = cur.lastrowid
        for m in d.get("markets",[]):
            c.execute("""INSERT INTO market_snapshots(event_id,market,selection,odds,observed_at,source)
                         VALUES (?,?,?,?,?,?)""",
                      (event_id,str(m.get("market","")),str(m.get("selection","")),m.get("odds"),now,d["provider"]))
        return event_id

def cross_source_candidates(d: dict):
    # Strict candidate check: sport, competition, participants and event time must all
    # agree. It labels candidates for review and never merges across providers.
    with db() as c:
        rows = c.execute("SELECT * FROM events WHERE provider<>? ORDER BY id DESC LIMIT 500", (d["provider"],)).fetchall()
    matches=[]
    for r in rows:
        same = (normalize(r["sport"]) == normalize(d["sport"]) and
                normalize(r["competition"]) == normalize(d.get("competition")) and
                normalize(r["home_or_runner"]) == normalize(d["home_or_runner"]) and
                normalize(r["away_or_field"]) == normalize(d.get("away_or_field")) and
                bool(r["event_time"]) and bool(d.get("event_time")) and
                r["event_time"] == d.get("event_time"))
        if same:
            matches.append({"event_id":r["id"],"provider":r["provider"],"provider_event_id":r["provider_event_id"],
                            "status":"candidate_exact_fields_need_shared_event_proof"})
    return matches

@app.on_event("startup")
async def startup():
    init_db()
    asyncio.create_task(feed_loop())

async def feed_loop():
    if not FEEDS: return
    while True:
        for url in FEEDS:
            try:
                async with httpx.AsyncClient(timeout=15, follow_redirects=True) as client:
                    r = await client.get(url, headers={"User-Agent":"VirtualEdge/0.1 (+public-feed-reader)"})
                    r.raise_for_status()
                    payload = r.json()
                items = payload if isinstance(payload,list) else payload.get("events",[])
                for item in items:
                    if all(k in item for k in ("sport","home_or_runner","provider")):
                        insert_event(item, url)
                with db() as c:
                    c.execute("INSERT INTO sources(name,feed_url,status,last_checked,last_error) VALUES(?,?,?,?,NULL) "
                              "ON CONFLICT(feed_url) DO UPDATE SET status='connected',last_checked=excluded.last_checked,last_error=NULL",
                              (url,url,"connected",datetime.now(timezone.utc).isoformat()))
            except Exception as e:
                with db() as c:
                    c.execute("INSERT INTO sources(name,feed_url,status,last_checked,last_error) VALUES(?,?,?,?,?) "
                              "ON CONFLICT(feed_url) DO UPDATE SET status='error',last_checked=excluded.last_checked,last_error=excluded.last_error",
                              (url,url,"error",datetime.now(timezone.utc).isoformat(),str(e)[:500]))
        await asyncio.sleep(POLL_SECONDS)

@app.get("/api/health")
def health():
    return {"ok":True,"app":"VIRTUAL EDGE","version":"0.1.0","feeds_configured":len(FEEDS),
            "database":DB_PATH,"note":"No GanamosVIP or virtual-sports provider has been verified yet."}

@app.get("/api/summary")
def summary():
    with db() as c:
        counts = {r["sport"]:r["n"] for r in c.execute("SELECT sport,COUNT(*) n FROM events GROUP BY sport")}
        sources = [dict(r) for r in c.execute("SELECT name,status,last_checked,last_error FROM sources")]
        total = c.execute("SELECT COUNT(*) n FROM events").fetchone()["n"]
        results = c.execute("SELECT COUNT(*) n FROM events WHERE result_json IS NOT NULL").fetchone()["n"]
        markets = c.execute("SELECT COUNT(*) n FROM market_snapshots").fetchone()["n"]
    return {"events":total,"completed_with_result":results,"market_snapshots":markets,"by_sport":counts,
            "sources":sources,"verified_provider":False,"prediction_status":"BLOCKED_NO_VERIFIED_DATA"}

@app.get("/api/events")
def events(limit:int=100):
    with db() as c:
        rows=c.execute("SELECT * FROM events ORDER BY id DESC LIMIT ?",(min(max(limit,1),500),)).fetchall()
    return [dict(r) for r in rows]

@app.post("/api/events")
def add_event(event: EventIn):
    d=event.model_dump()
    eid=insert_event(d,d.get("source_url"))
    return {"stored":True,"event_id":eid,"cross_source_candidates":cross_source_candidates(d),
            "note":"Cross-provider observations are not merged without shared event identity proof."}

@app.get("/api/pick")
def pick():
    return {"pick":None,"status":"NO_VERIFIED_PICK",
            "reason":"No verified provider feed or validated out-of-sample evidence is configured. The app will not invent probabilities or recommend a forced bet."}

@app.get("/", response_class=HTMLResponse)
def home():
    with open("static/index.html",encoding="utf-8") as f: return f.read()

app.mount("/static",StaticFiles(directory="static"),name="static")
