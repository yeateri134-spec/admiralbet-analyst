from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.db import Database, set_db


@pytest.fixture
def client(tmp_path, monkeypatch):
    set_db(Database(tmp_path / "api.sqlite3"))
    from app.pipeline import context
    import pandas as pd
    empty = {"football": pd.DataFrame(), "tennis": pd.DataFrame(), "basketball": pd.DataFrame()}
    monkeypatch.setattr(context, "load_datasets", lambda force=False: empty)
    from app.api.main import app
    with TestClient(app) as c:
        yield c


def test_overview_shows_insufficient_data(client):
    r = client.get("/api/overview").json()
    assert r["historical_win_rate"] == "Insufficient Data"
    assert r["historical_roi"] == "Insufficient Data"
    assert r["total_predictions"] == 0
    assert r["last_run"] is None


def test_settings_roundtrip_and_validation(client):
    r = client.put("/api/settings", json={"risk.max_budget": 500, "filter.min_ev": 0.04})
    assert r.status_code == 200 and r.json()["risk.max_budget"] == 500.0
    assert client.put("/api/settings", json={"nope": 1}).status_code == 400
    assert client.put("/api/settings", json={"risk.max_budget": -5}).status_code == 400


def test_kill_switch_blocks_analysis(client):
    assert client.post("/api/system/stop").json()["system_stopped"] is True
    assert client.post("/api/analysis/run").status_code == 409
    assert client.post("/api/system/start").json()["system_stopped"] is False


def test_import_and_matches(client):
    start = (datetime.now(timezone.utc) + timedelta(days=1)).strftime("%Y-%m-%d %H:%M")
    text = f"sport,league,start_time,home,away,market,selection,line,odds\nfootball,Premier League,{start},Arsenal,Chelsea,,1,,2.1\n"
    r = client.post("/api/import/odds", json={"text": text}).json()
    assert r["parsed_events"] == 1 and r["stored"]["new_odds_snapshots"] == 1
    m = client.get("/api/matches").json()
    assert len(m) == 1 and m[0]["label"] == "Arsenal - Chelsea" and not m[0]["analysed"]
    d = client.get(f"/api/matches/{m[0]['id']}").json()
    assert d["odds_history"][0]["current"] == 2.1


def test_no_bets_message_and_tickets_empty(client):
    assert client.get("/api/value-bets").json()["message"] == "NO QUALIFIED BETS TODAY."
    t = client.get("/api/tickets").json()
    assert not any(t["tickets"].values())


def test_web_source_never_invents(client):
    s = client.get("/api/sources").json()
    assert s["admiralbet_web"]["ready"] is False and s["admiralbet_manual"]["ready"] is True


def test_user_bet_bookkeeping(client):
    client.put("/api/settings", json={"risk.max_budget": 100, "risk.max_stake_pct": 5})
    r = client.post("/api/bets", json={"stake": 10, "total_odds": 2.0}).json()
    assert "Stake exceeds" in r["warnings"][0]
    st = client.post(f"/api/bets/{r['id']}/settle", json={"status": "lost"}).json()
    assert st["realised_pnl"] == -10


def test_paper_endpoints_empty_ledger(client):
    r = client.get("/api/paper")
    assert r.status_code == 200
    d = r.json()
    assert d["bets"] == [] and d["stats"]["n_total"] == 0
    assert d["stats"]["verdict"].startswith("Insufficient Data")
    assert d["stats"]["chain"]["ok"] is True
    v = client.get("/api/paper/verify").json()
    assert v["ok"] is True and v["n"] == 0


def test_agents_providers_and_full_run(client):
    import time
    a = client.get("/api/agents").json()
    names = [x["name"] for x in a["agents"]]
    assert names[0] == "risk_gate" and "final_decision" in names and names[-1] == "report"
    assert not any(x["uses_llm"] and x["sets_probabilities"] for x in a["agents"])
    prov = {p["key"]: p for p in client.get("/api/providers").json()}
    assert prov["admiralbet_manual"]["implemented"] and not prov["admiralbet_web"]["implemented"]
    assert not prov["oddspapi"]["implemented"]
    assert prov["the_odds_api"]["supports_admiralbet"] is False
    job = client.post("/api/agents/run", params={"hours": 48}).json()
    for _ in range(200):
        j = client.get(f"/api/jobs/{job['id']}").json()
        if j["status"] != "running":
            break
        time.sleep(0.05)
    assert j["status"] == "done", j
    assert j["result"]["no_bet"] is True and j["result"]["events_found"] == 0
    run = client.get(f"/api/agents/runs/{j['result']['agent_run_id']}").json()
    st = {s["agent"]: s["status"] for s in run["steps"]}
    assert st["risk_gate"] in ("ok", "warning") and st["reference_odds"] == "skipped"
    assert st["final_decision"] == "ok" and st["report"] == "ok"
    assert run["progress"]["done"] == run["progress"]["total"]
    assert client.get("/api/agents/runs").json()[0]["id"] == run["id"]
    assert client.get("/api/data-points").json() == []
    assert client.put("/api/settings", json={"providers.the_odds_api.sport_keys": "soccer"}).status_code == 400
    assert client.put("/api/settings", json={"providers.the_odds_api.sport_keys": ["soccer_x"]}).status_code == 200
