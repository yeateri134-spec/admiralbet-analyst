"""ODDS_DATA_QUALITY (0.5.2): from the entry of a price to its use in the model and the Ticket Engine.

Every price, match and answer of a service here is SIMULATED by the test, also where the code under test has to call it VERIFIED
or MANUAL. The tests prove the rules. They do not prove that a real provider works. V numbers: V052_FORENSIC_AUDIT.md."""
from __future__ import annotations

import sqlite3
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS

import pytest
from fastapi.testclient import TestClient

from app.agents import pipeline as P
from app.data_collection import archive, odds_quality as Q
from app.data_collection.admiralbet import importer
from app.data_collection.store import latest_odds, upcoming_events
from app.db import Database, set_db
from app.domain import OfferedOdd
from app.learning import consensus_strategy, paper
from app.learning.closing import closing_line, kickoff_for_closing
from app.odds_monitor.monitor import check_value_changes
from app.providers import the_odds_api
from app.ticket_builder import builder
from app.ticket_builder.check import CheckError, check
from app.value_detection.engine import GATES, evaluate_event
from test_phase4_value_tickets import S, cand, ev_sig, pred, study

NOW = datetime.now(timezone.utc).replace(microsecond=0)
START = NOW + timedelta(hours=20)
iso = archive.iso
SEL = ("1", "X", "2")
EVID = ev_sig(0.6, 0.4, 0.8)
GOOD = (2.10, 3.60, 3.80)                       # with pred(0.55) the home win passes every gate


@pytest.fixture
def db(tmp_path, monkeypatch):
    from app.config import CONFIG
    monkeypatch.setattr(type(CONFIG), "data_dir", property(lambda self: tmp_path), raising=False)
    d = Database(tmp_path / "q.sqlite3")
    set_db(d)
    return d


def add_event(db, home="Arsenal", away="Chelsea", start=START, source="oddspapi", key="k1", league="England - Premier League") -> int:
    return db.upsert_event("football", league, iso(start), home, away, source, key)


def contract(db, ok=1, kind="contract", ref=None):
    return db.insert("provider_contracts", dict(at=iso(NOW), provider="oddspapi", kind=kind, ok=ok, app_version="sim", ref_id=ref,
                                                report_json="{}"))


def snap(db, eid, odds=GOOD, hours_ago=0.2, origin="manual", market="1X2", sels=SEL, line=None):
    for s, o in zip(sels, odds):
        db.add_odds_snapshot(eid, "admiralbet_manual" if origin == "manual" else "oddspapi", market, s, line, o,
                             iso(NOW - timedelta(hours=hours_ago)), origin=origin)


def ev(db, eid) -> dict:
    e = db.one("SELECT * FROM events WHERE id=?", (eid,))
    return {**e, "label": f"{e['home']} - {e['away']}"}


def quality(db, eid, **k) -> Q.EventQuality:
    return Q.assess(db, ev(db, eid), now=NOW, max_age_h=24, **k)


def csv(odds=GOOD, home="Arsenal", away="Chelsea", start=START, seen=NOW - timedelta(minutes=5), extra=None) -> str:
    head = "start_time,home,away,sport,league,market,selection,odds,seen_at" + (f",{extra[0]}" if extra else "")
    return "\n".join([head] + [f"{iso(start)},{home},{away},football,England - Premier League,1X2,{s},{o},{iso(seen)}"
                               + (f",{extra[1]}" if extra else "") for s, o in zip(SEL, odds)])


def home_leg(db, eid, p=0.55):
    """The value engine on the offer as the pipeline sees it."""
    return next((c for c in evaluate_event(ev(db, eid), quality(db, eid).offered(), pred(p), S, evidence=EVID, now=NOW)
                 if c.selection == "1"), None)


def codes(q) -> set[str]:
    return {i["code"] for i in q.issues}


# ------------------------------------------------------------------------------------------- the six statuses, entry to ticket
def _verified(db):
    contract(db)
    eid = add_event(db)
    snap(db, eid, origin="feed")
    return eid


def _manual(db):
    assert importer.commit(db, csv(), now=NOW)["odds_accepted"] == 3
    return db.one("SELECT id FROM events")["id"]


def _unverified(db):
    eid = add_event(db)
    snap(db, eid, origin="feed")                 # no contract test
    return eid


def _stale(db):
    eid = add_event(db)
    snap(db, eid, hours_ago=60)
    return eid


def _simulated(db):
    assert importer.commit(db, csv(), now=NOW, simulated=True)["odds_accepted"] == 3
    return db.one("SELECT id FROM events")["id"]


@pytest.mark.parametrize("enter,status,usable", [(_verified, Q.VERIFIED, True), (_manual, Q.MANUAL, True), (_unverified, Q.UNVERIFIED, False),
                                                 (_stale, Q.STALE, False), (_simulated, Q.SIMULATED, False), (add_event, Q.MISSING, False)])
def test_every_status_from_entry_to_ticket(db, enter, status, usable):
    eid = enter(db)
    q = quality(db, eid)
    assert q.status == status and all(p.status == status for p in q.prices.values())
    c = home_leg(db, eid)
    if status == Q.MISSING:
        assert c is None
        legs = []
    else:
        assert c.details["price"]["status"] == status and c.details["price"]["seen_at"] and c.details["price"]["snapshot_id"]
        assert c.qualified is usable, c.reasons
        if not usable:
            assert [g for g, v in c.gates.items() if v["status"] == "fail"] == ["freshness" if status == Q.STALE else "data_quality"]
            assert any(status in r for r in c.reasons)                     # the reason names the status
        legs = [c]
    other = cand(99, league="SP1", start=iso(START + timedelta(days=2)))
    r = builder.build_tickets(legs + [other], S, correlation=study())
    assert any(leg["event_id"] == eid for ts in r["tickets"].values() for t in ts for leg in t.legs) is usable
    assert Q.overview(db, now=NOW)["matches_by_status"][status] == 1
    assert Q.overview(db, now=NOW)["matches_with_real_price"] == int(usable)
    assert paper.record_qualified(db, legs, S, now=NOW) == int(usable)
    if usable:
        assert status in db.one("SELECT context_json FROM paper_bets")["context_json"]


def test_ingestion_counts_only_usable_prices(db):
    snap(db, add_event(db), hours_ago=200)                                                          # V10
    snap(db, add_event(db, "Everton", "Fulham", key="k2"))
    importer.commit(db, csv(home="Leeds", away="Burnley"), now=NOW, simulated=True)
    add_event(db, "Brighton", "Brentford", key="k3")
    r = P.odds_ingestion(NS(db=db, settings=db.get_settings(), get=lambda k: 72, opt=lambda k, d=None: 72, check=lambda: None, log=print))
    assert r.summary["events"] == 4 and r.summary["with_admiralbet_price"] == 1
    assert r.summary["price_status"] == {"STALE": 1, "MANUAL": 1, "SIMULATED": 1, "MISSING": 1}


# ------------------------------------------------------------------------------------------- time
def test_age_is_judged_per_selection_not_per_match(db):                                              # V1
    eid = add_event(db)
    snap(db, eid, hours_ago=60)
    snap(db, eid, (1.95, 1.95), hours_ago=1, market="OU", sels=("O", "U"), line=2.5)
    q = quality(db, eid)
    assert {k[0]: p.status for k, p in q.prices.items()} == {"1X2": Q.STALE, "OU": Q.MANUAL}
    ctx = NS(db=db, settings=db.get_settings(), check=lambda: None, log=print, opt=lambda k, d=None: d,
             get=lambda k: {"events": [{**ev(db, eid), "priced": True}], "datasets_status": {"football": {"last_date": NOW.date().isoformat(), "rows": 1}}}[k])
    per = P.data_quality(ctx).output["quality"]
    c = replace(cand(eid), market="1X2", selection="1", line=None)
    assert P._price_age(c, per)["stale_odds"] and not P._price_age(replace(c, market="OU", selection="O", line=2.5), per)["stale_odds"]
    assert P._price_age(replace(c, market="OU", selection="O", line=3.5), per)["stale_odds"]        # a price nobody saw is not fresh


def test_prices_seen_apart_have_no_fair_probability(db):                                             # V2
    eid = add_event(db)
    snap(db, eid, (2.30,), hours_ago=5, sels=("1",))
    snap(db, eid, (3.60, 3.40), sels=("X", "2"))
    q = quality(db, eid)
    assert "time_misaligned" in codes(q) and not q.markets[("1X2", None)].comparable
    unpriced = []
    assert evaluate_event(ev(db, eid), q.offered(), pred(0.55), S, evidence=EVID, now=NOW, unpriced=unpriced) == []
    assert "minutes apart" in unpriced[0]["reason"]


def test_double_chance_needs_the_1x2_prices_of_the_same_moment(db):
    eid = add_event(db)
    snap(db, eid, hours_ago=3)
    snap(db, eid, (1.33, 1.85, 1.35), market="DC", sels=("1X", "X2", "12"))
    probs = {**pred(0.55).probs, ("DC", "1X", None): 0.78, ("DC", "X2", None): 0.45, ("DC", "12", None): 0.77}
    unpriced = []
    c = evaluate_event(ev(db, eid), quality(db, eid).offered(), replace(pred(0.55), probs=probs), S, evidence=EVID, now=NOW, unpriced=unpriced)
    assert {x.market for x in c} == {"1X2"} and {u["market"] for u in unpriced} == {"DC"}


def test_inverse_odds_below_one_are_impossible(db):                                                  # V2
    offered = [OfferedOdd("1X2", s, None, o) for s, o in zip(SEL, (2.6, 3.6, 3.7))]
    unpriced = []
    assert evaluate_event({**ev(db, add_event(db))}, offered, pred(0.45), S, evidence=EVID, now=NOW, unpriced=unpriced) == []
    assert unpriced and all("no fair probability" in u["reason"] for u in unpriced)


def test_a_price_seen_after_kickoff_is_never_used(db):                                               # V5, V6
    eid = add_event(db, start=NOW - timedelta(hours=1))
    with_ = [{"market": "1X2", "selection": s, "line": None, "odds": o} for s, o in zip(SEL, (1.05, 15, 60))]
    r = archive.store_market(db, eid, provider="sim", bookmaker="bet365", prices=with_, seen_at=iso(NOW))
    assert r["new"] == 0 and r["issues"] and db.one("SELECT COUNT(*) n FROM market_odds")["n"] == 0
    snap(db, eid)
    q = quality(db, eid)
    assert "after_kickoff" in codes(q) and not any(p.usable for p in q.prices.values())


def test_moved_kickoff_never_turns_an_in_play_price_into_the_closing_line(db):                       # V6
    a, b = iso(NOW + timedelta(hours=4)), iso(NOW)
    assert kickoff_for_closing(a, b, 60) == b and kickoff_for_closing(b, None, 60) == b
    assert kickoff_for_closing(b, a, 60) is None                                       # moved much later: the old last price is not closing
    eid = add_event(db, start=NOW + timedelta(hours=1))
    row = _paper_row(eid, NOW + timedelta(hours=1))
    assert paper.insert_bet(db, row, NOW - timedelta(hours=48))
    db.execute("UPDATE events SET start_time=? WHERE id=?", (iso(NOW - timedelta(hours=3)), eid))
    assert db.one("SELECT COUNT(*) n FROM event_start_history")["n"] == 1
    snap(db, eid, (1.2, 6.5, 15.0), hours_ago=0.1)                                      # seen long after the real start
    db.execute("UPDATE events SET status='finished', home_score=1, away_score=0 WHERE id=?", (eid,))
    paper.settle_paper(db)
    s = db.one("SELECT * FROM paper_settlements")
    assert s["closing_odds"] is None and s["clv"] is None and s["result_source"] == "events (final score of the match)"


def _paper_row(eid, start, sel="1"):
    return dict(event_id=eid, sport="football", league="x", event_label="A - B", start_time=iso(start), market="1X2", selection=sel, line=None,
                odds_taken=2.1, model_version="sim", model_prob=.5, adjusted_prob=.5, fair_market_prob=.48, ev=.05, confidence=90.,
                data_quality=90., kelly_fraction=0., source="sim", conservative_prob=.5, devig_method="power", fair_odds=2.08,
                strategy="model_value", context_json=None)


# ------------------------------------------------------------------------------------------- identity of a match
def test_the_same_match_under_two_names_counts_once(db):                                             # V3
    a = add_event(db, "Wolverhampton Wanderers", "Nottingham Forest", key="a")
    b = add_event(db, "Wolverhampton Wanderers", "Nottingham Forest", source="football_data_uk", key="b", start=START + timedelta(hours=26))
    snap(db, b)
    assert Q.mark_duplicates(db, NOW) == [{"event_id": a, "match": "Wolverhampton Wanderers - Nottingham Forest", "duplicate_of": b}]
    assert [e["id"] for e in upcoming_events(db, 100)] == [b] and Q.same_match(db, a) == {a, b}
    assert Q.mark_duplicates(db, NOW) == [] and "duplicate_event" in codes(quality(db, b))
    assert paper.insert_bet(db, _paper_row(a, START), NOW) and paper.insert_bet(db, _paper_row(b, START), NOW) is None
    assert db.one("SELECT COUNT(*) n FROM paper_bets")["n"] == 1 and db.one("SELECT COUNT(*) n FROM events")["n"] == 2   # nothing deleted
    assert db.one("SELECT COUNT(*) n FROM audit_log WHERE action='event.duplicate'")["n"] == 1


def test_similar_names_are_never_merged_and_never_combined(db):
    add_event(db, "Wolverhampton Wanderers", "Nottingham Forest", key="a")
    r = importer.commit(db, csv(home="Wolverhampton W.", away="Nottingham For."), now=NOW)
    assert db.one("SELECT COUNT(*) n FROM events")["n"] == 2 and r["warnings"]
    x = replace(cand(1), home="Wolverhampton Wanderers", away="Nottingham Forest")
    y = replace(cand(2, league="SP1"), home="Wolverhampton W.", away="Nottingham For.")
    d = builder.pair_dependence(x, y, study())
    assert not d["ok"] and d["relation"] == "possible_same_event"
    assert builder.pair_dependence(cand(1), cand(2, league="SP1"), study())["ok"]


def test_import_never_moves_an_official_kickoff(db):                                                 # V6
    eid = add_event(db, start=START)
    r = importer.commit(db, csv(start=START + timedelta(minutes=110)), now=NOW)
    assert db.one("SELECT start_time FROM events WHERE id=?", (eid,))["start_time"] == iso(START) and r["odds_accepted"] == 3
    assert any("stays" in w["message"] for w in r["warnings"])
    started = add_event(db, "Everton", "Fulham", start=NOW - timedelta(minutes=30), key="k2")
    r = importer.commit(db, csv(home="Everton", away="Fulham", start=NOW + timedelta(hours=1)), now=NOW)
    assert r["odds_accepted"] == 0 and any("before the start" in e["message"] for e in r["errors"])
    assert not db.query("SELECT 1 FROM odds_snapshots WHERE event_id=?", (started,))


# ------------------------------------------------------------------------------------------- wrong prices
def test_swapped_sides_are_recognised_against_the_market(db):
    eid = add_event(db)
    snap(db, eid, (6.0, 4.2, 1.60))
    ref = {"consensus": {("1X2", s, None): {"prob": p, "n_books": 5} for s, p in zip(SEL, (0.60, 0.235, 0.165))}}
    q = quality(db, eid, reference=ref)
    assert "selection_mapping" in codes(q) and q.status == Q.UNVERIFIED
    assert quality(db, eid).status == Q.MANUAL                         # without other bookmakers nothing can be said about it


def test_a_price_far_above_the_market_is_reported(db):
    eid = add_event(db)
    snap(db, eid, (2.9, 3.4, 2.5))
    ref = {"consensus": {("1X2", s, None): {"prob": p, "n_books": 5} for s, p in zip(SEL, (0.45, 0.27, 0.28))}}
    assert "far_from_market" in codes(quality(db, eid, reference=ref))


def test_incomplete_market_and_impossible_values(db):                                                # V17
    eid = add_event(db)
    snap(db, eid, (2.1, 3.6), sels=("1", "X"))
    q = quality(db, eid)
    assert "incomplete_market" in codes(q) and q.markets[("1X2", None)].inverse_sum is None
    for m, s, ln, o in (("1X2", "1", None, 1.0), ("1X2", "1", None, 5000.0), ("OU", "banana", 2.5, 2.0), ("XX", "1", None, 2.0)):
        with pytest.raises(ValueError):
            db.add_odds_snapshot(eid, "x", m, s, ln, o, iso(NOW))


def test_contradicting_reference_prices_stay_out_of_the_consensus(db):                               # V7
    eid = add_event(db)
    for b, o in (("bet365", (2.0, 3.5, 4.0)), ("bwin", (2.0, 3.5, 4.0)), ("betvictor", (4.0, 5.0, 6.0)), ("unibet", (2.0, 3.5, 4.0))):
        archive.store_market(db, eid, provider="sim", bookmaker=b, seen_at=iso(NOW),
                             prices=[{"market": "1X2", "selection": s, "line": None, "odds": x} for s, x in zip(SEL, o)])
    assert sorted(archive.consensus(db, eid, now=NOW)["books"]) == ["bet365", "bwin", "unibet"]


def test_user_check_against_the_site(db):
    eid = add_event(db)
    snap(db, eid)
    sid = db.one("SELECT id FROM odds_snapshots WHERE selection='1'")["id"]
    Q.record_check(db, sid, "same")
    assert quality(db, eid).prices[("1X2", "1", None)].usable
    Q.record_check(db, sid, "changed", 1.95)
    p = quality(db, eid).prices[("1X2", "1", None)]
    assert p.status == Q.STALE and p.availability == "changed" and "1.95" in p.reasons[0]
    assert "published_vs_available" in codes(quality(db, eid)) and not home_leg(db, eid).qualified
    assert Q.check_stats(db)["mean_difference"] is None                       # two checks say nothing about how often it happens
    for bad in (("changed", None), ("changed", 2.10), ("maybe", None)):
        with pytest.raises(ValueError):
            Q.record_check(db, sid, *bad)
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE price_checks SET outcome='same'")


# ------------------------------------------------------------------------------------------- simulated is never real
def test_simulated_prices_never_become_real(db):
    eid = add_event(db)
    importer.commit(db, csv((2.5, 3.6, 3.0)), now=NOW, simulated=True)
    assert quality(db, eid).status == Q.SIMULATED
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE odds_snapshots SET origin='manual'")
    with pytest.raises(CheckError, match="simulated"):
        check(db, [{"event_id": eid, "market": "1X2", "selection": "1"}])
    with pytest.raises(ValueError):
        Q.record_check(db, db.one("SELECT id FROM odds_snapshots")["id"], "same")
    assert paper.insert_bet(db, _paper_row(eid, START), NOW) is None
    assert closing_line(db, eid, "1X2", "1", None, iso(NOW), 60, "power")["odds"] is None
    assert consensus_strategy.evaluate(db, ev(db, eid), NOW)["bet"] is None
    importer.commit(db, csv(), now=NOW)                                       # a real price of the market replaces it completely
    q = quality(db, eid)
    assert q.status == Q.MANUAL and {p.odds for p in q.prices.values()} == set(GOOD)
    assert {o.odds for o in latest_odds(db, eid)} == set(GOOD)


def test_one_marked_row_makes_the_whole_import_simulated(db):
    r = importer.commit(db, csv(extra=("simulated", "yes")), now=NOW)
    assert r["simulated"] and db.query("SELECT DISTINCT origin FROM odds_snapshots") == [{"origin": "simulated"}]
    assert db.one("SELECT source FROM events")["source"] == Q.SIM_SOURCE and db.one("SELECT simulated s FROM import_log")["s"] == 1


# ------------------------------------------------------------------------------------------- source of the price
def test_feed_is_verified_only_by_the_newest_contract_test(db):
    eid = _verified(db)
    assert quality(db, eid).status == Q.VERIFIED
    c = db.one("SELECT MAX(id) i FROM provider_contracts")["i"]
    contract(db, ok=0, kind="confirmation", ref=c)                            # the user: the sample differs from the site
    assert quality(db, eid).status == Q.UNVERIFIED
    contract(db)
    assert quality(db, eid).status == Q.VERIFIED
    contract(db, ok=0)
    assert quality(db, eid).status == Q.UNVERIFIED


def test_withdrawn_selection_has_no_value(db):                                                       # V23
    eid = add_event(db)
    snap(db, eid)
    db.execute("UPDATE odds_snapshots SET withdrawn_at=? WHERE selection='1'", (iso(NOW),))
    assert not home_leg(db, eid) and "withdrawn" in codes(quality(db, eid))
    p = {"id": 1, "event_id": eid, "event_label": "Arsenal - Chelsea", "market": "1X2", "selection": "1", "line": None, "odds": 2.1, "ev": 0.05}
    from app.odds_monitor.monitor import _withdrawn
    x = _withdrawn(db, p)
    assert x["status"] == "value_gone" and x["new_odds"] is None and check_value_changes(db, 0.02) == []


def test_reference_age_is_the_time_the_service_gives(db):                                            # V8
    raw = {"id": "1", "home_team": "A", "away_team": "B", "commence_time": iso(START), "bookmakers": [
        {"key": "k", "title": "William Hill", "last_update": iso(NOW - timedelta(hours=5)), "markets": [
            {"key": "h2h", "last_update": iso(NOW - timedelta(hours=9)), "outcomes": [
                {"name": "A", "price": 2.0}, {"name": "B", "price": 3.9}, {"name": "Draw", "price": 3.5}]}]}]}
    r = the_odds_api.normalize_event(raw)
    assert the_odds_api.as_of(r, iso(NOW)) == iso(NOW - timedelta(hours=9)) and the_odds_api.book_key("William Hill") == "william_hill"
    raw["bookmakers"][0]["last_update"] = raw["bookmakers"][0]["markets"][0]["last_update"] = "soon"
    assert the_odds_api.as_of(the_odds_api.normalize_event(raw), iso(NOW - timedelta(hours=2))) == iso(NOW - timedelta(hours=2))
    raw["bookmakers"][0]["last_update"] = iso(NOW + timedelta(days=1))        # a time in the future is not believed
    assert the_odds_api.as_of(the_odds_api.normalize_event(raw), iso(NOW)) == iso(NOW)


def test_prices_of_the_odds_api_are_archived_with_their_own_time(db, monkeypatch):                     # V20
    eid = add_event(db)
    snap(db, eid)
    at = {b: NOW - timedelta(hours=h) for b, h in (("bet365", 2), ("Unibet", 3), ("AdmiralBet", 1))}
    raw = {"id": "r1", "home_team": "Arsenal", "away_team": "Chelsea", "commence_time": iso(START), "bookmakers": [
        {"key": b, "title": b, "last_update": iso(t), "markets": [{"key": "h2h", "last_update": iso(t), "outcomes": [
            {"name": "Arsenal", "price": 2.0}, {"name": "Chelsea", "price": 3.9}, {"name": "Draw", "price": 3.5}]}]} for b, t in at.items()]}
    monkeypatch.setattr(P.secrets_mod, "get_secret", lambda name: "simulated")
    monkeypatch.setattr(the_odds_api.TheOddsAPI, "odds", lambda self, sk, regions, markets: {
        "events": [the_odds_api.normalize_event(raw)], "discarded": 0, "quota": None})
    settings = {**db.get_settings(), "providers.the_odds_api.enabled": True, "providers.the_odds_api.sport_keys": ["soccer_epl"]}
    ctx = NS(db=db, settings=settings, get=lambda k: [NS(event_id=eid)], check=lambda: None, meter=NS(child=lambda n: None))
    _, _, info = P._live_reference(ctx, [ev(db, eid)])
    rows = db.query("SELECT bookmaker, last_seen_at, response_id, origin FROM market_odds WHERE provider='the_odds_api'")
    assert info["archived_prices"] == len(rows) == 6
    assert {(r["bookmaker"], r["last_seen_at"]) for r in rows} == {("bet365", iso(at["bet365"])), ("unibet", iso(at["Unibet"]))}
    assert {r["response_id"] for r in rows} == {"r1"} and {r["origin"] for r in rows} == {"feed"}
    assert db.one("SELECT COUNT(*) n FROM odds_snapshots WHERE event_id=?", (eid,))["n"] == 3   # and never as an AdmiralBet price
    P._live_reference(ctx, [ev(db, eid)])                                                       # the stored answer is used again, nothing twice
    assert db.one("SELECT COUNT(*) n FROM market_odds WHERE provider='the_odds_api'")["n"] == 6


def test_research_mode_refuses_a_reference_of_unknown_age():                                         # V16
    def pool(age):
        gates = {g: {"status": "fail" if g == "ev_threshold" else "pass", "detail": []} for g in GATES}
        market = {"reference_prob": 0.55, "reference_books": 5, "ev_vs_reference": 0.045, "reference_age_hours": age}
        return builder.research_pool([replace(cand(1), qualified=False, gates=gates, details={"market": market})])
    assert len(pool(1.0)) == 1 and pool(None) == []


# ------------------------------------------------------------------------------------------- storage and interface
def test_upgrade_from_v12_keeps_every_price_and_names_only_a_known_origin(tmp_path, monkeypatch):
    from app.core import migrations
    full = migrations.MIGRATIONS
    monkeypatch.setattr(migrations, "MIGRATIONS", [m for m in full if m[0] <= 12])
    c = sqlite3.connect(tmp_path / "old.sqlite3")
    c.executescript(__import__("app.db", fromlist=["SCHEMA"]).SCHEMA)
    c.isolation_level = None
    migrations.migrate(c)
    c.execute("INSERT INTO events(id, sport, league, start_time, home, away, source, source_event_id, status, created_at) VALUES "
              "(1,'football','x',?,'A','B','oddspapi','k','scheduled',?)", (iso(START), iso(NOW)))
    for i, (src, prov) in enumerate((("admiralbet_manual", "admiralbet_manual"), ("oddspapi", "oddspapi"), ("elsewhere", "elsewhere"))):
        c.execute("INSERT INTO odds_snapshots(event_id, source, bookmaker, provider, market, selection, odds, captured_at) VALUES "
                  "(1,?,'admiralbet',?,'1X2',?,?,?)", (src, prov, SEL[i], GOOD[i], iso(NOW)))
    for b, prov in (("bet365", "football_data_uk"), ("bwin", "the_odds_api"), ("unibet", "elsewhere")):
        c.execute("INSERT INTO market_odds(event_id, provider, bookmaker, market, selection, odds, captured_at, last_seen_at, validation_status) "
                  "VALUES (1,?,?,'1X2','1',2.0,?,?,'valid')", (prov, b, iso(NOW), iso(NOW)))
    before = c.execute("SELECT id, source, market, selection, odds, captured_at FROM odds_snapshots").fetchall()
    monkeypatch.setattr(migrations, "MIGRATIONS", full)
    assert 13 in migrations.migrate(c) and migrations.migrate(c) == []
    assert c.execute("SELECT id, source, market, selection, odds, captured_at FROM odds_snapshots").fetchall() == before
    assert [r[0] for r in c.execute("SELECT origin FROM odds_snapshots ORDER BY id")] == ["manual", "feed", "unknown"]
    assert [r[0] for r in c.execute("SELECT origin FROM market_odds ORDER BY id")] == ["file", "feed", "unknown"]
    c.close()


def test_a_price_without_a_named_origin_is_unverified(tmp_path):
    from app.core import migrations
    assert migrations.MIGRATIONS[-1][0] >= 13
    d = Database(tmp_path / "m.sqlite3")
    cols = {r["name"] for r in d.query("PRAGMA table_info(odds_snapshots)")}
    assert {"origin", "response_id", "last_seen_at", "source_ts", "bookmaker", "provider", "withdrawn_at"} <= cols
    e = add_event(d)
    d.add_odds_snapshot(e, "somewhere", "1X2", "1", None, 2.0, iso(NOW))
    assert d.one("SELECT origin FROM odds_snapshots")["origin"] == "unknown"
    assert Q.assess(d, ev(d, e), now=NOW, max_age_h=24).status == Q.UNVERIFIED


def test_quality_endpoints(db):
    from app.api.main import app
    eid = _manual(db)
    importer.commit(db, csv(home="Leeds", away="Burnley"), now=NOW, simulated=True)
    with TestClient(app) as c:
        o = c.get("/api/odds/quality").json()
        assert o["matches_by_status"]["MANUAL"] == 1 and o["matches_by_status"]["SIMULATED"] == 1 and o["matches_with_real_price"] == 1
        assert set(o["definitions"]) == set(Q.STATUSES)
        d = c.get(f"/api/odds/quality/{eid}").json()
        sid = d["prices"][0]["snapshot_id"]
        assert d["status"] == "MANUAL" and c.get("/api/odds/quality/999").status_code == 404
        assert c.post("/api/odds/price-check", json={"snapshot_id": sid, "outcome": "not_available"}).json()["outcome"] == "not_available"
        assert c.post("/api/odds/price-check", json={"snapshot_id": 999, "outcome": "same"}).status_code == 404
        assert c.post("/api/odds/price-check", json={"snapshot_id": sid, "outcome": "changed"}).status_code == 400
        i = c.get("/api/odds/intel").json()
        assert i["summary"]["events"] == i["summary"]["test_events"] == 1 and len(i["events"]) == 2     # the test match is shown, not counted
        assert i["summary"]["with_admiralbet"] == 1
        assert {e["price_status"] for e in i["events"]} == {"MANUAL", "SIMULATED"}
        r = c.post("/api/import/odds", json={"text": csv(home="Everton", away="Fulham"), "format": "csv", "simulated": True})
        assert r.status_code == 200 and db.one("SELECT COUNT(*) n FROM odds_snapshots WHERE origin='simulated'")["n"] == 6
