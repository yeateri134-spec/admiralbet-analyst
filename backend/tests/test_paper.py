"""Paper betting ledger: frozen records, hash chain, settlement, CLV and honest statistics."""
import sqlite3
from types import SimpleNamespace

import pytest

from app.db import Database, utcnow
from app.learning import paper


def cand(event_id, sel="1", odds=2.2, p=0.5, qualified=True, market="1X2", start="2030-01-01T15:00:00+00:00",
         league="E0", rank=1.0):
    return SimpleNamespace(event_id=event_id, sport="football", league=league, event_label=f"A{event_id} - B{event_id}",
                           start_time=start, market=market, selection=sel, line=None,
                           odds=odds, model_version="test-v1", model_prob=p + 0.02, adjusted_prob=p,
                           fair_market_prob=p - 0.03, ev=p * odds - 1, confidence=80.0, data_quality=85.0,
                           qualified=qualified, rank_score=rank, conservative_prob=p - 0.01, devig_method="power",
                           fair_odds=1 / (p - 0.03))


@pytest.fixture
def db(tmp_path):
    d = Database(tmp_path / "t.sqlite3")
    for i in range(1, 80):
        d.insert("events", dict(id=i, sport="football", league="E0", home=f"A{i}", away=f"B{i}",
                                start_time="2030-01-01T15:00:00+00:00", status="scheduled", source="test",
                                created_at=utcnow()))
    return d


def test_records_once_and_only_qualified(db):
    s = {"risk.kelly_fraction": 0.25, "risk.max_stake_pct": 2.0}
    assert paper.record_qualified(db, [cand(1), cand(2, qualified=False)], s) == 1
    assert paper.record_qualified(db, [cand(1, odds=2.5)], s) == 0          # already recorded: frozen
    row = db.one("SELECT * FROM paper_bets")
    assert row["odds_taken"] == 2.2 and row["event_id"] == 1
    assert 0 < row["kelly_fraction"] <= 0.02


def test_chain_detects_tampering(db):
    s = {}
    paper.record_qualified(db, [cand(i) for i in range(1, 6)], s)
    assert paper.verify_chain(db)["ok"]
    # frozen fields are protected by a trigger
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE paper_bets SET odds_taken=3.0 WHERE id=2")
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("DELETE FROM paper_bets WHERE id=2")
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE paper_bets SET model_version='edited' WHERE id=3")
    # a change made by someone who drops the trigger (editing the file directly) is caught by the hash
    db.execute("DROP TRIGGER paper_bets_immutable_v2")
    db.execute("UPDATE paper_bets SET model_version='edited' WHERE id=3")
    v = paper.verify_chain(db)
    assert not v["ok"] and v["broken_at_id"] == 3


def test_settlement_clv_and_stats(db):
    s = {"risk.kelly_fraction": 0.25, "risk.max_stake_pct": 2.0}
    paper.record_qualified(db, [cand(i) for i in range(1, 41)], s)
    for i in range(1, 41):
        # closing AdmiralBet prices: the home price shortened to 2.0
        for sel, o in (("1", 2.0), ("X", 3.4), ("2", 3.9)):
            db.insert("odds_snapshots", dict(event_id=i, market="1X2", selection=sel, line=None, odds=o,
                                             captured_at="2030-01-01T14:50:00+00:00", source="test"))
        won = i % 2 == 0
        db.insert("predictions", dict(event_id=i, run_id=None, created_at=utcnow(), sport="football",
                                      event_label=f"A{i} - B{i}", start_time="2030-01-01T15:00:00+00:00",
                                      market="1X2", selection="1", odds=2.2, implied_prob=1 / 2.2, model_prob=0.5,
                                      adjusted_prob=0.5, ev=0.1, confidence=80, data_quality=85, risk_score=40,
                                      value_score=50, qualified=1, model_version="test-v1",
                                      result="won" if won else "lost", won=int(won)))
    assert paper.settle_paper(db) == 40
    st = paper.paper_stats(db)
    assert st["n_settled"] == 40
    assert abs(st["flat"]["profit_units"] - (20 * 1.2 - 20)) < 1e-9
    assert st["clv"]["mean"] > 0                      # took 2.2, fair close ~0.48 -> positive CLV
    assert "INSUFFICIENT SAMPLE" in st["verdict"]     # 40 bets is not evidence
    assert st["chain"]["ok"]


def test_stats_insufficient_below_30(db):
    paper.record_qualified(db, [cand(1)], {})
    st = paper.paper_stats(db)
    assert st["verdict"].startswith("Insufficient Data")
