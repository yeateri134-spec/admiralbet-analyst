"""Audit phase 7: final independent audit.

* L6: the former "Live Sports" page is an Event Board of imported events and every row says where the event came
  from and when it (and its latest odds) were imported.
* M10 is covered in test_backtesting.py (tennis benchmark never reported as CLV).

All events here are SIMULATED test rows (marked as such); they prove the mechanics only.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app.data_collection.store import store_offers
from app.db import Database, set_db
from app.domain import EventOffer, OfferedOdd

EMPTY = {"football": pd.DataFrame(), "tennis": pd.DataFrame(), "basketball": pd.DataFrame()}


@pytest.fixture
def db(tmp_path, monkeypatch):
    from app.config import CONFIG
    from app.pipeline import context
    monkeypatch.setattr(type(CONFIG), "data_dir", property(lambda self: tmp_path), raising=False)
    monkeypatch.setattr(context, "load_datasets", lambda force=False: EMPTY)
    d = Database(tmp_path / "p7.sqlite3")
    set_db(d)
    yield d


@pytest.fixture
def client(db):
    from app.api.main import app
    with TestClient(app) as c:
        yield c


def _offer(eid: str, start: datetime, odds: float = 2.1) -> EventOffer:
    # SIMULATED event (test only)
    return EventOffer(source="admiralbet_manual", source_event_id=eid, sport="football", league="SIM League",
                      start_time=start, home=f"Sim Home {eid}", away=f"Sim Away {eid}",
                      odds=[OfferedOdd("1X2", "1", None, odds)])


def test_l6_event_board_shows_source_and_import_time(client, db):
    now = datetime.now(timezone.utc)
    store_offers(db, [_offer("up", now + timedelta(hours=5))], captured_at="2026-01-01T10:00:00+00:00")
    store_offers(db, [_offer("up", now + timedelta(hours=5))], captured_at="2026-01-01T12:00:00+00:00")  # unchanged
    store_offers(db, [_offer("run", now - timedelta(hours=1))], captured_at="2026-01-01T09:00:00+00:00")
    db.upsert_event("football", "SIM League", (now + timedelta(hours=2)).isoformat(), "Sim A", "Sim B",
                    "admiralbet_manual", "noodds")
    r = client.get("/api/event-board?hours=24").json()
    assert r["live_scores"] is False and "Imported events only" in r["note"] and r["generated_at"]
    up = {e["home"]: e for e in r["upcoming"]}
    e = up["Sim Home up"]
    assert e["source"] == "admiralbet_manual" and e["imported_at"]
    # an unchanged re-import still counts as the latest odds import
    assert e["last_odds_at"] == "2026-01-01T12:00:00+00:00" and e["last_odds_source"] == "admiralbet_manual"
    assert up["Sim A"]["last_odds_at"] is None
    assert [x["home"] for x in r["in_progress"]] == ["Sim Home run"]
    assert r["in_progress"][0]["source"] == "admiralbet_manual"
    # the pre-0.3.0 path still answers with the same board
    assert client.get("/api/live?hours=24").json()["upcoming"] == r["upcoming"]
