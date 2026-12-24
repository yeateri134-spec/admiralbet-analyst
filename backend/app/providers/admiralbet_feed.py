"""The automatic AdmiralBet odds feed: contract test, refresh within the quota, and an honest status.

States shown to the user:
  UNAVAILABLE  no key, switched off, the contract test has not passed, or the user saw that the prices differ
  CONNECTED    the contract test passed with the user's own key; the user has not compared the sample with the site
  CONFIRMED    the user compared the sample prices with admiralbet.rs and confirmed them
  DEGRADED     it worked before, but the last refresh failed or the prices are old. Waiting for the next day of the
               monthly quota plan is not a fault: the state stays, and `waiting` says until when

Only a CONNECTED/CONFIRMED/DEGRADED feed is ever refreshed. The contract test decides that, not documentation.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Callable

from ..config import APP_VERSION
from ..core import secrets as secrets_mod
from ..data_collection.odds_quality import mark_duplicates
from ..data_collection.archive import dt, iso, resolve_event, set_mapping, store_admiralbet, store_market
from ..data_collection.sports_data.names import league_name, load_user_aliases
from ..db import Database, utcnow
from ..value_detection.devig import overround
from . import oddspapi
from .base import CallMeter, ProviderError, QuotaExceeded, request_usage
from .oddspapi import ADMIRALBET, MAX_TOURNAMENTS, SOURCE, Client

UNAVAILABLE_TEXT = "ADMIRALBET AUTOMATED FEED UNAVAILABLE"
HORIZON_H = 72                      # prices are refreshed for tournaments with a match inside this window
FIXTURES_MAX_AGE_H = 20
CONTRACT_MAX_CALLS = 6
MARGIN_RANGE = (0.0, 0.20)          # a complete 1X2 outside this range is not a believable bookmaker offer
REQUIRED = ("account", "coverage", "markets", "fixtures", "odds", "margin")


def _cache_set(db: Database, key: str, payload) -> None:
    db.execute("INSERT INTO provider_cache(provider, key, fetched_at, payload_json) VALUES (?,?,?,?) ON "
               "CONFLICT(provider, key) DO UPDATE SET fetched_at=excluded.fetched_at, "
               "payload_json=excluded.payload_json", (SOURCE, key, utcnow(), json.dumps(payload)))


def _cache_get(db: Database, key: str) -> tuple[dict | list | None, datetime | None]:
    r = db.one("SELECT fetched_at, payload_json FROM provider_cache WHERE provider=? AND key=?", (SOURCE, key))
    return (json.loads(r["payload_json"]), dt(r["fetched_at"])) if r else (None, None)


# ------------------------------------------------------------------------------------------------ status
def _last_contract(db: Database, kind: str) -> dict | None:
    r = db.one("SELECT * FROM provider_contracts WHERE provider=? AND kind=? ORDER BY id DESC LIMIT 1", (SOURCE, kind))
    if r:
        r["report"] = json.loads(r.pop("report_json"))
        r["ok"] = bool(r["ok"])
    return r


def status(db: Database, settings: dict | None = None, now: datetime | None = None) -> dict:
    s = settings or db.get_settings()
    now = now or datetime.now(timezone.utc)
    key = bool(secrets_mod.get_secret(SOURCE))
    contract, confirm = _last_contract(db, "contract"), _last_contract(db, "confirmation")
    last, _ = _cache_get(db, "last_refresh")
    seen = db.one("SELECT MAX(COALESCE(last_seen_at, captured_at)) t FROM odds_snapshots WHERE provider=?", (SOURCE,))["t"]
    any_seen = db.one("SELECT MAX(COALESCE(last_seen_at, captured_at)) t FROM odds_snapshots")["t"]
    out = {"provider": oddspapi.INFO.name, "bookmaker": ADMIRALBET, "configured": key,
           "enabled": bool(s["providers.oddspapi.enabled"]), "contract": contract, "confirmation": confirm,
           "last_refresh": last, "last_price_at": seen, "last_admiralbet_price_at": any_seen,
           "last_price_source": None, "budget": oddspapi.budget(db, s, now) if key else None, "waiting": None,
           "plan_bookmakers": [x for x in (oddspapi.account_cached(db) or {}).get("bookmakers") or [] if "admiral" not in x]}
    if any_seen:
        out["last_price_source"] = db.one("SELECT source FROM odds_snapshots WHERE COALESCE(last_seen_at, captured_at)=? "
                                          "ORDER BY id DESC LIMIT 1", (any_seen,))["source"]
    reason = None
    if not key:
        reason = "no OddsPapi key stored (Settings, API keys)"
    elif not out["enabled"]:
        reason = "the OddsPapi connector is switched off (Data Providers page)"
    elif contract is None:
        reason = "the contract test with your key has not been run yet (Data Providers page)"
    elif not contract["ok"]:
        reason = "the last contract test failed: " + (contract["report"].get("reason") or "see the report")
    elif confirm and not confirm["ok"] and (confirm["ref_id"] or 0) >= contract["id"]:
        reason = "you reported that the sample prices differ from admiralbet.rs"
    if reason:
        return {**out, "state": "UNAVAILABLE", "text": UNAVAILABLE_TEXT, "reason": reason}
    limit_h = 2 * float(s["automation.feed_hours"] or 12) + 1
    if last and not last.get("ok"):
        return {**out, "state": "DEGRADED", "text": "ADMIRALBET FEED DEGRADED",
                "reason": "the last refresh failed: " + str(last.get("error"))}
    wait = ""
    if last and now - dt(last["at"]) > timedelta(hours=limit_h):
        ago = f"the last refresh was {(now - dt(last['at'])).total_seconds() / 3600:.0f} h ago"
        out["waiting"] = _waits_for_quota(db, s, out["budget"])
        if not out["waiting"]:
            return {**out, "state": "DEGRADED", "text": "ADMIRALBET FEED DEGRADED", "reason": ago}
        wait = f"; {ago}. {out['waiting']}"
    if confirm and confirm["ok"]:
        return {**out, "state": "CONFIRMED", "text": "ADMIRALBET FEED ACTIVE",
                "reason": "contract test passed and sample prices confirmed by you" + wait}
    return {**out, "state": "CONNECTED", "text": "ADMIRALBET FEED CONNECTED",
            "reason": "contract test passed; compare the sample prices with the site to confirm them" + wait}


def _waits_for_quota(db: Database, s: dict, b: dict | None) -> str | None:
    """Why the next refresh waits, when the reason is the plan for the month and not a fault or a used-up quota."""
    if not b or b["exhausted"]:
        return None
    ok, why = oddspapi.may_spend(b, refresh_cost(db, s), "refresh")
    return None if ok or b["remaining"] <= b["reserve"] else why


def reference_books(db: Database, settings: dict) -> tuple[list[str], list[str]]:
    """(read, not covered): the chosen other bookmakers, split by the list the user's own plan names. Without that list all
    are tried, because only the answer of the service can decide."""
    chosen = [x for x in dict.fromkeys(settings["providers.oddspapi.reference_bookmakers"]) if "admiral" not in x]
    plan = (oddspapi.account_cached(db) or {}).get("bookmakers") or []
    return [x for x in chosen if not plan or x in plan], [x for x in chosen if plan and x not in plan]


def usable(db: Database, settings: dict) -> tuple[bool, str]:
    st = status(db, settings)
    return st["state"] != "UNAVAILABLE", st["reason"]


# ------------------------------------------------------------------------------------------------ contract test
def contract_test(db: Database, client: Client | None = None, now: datetime | None = None) -> dict:
    """Proves with the user's own key that AdmiralBet Serbia is really delivered. Uses at most CONTRACT_MAX_CALLS
    requests (normally 4). Stores the result; prices are only shown as a sample, not stored as odds."""
    now = now or datetime.now(timezone.utc)
    s = db.get_settings()
    checks: list[dict] = []
    sample: list[dict] = []

    def add(name, ok, detail):
        checks.append({"name": name, "ok": ok, "detail": detail})
        return ok

    reason = None
    before = request_usage(db, SOURCE)["requests_this_month"]
    try:
        c = client or Client(db, secrets_mod.get_secret(SOURCE) or "", CallMeter(limit=CONTRACT_MAX_CALLS))
        acc = c.account()
        add("account", acc["active"], f"active subscription, {acc['request_limit']} requests per month, "
                                      f"{acc['request_count']} used" if acc["active"] else "no active subscription")
        listed = acc["admiralbet_rs"]
        add("coverage", listed or not acc["bookmakers"],
            f"your plan lists {ADMIRALBET}" if listed else
            "the account response lists no bookmakers; the prices below decide" if not acc["bookmakers"] else
            f"your plan does not list {ADMIRALBET} ({len(acc['bookmakers'])} other bookmakers)")
        index = c.markets("football")
        have = {(m, ln) for m, _, ln in index.values()}
        need = [("1X2", None), ("OU", 2.5), ("BTTS", None), ("DC", None)]
        miss = [m for m, ln in need if (m, ln) not in have]
        add("markets", ("1X2", None) in have, f"{len(index)} outcomes recognised" + (f"; not found: {', '.join(miss)}" if miss else ""))
        fx, bad = c.fixtures("football", now=now)
        up = sorted((f for f in fx if f.start > now), key=lambda f: f.start)
        add("fixtures", bool(up), f"{len(up)} upcoming matches with {ADMIRALBET} odds" + (f", {bad} records discarded" if bad else ""))
        res = oddspapi.resolve_tournaments(c.tournaments("football"), list(s["sources.football_leagues"]),
                                           s["providers.oddspapi.tournament_ids"])
        add("leagues", bool(res["map"]), f"{len(res['map'])} of {len(s['sources.football_leagues'])} chosen leagues "
                                         "recognised" + (f"; not recognised: {', '.join(res['unresolved'])}" if res["unresolved"] else ""))
        if up:
            ours = {v["id"] for v in res["map"].values()}
            counts: dict[int, int] = {}
            for f in up:
                counts[f.tournament_id] = counts.get(f.tournament_id, 0) + 1
            pick = sorted(counts, key=lambda t: (t not in ours, -counts[t]))[:MAX_TOURNAMENTS]
            odds = c.odds(pick, index)
            names = {f.id: f for f in up}
            complete, margins = 0, []
            for o in odds:
                one = {p.selection: p for p in o.prices if p.market == "1X2"}
                if len(one) == 3:
                    complete += 1
                    margins.append(overround([one[k].odds for k in ("1", "X", "2")]))
                    f = names.get(o.fixture_id)
                    if f and len(sample) < 5:
                        sample.append({"match": f"{f.home} - {f.away}", "league": f.tournament, "country": f.category,
                                       "start_time": iso(f.start), "prices": {k: one[k].odds for k in ("1", "X", "2")},
                                       "changed_at": one["1"].changed_at, "url": o.url, "margin": round(margins[-1], 4)})
            add("odds", complete > 0, f"{len(odds)} matches answered under the name {ADMIRALBET}, {complete} with a "
                                      "complete 1X2 on offer")
            lo, hi = MARGIN_RANGE
            ok = bool(margins) and all(lo < m < hi for m in margins)
            add("margin", ok, f"1X2 margin {min(margins):.1%} to {max(margins):.1%}" if margins else "no complete 1X2 to check")
    except ProviderError as e:
        reason = str(e)
        add("request", False, reason)
    by = {x["name"]: x["ok"] for x in checks}
    ok = all(by.get(k) for k in REQUIRED)
    if not ok and reason is None:
        bad_check = next((x for x in checks if not x["ok"] and x["name"] in REQUIRED), None)
        reason = bad_check["detail"] if bad_check else "the test could not be completed (no upcoming match to test with)"
    rep = {"checks": checks, "sample": sample if ok else sample[:5], "reason": None if ok else reason,
           "requests_used": request_usage(db, SOURCE)["requests_this_month"] - before,
           "note": "Compare the sample with the prices on admiralbet.rs now. Prices move: a small difference in one "
                   "price is normal, different matches or a whole different level are not."}
    rid = db.insert("provider_contracts", dict(at=utcnow(), provider=SOURCE, kind="contract", ok=int(ok),
                                               app_version=APP_VERSION, ref_id=None, report_json=json.dumps(rep)))
    return {"id": rid, "ok": ok, "report": rep}


def confirm(db: Database, contract_id: int, matches: bool, note: str = "") -> dict:
    """The user's own comparison of the sample with the site. Only the newest passed contract test can be confirmed."""
    c = _last_contract(db, "contract")
    if not c or c["id"] != contract_id or not c["ok"]:
        raise ValueError("only the newest contract test that passed can be confirmed")
    db.insert("provider_contracts", dict(at=utcnow(), provider=SOURCE, kind="confirmation", ok=int(matches),
                                         app_version=APP_VERSION, ref_id=contract_id,
                                         report_json=json.dumps({"note": note[:500]})))
    return status(db)


# ------------------------------------------------------------------------------------------------ refresh
def closing_targets(db: Database, settings: dict, now: datetime | None = None) -> list[dict]:
    """Matches with an open paper bet inside the closing window whose AdmiralBet price has not been seen there yet."""
    now = now or datetime.now(timezone.utc)
    gap = timedelta(minutes=float(settings["settlement.max_closing_gap_minutes"]))
    rows = db.query("SELECT e.id, e.start_time, l.provider_event_id fixture_id, (SELECT MAX(COALESCE(o.last_seen_at, "
                    "o.captured_at)) FROM odds_snapshots o WHERE o.event_id=e.id) seen FROM events e JOIN event_links l "
                    "ON l.event_id=e.id AND l.provider=? WHERE e.status='scheduled' AND e.start_time > ? AND "
                    "e.start_time <= ? AND EXISTS (SELECT 1 FROM paper_bets p WHERE p.event_id=e.id AND p.status='open')",
                    (SOURCE, iso(now), iso(now + gap)))
    return [r for r in rows if not r["seen"] or dt(r["seen"]) < dt(r["start_time"]) - gap]


def due(db: Database, settings: dict, now: datetime | None = None) -> tuple[str | None, str]:
    """(purpose, reason): 'closing' | 'refresh' | None."""
    now = now or datetime.now(timezone.utc)
    ok, why = usable(db, settings)
    if not ok:
        return None, why
    b = oddspapi.budget(db, settings, now)
    t = closing_targets(db, settings, now)
    if t:
        ok, why = oddspapi.may_spend(b, 1, "closing")
        return ("closing", f"{len(t)} match(es) with an open paper bet need the closing price") if ok else (None, why)
    last, _ = _cache_get(db, "last_refresh")
    hours = float(settings["automation.feed_hours"])
    if last:
        wait = dt(last["at"]) + timedelta(hours=hours if last.get("ok") else min(hours, 2.0)) - now
        if wait.total_seconds() > 60:
            return None, f"next refresh in {wait.total_seconds() / 3600:.1f} h"
    need = refresh_cost(db, settings)
    ok, why = oddspapi.may_spend(b, need, "refresh")
    return ("refresh", f"refresh of AdmiralBet prices, about {need} request(s); {why}") if ok else (None, why)


def refresh_cost(db: Database, settings: dict) -> int:
    n_books = 1 + len(reference_books(db, settings)[0])
    fx, at = _cache_get(db, "fixtures")
    fresh = at is not None and datetime.now(timezone.utc) - at < timedelta(hours=FIXTURES_MAX_AGE_H)
    tids = _targets(fx or [], datetime.now(timezone.utc), HORIZON_H) if fresh else None
    n = len(tids) if tids is not None else len(settings["sources.football_leagues"])
    return -(-n // MAX_TOURNAMENTS) * n_books + (0 if fresh else 1)


def _targets(fx: list[dict], now: datetime, horizon_h: float) -> list[int]:
    cnt: dict[int, int] = {}
    for f in fx:
        if now < dt(f["start"]) <= now + timedelta(hours=horizon_h):
            cnt[f["tournament_id"]] = cnt.get(f["tournament_id"], 0) + 1
    return sorted(cnt, key=lambda t: -cnt[t])


def refresh(db: Database, *, purpose: str = "refresh", mapper=None, client: Client | None = None,
            now: datetime | None = None, log: Callable = print) -> dict:
    """One refresh of AdmiralBet prices for the chosen leagues. Raises ProviderError when nothing could be read; the
    failure is also remembered, so that the status shows it."""
    now = now or datetime.now(timezone.utc)
    s = db.get_settings()
    ok, why = usable(db, s)
    if not ok:
        return {"skipped": f"{UNAVAILABLE_TEXT}: {why}"}
    try:
        out = _refresh(db, s, purpose, mapper, client, now, log)
    except ProviderError as e:
        _cache_set(db, "last_refresh", {"at": iso(now), "ok": False, "error": str(e), "purpose": purpose})
        raise
    if not out.get("skipped"):
        _cache_set(db, "last_refresh", {"at": iso(now), "ok": True, "purpose": purpose,
                                        **{k: out[k] for k in ("matches", "new_prices", "unchanged_prices", "withdrawn",
                                                               "rejected", "requests", "books", "book_issues")}})
    return out


def _refresh(db, s, purpose, mapper, client, now, log) -> dict:
    b = oddspapi.budget(db, s, now)
    ok, why = oddspapi.may_spend(b, 1, "closing" if purpose == "closing" else "manual")
    if not ok:
        raise QuotaExceeded(why)
    meter = CallMeter(limit=min(b["remaining"], int(s["providers.oddspapi.max_calls_per_run"])))
    c = client or Client(db, secrets_mod.get_secret(SOURCE) or "", meter)
    if purpose != "closing":
        c.account()                     # free of quota; keeps the budget honest when the key is used elsewhere too
    index = c.markets("football")
    res = oddspapi.resolve_tournaments(c.tournaments("football"), list(s["sources.football_leagues"]),
                                       s["providers.oddspapi.tournament_ids"])
    code_of = {v["id"]: k for k, v in res["map"].items()}
    out = {"purpose": purpose, "matches": 0, "new_events": 0, "linked": 0, "moved": [], "new_prices": 0,
           "unchanged_prices": 0, "withdrawn": 0, "rejected": 0, "reference_prices": 0, "books": {}, "book_issues": [],
           "unmapped": [], "issues": [],
           "unresolved_leagues": res["unresolved"], "requests": 0}
    fx, at = _cache_get(db, "fixtures")
    if fx is None or now - at > timedelta(hours=FIXTURES_MAX_AGE_H):
        found, bad = c.fixtures("football", now=now)
        fx = [{"id": f.id, "tournament_id": f.tournament_id, "start": iso(f.start), "home": f.home, "away": f.away}
              for f in found if f.tournament_id in code_of]
        _cache_set(db, "fixtures", fx)
        out["fixtures_listed"], out["fixtures_discarded"] = len(found), bad
    fx = [f for f in fx if f["tournament_id"] in code_of]
    by_id = {f["id"]: f for f in fx}
    if purpose == "closing":
        want = {t["fixture_id"] for t in closing_targets(db, s, now)}
        tids = sorted({by_id[i]["tournament_id"] for i in want if i in by_id})
    else:
        tids = _targets(fx, now, HORIZON_H)
    if not tids:
        out["note"] = f"no match of the chosen leagues with AdmiralBet odds in the next {HORIZON_H} h"
        out["requests"] = meter.used
        return out
    aliases = load_user_aliases().get("teams", {})
    others, missing = ([], []) if purpose == "closing" else reference_books(db, s)
    out["books"] = {x: 0 for x in others}
    out["book_issues"] = [f"{x}: not covered by your OddsPapi plan, so no request was spent on it" for x in missing]
    events: dict[str, tuple[int, str, datetime]] = {}
    # AdmiralBet first in every league: when a limit is reached, only a reference bookmaker can be missing
    for book in [ADMIRALBET] + others:
        for i in range(0, len(tids), MAX_TOURNAMENTS):
            batch = tids[i:i + MAX_TOURNAMENTS]
            try:
                got = c.odds(batch, index, book)
            except ProviderError as e:
                if book == ADMIRALBET:
                    raise
                out["book_issues"].append(f"{book}: {e}")          # a reference source never stops the feed
                continue
            at_call = iso(datetime.now(timezone.utc) if client is None else now)
            for o in got:
                f = by_id.get(o.fixture_id)
                if f is None or o.status_id not in (0, None):
                    continue
                start = o.start or dt(f["start"])
                if o.fixture_id not in events:
                    code = code_of[f["tournament_id"]]
                    mapping, note = mapper.football({"league": code, "home": f["home"], "away": f["away"]}) \
                        if mapper else (None, "no local results")
                    r = resolve_event(db, SOURCE, o.fixture_id, sport="football", league=league_name(code),
                                      home=f["home"], away=f["away"], start=start, mapping=mapping,
                                      authoritative_time=True, aliases=aliases)
                    if mapping:
                        set_mapping(db, r["event_id"], mapping)
                    else:
                        out["unmapped"].append(f"{f['home']} - {f['away']}: {note}")
                    label = f"{f['home']} - {f['away']}"
                    events[o.fixture_id] = (r["event_id"], label, start)
                    out["new_events"] += r["created"]
                    out["linked"] += not r["created"]
                    if r["moved"]:
                        out["moved"].append({"event_id": r["event_id"], "match": label, **r["moved"]})
                eid, label, start = events[o.fixture_id]
                rows = [{"market": p.market, "selection": p.selection, "line": p.line, "odds": p.odds,
                         "source_ts": p.changed_at} for p in o.prices]
                if book == ADMIRALBET:
                    r = store_admiralbet(db, eid, label, rows, provider=SOURCE, bookmaker=ADMIRALBET,
                                         captured_at=at_call, start=start, response_id=o.fixture_id)
                    out["matches"] += 1
                    out["new_prices"] += r["new"]
                    out["unchanged_prices"] += r["unchanged"]
                    out["withdrawn"] += r["withdrawn"]
                    out["rejected"] += r["rejected"]
                    out["issues"] += [f"{label}: {x}" for x in r["issues"]]
                elif rows:
                    out["reference_prices"] += store_market(db, eid, provider=SOURCE, bookmaker=book, prices=rows,
                                                            seen_at=at_call, response_id=o.fixture_id)["new"]
                    out["books"][book] += 1
    out["requests"] = meter.used
    out["book_issues"] = out["book_issues"][:10]
    out["issues"] += out["book_issues"]
    out["duplicates"] = mark_duplicates(db, now)
    out["issues"] = out["issues"][:30]
    log(f"AdmiralBet feed: {out['matches']} matches, {out['new_prices']} new prices, {out['unchanged_prices']} unchanged, "
        f"{out['withdrawn']} withdrawn, {out['rejected']} rejected; {out['requests']} request(s)")
    return out
