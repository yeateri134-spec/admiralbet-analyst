"""Football information 0.5.2: which tip is the original, complete records, public addresses only, team news, xG in the form,
coverage per kind of information, and proof that tips never reach a decision.

All matches, prices, tips and reports here are SIMULATED. The tests prove the rules, not that a source is good."""
from __future__ import annotations

import ast
import sqlite3
from datetime import timedelta
from pathlib import Path

import pandas as pd
import pytest

from app.data_collection.sports_data.football_data_uk import parse_csv
from app.intelligence import coverage, schedule, signals, sources, team_news
from app.intelligence.players import PlayerReportError
from app.learning import consensus_strategy
import test_football_intelligence as tfi
from test_football_intelligence import NOW, THREE, _finish, _history, _market_event, _results, iso
from test_quant_feed import _admiral, _ev

db = tfi.db

TEXT = "Arsenal look much stronger at home this season and Chelsea miss two defenders"


def _tip(db, sid, eid, h, text=None, sel="1", odds=2.0, now=NOW):
    return sources.add_tip(db, sid, eid, iso(NOW - timedelta(hours=h)), "1X2", sel, odds=odds, original_text=text, now=now)


# --------------------------------------------------------------------------------------------------- originals and copies
def test_the_original_is_the_tip_published_first_not_entered_first(db):
    """Finding V14, first example: the copy was entered first, the original (published 8 hours earlier) afterwards."""
    eid = _market_event(db, THREE)
    a, b = sources.add_source(db, "First", "forum"), sources.add_source(db, "Copier", "forum")
    copy = _tip(db, b, eid, 1, TEXT + " again")
    orig = _tip(db, a, eid, 9, TEXT)
    t = {r["id"]: r for r in sources.tips(db)}
    assert t[orig]["copy_of"] is None and t[copy]["copy_of"] == orig and t[copy]["same_as"] == "copy"
    qa, qb = sources.quality(db, a), sources.quality(db, b)
    assert (qa["tips"], qa["copied_tips"]) == (1, 0) and (qb["tips"], qb["copied_tips"]) == (0, 1)
    assert sources.community_view(db, eid)[0]["independent"] == 1


def test_a_repeated_tip_counts_once(db):
    """Finding V14, second example: one match gave two settled tips of the same source."""
    eid = _market_event(db, THREE)
    a = sources.add_source(db, "Loud", "forum")
    first = _tip(db, a, eid, 200, "Short", odds=1.9)            # more than 72 hours apart: still the same tip of the same source
    for h in (30, 5, 1):
        _tip(db, a, eid, h, f"Home win, message {h}")
    _tip(db, a, eid, 1, "Other side", sel="2")
    _finish(db, eid, 1, 0)
    sources.settle_tips(db)
    q = sources.quality(db, a)
    assert (q["stored"], q["tips"], q["settled"], q["won"], q["lost"], q["repeated_tips"]) == (5, 2, 2, 1, 1, 3)
    assert q["roi"] == pytest.approx((0.9 - 1) / 2)             # the price of the tip published first
    assert {r["copy_of"] for r in sources.tips(db) if r["same_as"] == "repeat"} == {first}


def test_different_texts_of_different_sources_stay_independent(db):
    eid = _market_event(db, THREE)
    a, b = sources.add_source(db, "One", "forum"), sources.add_source(db, "Two", "news")
    _tip(db, a, eid, 9, TEXT)
    _tip(db, b, eid, 8, "Visitors played on Thursday in Portugal and travel again without their captain today")
    _tip(db, b, eid, 7)
    v = sources.community_view(db, eid)[0]
    assert v["tips"] == 3 and v["independent"] == 2
    assert sources.quality(db, a)["tips"] == sources.quality(db, b)["tips"] == 1


def test_similar_texts_weeks_apart_are_not_the_same_tip(db):
    eid = _market_event(db, THREE)
    a, b = sources.add_source(db, "One", "forum"), sources.add_source(db, "Two", "forum")
    _tip(db, a, eid, 100, TEXT)
    _tip(db, b, eid, 1, TEXT)
    assert sources.community_view(db, eid)[0]["independent"] == 2


def test_a_declared_copy_is_never_the_original(db):
    eid = _market_event(db, THREE)
    a = sources.add_source(db, "Original", "forum")
    m = sources.add_source(db, "Mirror", "telegram_public", copies_of=a)
    _tip(db, m, eid, 5)                                         # claims to be earlier than its original
    t = _tip(db, a, eid, 4)
    assert sources.links(db)[t]["kind"] is None and sources.quality(db, m)["tips"] == 0
    _history(db, m, 260, 0.75)
    sources.update_source(db, m, history_complete=True, tracked_from="2026-01-01")
    q = sources.quality(db, m)
    assert q["status"] == "UNVERIFIED" and any("declared as a copy" in x for x in q["missing_for_verification"])


def test_a_first_tip_entered_after_the_match_does_not_hide_the_one_stored_in_time(db):
    eid = _market_event(db, THREE)
    a = sources.add_source(db, "One", "forum")
    _tip(db, a, eid, 2, "second message")
    _tip(db, a, eid, 9, "first message", now=NOW + timedelta(hours=23))
    q = sources.quality(db, a)
    assert (q["stored"], q["tips"], q["entered_after_kickoff"]) == (2, 1, 1)


def test_the_links_do_not_depend_on_the_order_of_entry(db):
    texts = [(9, TEXT), (8, TEXT + " again"), (3, "Something else entirely about the weather and the referee tonight"), (1, TEXT + " once more")]
    seen = set()
    for n, order in enumerate(([0, 1, 2, 3], [3, 2, 1, 0], [2, 0, 3, 1])):
        eid = db.upsert_event("football", "SIM", iso(NOW + timedelta(hours=20)), f"H{n}", f"A{n}", "t", f"o{n}")
        name = {}
        for i in order:
            s = sources.add_source(db, f"S{n}-{i}", "forum")
            name[_tip(db, s, eid, *texts[i])] = i
        k = sources.links(db, eid)
        seen.add(tuple(sorted((name[t], name[v["original"]]) for t, v in k.items())))
    assert seen == {((0, 0), (1, 0), (2, 2), (3, 0))}


# --------------------------------------------------------------------------------------------------- complete records
def _declared(db, name, win=0.75, n=260):
    s = sources.add_source(db, name, "forum")
    _history(db, s, n, win)
    sources.update_source(db, s, history_complete=True, tracked_from="2026-01-01")
    return s


def test_the_public_counter_of_a_source_can_disprove_a_complete_record(db):
    s = _declared(db, "Counted")
    assert sources.quality(db, s)["status"] == "PROVEN VALUE"
    t0, t1 = iso(NOW - timedelta(days=300)), iso(NOW - timedelta(minutes=1))
    sources.add_count(db, s, 1000, t0)
    assert sources.quality(db, s)["completeness"]["checked"] is False              # one number proves nothing
    sources.add_count(db, s, 1260, t1)
    q = sources.quality(db, s)
    assert q["completeness"]["share"] == 1.0 and q["status"] == "PROVEN VALUE"
    sources.add_count(db, s, 1400, iso(NOW))                                       # 400 published, 260 stored: the rest is missing
    q = sources.quality(db, s)
    assert q["status"] == "UNVERIFIED" and "400 tips for the period, 260 are stored" in " ".join(q["missing_for_verification"])
    assert next(r for r in q["reliability"] if r["key"] == "counter")["ok"] is False
    for bad in (-1, "many"):
        with pytest.raises(sources.IntelError):
            sources.add_count(db, s, bad)
    for stmt in ("UPDATE intel_source_counts SET published_total=1", "DELETE FROM intel_source_counts"):
        with pytest.raises(sqlite3.Error):
            db.execute(stmt)


def test_many_tips_entered_after_kick_off_make_a_record_incomplete(db):
    s = _declared(db, "Late entries")
    for i in range(20):                                         # 20 of 280 = 7% entered after the match, for example only the lost ones
        start = NOW - timedelta(days=i + 1)
        eid = db.upsert_event("football", "SIM", iso(start), f"L{i}", f"M{i}", "t", f"late{i}")
        db.insert("intel_tips", dict(source_id=s, event_id=eid, published_at=iso(start - timedelta(hours=5)), market="1X2", selection="1",
                                     odds=2.1, collected_at=iso(start + timedelta(hours=4)), content_hash=f"late{i}"))
    q = sources.quality(db, s)
    assert q["tips"] == 260 and q["status"] == "UNVERIFIED" and "20 of 280 tips were entered after kick-off" in " ".join(q["missing_for_verification"])


def test_reliability_names_what_cannot_be_judged(db):
    s = sources.add_source(db, "New", "forum")
    r = {x["key"]: x["ok"] for x in sources.quality(db, s)["reliability"]}
    assert r["declared"] is False and all(v is None for k, v in r.items() if k != "declared")
    eid = _market_event(db, THREE)
    sources.add_tip(db, s, eid, iso(NOW), "1X2", "1", odds=9.0, url="https://example.org/post/1", now=NOW)      # best known price 2.00
    r = {x["key"]: x["ok"] for x in sources.quality(db, s)["reliability"]}
    assert r["link"] is True and r["odds"] is True and r["fast"] is True and r["real_odds"] is False


# --------------------------------------------------------------------------------------------------- public sources only
@pytest.mark.parametrize("url", ["https://t.me/+AbCdEf123", "https://t.me/joinchat/AAAA", "https://t.me/c/1234567/89",
                                 "https://discord.com/channels/@me/123", "https://chat.whatsapp.com/AbC", "https://www.instagram.com/direct/t/1"])
def test_private_groups_are_refused(db, url):
    with pytest.raises(sources.IntelError, match="private group"):
        sources.add_source(db, "Private", "telegram_public", url)
    assert not db.query("SELECT id FROM intel_sources")


@pytest.mark.parametrize("url", ["https://example.org/win.PNG", "https://i.imgur.com/abc", "https://example.org/a/ticket.jpg?x=1", "https://prnt.sc/abc"])
def test_a_picture_of_a_ticket_is_not_accepted(db, url):
    eid = _market_event(db, THREE)
    s = sources.add_source(db, "Pictures", "forum", "https://t.me/publicchannel")
    with pytest.raises(sources.IntelError, match="picture proves nothing"):
        sources.add_tip(db, s, eid, iso(NOW), "1X2", "1", url=url, now=NOW)
    assert not db.query("SELECT id FROM intel_tips")


def test_followers_are_not_stored_and_sources_are_not_ranked(db):
    cols = {r["name"] for t in ("intel_sources", "intel_tips", "intel_source_counts") for r in db.query(f"PRAGMA table_info({t})")}
    assert not [c for c in cols if any(w in c for w in ("follow", "subscriber", "member", "like", "popular"))]
    z, a = sources.add_source(db, "Zeta", "forum"), sources.add_source(db, "Alpha", "forum")
    _history(db, z, 40, 0.9)
    assert [s["name"] for s in sources.list_sources(db)] == ["Alpha", "Zeta"]


# --------------------------------------------------------------------------------------------------- never a recommendation
def test_no_decision_module_reads_tips_or_team_news():
    app = Path(sources.__file__).resolve().parents[1]
    allowed = {"api", "intelligence"}
    found = {}
    for f in app.rglob("*.py"):
        for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if isinstance(node, (ast.ImportFrom, ast.Import)):
                names = [f"{getattr(node, 'module', None) or ''}.{a.name}" for a in node.names]
                if any(n.endswith(("intelligence.sources", "intelligence.team_news", "intelligence.coverage")) or "intelligence.sources." in n for n in names):
                    found.setdefault(f.relative_to(app).parts[0], set()).add(f.name)
        if f.relative_to(app).parts[0] not in allowed | {"learning", "core"} and f.name != "trail.py":      # trail.py only shows the steps
            assert "intel_tip" not in f.read_text(encoding="utf-8") and "team_reports" not in f.read_text(encoding="utf-8"), f
    assert {k: v for k, v in found.items() if k not in allowed} == {"learning": {"settlement.py"}}          # only to settle the tips themselves


def test_a_price_decision_is_the_same_with_and_without_tips(db):
    eid = _market_event(db, THREE)
    _admiral(db, eid, (2.02, 3.5, 4.0))
    before = consensus_strategy.evaluate(db, _ev(db), NOW)
    s = _declared(db, "Star")
    assert sources.quality(db, s)["status"] == "PROVEN VALUE"
    for i in range(30):
        _tip(db, s, eid, i / 10, f"text {i}", odds=2.0)
    team_news.add_report(db, eid, "away", "manager_change", NOW.date().isoformat(), "club_official", "Chelsea", now=NOW)
    assert consensus_strategy.evaluate(db, _ev(db), NOW) == before
    assert not db.query("SELECT id FROM tickets") and not db.query("SELECT id FROM predictions WHERE qualified=1")


# --------------------------------------------------------------------------------------------------- team news
def _day(d):
    return (NOW + timedelta(hours=20)).date() - timedelta(days=d)


def test_team_news_keeps_the_level_of_its_source(db):
    eid = _market_event(db, THREE)
    add = lambda **k: team_news.add_report(db, eid, **{**dict(side="home", kind="manager_change", happened_on=_day(5).isoformat(),
                                                             source_type="community", source="Forum A", now=NOW), **k})
    with pytest.raises(PlayerReportError, match="at most 'rumour'"):
        add(reliability="confirmed")
    a = add()
    assert add() == a                                           # the same report twice is one report
    for bad in (dict(kind="gossip"), dict(happened_on="soon"), dict(happened_on=_day(-3).isoformat()), dict(kind="news"), dict(side="left"),
                dict(source_url="https://t.me/+secret"), dict(source_type="friend")):
        with pytest.raises(PlayerReportError):
            add(**bad)
    add(source_type="club_official", source="Arsenal")
    start = NOW + timedelta(hours=20)
    v = team_news.for_match(db, "Arsenal", "Chelsea", start)
    assert [r["reliability"] for r in v["home"]] == ["confirmed", "rumour"] and v["away"] == []
    assert team_news.for_match(db, "Arsenal", "Chelsea", start + timedelta(days=90))["home"] == []          # too old by then
    assert team_news.for_match(db, "Arsenal", "Chelsea", NOW - timedelta(hours=1))["home"] == []            # stored after that kick-off
    p = next(x for x in signals.overview(db, eid, None, NOW)["parts"] if x["kind"] == "news")
    assert p["evidence"] == "reported" and p["leans"] is None and "new manager" in p["text"]
    for stmt in ("UPDATE team_reports SET reliability='confirmed'", "DELETE FROM team_reports"):
        with pytest.raises(sqlite3.Error):
            db.execute(stmt)


def test_a_reported_european_match_shortens_the_rest_and_a_rumour_does_not(db):
    eid = _market_event(db, THREE)
    load = schedule.match_load(_results(days=(7, 14, 21)), "E0", "Arsenal", "Chelsea", NOW + timedelta(hours=20))
    get = lambda: team_news.with_extra_matches(load, team_news.for_match(db, "Arsenal", "Chelsea", NOW + timedelta(hours=20)))
    base = get()
    assert base["home"]["rest_days"] == 7 and base["extra_matches"] == 0
    team_news.add_report(db, eid, "home", "extra_match", _day(3).isoformat(), "community", "Forum A", now=NOW)
    assert get()["home"] == base["home"]
    team_news.add_report(db, eid, "home", "extra_match", _day(3).isoformat(), "league_official", "UEFA", now=NOW)
    team_news.add_report(db, eid, "home", "extra_match", _day(7).isoformat(), "league_official", "League", now=NOW)      # the known league match
    team_news.add_report(db, eid, "home", "extra_match", _day(-4).isoformat(), "league_official", "UEFA", now=NOW)       # still to be played
    x = get()
    assert x["home"]["rest_days"] == 3 and x["extra_matches"] == 1 and x["home"]["matches_14d"] == base["home"]["matches_14d"] + 1
    assert x["rest_difference"] == 3 - x["away"]["rest_days"] and load["home"]["rest_days"] == 7


# --------------------------------------------------------------------------------------------------- xG and coverage
def test_xg_of_the_source_is_read_and_shown_only_when_complete():
    head = "Div,Date,Time,HomeTeam,AwayTeam,FTHG,FTAG,HS,AS,HST,AST"
    d = parse_csv(f"{head},HxG,AxG\nE0,01/09/2026,15:00,A,B,1,0,9,8,4,3,1.42,0.66\nE0,08/09/2026,15:00,B,A,1,0,9,8,4,3,,\n".encode(), "E0", "2627")
    assert d["hxg"].tolist()[0] == 1.42 and d["axg"].isna().tolist() == [False, True]
    assert "hxg" not in parse_csv(f"{head}\nE0,01/09/2025,15:00,A,B,1,0,9,8,4,3\n".encode(), "E0", "2526")
    start = NOW + timedelta(hours=20)
    r = _results().assign(hxg=1.5, axg=0.5)
    h = schedule.match_load(r, "E0", "Arsenal", "Chelsea", start)
    assert (h["home"]["last5"]["xg_for"], h["home"]["last5"]["xg_against"]) == (4.5, 1.5) and h["away"]["last5"]["xg_for"] == 1.5
    r.loc[0, "hxg"] = None
    assert schedule.match_load(r, "E0", "Arsenal", "Chelsea", start)["home"]["last5"]["xg_for"] is None


def test_coverage_counts_only_what_its_definition_says(db):
    from app.intelligence import players
    eid = _market_event(db, THREE)
    db.upsert_event("football", "SIM", iso(NOW + timedelta(hours=30)), "Nobody", "Known", "t", "x2")
    get = lambda res=None: {r["key"]: r for r in coverage.coverage(db, res, NOW)["rows"]}
    c = coverage.coverage(db, None, NOW)
    assert c["matches"] == 2 and all(r["matches"] == 0 and r["definition"] and r["history"] for r in c["rows"])
    assert [r["key"] for r in c["rows"]] == ["lineups", "injuries", "xg", "manager", "schedule", "news", "communities"]
    assert {r["key"]: r["state"] for r in c["rows"]}["lineups"] == "NEEDS YOUR KEY"
    players.add_report(db, eid, "home", "A B", "out", "injury", "community", "Forum", now=NOW)               # a rumour does not count
    assert get()["injuries"]["matches"] == 0
    players.add_report(db, eid, "home", "A B", "out", "injury", "news", "Paper", now=NOW)
    players.from_lineup(db, eid, {"home": {"starting": [{"player": "P1", "position": None}], "bench": []}}, "sim")
    r = get()
    assert r["injuries"]["matches"] == 1 and r["lineups"]["matches"] == 0                                    # one team is not enough
    db.insert("event_mapping", {**{k["name"]: "x" for k in db.query("PRAGMA table_info(event_mapping)") if k["notnull"] and k["dflt_value"] is None},
                                "event_id": eid, "league": "E0", "home": "Arsenal", "away": "Chelsea"})
    r = get(_results().assign(hxg=1.0, axg=1.0))
    assert r["schedule"]["matches"] == 1 and r["xg"]["matches"] == 0                                         # three matches, five are needed
    assert get(_results(days=(3, 10, 17, 24, 31)).assign(hxg=1.0, axg=1.0))["xg"]["matches"] == 1
    assert "0 passed. No proven value." in r["lineups"]["history"]


def test_source_tracking_endpoints(db):
    from fastapi.testclient import TestClient

    from app.api.main import app
    with TestClient(app) as c:
        eid = _market_event(db, THREE)
        sid = c.post("/api/intel/sources", json={"name": "Forum A", "type": "forum"}).json()["id"]
        r = c.post(f"/api/intel/sources/{sid}/count", json={"published_total": 12})
        assert r.status_code == 200 and r.json()["completeness"]["counts"] == 1
        assert c.post(f"/api/intel/sources/{sid}/count", json={"published_total": -2}).status_code == 422
        assert c.post("/api/intel/sources/999/count", json={"published_total": 2}).status_code == 422
        b = {"event_id": eid, "side": "home", "kind": "news", "happened_on": NOW.date().isoformat(), "source_type": "news", "source": "Paper", "text": "Pitch frozen"}
        assert c.post("/api/intel/teams", json=b).status_code == 200
        assert c.post("/api/intel/teams", json={**b, "reliability": "confirmed"}).status_code == 422
        p = c.get("/api/intel/players").json()
        assert p["with_news"] == 1 and p["events"][0]["news"]["home"][0]["text"] == "Pitch frozen" and set(p["news_kinds"]) == set(team_news.KINDS)
        assert len(c.get("/api/intel/coverage").json()["rows"]) == 7
