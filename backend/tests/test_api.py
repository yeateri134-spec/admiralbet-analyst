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
    assert r["tracked"]["win_rate"] == "Insufficient Data"
    assert r["tracked"]["roi"] == "Insufficient Data"
    assert r["paper"]["yield"] == "Insufficient Data" and r["paper"]["validation"] == "NOT VALIDATED"
    assert "not money" in r["tracked"]["label"] and "never placed" in r["paper"]["label"]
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
    names = [x["name"] for x in a["agents"] if not x["on_demand"]]
    od = [x for x in a["agents"] if x["on_demand"]]
    assert [x["name"] for x in od] == ["llm_explainer"] and od[0]["uses_llm"] and not od[0]["sets_probabilities"]
    assert names[0] == "risk_gate" and "final_decision" in names and names[-1] == "report"
    assert not any(x["uses_llm"] and x["sets_probabilities"] for x in a["agents"])
    prov = {p["key"]: p for p in client.get("/api/providers").json()}
    assert prov["admiralbet_manual"]["implemented"] and not prov["admiralbet_web"]["implemented"]
    assert prov["oddspapi"]["implemented"] and not prov["oddspapi"]["configured"]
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


def test_ui_endpoints(client, tmp_path, monkeypatch):
    from app.config import CONFIG
    monkeypatch.setattr(type(CONFIG), "data_dir", property(lambda self: tmp_path), raising=False)
    from app.db import get_db
    db = get_db()
    start = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    eid = db.upsert_event("hockey", "KHL", start, "Team A", "Team B", "admiralbet_manual", "h1")
    fid = db.upsert_event("football", "E0", start, "Arsenal", "Chelsea", "admiralbet_manual", "f1")
    for sel, o in (("1", 2.0), ("X", 3.5), ("2", 4.0)):
        db.add_odds_snapshot(fid, "admiralbet_manual", "1X2", sel, None, o, datetime.now(timezone.utc).isoformat())
    db.add_odds_snapshot(fid, "admiralbet_manual", "1X2", "1", None, 2.1, datetime.now(timezone.utc).isoformat())
    pid = db.insert("predictions", dict(event_id=fid, created_at="x", sport="football", league="E0",
                                        event_label="Arsenal - Chelsea", start_time=start, market="1X2", selection="1",
                                        line=None, odds=2.1, implied_prob=0.476, fair_market_prob=0.46, model_prob=0.5,
                                        adjusted_prob=0.49, ev=0.029, confidence=70, data_quality=80, risk_score=30,
                                        value_score=55, qualified=1, model_version="t",
                                        reasons_json='{"reasons": [], "notes": [], "rationale": "r"}',
                                        details_json='{"mapping": {"dataset": "football-data.co.uk"}}'))
    other = client.get("/api/sports/other").json()
    assert other["status"] == "INSUFFICIENT MODEL DATA" and other["by_sport"]["hockey"][0]["id"] == eid
    fb = client.get("/api/sports/football").json()
    assert fb["events"][0]["n_qualified"] == 1 and fb["model"] is None
    assert client.get("/api/sports/cricket").status_code == 404
    s = client.get("/api/search", params={"q": "arsen"}).json()
    assert s["events"][0]["id"] == fid and s["predictions"][0]["id"] == pid
    oi = client.get("/api/odds/intel").json()
    ev = [e for e in oi["events"] if e["id"] == fid][0]
    m = ev["markets"][0]
    assert abs(m["margin"] - (1 / 2.1 + 1 / 3.5 + 1 / 4.0 - 1)) < 1e-9
    home = [x for x in m["selections"] if x["selection"] == "1"][0]
    assert home["opening"] == 2.0 and home["current"] == 2.1 and home["movement_pct"] == 5.0
    vv = client.get("/api/value/views").json()
    assert vv["best_singles"][0]["id"] == pid and vv["best_value"][0]["id"] == pid
    pc = client.get("/api/performance/center").json()
    assert set(pc) == {"backtest", "paper", "paper_consensus", "paper_predicted_close", "real", "tracked"} and "Not money" in pc["paper"]["label"]
    assert "Actual money" in pc["real"]["label"] and pc["real"]["stats"]["yield_"] == "Insufficient Data"
    d = client.get("/api/research/discovery").json()
    assert d["tested"] == 0 and d["discoveries"] == []
    ex = client.get(f"/api/explain/{pid}").json()
    assert ex["verdict"].startswith("Qualified") and any("2.10" in p for p in ex["points"])
    assert any("football-data.co.uk" in x for x in ex["sources"])
    sv = client.post("/api/saved", json={"kind": "match", "title": "Arsenal - Chelsea", "ref_id": fid}).json()
    assert client.post("/api/saved", json={"kind": "match", "title": "x", "ref_id": fid}).json()["duplicate"]
    assert client.get("/api/saved").json()[0]["id"] == sv["id"]
    client.delete(f"/api/saved/{sv['id']}")
    assert client.get("/api/saved").json() == []
    csv_r = client.get("/api/export/predictions.csv")
    assert csv_r.status_code == 200 and "Arsenal - Chelsea" in csv_r.text
    assert client.get("/api/export/secrets.csv").status_code == 404
    pdf = client.get("/api/report/pdf")
    assert pdf.content.startswith(b"%PDF-1.4") and pdf.headers["content-type"] == "application/pdf"


def test_benjamini_hochberg():
    from app.api.routes_ui import benjamini_hochberg
    q = benjamini_hochberg([0.01, 0.04, 0.03, 0.5])
    assert [round(x, 4) for x in q] == [0.04, 0.0533, 0.0533, 0.5]
