"""What must NOT happen (0.5.2, phase 9). Each test tries to break one rule: a match stored twice adds a bet, the confirmation
period changes a choice, an older backup gives a second try, a missing bet goes unnoticed.

All matches, prices and results here are SIMULATED by the test."""
from __future__ import annotations

import json
from datetime import date, timedelta

import numpy as np
import pytest

from app.core import backup
from app.data_collection import odds_quality as Q
from app.learning import paper
from app.learning.reports import performance
from app.research.holdout import evaluate as ev, protocol
from app.research.quant import ratings, study
from app.ticket_builder import builder
import test_odds_quality
from test_odds_quality import NOW, START, S, _paper_row, add_event, home_leg, snap
from test_residual_research import _sim

db = test_odds_quality.db                     # the same database fixture


def _pick(db, eid, won=1):
    return db.insert("predictions", dict(
        created_at=NOW.isoformat(), event_id=eid, event_label="x", sport="football", league="x", start_time=START.isoformat(), market="1X2",
        selection="1", line=None, odds=2.1, implied_prob=.476, fair_market_prob=.47, model_prob=.55, adjusted_prob=.53, ev=.1, confidence=80.,
        data_quality=80., risk_score=30., value_score=55., reasons_json="[]", qualified=1, model_version="sim", won=won, result="won" if won else "lost",
        details_json=json.dumps({"price": {"status": "MANUAL"}})))


# ------------------------------------------------------------------------------------------- one match, stored twice
def _twice(db):
    """The same match from two sources. The second row is the one analysed, because it has the newer price."""
    a = add_event(db, "Wolverhampton Wanderers", "Nottingham Forest", key="a")
    b = add_event(db, "Wolverhampton Wanderers", "Nottingham Forest", source="football_data_uk", key="b", start=START + timedelta(hours=1))
    snap(db, a, hours_ago=3)
    snap(db, b, hours_ago=0.2)
    return a, b


def test_a_match_stored_twice_gives_one_paper_bet_and_one_ticket_leg(db):
    a, b = _twice(db)
    legs = [home_leg(db, a), home_leg(db, b)]
    assert all(c.qualified for c in legs)                                    # both rows would pass on their own
    assert paper.record_qualified(db, legs, S, now=NOW) == 1
    assert paper.record_qualified(db, legs[::-1], S, now=NOW) == 0           # nor in another order later
    assert db.one("SELECT COUNT(*) n FROM paper_bets")["n"] == 1
    tickets = [t for ts in builder.build_tickets(legs, S, correlation=test_odds_quality.study())["tickets"].values() for t in ts]
    assert not any({a, b} <= {leg["event_id"] for leg in t.legs} for t in tickets)


def test_a_match_stored_twice_counts_once_in_the_tracked_record(db):
    a, b = _twice(db)
    _pick(db, a)                                                             # analysed first
    assert performance(db)["settled_qualified"] == 1
    assert {d["event_id"]: d["duplicate_of"] for d in Q.mark_duplicates(db, NOW)} == {a: b}
    assert performance(db)["settled_qualified"] == 1                         # the other row has no selection: this one still counts
    _pick(db, b)
    p = performance(db)
    assert (p["total_predictions"], p["qualified_predictions"], p["settled_qualified"], len(p["recent_results"])) == (1, 1, 1, 1)
    c = add_event(db, "Leeds", "Burnley", key="c")                           # another match is not affected
    _pick(db, c, won=0)
    assert performance(db)["settled_qualified"] == 2 and db.one("SELECT COUNT(*) n FROM predictions")["n"] == 3      # nothing deleted


# ------------------------------------------------------------------------------------------- the confirmation period
@pytest.fixture(scope="module")
def seasons():
    d = ratings.prepare(_sim(n_teams=12, seasons=("1819", "1920", "2021", "2122", "2223")))
    f, y, P, _ = study.frame(d, "1x2")
    return f, y, P


def test_results_of_the_confirmation_period_change_no_choice(seasons):
    """Other results in the confirmation seasons: every setting, weight and forecast chosen before them stays the same."""
    f, y, P = seasons
    seas, X, off = f["season"].to_numpy(), f[study.cols(["elo_all"])].to_numpy(), np.log(P)
    tests, first = ["2021", "2122", "2223"], np.isin(seas, ["2021", "2122"])          # 2021 discovery, the others confirmation
    other = np.where(seas >= "2122", (y + 1) % 3, y)
    assert (other != y).sum() > 100

    def run(t):
        preds, info = {"market": P}, {}
        preds["logit"], info["logit"] = study.wf_logit(X, off, t, seas, tests, True)
        preds["trees"], info["trees"] = study.wf_trees("xgb", X, off, t, seas, tests, True)
        G = np.stack([np.log(np.clip(preds[k], 1e-9, 1)) for k in ("logit", "trees")])
        preds["stack"], info["stack"] = study.stack(G, t, seas, tests, P)
        return preds, info, study.compare(preds, info, t, seas, f["date"], "market", {"discovery": ["2021"], "confirmation": tests[1:]},
                                          ["logit", "trees", "stack"])["phases"]
    (p1, i1, r1), (p2, i2, r2) = run(y), run(other)
    for k in ("logit", "trees", "stack"):
        assert {s: i1[k][s] for s in tests[:2]} == {s: i2[k][s] for s in tests[:2]}
        np.testing.assert_array_equal(p1[k][first], p2[k][first])
    assert r1["discovery"] == r2["discovery"] and r1["confirmation"] != r2["confirmation"]


# ------------------------------------------------------------------------------------------- an older backup
def test_an_older_backup_gives_no_second_try_of_the_future_test(db):
    old = backup.create_backup(db._conn)["name"]
    p, day = protocol.load(protocol.CURRENT), date(2027, 7, 20)
    assert ev.due(db, p, day)["id"] == 1
    ev._store(db, p, 1, "EVALUATED", {"checkpoint": 1, "note": "SIMULATED result"})
    assert ev.due(db, p, day) is None
    for kept in (1, 0):                                                      # twice: the second time the safety copy has it already
        r = backup.restore_backup(db._conn, old if kept else safety)
        safety = r["safety_backup"]
        assert r["holdout_results_kept"] == kept and r["integrity_after"] == "ok"
        assert [x["result"]["note"] for x in ev.runs(db)] == ["SIMULATED result"] and ev.due(db, p, day) is None


def test_bets_missing_after_a_restore_are_named_and_stop_the_validation(db, monkeypatch):
    ids = [add_event(db, *t, key=t[0]) for t in (("Leeds", "Burnley"), ("Everton", "Fulham"), ("Brighton", "Brentford"))]
    assert paper.insert_bet(db, _paper_row(ids[0], START), NOW)
    old = backup.create_backup(db._conn)["name"]
    assert paper.insert_bet(db, _paper_row(ids[1], START), NOW) and paper.insert_bet(db, _paper_row(ids[2], START), NOW)
    db.execute("UPDATE events SET status='finished', home_score=0, away_score=2 WHERE id=?", (ids[1],))
    assert paper.settle_paper(db) == 1                                       # a lost bet the older backup does not know
    assert paper.missing_bets(db, "model_value") == 0
    r = backup.restore_backup(db._conn, old)
    assert (r["paper_bets_missing"], r["paper_bets_missing_settled"]) == (2, 1)
    s = paper.paper_stats(db)
    assert s["n_total"] == 1 and s["n_missing"] == 2 and "complete_record" in s["validation"]["failed"] and s["chain"]["ok"]
    assert paper.missing_bets(db, "consensus_price") == 0                    # each strategy answers for its own bets
    monkeypatch.setattr(paper, "VALIDATION_MIN_BETS", 0)                     # the gap alone is enough to refuse
    monkeypatch.setattr(paper, "validation_status", lambda settled, missing=0: {"status": "NOT VALIDATED" if missing else "PASSED"})
    assert not paper.strategy_validated(db)
    backup.restore_backup(db._conn, old)                                     # restoring again does not hide the gap
    assert paper.missing_bets(db, "model_value") == 2
    back = backup.restore_backup(db._conn, r["safety_backup"])               # the safety copy has all three
    assert back["paper_bets_missing"] == 0 and paper.missing_bets(db, "model_value") == 0 and paper.strategy_validated(db)
