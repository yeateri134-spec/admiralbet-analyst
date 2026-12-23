"""Football intelligence 0.5.0: sources and tips, player reports, schedule, signals, migration v12, expected closing price,
goal markets derived from the market and the paper strategy built on the expected closing price.

All matches, prices, tips and reports here are SIMULATED. The tests prove the rules, not that a source or a model is good."""
from __future__ import annotations

import json
import sqlite3
from datetime import timedelta

import numpy as np
import pandas as pd
import pytest

from app.data_collection import archive
from app.intelligence import catalogue, players, schedule, signals, sources
from app.learning import consensus_strategy, paper
from app.learning.settlement import settle
from app.probability_engine.football import closing_model, market_goals
from app.probability_engine.football import score_distribution as sd
import test_quant_feed
from test_quant_feed import NOW, THREE, _admiral, _ev, _market_event

db = test_quant_feed.db          # the same database fixture

iso = archive.iso


def _finish(db, eid, hg, ag):
    db.execute("UPDATE events SET status='finished', home_score=?, away_score=? WHERE id=?", (hg, ag, eid))


# ------------------------------------------------------------------------------------------------------- catalogue
def test_catalogue_states_what_is_and_is_not_connected():
    c = catalogue()
    rows = c["sources"]
    assert len(rows) >= 20 and len({r["name"] for r in rows}) == len(rows)
    for r in rows:
        assert r["status"] in {"CONNECTED", "NEEDS YOUR KEY", "RESEARCH ONLY", "MANUAL ENTRY ONLY", "NOT CONNECTED", "UNAVAILABLE"}
        assert r["price"] and r["basis"], r["name"]
        assert r["licence"] or r["status"] in ("NOT CONNECTED", "UNAVAILABLE"), r["name"]          # an unknown licence is never used
    social = [r for r in rows if any(w in r["name"] for w in ("Telegram", "Discord", "Reddit"))]
    assert len(social) >= 3 and all(r["status"] == "MANUAL ENTRY ONLY" for r in social)


# ------------------------------------------------------------------------------------------------------- tips
def test_tip_rules_and_copies(db):
    eid = _market_event(db, THREE)
    a = sources.add_source(db, "Forum A", "forum", "https://example.org/a")
    b = sources.add_source(db, "Forum B", "forum")
    c = sources.add_source(db, "Mirror of A", "telegram_public", copies_of=a)
    text = "Arsenal look much stronger at home this season and Chelsea miss two defenders"
    t1 = sources.add_tip(db, a, eid, iso(NOW - timedelta(hours=2)), "1X2", "1", odds=2.2, original_text=text, now=NOW)
    t2 = sources.add_tip(db, b, eid, iso(NOW - timedelta(hours=1)), "1X2", "1", odds=2.0, original_text=text + " again", now=NOW)
    t3 = sources.add_tip(db, c, eid, iso(NOW - timedelta(hours=1)), "1X2", "1", odds=2.0, now=NOW)
    d = sources.add_source(db, "Independent", "news")
    t4 = sources.add_tip(db, d, eid, iso(NOW), "1X2", "1", original_text="Home side rested, visitors played on Thursday in Portugal", now=NOW)
    rows = {r["id"]: r for r in sources.tips(db, eid)}
    assert rows[t1]["copy_of"] is None and rows[t2]["copy_of"] == t1 and rows[t3]["copy_of"] == t1 and rows[t4]["copy_of"] is None
    assert rows[t1]["reference_odds"] == 2.0                      # the highest price other bookmakers showed
    v = sources.community_view(db, eid)
    assert v[0]["tips"] == 4 and v[0]["independent"] == 2 and v[0]["verified_sources"] == []
    for bad, msg in [(dict(published_at=iso(NOW + timedelta(hours=30))), "future"), (dict(selection="9"), "unknown market"),
                     (dict(market="OU", selection="O"), "needs a line"), (dict(odds=0.9), "above 1")]:
        k = {"published_at": iso(NOW), "market": "1X2", "selection": "2", **bad}
        with pytest.raises(sources.IntelError, match=msg):
            sources.add_tip(db, a, eid, now=NOW, **k)
    with pytest.raises(sources.IntelError, match="already stored"):
        sources.add_tip(db, a, eid, iso(NOW - timedelta(hours=2)), "1X2", "1", odds=2.2, original_text=text, now=NOW)
    with pytest.raises(sources.IntelError, match="after kick-off"):
        sources.add_tip(db, a, eid, iso(NOW + timedelta(hours=21)), "1X2", "2", now=NOW + timedelta(hours=22))


def test_tips_cannot_be_rewritten_and_sources_cannot_disappear(db):
    eid = _market_event(db, THREE)
    a = sources.add_source(db, "Forum A", "forum")
    sources.add_tip(db, a, eid, iso(NOW), "1X2", "1", odds=2.2, now=NOW)
    for q in ("UPDATE intel_tips SET odds=9", "DELETE FROM intel_tips", "UPDATE intel_sources SET name='x'", "DELETE FROM intel_sources"):
        with pytest.raises(sqlite3.Error):
            db.execute(q)
    with pytest.raises(sources.IntelError):
        sources.add_source(db, "forum a", "forum")
    with pytest.raises(sources.IntelError):
        sources.add_source(db, "Other", "forum", "javascript:alert(1)")
    b = sources.add_source(db, "Copy of A", "forum", copies_of=a)
    with pytest.raises(sources.IntelError, match="copy of itself"):
        sources.update_source(db, a, copies_of=b)


def test_return_uses_the_lower_checked_price_and_late_tips_do_not_count(db):
    eid = _market_event(db, THREE)
    a = sources.add_source(db, "Forum A", "forum")
    sources.add_tip(db, a, eid, iso(NOW), "1X2", "1", odds=3.0, now=NOW)                        # claims 3.00, best price seen 2.00
    b = sources.add_source(db, "Late", "forum")
    sources.add_tip(db, b, eid, iso(NOW), "1X2", "1", odds=2.0, now=NOW + timedelta(hours=23))  # entered after the match
    assert sources.settle_tips(db) == 0
    _finish(db, eid, 2, 0)
    assert sources.settle_tips(db) == 2 and sources.settle_tips(db) == 0
    q = sources.quality(db, a)
    assert q["won"] == 1 and q["roi"] == pytest.approx(1.0) and q["status"] == "UNVERIFIED"
    late = sources.quality(db, b)
    assert late["settled"] == 0 and late["entered_after_kickoff"] == 1 and late["roi"] is None


def _history(db, sid, n, win_rate, seed=3):
    """n settled tips at even odds with a fair closing probability of 48%, one a day (written directly: simulated history)."""
    rng = np.random.default_rng(seed)
    for i in range(n):
        start = NOW - timedelta(days=n - i)
        eid = db.upsert_event("football", "SIM", iso(start), f"H{sid}-{i}", f"A{sid}-{i}", "t", f"{sid}-{i}")
        t = db.insert("intel_tips", dict(source_id=sid, event_id=eid, published_at=iso(start - timedelta(hours=5)), market="1X2", selection="1",
                                         odds=2.1, collected_at=iso(start - timedelta(hours=4)), reference_odds=2.1, content_hash=f"{sid}-{i}"))
        won = rng.random() < win_rate
        db.insert("intel_tip_results", dict(tip_id=t, settled_at=iso(start), result="won" if won else "lost", odds_used=2.1,
                                            pnl=1.1 if won else -1.0, closing_prob=0.5, clv=0.05))


def test_a_source_stays_unverified_without_a_complete_history(db):
    a = sources.add_source(db, "Lucky", "forum")
    _history(db, a, 60, 0.9)
    q = sources.quality(db, a)
    assert q["roi"] > 0.5 and q["status"] == "UNVERIFIED" and len(q["missing_for_verification"]) == 3
    b = sources.add_source(db, "Long and good", "forum")
    _history(db, b, 260, 0.75)
    assert sources.quality(db, b)["status"] == "UNVERIFIED"                  # nobody confirmed that all tips are recorded
    with pytest.raises(sources.IntelError, match="date"):
        sources.update_source(db, b, history_complete=True)
    sources.update_source(db, b, history_complete=True, tracked_from="2026-01-01")
    assert sources.quality(db, b)["status"] == "PROVEN VALUE"
    c = sources.add_source(db, "Long and average", "forum")
    _history(db, c, 260, 0.48)
    sources.update_source(db, c, history_complete=True, tracked_from="2026-01-01")
    assert sources.quality(db, c)["status"] == "TRACKED"


def test_csv_import_reports_every_refused_line(db):
    _market_event(db, THREE)
    sources.add_source(db, "Forum A", "forum")
    t = iso(NOW - timedelta(minutes=5))
    csv = (",".join(sources.CSV_COLUMNS) + "\n" + f"Forum A,{t},Arsenal,Chelsea,1X2,1,,2.1,form,,\n" + f"Nobody,{t},Arsenal,Chelsea,1X2,1,,2.1,,,\n"
           + f"Forum A,{t},Leeds,Everton,1X2,1,,2.1,,,\n" + f"Forum A,{t},Arsenal,Chelsea,OU,O,,2.1,,,\n")
    r = sources.import_csv(db, csv, NOW)
    assert r["stored"] == 1 and [x["line"] for x in r["refused"]] == [3, 4, 5]
    assert "add it first" in r["refused"][0]["reason"] and "not in the app" in r["refused"][1]["reason"]
    with pytest.raises(sources.IntelError, match="missing columns"):
        sources.import_csv(db, "a,b\n1,2\n", NOW)


# ------------------------------------------------------------------------------------------------------- players
def test_a_rumour_never_becomes_confirmed(db):
    eid = _market_event(db, THREE)
    add = lambda **k: players.add_report(db, eid, "home", k.pop("player", "Bukayo Saka"), k.pop("availability", "out"), "injury", now=NOW, **k)
    with pytest.raises(players.PlayerReportError, match="at most 'rumour'"):
        add(source_type="community", source="Forum A", reliability="confirmed")
    with pytest.raises(players.PlayerReportError, match="at most 'probable'"):
        add(source_type="news", source="Paper", reliability="confirmed")
    for i in range(5):
        add(source_type="community", source=f"Forum {i}")
    s = players.state(db, eid)["home"][0]
    assert s["reliability"] == "rumour" and len(s["reports"]) == 5
    add(source_type="none", source="", player="Someone Else")
    assert players.state(db, eid)["by_reliability"]["unknown"] == 1
    add(source_type="club_official", source="Arsenal", availability="available")
    s = next(p for p in players.state(db, eid)["home"] if p["player"] == "Bukayo Saka")
    assert s["reliability"] == "confirmed" and s["availability"] == "available" and s["conflict"]
    with pytest.raises(sqlite3.Error):
        db.execute("UPDATE player_reports SET reliability='confirmed'")


def test_player_importance_is_unknown_without_minutes():
    assert players.importance("attacker", None, 0.5)["level"] == "unknown"
    assert players.importance("attacker", 0.9, 0.4)["level"] == "high"
    assert players.importance("defender", 0.1, 0.0)["level"] == "low"
    assert players.importance("goalkeeper", 0.9, 0.0)["level"] == "high"


def test_provider_lists_and_lineups(db):
    eid = _market_event(db, THREE)
    items = [{"team": "Arsenal", "player": "A B", "type": "Missing Fixture", "reason": "Knee Injury"},
             {"team": "Chelsea", "player": "C D", "type": "Missing Fixture", "reason": "Yellow Cards"},
             {"team": "Chelsea", "player": "E F", "type": "Questionable", "reason": "Illness"}, {"team": "Other", "player": "X", "type": "Missing Fixture"}]
    assert players.from_provider(db, eid, items, {"Arsenal": "home", "Chelsea": "away"}, "Provider", iso(NOW)) == 3
    assert players.from_provider(db, eid, items, {"Arsenal": "home", "Chelsea": "away"}, "Provider", iso(NOW)) == 0     # no duplicates
    s = players.state(db, eid)
    assert s["home"][0]["cause"] == "injury" and {p["cause"] for p in s["away"]} == {"suspension", "injury"}
    assert s["by_reliability"]["probable"] == 3 and s["lineup"] == {"home": False, "away": False}
    team = {"starting": [{"player": f"P{i}", "position": "defender"} for i in range(10)] + [{"player": "A B", "position": "attacker"}], "bench": []}
    players.from_lineup(db, eid, {"home": team}, "Provider")
    s = players.state(db, eid)
    ab = next(p for p in s["home"] if p["player"] == "A B")
    assert s["lineup"]["home"] and ab["availability"] == "starting" and ab["reliability"] == "confirmed" and ab["conflict"]


# ------------------------------------------------------------------------------------------------------- schedule and signals
def _results(days=(3, 10, 20), team="Arsenal", other="Chelsea"):
    rows = []
    for i, d in enumerate(days):
        t = pd.Timestamp((NOW + timedelta(hours=20)).date()) - pd.Timedelta(days=d)
        rows += [dict(league="E0", date=t, home=team, away=f"X{i}", hg=2.0, ag=1.0, hst=6.0, ast=2.0),
                 dict(league="E0", date=t - pd.Timedelta(days=2), home=f"Y{i}", away=other, hg=1.0, ag=1.0, hst=3.0, ast=4.0)]
    return pd.DataFrame(rows)


def test_schedule_uses_only_earlier_matches():
    start = NOW + timedelta(hours=20)
    r = _results()
    future = r.iloc[:1].assign(date=pd.Timestamp(start.date()), hg=9.0)
    a, b = (schedule.match_load(x, "E0", "Arsenal", "Chelsea", start) for x in (r, pd.concat([r, future])))
    assert a == b and a["home"]["rest_days"] == 3 and a["away"]["rest_days"] == 5 and a["rest_difference"] == -2
    assert a["home"]["last5"] == {"matches": 3, "points": 9, "goals_for": 6, "goals_against": 3, "shots_on_target_for": 18, "shots_on_target_against": 6,
                                  "xg_for": None, "xg_against": None}
    assert not schedule.match_load(r, "E0", "Arsenal", "Nobody", start)["available"]


def _analysis(db, eid, model, cons):
    db.insert("event_analyses", dict(event_id=eid, at=iso(NOW), price_status="ADMIRALBET PRICE MISSING", payload_json=json.dumps(
        {"rows": [{"selection": s, "model_prob": m, "consensus_prob": c, "model_minus_consensus": m - c} for s, m, c in zip("1X2", model, cons)]}),
        **_extra(db)))


def _extra(db):
    cols = {r["name"]: r for r in db.query("PRAGMA table_info(event_analyses)")}
    return {k: "x" for k, r in cols.items() if r["notnull"] and not r["pk"] and r["dflt_value"] is None
            and k not in ("event_id", "at", "price_status", "payload_json")}


def test_signals_need_a_checkable_reason_and_opinions_never_count(db):
    eid = _market_event(db, THREE, seen=NOW - timedelta(hours=20))
    o = signals.overview(db, eid, None, NOW)
    assert o["status"] == "INSUFFICIENT DATA" and o["is_recommendation"] is False
    _analysis(db, eid, (0.60, 0.22, 0.18), (0.48, 0.27, 0.25))
    src = sources.add_source(db, "Forum A", "forum")
    for i in range(6):
        sources.add_tip(db, src, eid, iso(NOW - timedelta(minutes=i)), "1X2", "1", odds=2.0, now=NOW)
    o = signals.overview(db, eid, _results(), NOW)
    assert o["status"] == "DIFFERENCE WITHOUT SUPPORT" and o["support"] == []
    assert next(p for p in o["parts"] if p["kind"] == "community")["leans"] is None
    for b in THREE:                                             # now the whole market moves towards the home team
        archive.store_market(db, eid, provider="sim", bookmaker=b, seen_at=iso(NOW),
                             prices=[{"market": "1X2", "selection": s, "line": None, "odds": x} for s, x in zip("1X2", (1.80, 3.7, 4.8))])
    o = signals.overview(db, eid, _results(), NOW)
    assert o["status"] == "WORTH A LOOK" and o["support"] == ["Market movement"] and "3 to 4%" in o["text"]
    players.add_report(db, eid, "home", "Key Man", "out", "injury", "club_official", "Arsenal", minutes_share=0.95, goals_share=0.4, now=NOW)
    o = signals.overview(db, eid, _results(), NOW)
    assert o["status"] == "DIFFERENCE WITHOUT SUPPORT" and o["against"] == ["Injuries and line-ups"]
    assert not db.query("SELECT id FROM predictions WHERE qualified=1") and not db.query("SELECT id FROM tickets")


# ------------------------------------------------------------------------------------------------------- goal markets
def test_goal_markets_reproduce_the_market_they_come_from():
    lam, mu, rho = np.array([1.62]), np.array([1.05]), np.array([-0.06])
    M = sd.score_matrices(lam, mu, "dixon_coles", rho)
    assert M[0].sum() == pytest.approx(1, abs=1e-9)
    p, over = sd.p_1x2(M)[0], sd.p_over(M, 2.5)[0]
    cons = {**{("1X2", s, None): {"prob": float(x)} for s, x in zip("1X2", p)}, ("OU", "O", 2.5): {"prob": float(over)}}
    g = market_goals.derive(cons)
    assert g["home_goals"] == pytest.approx(1.62, abs=0.02) and g["away_goals"] == pytest.approx(1.05, abs=0.02)
    v = {(x["market"], x["selection"], x["line"]): x["prob"] for x in g["markets"]}
    assert v[("BTTS", "Y", None)] == pytest.approx(float(sd.p_btts(M)[0]), abs=2e-3) and v[("OU", "O", 1.5)] > over > v[("OU", "O", 3.5)]
    assert v[("BTTS", "Y", None)] + v[("BTTS", "N", None)] == pytest.approx(1, abs=2e-4)
    assert len(g["scores"]) == 6 and ":" in g["scores"][0]["score"]
    assert market_goals.derive({k: x for k, x in cons.items() if k[0] == "1X2"}) is None         # no goals line: no numbers
    assert market_goals.derive(None) is None


# ------------------------------------------------------------------------------------------------------- expected closing price
AVG = {"1": 2.00, "X": 3.50, "2": 4.00}


def test_expected_close_needs_enough_books_and_an_unchanged_file(monkeypatch, tmp_path):
    prices = {"market_average": AVG, "bet365": AVG, "bwin": AVG}
    r = closing_model.predict(prices)
    assert sum(r["probs"].values()) == pytest.approx(1) and sum(r["average"].values()) == pytest.approx(1)
    assert max(abs(r["probs"][s] - r["average"][s]) for s in "1X2") < 0.02          # a small correction, never a new opinion
    assert closing_model.predict({"market_average": AVG, "bet365": AVG}) is None
    assert closing_model.predict({"bet365": AVG, "bwin": AVG}) is None
    short = {"1": 1.80, "X": 3.7, "2": 4.8}
    moved = closing_model.predict({**prices, "betfair_exchange": short})
    assert moved["probs"]["1"] > closing_model.predict({**prices, "betfair_exchange": AVG})["probs"]["1"]
    m = json.loads(closing_model.FILE.read_text())
    m["model"]["coef"][0][0] += 0.1
    f = tmp_path / "closing_model.json"
    f.write_text(json.dumps(m))
    monkeypatch.setattr(closing_model, "FILE", f)
    closing_model.load.cache_clear()
    try:
        assert closing_model.predict(prices) is None
    finally:
        monkeypatch.undo()
        closing_model.load.cache_clear()


def test_predicted_close_strategy_is_a_separate_paper_strategy(db):
    books = {**THREE, "betfair_exchange": (1.85, 3.7, 4.6), "market_average": (2.0, 3.5, 4.0)}
    eid = _market_event(db, books)
    _admiral(db, eid, (2.14, 3.5, 4.0))
    ev = _ev(db)
    ec = consensus_strategy.expected_close(db, eid, NOW)
    assert ec and ec["probs"]["1"] > ec["average"]["1"]
    r = consensus_strategy.record(db, [ev], {}, NOW)
    assert r["predicted_close"]["new"] == 1
    b = db.one("SELECT * FROM paper_bets WHERE strategy=?", (paper.PREDICTED_CLOSE,))
    assert b["selection"] == "1" and json.loads(b["context_json"])["rule"]["version"] == "predicted-close-2"
    assert b["ev"] == pytest.approx(ec["probs"]["1"] * 2.14 - 1, abs=1e-3)
    assert consensus_strategy.record(db, [ev], {}, NOW)["new"] == 0 and paper.verify_chain(db)["ok"]
    assert paper.paper_stats(db)["n_total"] == 0                         # the model strategy has no bet
    assert paper.strategy_validated(db) is False


def test_settlement_reports_tips(db):
    eid = _market_event(db, THREE)
    a = sources.add_source(db, "Forum A", "forum")
    sources.add_tip(db, a, eid, iso(NOW), "1X2", "1", odds=2.0, now=NOW)
    _finish(db, eid, 0, 1)
    assert settle(db, pd.DataFrame(), None, log=lambda *x: None)["tips"] == 1
    assert sources.tips(db, eid)[0]["result"] == "lost"


# ------------------------------------------------------------------------------------------------------- API
def test_intel_endpoints(db):
    from fastapi.testclient import TestClient

    from app.api.main import app
    with TestClient(app) as c:
        eid = _market_event(db, THREE)
        assert c.get("/api/intel/catalogue").json()["sources"]
        r = c.post("/api/intel/sources", json={"name": "Forum A", "type": "forum"})
        assert r.status_code == 200 and c.post("/api/intel/sources", json={"name": "Forum A", "type": "forum"}).status_code == 422
        sid = r.json()["id"]
        tip = {"source_id": sid, "event_id": eid, "published_at": iso(NOW - timedelta(minutes=3)), "market": "1X2", "selection": "1", "odds": 2.0}
        assert c.post("/api/intel/tips", json=tip).status_code == 200
        assert c.post("/api/intel/tips", json={**tip, "secret": 1}).status_code == 422
        assert c.get("/api/intel/tips/template").text.startswith("source,published_at")
        assert c.get("/api/intel/sources").json()["sources"][0]["status"] == "UNVERIFIED"
        rep = {"event_id": eid, "side": "home", "player": "X Y", "availability": "out", "cause": "injury", "source_type": "community", "source": "Forum A"}
        assert c.post("/api/intel/players", json={**rep, "reliability": "confirmed"}).status_code == 422
        assert c.post("/api/intel/players", json=rep).status_code == 200
        p = c.get("/api/intel/players").json()
        assert p["with_reports"] == 1 and p["events"][0]["state"]["home"][0]["reliability"] == "rumour"
        e = c.get("/api/intel/events").json()["events"]
        assert e[0]["event_id"] == eid and c.get(f"/api/intel/events/{eid}").json()["is_recommendation"] is False
        assert c.get("/api/intel/events/999").status_code == 404
        q = c.get("/api/quant").json()
        assert q["closing_model"]["validation"] == "NOT MARKET-VALIDATED" and q["registry"] and "summary" in q["study"]
