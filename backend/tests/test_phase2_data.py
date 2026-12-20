"""Quant audit phase 2: data infrastructure. All inputs are SIMULATED (made-up teams and prices); a passing test shows
that a rule is enforced, not that any real data source works."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app.data_collection.admiralbet import importer
from app.data_collection.coverage import closing_coverage, source_comparison
from app.db import Database
from app.pipeline.daily import upsert_prediction
from app.providers.provenance import record

BG = ZoneInfo("Europe/Belgrade")
NOW = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
HEADER = "sport,league,start_time,home,away,market,selection,line,odds,seen_at"


def local(dt: datetime) -> str:
    return dt.astimezone(BG).strftime("%Y-%m-%d %H:%M")


START = NOW + timedelta(days=1)


def rows(*lines: str) -> str:
    return "\n".join([HEADER, *lines]) + "\n"


def r(sel, odds, *, home="Arsenal", away="Chelsea", start=START, market="", line="", seen="", sport="football"):
    return f"{sport},Premier League,{local(start)},{home},{away},{market},{sel},{line},{odds},{seen}"


GOOD_1X2 = (r("1", 2.10), r("X", 3.40), r("2", 3.60))


@pytest.fixture
def db(tmp_path):
    return Database(tmp_path / "p2.sqlite3")


def count(db, table):
    return db.one(f"SELECT COUNT(*) n FROM {table}")["n"]


# ----------------------------------------------------------------------------- preview / commit
def test_preview_writes_nothing(db):
    plan = importer.preview(db, rows(*GOOD_1X2), now=NOW)
    assert plan["committed"] is False and plan["odds_accepted"] == 3 and not plan["errors"]
    assert plan["events"][0]["action"] == "create new event"
    assert count(db, "events") == 0 and count(db, "odds_snapshots") == 0 and count(db, "import_log") == 0


def test_commit_stores_with_provenance(db):
    plan = importer.commit(db, rows(*GOOD_1X2), now=NOW)
    assert plan["committed"] and plan["stored"]["new_odds_snapshots"] == 3 and plan["stored"]["new_events"] == 1
    log = db.one("SELECT * FROM import_log")
    assert log["status"] == "committed" and log["odds_accepted"] == 3 and len(log["content_hash"]) == 64
    snaps = db.query("SELECT * FROM odds_snapshots")
    assert all(s["import_id"] == log["id"] and s["captured_at"] == NOW.isoformat() and s["collected_at"] for s in snaps)


def test_sure_profit_market_is_rejected_other_markets_kept(db):
    text = rows(r("1", 3.10), r("X", 3.60), r("2", 3.90),         # 1/3.1+1/3.6+1/3.9 = 0.856 < 1
                r("3+", 1.85), r("0-2", 1.95))
    plan = importer.commit(db, text, now=NOW)
    assert any("sure profit" in e["message"] and e["market"] == "1X2" for e in plan["errors"])
    stored = {(s["market"], s["selection"]) for s in db.query("SELECT market, selection FROM odds_snapshots")}
    assert stored == {("OU", "O"), ("OU", "U")}
    assert plan["odds_rejected"] == 3


def test_high_margin_is_a_warning_not_an_error(db):
    plan = importer.preview(db, rows(r("1", 1.60), r("X", 2.60), r("2", 3.00)), now=NOW)   # sum 1.343
    assert not plan["errors"] and any("margin unusually high" in w["message"] for w in plan["warnings"])
    assert plan["odds_accepted"] == 3


def test_double_chance_longer_than_its_outcome_is_impossible(db):
    plan = importer.preview(db, rows(*GOOD_1X2, r("1X", 2.20), r("X2", 1.70), r("12", 1.30)), now=NOW)
    assert any("double chance 1X" in e["message"] for e in plan["errors"])
    assert {s["market"] for s in plan["events"][0]["snapshots"]} == {"1X2"}


def test_over_under_lines_must_be_ordered(db):
    text = rows(r("O", 2.40, market="OU", line="1.5"), r("U", 1.55, market="OU", line="1.5"),
                r("O", 1.90, market="OU", line="2.5"), r("U", 1.90, market="OU", line="2.5"))
    plan = importer.preview(db, text, now=NOW)
    assert any("over 1.5" in e["message"] and "longer than over 2.5" in e["message"] for e in plan["errors"])
    assert plan["odds_accepted"] == 0


def test_conflicting_and_duplicate_rows(db):
    plan = importer.preview(db, rows(*GOOD_1X2, r("1", 2.15)), now=NOW)
    assert any("conflicting prices" in e["message"] for e in plan["errors"]) and plan["odds_accepted"] == 0
    plan = importer.preview(db, rows(*GOOD_1X2, r("1", 2.10)), now=NOW)
    assert not plan["errors"] and any("duplicate rows" in w["message"] for w in plan["warnings"])
    assert plan["odds_accepted"] == 3 and plan["odds_rejected"] == 0


def test_started_events_and_bad_seen_times(db):
    past = NOW - timedelta(minutes=5)
    plan = importer.preview(db, rows(r("1", 2.1, start=past), r("X", 3.4, start=past), r("2", 3.6, start=past)),
                            now=NOW)
    assert plan["odds_accepted"] == 0 and any("already started" in e["message"] for e in plan["errors"])
    soon = NOW + timedelta(minutes=1)
    bad = rows(r("1", 2.1, seen=local(NOW + timedelta(hours=1))),                       # future
               r("X", 3.4, seen=local(NOW - timedelta(hours=30))),                      # too old
               r("1", 2.1, start=soon, home="Leeds", away="Hull", seen=local(soon)))    # at the start
    msgs = [e["message"] for e in importer.preview(db, bad, now=NOW)["errors"]]
    assert any("future" in m for m in msgs) and any("h old" in m for m in msgs) and any("at or after" in m for m in msgs)


def test_unreadable_input_is_refused(db):
    with pytest.raises(importer.ImportError_):
        importer.preview(db, "a,b\n1,2\n", now=NOW)
    with pytest.raises(importer.ImportError_):
        importer.preview(db, "{not json", "json", now=NOW)


# ----------------------------------------------------------------------------- event identity
def test_same_match_with_different_spelling_is_not_duplicated(db):
    importer.commit(db, rows(*GOOD_1X2), now=NOW)
    later = START + timedelta(minutes=30)
    plan = importer.commit(db, rows(r("1", 2.05, home="ARSENAL FC", away="Chelsea F.C.", start=later)),
                           now=NOW + timedelta(hours=1))
    assert count(db, "events") == 1
    assert any("start time of event" in w["message"] for w in plan["warnings"])
    assert db.one("SELECT start_time FROM events")["start_time"] == later.isoformat()
    assert count(db, "odds_snapshots") == 4


def test_similar_names_and_swapped_teams_only_warn(db):
    importer.commit(db, rows(*GOOD_1X2), now=NOW)
    plan = importer.commit(db, rows(r("1", 2.1, home="Arsenall", away="Chelsea")), now=NOW)
    assert any("probable duplicate" in w["message"] for w in plan["warnings"])
    plan = importer.commit(db, rows(r("1", 3.6, home="Chelsea", away="Arsenal")), now=NOW)
    assert any("swapped" in w["message"] for w in plan["warnings"])
    assert count(db, "events") == 3                        # never merged automatically


def test_reimport_of_identical_text_only_marks_prices_seen(db):
    text = rows(*GOOD_1X2)
    importer.commit(db, text, now=NOW)
    plan = importer.commit(db, text, now=NOW + timedelta(hours=2))
    assert any("identical text" in w["message"] for w in plan["warnings"])
    assert plan["stored"]["new_odds_snapshots"] == 0 and plan["stored"]["unchanged_prices_seen"] == 3
    # seen_at defaults to the import time: the price is now known to be on offer 2 h later
    assert db.one("SELECT MAX(last_seen_at) m FROM odds_snapshots")["m"] == (NOW + timedelta(hours=2)).isoformat()


def test_seen_at_history_and_backfill(db):
    t0, t1 = NOW - timedelta(hours=2), NOW - timedelta(hours=1)
    importer.commit(db, rows(r("1", 2.20, seen=local(t1))), now=NOW)
    importer.commit(db, rows(r("1", 2.30, seen=local(t0))), now=NOW)     # an older observation, imported later
    hist = db.query("SELECT odds, captured_at FROM odds_snapshots ORDER BY captured_at")
    assert [h["odds"] for h in hist] == [2.30, 2.20]


# ----------------------------------------------------------------------------- immutability
def test_import_log_and_prices_are_immutable(db):
    importer.commit(db, rows(*GOOD_1X2), now=NOW)
    for sql in ("UPDATE import_log SET rows=0", "DELETE FROM import_log", "UPDATE odds_snapshots SET odds=9.9",
                "UPDATE odds_snapshots SET captured_at='2020-01-01'", "DELETE FROM odds_snapshots",
                "UPDATE odds_snapshots SET last_seen_at='2020-01-01T00:00:00+00:00'"):
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(sql)
    db.execute("UPDATE odds_snapshots SET last_seen_at=?", ((NOW + timedelta(hours=1)).isoformat(),))   # forward ok


# ----------------------------------------------------------------------------- prediction history (H8)
def cand(event_id, odds=2.1, model_prob=0.5, qualified=False):
    return SimpleNamespace(event_id=event_id, market="1X2", selection="1", line=None, sport="football",
                           league="Premier League", event_label="Arsenal - Chelsea", start_time=START.isoformat(),
                           odds=odds, implied_prob=1 / odds, fair_market_prob=0.45, model_prob=model_prob,
                           adjusted_prob=0.45, ev=0.45 * odds - 1, confidence=80.0, data_quality=90.0, risk_score=50.0,
                           value_score=0.0, qualified=qualified, reasons=[], notes=[], rationale="", details={},
                           model_version="m1")


def test_prediction_history_keeps_the_original(db):
    importer.commit(db, rows(*GOOD_1X2), now=NOW)
    eid = db.one("SELECT id FROM events")["id"]
    upsert_prediction(db, None, cand(eid, odds=2.10, qualified=True))
    upsert_prediction(db, None, cand(eid, odds=2.10, qualified=True))           # unchanged -> no new history row
    upsert_prediction(db, None, cand(eid, odds=1.95, qualified=False))
    h = db.query("SELECT odds, qualified FROM prediction_history ORDER BY id")
    assert [(x["odds"], x["qualified"]) for x in h] == [(2.10, 1), (1.95, 0)]
    p = db.one("SELECT * FROM predictions")
    assert p["odds"] == 1.95 and p["first_qualified_odds"] == 2.10            # latest state + first qualification
    for sql in ("UPDATE predictions SET first_qualified_odds=3.0", "UPDATE predictions SET created_at='x'",
                "DELETE FROM predictions", "UPDATE prediction_history SET odds=9", "DELETE FROM prediction_history"):
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(sql)
    db.execute("UPDATE predictions SET result='won', won=1, settled_at='t'")
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE predictions SET odds=5.0")                            # settled -> frozen


def test_migration_v6_backfills_history_for_existing_predictions(tmp_path):
    from app.core import migrations
    path = tmp_path / "old.sqlite3"
    db = Database(path)
    eid = db.insert("events", dict(sport="football", league="L", start_time=START.isoformat(), home="A", away="B",
                                   source="s", source_event_id="1", created_at=NOW.isoformat()))
    # simulate a version-5 database that already holds a prediction
    db.execute("DROP TRIGGER predictions_no_delete")
    db.execute("DELETE FROM prediction_history")
    db.execute("DELETE FROM schema_version WHERE version=6")
    for t in ("prediction_history_no_delete", "prediction_history_immutable"):
        db.execute(f"DROP TRIGGER {t}")
    db.execute("DROP TABLE prediction_history")
    db.insert("predictions", dict(event_id=eid, created_at=NOW.isoformat(), sport="football", event_label="A - B",
                                  start_time=START.isoformat(), market="1X2", selection="1", odds=2.0, implied_prob=0.5,
                                  model_prob=0.5, adjusted_prob=0.5, ev=0.0, confidence=80, data_quality=90,
                                  risk_score=50, value_score=0, qualified=0, model_version="m0"))
    db.close()
    db2 = Database(path)                                     # re-opening applies migration 6 again
    assert migrations.current_version(db2._conn) == migrations.LATEST
    assert db2.one("SELECT COUNT(*) n FROM prediction_history")["n"] == 1


# ----------------------------------------------------------------------------- closing coverage
def test_closing_coverage_statuses(db):
    soon = NOW + timedelta(minutes=60)
    importer.commit(db, rows(*GOOD_1X2, r("1", 2.0, home="Leeds", away="Hull", start=soon),
                             r("1", 2.5, home="Derby", away="Stoke", start=soon)), now=NOW - timedelta(hours=3))
    ids = {e["home"]: e["id"] for e in db.query("SELECT id, home FROM events")}
    for home in ("Arsenal", "Leeds", "Derby"):
        upsert_prediction(db, None, cand(ids[home], qualified=True))
    # Derby: price seen again inside the 90-minute closing window
    importer.commit(db, rows(r("1", 2.5, home="Derby", away="Stoke", start=soon)), now=NOW - timedelta(minutes=10))
    cov = closing_coverage(db, 90, 48, now=NOW)
    st = {i["label"]: i["status"] for i in cov["items"]}
    assert st == {"Arsenal - Chelsea": "upcoming", "Leeds - Hull": "needed_now", "Derby - Stoke": "captured"}
    assert cov["needed_now"] == 1


# ----------------------------------------------------------------------------- source conflicts
def test_source_comparison_flags_disagreement(db):
    importer.commit(db, rows(*GOOD_1X2), now=NOW)
    eid = db.one("SELECT id FROM events")["id"]
    out = source_comparison(db, eid)
    assert {x["status"] for x in out["rows"]} == {"no reference"} and out["reference"] is None
    record(db, "reference_odds", "the_odds_api", {"consensus": [["1X2", "1", None, 0.60, 6, 0.01],
                                                               ["1X2", "X", None, 0.27, 6, 0.01]]}, event_id=eid)
    out = source_comparison(db, eid)
    st = {x["selection"]: x["status"] for x in out["rows"]}
    assert st == {"1": "conflict", "X": "agree", "2": "no reference"} and out["conflicts"] == 1


# ----------------------------------------------------------------------------- API
def test_api_preview_commit_log(tmp_path, monkeypatch):
    import app.db as dbmod
    monkeypatch.setattr(dbmod, "_db", Database(tmp_path / "api.sqlite3"))
    from app.api.main import app
    client = TestClient(app)
    start = datetime.now(timezone.utc) + timedelta(days=1)
    text = rows(*(r(s, o, start=start) for s, o in (("1", 2.1), ("X", 3.4), ("2", 3.6))))
    p = client.post("/api/import/odds/preview", json={"text": text}).json()
    assert p["committed"] is False and p["parsed_odds"] == 3
    assert client.get("/api/import/log").json() == []
    c = client.post("/api/import/odds", json={"text": text}).json()
    assert c["committed"] and c["stored"]["new_odds_snapshots"] == 3
    log = client.get("/api/import/log").json()
    assert len(log) == 1 and log[0]["odds_accepted"] == 3
    assert client.post("/api/import/odds", json={"text": "x,y\n1,2"}).status_code == 400
    eid = client.get("/api/matches").json()[0]["id"]
    assert client.get(f"/api/matches/{eid}/sources").json()["rows"]
    assert client.get("/api/odds/closing-coverage").json()["items"] == []
