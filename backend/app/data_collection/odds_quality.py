"""ODDS_DATA_QUALITY: what is known about every AdmiralBet price, and what is wrong with it.

Every price gets exactly one status:

  VERIFIED    read from an API whose contract test passed with the user's own key, still fresh, no problem found
  MANUAL      typed or pasted by the user from the site, still fresh, no problem found
  UNVERIFIED  the source is unknown or not confirmed, or the price contradicts the rest of the offer
  STALE       older than the limit, withdrawn, contradicted by the user's later check, or the match has started
  SIMULATED   test data. Never a real price, whatever else is true about it
  MISSING     there is no price

Only VERIFIED and MANUAL prices can take part in a recommendation, a ticket or a paper bet. The others are shown with
the reason. The status is computed from stored facts at the moment of reading: a price that was fresh yesterday is stale
today without anything being rewritten.

A market is compared with a model only when its prices belong together: every selection present, seen within
ALIGN_MINUTES of each other, and the inverse odds adding up to at least 1. Otherwise its margin belongs to an offer that never
existed, and removing it would produce an invented probability.

Nothing here downloads anything, places a bet or changes a stored price.
"""
from __future__ import annotations

import difflib
import json
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from functools import lru_cache

from ..core.audit import audit
from ..db import Database, utcnow
from ..domain import COMPLETE_MARKETS, MARKETS, OfferedOdd
from ..value_detection.devig import fair_probabilities
from .sports_data.names import canonical_team, load_user_aliases, normalize

VERIFIED, MANUAL, UNVERIFIED, STALE, SIMULATED, MISSING = "VERIFIED", "MANUAL", "UNVERIFIED", "STALE", "SIMULATED", "MISSING"
STATUSES = (VERIFIED, MANUAL, UNVERIFIED, STALE, SIMULATED, MISSING)
USABLE = frozenset({VERIFIED, MANUAL})

DEFINITIONS = {
    VERIFIED: "Read from an API that passed the contract test with your own key. Fresh and without a detected problem.",
    MANUAL: "Entered by you from the AdmiralBet site. Fresh and without a detected problem.",
    UNVERIFIED: "The source is not confirmed, or the price contradicts the rest of the offer. Not used for a recommendation.",
    STALE: "Older than the limit in Settings, withdrawn, contradicted by your later check, or the match has started.",
    SIMULATED: "Test data. Never counted as a real price and never used for a recommendation, a ticket or a paper bet.",
    MISSING: "No AdmiralBet price is stored for the match.",
}

ALIGN_MINUTES = 30.0           # selections of one market must have been seen within this time of each other
DUPLICATE_DAYS = 3.0           # the same home and away team this close together is one match
SIMILAR_H = 2.0                # differently named teams are compared only when the kick-offs are this close
SIMILAR_NAMES = 0.7            # on 530,920 pairs of different real matches of one day this confuses 1 (0.6: 23)
SWAP_MIN_GAP = 0.12            # a selection this far from the other bookmakers is checked for swapped sides
FAR_FROM_MARKET_EV = 0.15      # the paper rules treat a larger difference as a price error as well
SIM_SOURCE = "simulated_import"

ISSUES = {
    "stale": "Price older than the limit",
    "withdrawn": "Selection no longer on offer",
    "duplicate_event": "The same match is stored more than once",
    "possible_duplicate": "Two matches at the same time with similar names",
    "event_mapping": "The match is linked to the statistics on similar names only",
    "selection_mapping": "The prices fit the market only with the sides swapped",
    "incomplete_market": "Not every selection of the market has a price",
    "impossible_odds": "The prices contradict each other",
    "time_misaligned": "Prices of one market were seen at different times",
    "after_kickoff": "Price seen at or after the start of the match",
    "start_moved": "The kick-off time changed after the price was seen",
    "published_vs_available": "The price at AdmiralBet differed from the stored one",
    "far_from_market": "Price far above the other bookmakers: more likely an error than value",
}


@lru_cache(maxsize=20_000)
def _dt(s) -> datetime:
    d = s if isinstance(s, datetime) else datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _iso(d: datetime) -> str:
    return d.astimezone(timezone.utc).isoformat()


@dataclass
class PriceQuality:
    market: str
    selection: str
    line: float | None
    odds: float
    status: str
    origin: str
    source: str
    bookmaker: str
    snapshot_id: int
    response_id: str | None
    captured_at: str               # first time this price was seen
    seen_at: str                   # last time it was seen on offer
    source_ts: str | None          # the provider's own time of the change
    age_hours: float
    availability: str              # on offer | withdrawn | changed | not available
    reasons: list[str] = field(default_factory=list)

    @property
    def usable(self) -> bool:
        return self.status in USABLE


@dataclass
class MarketQuality:
    market: str
    line: float | None
    complete: bool
    gap_minutes: float             # between the oldest and the newest selection
    inverse_sum: float | None      # None when incomplete
    comparable: bool               # a fair probability may be computed from it
    problems: list[str] = field(default_factory=list)


@dataclass
class EventQuality:
    event_id: int
    status: str                                    # best status among its prices
    prices: dict[tuple, PriceQuality]              # (market, selection, line)
    markets: dict[tuple, MarketQuality]            # (market, line)
    issues: list[dict]
    age_hours: float | None                        # of the freshest price that can still be used, else the freshest of all

    def offered(self) -> list[OfferedOdd]:
        """The offer for the value engine: every price still on offer, with its status, time and origin."""
        return [OfferedOdd(p.market, p.selection, p.line, p.odds, status=p.status, seen_at=p.seen_at, origin=p.origin,
                           reason="; ".join(p.reasons) or None, snapshot_id=p.snapshot_id)
                for p in self.prices.values() if p.availability != "withdrawn"]

    def to_dict(self) -> dict:
        return {"event_id": self.event_id, "status": self.status, "age_hours": self.age_hours, "issues": self.issues,
                "prices": [asdict(p) for p in self.prices.values()], "markets": [asdict(m) for m in self.markets.values()]}


# ------------------------------------------------------------------------------------------------ sources
def provider_confirmed(db: Database, provider: str | None) -> bool:
    """True when the newest contract test of this provider passed with the user's key and the user has not since said that
    the sample prices differ from the site. Documentation or a price list of the provider is not a confirmation."""
    if not provider:
        return False
    rows = {r["kind"]: r for r in db.query("SELECT * FROM provider_contracts WHERE provider=? ORDER BY id", (provider,))}
    c, conf = rows.get("contract"), rows.get("confirmation")
    if not c or not c["ok"]:
        return False
    return not (conf and not conf["ok"] and (conf["ref_id"] or 0) >= c["id"])


def _last_rows(db: Database, event_id: int) -> dict[tuple, dict]:
    """The newest row of every selection. A simulated row counts only where no real price of the market exists."""
    real: dict[tuple, dict] = {}
    sim: dict[tuple, dict] = {}
    for r in db.query("SELECT * FROM odds_snapshots WHERE event_id=? AND validation_status='valid' ORDER BY captured_at, id",
                      (event_id,)):
        (sim if r["origin"] == "simulated" else real)[(r["market"], r["selection"], r["line"])] = r
    markets = {(k[0], k[2]) for k in real}
    return {**{k: r for k, r in sim.items() if (k[0], k[2]) not in markets}, **real}


# ------------------------------------------------------------------------------------------------ one match
def assess(db: Database, event: dict, *, now: datetime | None = None, max_age_h: float | None = None,
           reference: dict | None = None) -> EventQuality:
    """Status of every stored price of a match and every problem found. `reference`: the consensus of other bookmakers
    (archive.consensus), used only to recognise swapped sides and prices far from the market."""
    from .admiralbet.importer import _market_checks
    now = now or datetime.now(timezone.utc)
    max_age_h = float(db.get_settings()["decision.max_odds_age_hours"]) if max_age_h is None else float(max_age_h)
    start = _dt(event["start_time"])
    label = event.get("label") or f"{event['home']} - {event['away']}"
    rows = _last_rows(db, event["id"])
    issues: list[dict] = []

    def issue(code: str, detail: str, level: str = "error", market: str | None = None, line=None) -> None:
        issues.append({"event_id": event["id"], "event": label, "code": code, "title": ISSUES[code], "level": level,
                       "detail": detail, "market": market, "line": line})

    checks = {r["snapshot_id"]: r for r in db.query("SELECT * FROM price_checks WHERE event_id=? ORDER BY id", (event["id"],))}
    confirmed: dict = {}
    prices: dict[tuple, PriceQuality] = {}
    for key, r in rows.items():
        seen = _dt(r["last_seen_at"] or r["captured_at"])
        age = (now - seen).total_seconds() / 3600
        why, availability = [], "withdrawn" if r["withdrawn_at"] else "on offer"
        tag = _tag(*key)
        ck = checks.get(r["id"])
        if ck and _dt(ck["checked_at"]) >= seen and ck["outcome"] != "same":
            availability = "changed" if ck["outcome"] == "changed" else "not available"
            why.append(f"you checked it at {ck['checked_at'][:16]}: "
                       + (f"the site showed {ck['actual_odds']:g}" if ck["outcome"] == "changed" else "not on offer"))
            issue("published_vs_available", f"{tag}: stored {r['odds']:g}, " + why[-1], "warning", key[0], key[2])
        if seen >= start:
            issue("after_kickoff", f"{tag} @ {r['odds']:g} seen {_iso(seen)[:16]}, kick-off {_iso(start)[:16]} UTC", market=key[0], line=key[2])
        if r["origin"] == "simulated":
            status = SIMULATED
            why.insert(0, "simulated test data, not a real price")
        elif r["withdrawn_at"]:
            status = STALE
            why.insert(0, f"withdrawn from the offer at {r['withdrawn_at'][:16]}")
        elif why:
            status = STALE
        elif seen >= start:
            status, why = UNVERIFIED, ["seen at or after the start of the match"]
        elif now >= start:
            status, why = STALE, ["the match has started"]
        elif age > max_age_h:
            status, why = STALE, [f"last seen {age:.0f} h ago (limit {max_age_h:g} h)"]
        elif r["origin"] == "feed":
            p = r["provider"] or r["source"]
            if p not in confirmed:
                confirmed[p] = provider_confirmed(db, p)
            status = VERIFIED if confirmed[p] else UNVERIFIED
            if not confirmed[p]:
                why = [f"{p} has not passed the contract test with your key"]
        elif r["origin"] == "manual":
            status = MANUAL
        else:
            status, why = UNVERIFIED, ["the origin of this price is not known"]
        prices[key] = PriceQuality(*key, float(r["odds"]), status, r["origin"], r["source"], r["bookmaker"], r["id"],
                                   r["response_id"], r["captured_at"], _iso(seen), r["source_ts"], round(age, 2),
                                   availability, why)

    markets = _markets(prices)
    current = {k: p for k, p in prices.items() if p.availability != "withdrawn"}
    groups: dict[tuple, dict[str, float]] = {}
    for (m, s, ln), p in current.items():
        groups.setdefault((m, ln), {})[s] = p.odds
    bad, found = _market_checks(label, {k: v for k, v in groups.items() if k[0] in MARKETS})
    for i in found:
        if i.level == "error":
            m, _, ln = (i.market or "").partition(" ")
            issue("impossible_odds", i.message, market=m, line=float(ln) if ln else None)
    for (m, ln) in bad:
        _block(prices, markets, m, ln, "the prices of this market contradict each other")
    _against_reference(prices, markets, groups, reference, issue)

    for (m, ln), q in markets.items():
        if not q.complete and m in COMPLETE_MARKETS:
            have = {s for (mm, s, l2), p in current.items() if (mm, l2) == (m, ln)}
            lost = [s for s in MARKETS[m]["selections"] if s not in have]
            if have:
                issue("incomplete_market", f"{_tag(m, None, ln)}: no price for {', '.join(lost)}", "warning", m, ln)
        elif q.gap_minutes > ALIGN_MINUTES:
            issue("time_misaligned", f"{_tag(m, None, ln)}: prices seen {q.gap_minutes:.0f} min apart (limit "
                                     f"{ALIGN_MINUTES:g})", market=m, line=ln)
    old = [p for p in prices.values() if p.status == STALE and p.availability == "on offer" and now < start]
    if old:
        issue("stale", f"{len(old)} of {len(prices)} prices are older than {max_age_h:g} h (oldest "
                       f"{max(p.age_hours for p in old):.0f} h)", "warning")
    gone = sum(p.availability == "withdrawn" for p in prices.values())
    if gone:
        issue("withdrawn", f"{gone} selection(s) are no longer on offer", "info")
    if prices:
        newest = max(_dt(p.seen_at) for p in prices.values())
        for h in db.query("SELECT * FROM event_start_history WHERE event_id=? ORDER BY id", (event["id"],)):
            if _dt(h["changed_at"]) > newest and abs(_dt(h["old_start"]) - _dt(h["new_start"])) > timedelta(minutes=1):
                issue("start_moved", f"from {h['old_start'][:16]} to {h['new_start'][:16]} UTC: check the prices again", "warning")
    issues += _identity_issues(db, event, label)
    status = next((s for s in STATUSES if any(p.status == s for p in prices.values())), MISSING)
    fresh = [p.age_hours for p in prices.values() if p.usable] or [p.age_hours for p in prices.values()]
    return EventQuality(event["id"], status, prices, markets, issues, round(min(fresh), 1) if fresh else None)


def _tag(market: str, selection: str | None, line) -> str:
    return " ".join(x for x in (market, selection, None if line is None else f"{line:g}") if x)


def _markets(prices: dict[tuple, PriceQuality]) -> dict[tuple, MarketQuality]:
    by: dict[tuple, dict[str, PriceQuality]] = {}
    for (m, s, ln), p in prices.items():
        if p.availability != "withdrawn":
            by.setdefault((m, ln), {})[s] = p
        else:
            by.setdefault((m, ln), {})
    out = {}
    for (m, ln), sel in by.items():
        complete = m in MARKETS and set(sel) == set(MARKETS[m]["selections"])
        seen = [_dt(p.seen_at) for p in sel.values()]
        gap = (max(seen) - min(seen)).total_seconds() / 60 if seen else 0.0
        inv = sum(1 / p.odds for p in sel.values()) if complete and m in COMPLETE_MARKETS else None
        q = MarketQuality(m, ln, complete, round(gap, 1), None if inv is None else round(inv, 5), False)
        if not complete:
            q.problems.append("not every selection has a price")
        if gap > ALIGN_MINUTES:
            q.problems.append(f"prices seen {gap:.0f} min apart")
        if inv is not None and inv < 1.0 - 1e-9:
            q.problems.append(f"inverse odds add up to {inv:.3f}, below 1")
        q.comparable = not q.problems
        out[(m, ln)] = q
    return out


def _block(prices, markets, market: str, line, why: str) -> None:
    """The prices of a market that contradicts itself are kept and shown, but not trusted."""
    q = markets.get((market, line))
    if q:
        q.comparable = False
        q.problems.append(why)
    for (m, _, ln), p in prices.items():
        if (m, ln) == (market, line) and p.usable:
            p.status = UNVERIFIED
            p.reasons.append(why)


def _against_reference(prices, markets, groups, reference: dict | None, issue) -> None:
    cons = (reference or {}).get("consensus") or {}
    for (m, ln), swap in [(("1X2", None), {"1": "2", "X": "X", "2": "1"})] + \
                         [((m, ln), {"O": "U", "U": "O"}) for (m, ln) in groups if m == "OU"]:
        odds = groups.get((m, ln)) or {}
        ref = {s: cons.get((m, s, ln)) for s in swap}
        q = markets.get((m, ln))
        if set(odds) != set(swap) or not all(ref.values()) or not q or not q.comparable:
            continue
        fair = dict(zip(swap, fair_probabilities([odds[s] for s in swap])))
        d = max(abs(fair[s] - ref[s]["prob"]) for s in swap)
        ds = max(abs(fair[swap[s]] - ref[s]["prob"]) for s in swap)
        if d > SWAP_MIN_GAP and ds < d / 3:
            issue("selection_mapping", f"{_tag(m, None, ln)}: {d * 100:.0f} points from the other bookmakers, "
                                       f"{ds * 100:.0f} with the sides swapped", market=m, line=ln)
            _block(prices, markets, m, ln, "the sides look swapped compared with the other bookmakers")
            continue
        for s in swap:
            ev = odds[s] * ref[s]["prob"] - 1
            if ev > FAR_FROM_MARKET_EV:
                issue("far_from_market", f"{_tag(m, s, ln)} @ {odds[s]:g}: {ev:+.0%} against {ref[s]['n_books']} other "
                                         "bookmakers", "warning", m, ln)


# ------------------------------------------------------------------------------------------------ identity of a match
_CANON: dict = {"aliases": None, "names": {}}


def _canon(name: str, aliases: dict) -> str:
    """canonical_team with a memory: a day has hundreds of matches and each is compared with all others."""
    if _CANON["aliases"] != aliases:
        _CANON.update(aliases=dict(aliases), names={})
    known = _CANON["names"]
    if name not in known:
        known[name] = canonical_team(name, aliases)
    return known[name]


@lru_cache(maxsize=50_000)
def _names_alike(x: str, y: str) -> bool:
    # the full names as well: an alias ("wolves") no longer resembles another spelling of the same team
    return any(p and q and (p == q or p.startswith(q) or q.startswith(p) or difflib.SequenceMatcher(None, p, q).ratio() >= SIMILAR_NAMES)
               for p, q in ((canonical_team(x), canonical_team(y)), (normalize(x), normalize(y))))


def _identity(ev: dict, aliases: dict) -> set[tuple]:
    out = {("names", _canon(ev["home"], aliases), _canon(ev["away"], aliases))}
    if ev.get("d_home"):
        out.add(("dataset", ev.get("d_league"), ev["d_home"], ev["d_away"]))
    return out


def _near(db: Database, ev: dict) -> list[dict]:
    lo, hi = (_iso(_dt(ev["start_time"]) + timedelta(days=s * DUPLICATE_DAYS)) for s in (-1, 1))
    return db.query("SELECT e.*, m.league d_league, m.home d_home, m.away d_away, m.match_info_json d_info FROM events e LEFT JOIN "
                    "event_mapping m ON m.event_id=e.id WHERE e.sport=? AND e.start_time BETWEEN ? AND ? ORDER BY e.id",
                    (ev["sport"], lo, hi))


def same_match(db: Database, event_id: int, near: list[dict] | None = None) -> set[int]:
    """Ids of every stored event that is the same real match as this one (itself included): the same home and away team, by
    name or by their identity in the results data, at most DUPLICATE_DAYS apart."""
    if near is None:
        ev = db.one("SELECT * FROM events WHERE id=?", (event_id,))
        if not ev:
            return {event_id}
        near = _near(db, ev)
    aliases = load_user_aliases().get("teams", {})
    keys = {e["id"]: _identity(e, aliases) for e in near}
    group, todo = {event_id}, [event_id]
    while todo:
        mine = keys.get(todo.pop(), set())
        for i, k in keys.items():
            if i not in group and k & mine:
                group.add(i)
                todo.append(i)
    return group


def look_alike(a: dict, b: dict) -> bool:
    """Two matches that may be one under different names: kick-offs at most SIMILAR_H apart and both team names similar.
    Not enough to merge them, enough not to combine or count them as two independent matches."""
    if abs(_dt(a["start_time"]) - _dt(b["start_time"])) > timedelta(hours=SIMILAR_H):
        return False
    return _names_alike(a["home"], b["home"]) and _names_alike(a["away"], b["away"])


def _identity_issues(db: Database, event: dict, label: str) -> list[dict]:
    out = []

    def add(code, detail, level="warning"):
        out.append({"event_id": event["id"], "event": label, "code": code, "title": ISSUES[code], "level": level,
                    "detail": detail, "market": None, "line": None})
    near = _near(db, event)
    me = next((e for e in near if e["id"] == event["id"]), None)
    if me is None:
        return out
    same = same_match(db, event["id"], near)
    for e in near:
        if e["id"] == event["id"]:
            continue
        if e["id"] in same:
            add("duplicate_event", f"also stored as #{e['id']} ({e['home']} - {e['away']}, {e['start_time'][:16]} UTC, {e['source']}); "
                                   "only one of them is analysed")
        elif look_alike(me, e):
            add("possible_duplicate", f"#{e['id']} {e['home']} - {e['away']} ({e['source']}): never combined on a ticket; if it is one "
                                      "match, add the name to the aliases")
    scores = (json.loads(me["d_info"] or "{}") or {}).get("match_scores") if me["d_home"] else None
    if scores and min(scores) < 0.95:
        add("event_mapping", f"{event['home']} = {me['d_home']}, {event['away']} = {me['d_away']} (similarity "
                             f"{min(scores):.2f}): check that these are the same teams")
    return out


def mark_duplicates(db: Database, now: datetime | None = None) -> list[dict]:
    """Decides, for every upcoming match stored more than once, which row is analysed. The others get `duplicate_of` and take
    no part in the analysis, tickets, paper bets or counts. Nothing is deleted or merged, and every change is in the audit log.
    First choice: the row with the most recently seen real AdmiralBet price; then the row with the most sources; then the oldest."""
    now = now or datetime.now(timezone.utc)
    rows = db.query("SELECT e.*, m.league d_league, m.home d_home, m.away d_away, (SELECT MAX(COALESCE(o.last_seen_at, o.captured_at)) "
                    "FROM odds_snapshots o WHERE o.event_id=e.id AND o.origin<>'simulated' AND o.withdrawn_at IS NULL) priced_at, "
                    "(SELECT COUNT(*) FROM event_links l WHERE l.event_id=e.id) links FROM events e LEFT JOIN event_mapping m ON "
                    "m.event_id=e.id WHERE e.status='scheduled' AND e.start_time > ? ORDER BY e.id", (_iso(now),))
    aliases = load_user_aliases().get("teams", {})
    by_key: dict[tuple, list[dict]] = {}
    for e in rows:
        for k in _identity(e, aliases):
            by_key.setdefault((e["sport"], *k), []).append(e)
    parent = {e["id"]: e["id"] for e in rows}

    def root(i):
        while parent[i] != i:
            i = parent[i]
        return i
    for group in by_key.values():
        group = sorted(group, key=lambda e: _dt(e["start_time"]))
        for a, b in zip(group, group[1:]):
            if _dt(b["start_time"]) - _dt(a["start_time"]) <= timedelta(days=DUPLICATE_DAYS):
                parent[root(a["id"])] = root(b["id"])
    groups: dict[int, list[dict]] = {}
    for e in rows:
        groups.setdefault(root(e["id"]), []).append(e)
    changed = []
    for g in groups.values():
        first = min(g, key=lambda e: (e["priced_at"] is None, -_dt(e["priced_at"]).timestamp() if e["priced_at"] else 0, -e["links"], e["id"]))
        for e in g:
            want = None if e["id"] == first["id"] else first["id"]
            if e["duplicate_of"] != want:
                db.execute("UPDATE events SET duplicate_of=? WHERE id=?", (want, e["id"]))
                changed.append({"event_id": e["id"], "match": f"{e['home']} - {e['away']}", "duplicate_of": want})
                audit(db, "event.duplicate", changed[-1], "the same match stored more than once" if want else "no longer a duplicate")
    return changed


# ------------------------------------------------------------------------------------------------ published vs available
def record_check(db: Database, snapshot_id: int, outcome: str, actual_odds: float | None = None, note: str = "") -> dict:
    """The user looked at AdmiralBet and says whether the stored price was really there. Append-only."""
    r = db.one("SELECT * FROM odds_snapshots WHERE id=?", (int(snapshot_id),))
    if not r:
        raise KeyError(snapshot_id)
    if r["origin"] == "simulated":
        raise ValueError("a simulated price cannot be checked against the site")
    if outcome not in ("same", "changed", "not_available"):
        raise ValueError("outcome must be same, changed or not_available")
    if outcome == "changed":
        if actual_odds is None or not 1.0 < float(actual_odds) <= 1000:
            raise ValueError("enter the odds the site showed (above 1.00)")
        if abs(float(actual_odds) - r["odds"]) < 1e-9:
            raise ValueError("the odds are the same as the stored ones")
    cid = db.insert("price_checks", dict(snapshot_id=r["id"], event_id=r["event_id"], checked_at=utcnow(), published_odds=r["odds"],
                                         outcome=outcome, actual_odds=float(actual_odds) if outcome == "changed" else
                                         r["odds"] if outcome == "same" else None, note=(note or "")[:300]))
    return db.one("SELECT * FROM price_checks WHERE id=?", (cid,))


def check_stats(db: Database) -> dict:
    """How often a stored price was really available. Says nothing below 30 checks."""
    rows = db.query("SELECT outcome, published_odds, actual_odds FROM price_checks")
    n = Counter(r["outcome"] for r in rows)
    diff = [r["actual_odds"] / r["published_odds"] - 1 for r in rows if r["actual_odds"]]
    return {"checks": len(rows), "same": n["same"], "changed": n["changed"], "not_available": n["not_available"],
            "mean_difference": round(sum(diff) / len(diff), 5) if len(rows) >= 30 and diff else None,
            "note": None if len(rows) >= 30 else f"Insufficient Data ({len(rows)} of 30 checks)"}


# ------------------------------------------------------------------------------------------------ overview
def usable_event_ids(db: Database, *, now: datetime | None = None, max_age_h: float | None = None, hours: float | None = None) -> set[int]:
    """Upcoming matches with at least one price that can take part in a recommendation."""
    return {i for i, s in event_statuses(db, now=now, max_age_h=max_age_h, hours=hours).items() if s in USABLE}


def event_statuses(db: Database, *, now: datetime | None = None, max_age_h: float | None = None, hours: float | None = None,
                   full: bool = False) -> dict:
    from .archive import consensus
    now = now or datetime.now(timezone.utc)
    max_age_h = float(db.get_settings()["decision.max_odds_age_hours"]) if max_age_h is None else max_age_h
    evs = db.query("SELECT * FROM events WHERE status='scheduled' AND sport='football' AND duplicate_of IS NULL AND start_time > ? AND "
                   "start_time <= ?", (_iso(now), _iso(now + timedelta(hours=hours or 24 * 60))))
    priced = {r["event_id"] for r in db.query("SELECT DISTINCT event_id FROM odds_snapshots")}
    out = {}
    for e in evs:
        if e["id"] in priced:
            q = assess(db, e, now=now, max_age_h=max_age_h, reference=consensus(db, e["id"], now=now))
            out[e["id"]] = q if full else q.status
        elif not full:
            out[e["id"]] = MISSING
    return out


def overview(db: Database, hours: float = 72, now: datetime | None = None) -> dict:
    """Counts by status, every problem found and the definitions, for the next `hours`."""
    now = now or datetime.now(timezone.utc)
    qs = event_statuses(db, now=now, hours=hours, full=True)
    total = db.one("SELECT COUNT(*) n, SUM(source=?) sim FROM events WHERE status='scheduled' AND sport='football' AND duplicate_of IS "
                   "NULL AND start_time > ? AND start_time <= ?", (SIM_SOURCE, _iso(now), _iso(now + timedelta(hours=hours))))
    dup = db.one("SELECT COUNT(*) n FROM events WHERE status='scheduled' AND sport='football' AND duplicate_of IS NOT NULL AND "
                 "start_time > ? AND start_time <= ?", (_iso(now), _iso(now + timedelta(hours=hours))))["n"]
    by_event = Counter(q.status for q in qs.values())
    by_event[MISSING] = total["n"] - len(qs)
    by_price = Counter(p.status for q in qs.values() for p in q.prices.values())
    issues = [i for q in qs.values() for i in q.issues]
    order = {"error": 0, "warning": 1, "info": 2}
    issues.sort(key=lambda i: (order[i["level"]], i["event_id"]))
    return {"module": "ODDS_DATA_QUALITY", "at": _iso(now), "hours": hours, "matches": total["n"], "simulated_matches": total["sim"] or 0,
            "duplicates_hidden": dup, "matches_by_status": {s: by_event[s] for s in STATUSES},
            "prices_by_status": {s: by_price[s] for s in STATUSES if s != MISSING},
            "matches_with_real_price": sum(by_event[s] for s in USABLE), "issues": issues[:200], "issues_total": len(issues),
            "issues_by_code": dict(Counter(i["code"] for i in issues)), "issue_titles": ISSUES, "definitions": DEFINITIONS,
            "checks": check_stats(db), "align_minutes": ALIGN_MINUTES}
