"""One football round through the whole app, in the ten steps of the directive.

SIMULATED: the answers of football-data.co.uk (history, fixtures, results), the AdmiralBet prices, the reports and the clock.
REAL: everything else. The files are downloaded, parsed and stored by the production code, the model is trained on them, and
the steps run as the same jobs the app starts itself. This proves the flow and its data trail. It proves nothing about real
prices, real matches or profit."""
import os
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pandas as pd
import pytest
import requests
from fastapi.testclient import TestClient

from app.db import Database, set_db
from app.pipeline.trail import STEPS, match_trail
from test_backtesting import simulate_with_odds

START = (datetime.now(timezone.utc) + timedelta(hours=20)).replace(minute=0, second=0, microsecond=0)
OFFSET = {"d": timedelta(0)}
BOOKS = ("B365", "BW", "PP", "BFD", "BV", "SKB")
MATCHES = (("T0", "T1"), ("T2", "T3"))


class Clock(datetime):
    """The real clock plus the time the test has let pass."""
    @classmethod
    def now(cls, tz=None):
        return datetime.now(tz) + OFFSET["d"]


def _go_to(t: datetime) -> None:
    OFFSET["d"] = t - datetime.now(timezone.utc)


# --------------------------------------------------------------------------------------------- the simulated website
class Site:
    def __init__(self, history: pd.DataFrame, current: str):
        self.asked: list[str] = []
        self.prices = {MATCHES[0]: (2.00, 3.60, 3.90), MATCHES[1]: (2.60, 3.30, 2.80)}
        self.results: dict = {}
        self.files = {s: g for s, g in history.groupby("season")}
        self.files.setdefault(current, history.iloc[:0])

    def fixtures(self) -> str:
        uk = START.astimezone(ZoneInfo("Europe/London"))
        head = "Div,Date,Time,HomeTeam,AwayTeam," + ",".join(f"{b}{x}" for b in (*BOOKS, "Avg") for x in "HDA") + ",Avg>2.5,Avg<2.5"
        rows = [f"E0,{uk:%d/%m/%Y},{uk:%H:%M},{h},{a}," + ",".join(str(o) for _ in (*BOOKS, "Avg") for o in p) + ",1.85,1.98"
                for (h, a), p in self.prices.items()]
        return "\n".join([head, *rows])

    def season(self, s: str) -> str:
        cols = {"home": "HomeTeam", "away": "AwayTeam", "hg": "FTHG", "ag": "FTAG", "hs": "HS", "as": "AS", "hst": "HST", "ast": "AST",
                "bk_1": "B365H", "bk_x": "B365D", "bk_2": "B365A", "pinc_1": "PSCH", "pinc_x": "PSCD", "pinc_2": "PSCA",
                "bk_o25": "B365>2.5", "bk_u25": "B365<2.5", "pinc_o25": "PC>2.5", "pinc_u25": "PC<2.5"}
        g = self.files[s]
        d = g[list(cols)].rename(columns=cols)
        d.insert(0, "Date", g["date"].dt.strftime("%d/%m/%Y"))
        d.insert(0, "Div", "E0")
        if self.results and s == max(self.files):
            uk = START.astimezone(ZoneInfo("Europe/London"))
            d = pd.concat([d, pd.DataFrame([{"Div": "E0", "Date": f"{uk:%d/%m/%Y}", "HomeTeam": h, "AwayTeam": a, "FTHG": x, "FTAG": y}
                                            for (h, a), (x, y) in self.results.items()])])
        return d.to_csv(index=False)

    def get(self, url, **kw):
        self.asked.append(url)
        r = requests.Response()
        r.status_code, r.headers["Last-Modified"] = 200, Clock.now(timezone.utc).strftime("%a, %d %b %Y %H:%M:%S GMT")
        assert url.startswith("https://www.football-data.co.uk/"), f"unexpected request to {url}"      # nothing else may be called
        name = url.rsplit("/", 1)[1]
        if name == "robots.txt":
            r._content = b"User-agent: *\nDisallow:\n"
        elif name == "fixtures.csv":
            r._content = self.fixtures().encode()
        elif name == "E0.csv" and url.split("/")[-2] in self.files:
            r._content = self.season(url.split("/")[-2]).encode()
        else:
            r.status_code, r._content = 404, b""
        return r


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    from app.config import CONFIG
    from app.data_collection import http
    from app.data_collection.sports_data.football_data_uk import current_season_start, season_code
    from app.learning import registry
    from app.pipeline import context
    from app.api import main                                            # loads every module before the clock is replaced
    tmp, mp = tmp_path_factory.mktemp("flow"), pytest.MonkeyPatch()
    y = current_season_start()
    codes = [season_code(y - k) for k in (4, 3, 2, 1)]
    hist = simulate_with_odds(seed=4, seasons=codes, n_teams=24)            # 1,000 evaluated matches are needed before a model may become active
    this = hist[hist["season"] == codes[-1]].copy()                     # the current season so far: up to a few days ago
    this["season"], this["date"] = season_code(y), this["date"] + pd.Timedelta(days=364)
    this = this[this["date"] < pd.Timestamp(datetime.now().date()) - pd.Timedelta(days=3)]
    site = Site(pd.concat([hist, this], ignore_index=True), season_code(y))
    mp.setattr(type(CONFIG), "data_dir", property(lambda self: tmp), raising=False)
    mp.setattr(http.requests, "Session", lambda: type("S", (), {"headers": {}, "get": site.get})())
    mp.setattr(http.PoliteHttp, "_wait", lambda self, host: None)
    mp.setattr(registry, "model_dir", lambda sport: (tmp / sport).mkdir(exist_ok=True) or tmp / sport)
    for name, m in list(sys.modules.items()):
        if name.startswith("app.") and getattr(m, "datetime", None) is datetime:
            mp.setattr(m, "datetime", Clock)
    context.invalidate()
    OFFSET["d"] = timedelta(0)
    db = Database(tmp / "flow.sqlite3")
    set_db(db)
    db.set_settings({"sources.football_leagues": ["E0"], "sources.football_seasons_back": 4, "automation.paused": True})
    with TestClient(main.app) as client:
        yield db, site, client, tmp
    context.invalidate()
    mp.undo()


def _job(key: str) -> dict:
    """Start one task exactly like the button on the Automation page and wait for its stored record."""
    from app.pipeline import automation
    from app.pipeline.jobs import RUNNER
    r = automation.CURRENT.run_now(key)
    assert r["started"], r
    j = RUNNER.wait(r["job"]["id"], 60)
    assert j["status"] == "done", j
    return j["result"]


def _import(client, prices, seen: datetime) -> dict:
    local = ZoneInfo("Europe/Belgrade")
    h, a = MATCHES[0]
    rows = ["sport,league,start_time,home,away,market,selection,line,odds,surface,best_of,seen_at"]
    rows += [f"football,Premier League,{START.astimezone(local):%Y-%m-%d %H:%M},{h},{a},,{s},,{o},,,{seen.astimezone(local):%Y-%m-%d %H:%M}"
             for s, o in prices]
    r = client.post("/api/import/odds", json={"text": "\n".join(rows), "format": "csv"})
    assert r.status_code == 200, r.text
    return r.json()


def test_ten_steps_with_a_data_trail(world):
    db, site, client, tmp = world

    def trail(eid):
        t = client.get(f"/api/matches/{eid}/trail").json()["steps"]
        assert [s["key"] for s in t] == [k for k, _ in STEPS]
        for s in t:                                                      # a finished step names its source, time and rows
            assert s["state"] in ("DONE", "PARTLY", "MISSING", "NOTHING", "WAITING") and s["text"]
            if s["state"] == "DONE":
                assert s["proof"] and s["at"] and s["source"], s
        return {s["key"]: s for s in t}

    # 0. the model learns from downloaded history (trained once, the same call as "Train football")
    from app.backtesting.football import run_football_backtest
    from app.learning.registry import register, save_artifact
    from app.pipeline import context
    assert _job("data_refresh")["downloaded"] == 5
    df = context.load_datasets()["football"]
    res = run_football_backtest(df, sorted(df["season"].unique())[1:], kinds=("lr",), log=lambda *a: None)
    save_artifact("football", res.artifact.version, res.artifact)
    reg = register(db, "football", res.artifact.version, {"log_loss": res.artifact.metrics["1x2_log_loss"], "n_eval": res.artifact.metrics["n_eval"]},
                   evidence=res.artifact.evidence)
    assert db.one("SELECT status FROM model_versions WHERE version=?", (res.artifact.version,))["status"] == "active", reg

    # 1. and 2. matches and prices of other bookmakers
    out = _job("fixtures")
    assert out["new_events"] == 2
    a, b = (db.one("SELECT id FROM events WHERE home=?", (h,))["id"] for h, _ in MATCHES)
    t = trail(a)
    assert t["match"]["state"] == "DONE" and t["match"]["source"] == "football_data_uk"
    assert t["reference_odds"]["state"] == "PARTLY" and "3 or more" in t["reference_odds"]["text"]     # goals: only the average
    assert [t[k]["state"] for k in ("admiralbet_odds", "information")] == ["MISSING", "MISSING"]
    assert {t[k]["state"] for k in ("prediction", "market", "ticket", "paper", "settlement", "report")} == {"WAITING"}

    # 3. AdmiralBet prices, typed in by hand for one of the two matches: the home win pays 5% above the others' fair price
    from app.data_collection import archive
    fair = archive.consensus(db, a)["consensus"][("1X2", "1", None)]["prob"]
    took = round(1.05 / fair, 2)
    offer = (("1", took), ("X", 3.45), ("2", 3.70), ("3+", 1.80), ("0-2", 1.92))
    assert _import(client, offer, Clock.now(timezone.utc))["odds_accepted"] == 5
    assert trail(a)["admiralbet_odds"]["state"] == "DONE" and trail(b)["admiralbet_odds"]["state"] == "MISSING"
    assert db.one("SELECT COUNT(*) n FROM events")["n"] == 2                 # recognised as the match from step 1

    # 4. information: a news report and a public tip
    p = {"event_id": a, "side": "away", "player": "Simulated Player", "availability": "out", "cause": "injury", "source_type": "news",
         "source": "Simulated newspaper"}
    r = client.post("/api/intel/players", json=p)
    assert r.status_code == 200, r.text
    src = client.post("/api/intel/sources", json={"name": "Simulated forum", "type": "forum"}).json()["id"]
    r = client.post("/api/intel/tips", json={"source_id": src, "event_id": a, "market": "1X2", "selection": "1", "odds": 2.05,
                                              "published_at": (Clock.now(timezone.utc) - timedelta(minutes=5)).isoformat()})
    assert r.status_code == 200, r.text
    t = trail(a)["information"]
    assert t["state"] == "DONE" and "0 confirmed, 1 probable" in t["text"] and "Tips: 1" in t["text"]     # news never confirms

    # 5. to 8. forecast, comparison with the market, ticket, paper bet
    out = _job("analysis")
    assert out["qualified_bets"] == 0 and out["message"] == "NO QUALIFIED BETS TODAY."
    t = trail(a)
    assert t["prediction"]["state"] == "DONE" and t["prediction"]["source"] == res.artifact.version
    assert t["market"]["state"] == "NOTHING" and "5 selections checked, 0 qualified" in t["market"]["text"]
    assert t["ticket"]["state"] == "NOTHING" and t["ticket"]["text"].startswith("NO QUALIFIED TICKET")
    assert t["paper"]["state"] == "DONE" and "consensus_price" in t["paper"]["text"]
    u = trail(b)
    assert [u[k]["state"] for k in ("prediction", "market", "ticket", "paper")] == ["DONE", "MISSING", "MISSING", "WAITING"]
    assert not db.query("SELECT id FROM tickets WHERE status='proposed'") and not db.query("SELECT id FROM user_bets")
    bets = db.query("SELECT * FROM paper_bets WHERE event_id=?", (a,))
    assert bets and all(x["selection"] == "1" and x["odds_taken"] == took and x["status"] == "open" for x in bets)

    # the price just before the start: AdmiralBet has moved towards the others
    _go_to(START - timedelta(minutes=30))
    _import(client, (("1", 1.92), ("X", 3.55), ("2", 3.90), ("3+", 1.80), ("0-2", 1.92)), Clock.now(timezone.utc))

    # 9. result and settlement
    _go_to(START + timedelta(hours=26))
    assert trail(a)["settlement"]["state"] == "MISSING"                      # played, but no result yet: said openly
    site.results = {MATCHES[0]: (2, 0), MATCHES[1]: (1, 1)}
    for f in (tmp / "raw" / "football").glob("*.csv"):
        os.utime(f, (f.stat().st_mtime - 26 * 3600,) * 2)                    # the files have aged with the clock
    out = _job("settlement")
    assert out["events"] == 2 and out["paper_bets"] == len(bets) and out["predictions"] == 5 and out["tips"] == 1 and out["paper_ledger_ok"]
    t = trail(a)["settlement"]
    assert t["state"] == "DONE" and t["text"].startswith("Result 2:0.")
    for x in db.query("SELECT * FROM paper_bets WHERE event_id=?", (a,)):
        assert x["status"] == "won" and abs(x["pnl_flat"] - (took - 1)) < 1e-9
        assert x["closing_odds"] == 1.92 and x["clv"] > 0                    # measured against the price seen 30 minutes before
        assert x["odds_taken"] == took                                       # the original record did not change

    # 10. performance report
    _job("daily_report")
    t = trail(a)["report"]
    assert t["state"] == "DONE" and "Daily report" in t["text"] and t["proof"].startswith("daily_reports #")
    pc = client.get("/api/performance/center").json()
    st = pc["paper_consensus"]["stats"]
    assert st["n_settled"] == 1 and st["validation"]["status"] == "NOT VALIDATED" and "Not money" in pc["paper_consensus"]["label"]
    assert pc["paper"]["stats"]["n_settled"] == 0 and pc["real"]["stats"]["n_settled"] == 0      # the records are never mixed
    ov = client.get("/api/overview").json()["football"]["edge"]
    assert ov["proven"] is False                                             # one won bet proves nothing, and the app says so

    # the whole way is in the job list, and only the public file source was asked
    kinds = {j["kind"]: j["status"] for j in db.query("SELECT kind, status FROM jobs")}
    assert kinds == {k: "done" for k in ("data_refresh", "fixtures", "analysis", "settlement", "daily_report")}
    assert {r["provider"] for r in db.query("SELECT provider FROM provider_requests")} <= {"football_data_uk"}
    assert site.asked


def test_backup_and_restore_keep_the_whole_trail(world):
    from app.core import backup
    from app.learning.paper import verify_chain
    db, _, client, _ = world
    a = db.one("SELECT id FROM events WHERE home=?", (MATCHES[0][0],))["id"]
    before, chain = client.get(f"/api/matches/{a}/trail").json(), verify_chain(db)
    assert [s["key"] for s in before["steps"] if s["state"] == "MISSING"] == [] and chain["ok"] and chain["n"] >= 1
    b = backup.create_backup(db._conn)
    for table in ("intel_tip_results", "odds_snapshots", "paper_settlements", "daily_reports"):      # the evidence cannot be removed
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(f"DELETE FROM {table}")
    db.execute("UPDATE events SET status='scheduled' WHERE id=?", (a,))
    db.execute("DELETE FROM event_links WHERE event_id=?", (a,))
    assert client.get(f"/api/matches/{a}/trail").json() != before
    backup.restore_backup(db._conn, b["name"])
    assert client.get(f"/api/matches/{a}/trail").json() == before and verify_chain(db) == chain


def test_trail_never_claims_a_step_without_rows(world):
    db, *_ = world
    eid = db.upsert_event("football", "League", (Clock.now(timezone.utc) + timedelta(hours=5)).isoformat(), "New", "Team", "t", "trail1")
    s = {x["key"]: x for x in match_trail(db, eid, Clock.now(timezone.utc))["steps"]}
    assert [k for k, v in s.items() if v["state"] == "DONE"] == ["match"]
    with pytest.raises(KeyError):
        match_trail(db, 10 ** 9)
