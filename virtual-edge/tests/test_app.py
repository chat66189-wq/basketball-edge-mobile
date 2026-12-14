import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest
from pydantic import ValidationError
from fastapi.testclient import TestClient

import app as ve


def setup_database(monkeypatch, tmp_path):
    monkeypatch.setattr(ve, "DB_PATH", str(tmp_path / "virtual-edge-test.sqlite3"))
    ve.init_db()
    ve.init_db()  # migrations and initialization must be idempotent


def sample_event(event_id="event-001", event_time="2099-01-01T12:00:00Z", markets=None):
    return {
        "sport": "virtual_football",
        "competition": "Virtual League",
        "event_time": event_time,
        "home_or_runner": "Team A",
        "away_or_field": "Team B",
        "provider": "test-provider",
        "provider_event_id": event_id,
        "status": "scheduled",
        "markets": markets or [],
        "raw": {"test": True},
    }


def test_event_requires_stable_provider_id_and_timezone():
    missing_id = sample_event()
    missing_id.pop("provider_event_id")
    with pytest.raises(ValidationError):
        ve.EventIn.model_validate(missing_id)

    naive_time = sample_event(event_time="2099-01-01T12:00:00")
    with pytest.raises(ValidationError):
        ve.EventIn.model_validate(naive_time)


def test_market_lines_are_separate_and_unchanged_snapshots_are_not_duplicated(monkeypatch, tmp_path):
    setup_database(monkeypatch, tmp_path)
    event = sample_event(markets=[
        {"market": "total", "selection": "over", "line": "2.5", "odds": 1.90},
        {"market": "total", "selection": "over", "line": "3.5", "odds": 2.10},
    ])
    validated = ve.EventIn.model_validate(event).model_dump()
    first_id = ve.insert_event(validated)
    second_id = ve.insert_event(validated)
    assert first_id == second_id

    with ve.db() as conn:
        rows = conn.execute(
            "SELECT line, odds FROM market_snapshots ORDER BY line"
        ).fetchall()
        event_count = conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
    assert event_count == 1
    assert [(row["line"], row["odds"]) for row in rows] == [("2.5", 1.9), ("3.5", 2.1)]


def test_settlement_is_recorded_without_losing_pregame_price(monkeypatch, tmp_path):
    setup_database(monkeypatch, tmp_path)
    event = sample_event(markets=[
        {"market": "winner", "selection": "home", "odds": 1.85}
    ])
    ve.insert_event(ve.EventIn.model_validate(event).model_dump())

    settled = sample_event(markets=[
        {"market": "winner", "selection": "home", "odds": None, "outcome": "win"}
    ])
    ve.insert_event(ve.EventIn.model_validate(settled).model_dump())

    with ve.db() as conn:
        rows = conn.execute(
            "SELECT odds, outcome FROM market_snapshots ORDER BY id"
        ).fetchall()
    assert rows[0]["odds"] == 1.85
    assert rows[-1]["outcome"] == "win"


def test_pick_engine_abstains_without_trusted_provider(monkeypatch, tmp_path):
    setup_database(monkeypatch, tmp_path)
    monkeypatch.setattr(ve, "TRUSTED_PROVIDERS", set())
    result = ve.evaluated_pick()
    assert result["pick"] is None
    assert result["status"] == "NO_VERIFIED_PICK"
    assert "GanamosVIP" in result["reason"]


def test_quote_bands_and_conservative_probability():
    assert ve.odds_bucket(1.25) == "1.01–1.30"
    assert ve.odds_bucket(1.30) == "1.30–1.60"
    assert ve.wilson_lower(80, 100) < 0.80
    assert ve.wilson_lower(0, 0) == 0.0


def test_pwa_service_worker_has_root_scope(monkeypatch, tmp_path):
    setup_database(monkeypatch, tmp_path)
    client = TestClient(ve.app)
    response = client.get("/sw.js")
    assert response.status_code == 200
    assert response.headers.get("service-worker-allowed") == "/"
    assert "virtual-edge-shell-v05" in response.text


def test_ingestion_is_closed_without_token(monkeypatch, tmp_path):
    setup_database(monkeypatch, tmp_path)
    monkeypatch.setattr(ve, "INGEST_TOKEN", "")
    client = TestClient(ve.app)
    response = client.post("/api/events", json=sample_event())
    assert response.status_code == 403


def test_unchanged_upcoming_quote_refreshes_heartbeat(monkeypatch, tmp_path):
    setup_database(monkeypatch, tmp_path)
    event = sample_event(markets=[
        {"market": "winner", "selection": "home", "odds": 1.90}
    ])
    validated = ve.EventIn.model_validate(event).model_dump()
    ve.insert_event(validated)
    time.sleep(0.002)
    ve.insert_event(validated)

    with ve.db() as conn:
        row = conn.execute(
            "SELECT observed_at, last_seen_at FROM market_snapshots"
        ).fetchone()
    assert row["observed_at"] is not None
    assert row["last_seen_at"] > row["observed_at"]


def test_backup_exports_events_and_markets_without_raw_payload_or_source_url(monkeypatch, tmp_path):
    setup_database(monkeypatch, tmp_path)
    event = sample_event(markets=[
        {"market": "winner", "selection": "home", "odds": 1.91}
    ])
    event["raw"] = {"private_debug": "must-not-export"}
    event["source_url"] = "https://feed.example/events?token=secret"
    ve.insert_event(ve.EventIn.model_validate(event).model_dump())
    client = TestClient(ve.app)
    response = client.get("/api/backup")
    assert response.status_code == 200
    assert "attachment;" in response.headers.get("content-disposition", "")
    payload = response.json()
    assert payload["format"] == "virtual-edge-backup"
    assert len(payload["events"]) == 1
    assert payload["events"][0]["provider_event_id"] == "event-001"
    assert len(payload["market_snapshots"]) == 1
    assert payload["market_snapshots"][0]["odds"] == 1.91
    assert "raw" not in payload["events"][0]
    assert "source_url" not in payload["events"][0]
    assert "must-not-export" not in response.text
    assert "token=secret" not in response.text



def test_integration_status_does_not_claim_ganamosvip_provider_is_verified(monkeypatch, tmp_path):
    setup_database(monkeypatch, tmp_path)
    client = TestClient(ve.app)
    response = client.get("/api/integration-status")
    assert response.status_code == 200
    payload = response.json()
    assert payload["provider_identity"] == "unverified"
    assert payload["automatic_collection"] == "blocked_pending_authorized_event_feed_or_browser_capture"
    assert all(item["usable_for_virtual_sports_attribution"] is False
               for item in payload["evidence"] if item["scope"] == "slots")


def test_paste_history_parses_and_deduplicates(monkeypatch, tmp_path):
    setup_database(monkeypatch, tmp_path)
    client = TestClient(ve.app)
    sample = "Ant\n2\nTS\n1\nW\n14.12\n03:43\nAnt\n0\nIst\n0\nD\n14.12\n03:45"
    first = client.post("/api/history/import", json={"text": sample})
    assert first.status_code == 200
    assert first.json()["recognized"] == 2
    assert first.json()["inserted"] == 2
    assert first.json()["saved_by_team"]["ANT"] == 2
    again = client.post("/api/history/import", json={"text": sample})
    assert again.status_code == 200
    assert again.json()["inserted"] == 0
    assert again.json()["duplicates"] == 2
    history = client.get("/api/history?team=ANT")
    assert len(history.json()["matches"]) == 2


def test_paste_history_rejects_unrecognized_text(monkeypatch, tmp_path):
    setup_database(monkeypatch, tmp_path)
    client = TestClient(ve.app)
    response = client.post("/api/history/import", json={"text": "esto no es un historial"})
    assert response.status_code == 422


def _sample_history(code, rows):
    return "\n".join(f"{code}\n{a}\n{opp}\n{b}\n{('W' if a>b else 'L' if a<b else 'D')}\n14.12\n{hour:02d}:00" for hour,(a,opp,b) in enumerate(rows,1))

def test_match_analysis_requires_two_five_match_histories(monkeypatch, tmp_path):
    setup_database(monkeypatch, tmp_path)
    one = _sample_history("FB", [(2,"TS",1),(1,"IST",0),(0,"ANT",0),(3,"BJK",1),(1,"GAL",2)])
    two = _sample_history("ANT", [(1,"FB",0),(0,"TS",0),(2,"IST",1),(1,"BJK",2),(3,"GAL",1)])
    payload = ve.MatchAnalysisIn(team1="fb", team2="ant", history1=one, history2=two)
    result = ve.analyze_match_histories(payload)
    assert result["sample"]["team1"]["code"] == "FB"
    assert result["sample"]["team2"]["code"] == "ANT"
    assert result["status"] == "EXPLORATORY_MODEL"
    assert result["top_candidates"]
    assert result["expected_goals"]["total"] > 0
    with ve.db() as conn:
        saved = conn.execute("SELECT COUNT(*) FROM team_history").fetchone()[0]
    assert saved == 10

def test_match_analysis_rejects_history_for_wrong_team():
    one = _sample_history("XX", [(2,"TS",1),(1,"IST",0),(0,"ANT",0),(3,"BJK",1),(1,"GAL",2)])
    two = _sample_history("ANT", [(1,"FB",0),(0,"TS",0),(2,"IST",1),(1,"BJK",2),(3,"GAL",1)])
    with pytest.raises(Exception):
        ve.analyze_match_histories(ve.MatchAnalysisIn(team1="FB", team2="ANT", history1=one, history2=two))


def test_match_analysis_orients_team_when_listed_as_away(monkeypatch, tmp_path):
    setup_database(monkeypatch, tmp_path)
    client = TestClient(ve.app)
    history_kny = "\n".join([
        "KNY\n4\nTS\n0\nW\n14.12\n01:00",
        "KNY\n3\nIST\n1\nW\n14.12\n02:00",
        "KNY\n3\nPEN\n0\nW\n14.12\n03:00",
        "ALY\n0\nKNY\n2\nW\n14.12\n04:00",
        "BFK\n1\nKNY\n3\nW\n14.12\n05:00",
    ])
    history_ts = _sample_history("TS", [
        (2, "ANT", 1),
        (1, "FB", 0),
        (0, "BJK", 0),
        (3, "GAL", 1),
        (1, "ANK", 2),
    ])
    # Last two KNY matches are represented with KNY as the away side.
    history_kny = history_kny.replace(
        "KNY\\n0\\nALY\\n2\\nL", "ALY\\n0\\nKNY\\n2\\nW"
    ).replace(
        "KNY\\n1\\nBFK\\n3\\nL", "BFK\\n1\\nKNY\\n3\\nW"
    )
    payload = ve.MatchAnalysisIn(
        team1="KNY", team2="TS", history1=history_kny, history2=history_ts
    )
    result = ve.analyze_match_histories(payload)
    assert result["sample"]["team1"]["code"] == "KNY"
    assert result["sample"]["team1"]["wins"] == 5
    assert result["sample"]["team1"]["avg_for"] == 3.0


def test_market_analysis_includes_requested_full_time_markets_and_excludes_halves(monkeypatch, tmp_path):
    setup_database(monkeypatch, tmp_path)
    one = _sample_history("FB", [(6,"TS",1),(5,"IST",0),(4,"ANT",0),(7,"BJK",1),(6,"GAL",2)])
    two = _sample_history("ANT", [(1,"FB",6),(0,"TS",5),(2,"IST",4),(1,"BJK",7),(3,"GAL",6)])
    payload = ve.MatchAnalysisIn(team1="FB", team2="ANT", history1=one, history2=two)
    result = ve.analyze_match_histories(payload)
    markets = set(result["available_markets"])
    assert {"Resultado", "Doble oportunidad", "Apuesta sin empate", "Handicap",
            "Total", "Total FB", "Total ANT", "Ambos equipos anotarán",
            "1er Gol", "Resultado Exacto"} <= markets
    assert not any("Mitad" in market or "segunda" in market.casefold()
                   for market in result["available_markets"])
    assert result["excluded_markets"]
    assert any(x["market"] == "Handicap" and x.get("line") == "-0.5"
               for x in result["market_candidates"])
    assert any(x["market"] == "Total" and x.get("line") == "5.5"
               for x in result["market_candidates"])
    assert any(x["market"] == "Total" and x.get("line") == "4.5"
               for x in result["market_candidates"])
    assert any(x["market"] == "Total FB" and x.get("line") == "3.5"
               for x in result["market_candidates"])
    assert all("Mitad" not in x["market"] for x in result["market_candidates"])
