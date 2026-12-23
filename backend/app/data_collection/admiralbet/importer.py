"""Checked import of AdmiralBet odds that the user copied from admiralbet.rs (quant audit phase 2, finding M6).

    parse -> check -> preview (nothing written)  |  commit (valid markets written + one import_log record)

What is checked, and what happens:

* row level (error, row dropped): unknown sport / market / selection, missing teams, unreadable time, odds outside
  (1, 1000], a `seen_at` time in the future or more than 24 h old, a price seen at or after the start;
* event level (error, every row of the event dropped): the event has already started at import time. Prices are
  pre-match only, and importing them after kick-off could rewrite the closing line of a settled paper bet;
* market level (error, the market of that event is dropped):
    - a complete market whose inverse odds sum to < 1.0 (the prices imply a sure profit: almost certainly a
      copying error), double chance summing to < 2.0;
    - double chance priced at or above one of its own 1X2 outcomes (1X must be shorter than both 1 and X);
    - over/under lines that contradict each other (over 1.5 longer than over 2.5, under 3.5 longer than under 2.5);
    - two rows with the same selection, time and different prices;
* warnings (stored, shown): a complete market with an unusually high margin (sum > 1.25, DC > 2.5), an incomplete
  market (no fair price can be computed from it), very long odds, a start more than 30 days ahead, an identical
  file imported before, a changed start time, the same teams imported for a different start, a probable duplicate
  under slightly different names, home/away swapped.

Event identity: the same sport, the same teams after normalisation (case, diacritics, punctuation, "FC" ...) and a
start within +-2 h is the same event: new prices are attached to it instead of creating a duplicate. For a fixture known
from an automatic source the same two teams within 3 days are enough, also when the names are equal only after the mapping
to the results data. Similar but different names are never merged automatically: they produce a warning.

Kick-off time: an import never changes the time of a fixture that an automatic source knows, and a price seen after that
official time is refused. Otherwise a wrongly typed time could let an in-play price become the closing line.

Test data: an import marked as simulated (the option, or a column `simulated`) is stored with that origin for good. It is
never counted or used as a real price.

Provenance: every stored price points to its import (`odds_snapshots.import_id`); `captured_at` is when the price was
seen on the site (`seen_at` column, default: import time), `collected_at` when it was imported. `import_log` holds the
SHA-256 of the pasted text, the counts and every error and warning, and cannot be edited or deleted.
"""
from __future__ import annotations

import csv
import difflib
import hashlib
import io
import json
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone

from ...db import Database, utcnow
from ...domain import COMPLETE_MARKETS, MARKETS
from ..sports_data.names import canonical_team, load_user_aliases
from ..sports_data.names import normalize as _normalize
from ..odds_quality import DUPLICATE_DAYS, SIM_SOURCE, look_alike, mark_duplicates
from .markets import canonical_market, canonical_selection
from .providers import MODELLED_SPORTS, OTHER_SPORTS, parse_time

SOURCE = "admiralbet_manual"
BOOK_SUM_MIN = 1.0          # complete market: below -> sure profit implied -> copying error -> rejected
BOOK_SUM_WARN = 1.25        # complete market: above -> unusually high margin -> warning
DC_SUM_MIN, DC_SUM_WARN = 2.0, 2.5
LONG_ODDS_WARN = 50.0
SAME_EVENT_WINDOW_H = 2.0
SIMILAR_EVENT_WINDOW_H = 48.0
NAME_SIMILARITY_WARN = 0.8
MAX_FUTURE_DAYS = 30
MAX_SEEN_AGE_H = 24.0
MAX_ROWS = 5000


class ImportError_(ValueError):
    """The input cannot be read at all (not a per-row problem)."""


@dataclass
class Issue:
    level: str                    # error | warning
    message: str
    row: int | None = None
    event: str | None = None
    market: str | None = None


@dataclass
class Row:
    row: int
    sport: str
    league: str | None
    start: datetime
    home: str
    away: str
    market: str
    selection: str
    line: float | None
    odds: float
    seen_at: datetime
    extra: dict = field(default_factory=dict)
    simulated: bool = False

    @property
    def event_key(self) -> tuple:
        return (self.sport, normalize(self.home), normalize(self.away), self.start.isoformat())

    @property
    def label(self) -> str:
        return f"{self.home} - {self.away}"


def normalize(name: str) -> str:
    """Team identity for event matching: case, diacritics, punctuation and club suffixes ignored ("F.C." = "FC")."""
    return _normalize(str(name).replace(".", ""))


def _to_utc_iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


def _rows_from_text(text: str, fmt: str) -> list[dict]:
    if fmt == "json":
        try:
            data = json.loads(text)
        except json.JSONDecodeError as e:
            raise ImportError_(f"invalid JSON: {e}") from e
        rows = data if isinstance(data, list) else (data.get("rows", []) if isinstance(data, dict) else [])
        if not all(isinstance(r, dict) for r in rows):
            raise ImportError_("JSON must be a list of objects (or {\"rows\": [...]})")
        return rows
    if fmt != "csv":
        raise ImportError_("format must be csv or json")
    reader = csv.DictReader(io.StringIO(text.strip()))
    need = {"start_time", "home", "away", "selection", "odds"}
    if not reader.fieldnames or not need <= {f.strip() for f in reader.fieldnames if f}:
        raise ImportError_(f"CSV header must contain at least: {', '.join(sorted(need))}")
    return list(reader)


def _parse_row(i: int, r: dict, now: datetime) -> Row:
    if r.get(None):
        raise ValueError("too many columns - use '.' as decimal separator or quote values like \"3,60\"")
    r = {(k or "").strip(): v for k, v in r.items()}
    sport = (str(r.get("sport") or "football")).strip().lower()
    if sport not in MODELLED_SPORTS and sport not in OTHER_SPORTS:
        raise ValueError(f"unsupported sport '{sport}'")
    home, away = str(r.get("home") or "").strip(), str(r.get("away") or "").strip()
    if not home or not away:
        raise ValueError("home and away are required")
    if normalize(home) == normalize(away):
        raise ValueError("home and away are the same team")
    try:
        start = parse_time(r["start_time"])
    except (KeyError, ValueError) as e:
        raise ValueError(f"unreadable start_time '{r.get('start_time')}'") from e
    try:
        odds = float(str(r.get("odds")).replace(",", "."))
    except ValueError as e:
        raise ValueError(f"unreadable odds '{r.get('odds')}'") from e
    if not (odds > 1.0) or odds > 1000:
        raise ValueError(f"invalid odds {odds} (must be > 1.00 and <= 1000)")
    line_raw = r.get("line")
    try:
        line = float(str(line_raw).replace(",", ".")) if line_raw not in (None, "", "nan") else None
    except ValueError as e:
        raise ValueError(f"unreadable line '{line_raw}'") from e
    market = canonical_market(r.get("market")) if r.get("market") else None
    if r.get("market") and market is None:
        raise ValueError(f"unknown market '{r.get('market')}'")
    if market is None and sport != "football":
        market = "ML"
    cs = canonical_selection(market, str(r.get("selection") or ""), line)
    if cs is None:
        raise ValueError(f"cannot interpret selection '{r.get('selection')}' for market '{market or 'auto'}'")
    if start <= now:
        raise ValueError("event has already started: prices can only be imported before the start")
    seen_raw = r.get("seen_at")
    if seen_raw not in (None, ""):
        try:
            seen = parse_time(seen_raw)
        except ValueError as e:
            raise ValueError(f"unreadable seen_at '{seen_raw}'") from e
        if seen > now + timedelta(minutes=2):
            raise ValueError("seen_at is in the future")
        if seen < now - timedelta(hours=MAX_SEEN_AGE_H):
            raise ValueError(f"seen_at is more than {MAX_SEEN_AGE_H:g} h old: import prices soon after you see them")
    else:
        seen = now
    if seen >= start:
        raise ValueError("price seen at or after the start: only pre-match prices are stored")
    extra = {k: r[k] for k in ("surface", "best_of") if r.get(k)}
    sim = str(r.get("simulated") or "").strip().lower() in ("1", "true", "yes", "da", "simulated")
    return Row(i, sport, (str(r.get("league") or "").strip() or None), start, home, away, cs[0], cs[1], cs[2],
               odds, seen, extra, sim)


def _market_checks(ev_label: str, sels: dict[tuple, dict[str, float]]) -> tuple[set, list[Issue]]:
    """sels: (market, line) -> {selection: odds} for ONE event and ONE seen_at time.
    Returns the (market, line) groups to reject and the issues."""
    bad: set = set()
    out: list[Issue] = []
    for (market, line), by in sels.items():
        names = MARKETS[market]["selections"]
        tag = market + (f" {line:g}" if line is not None else "")
        inv = sum(1.0 / o for o in by.values())
        if market == "DC":
            if set(by) == set(names):
                if inv < DC_SUM_MIN - 1e-9:
                    bad.add((market, line))
                    out.append(Issue("error", f"double chance inverse odds sum to {inv:.3f} < 2.0: the prices imply a "
                                              "sure profit, check the copied odds", event=ev_label, market=tag))
                elif inv > DC_SUM_WARN:
                    out.append(Issue("warning", f"double chance margin unusually high (sum {inv:.3f})",
                                     event=ev_label, market=tag))
            one = sels.get(("1X2", None), {})
            for dc, parts in (("1X", ("1", "X")), ("X2", ("X", "2")), ("12", ("1", "2"))):
                if dc in by and any(p in one and by[dc] >= one[p] for p in parts):
                    bad.add((market, line))
                    out.append(Issue("error", f"impossible price: double chance {dc} @ {by[dc]:g} is not shorter than "
                                              f"{' / '.join(f'{p} @ {one[p]:g}' for p in parts if p in one)}",
                                     event=ev_label, market=tag))
            continue
        if market not in COMPLETE_MARKETS:
            continue
        if set(by) != set(names):
            out.append(Issue("warning", f"incomplete market ({len(by)} of {len(names)} selections): no margin check "
                                        "and no fair price from this import alone", event=ev_label, market=tag))
            continue
        if inv < BOOK_SUM_MIN - 1e-9:
            bad.add((market, line))
            out.append(Issue("error", f"inverse odds sum to {inv:.3f} < 1.0: the prices imply a sure profit, check "
                                      "the copied odds", event=ev_label, market=tag))
        elif inv > BOOK_SUM_WARN:
            out.append(Issue("warning", f"margin unusually high (inverse odds sum {inv:.3f} > {BOOK_SUM_WARN})",
                             event=ev_label, market=tag))
    # over/under lines must be ordered: a higher line is harder to go over
    for market in ("OU", "TOTAL"):
        lines = sorted(ln for (m, ln) in sels if m == market and ln is not None)
        for lo, hi in zip(lines, lines[1:]):
            a, b = sels[(market, lo)], sels[(market, hi)]
            if "O" in a and "O" in b and a["O"] > b["O"]:
                bad.update({(market, lo), (market, hi)})
                out.append(Issue("error", f"impossible prices: over {lo:g} @ {a['O']:g} is longer than over {hi:g} @ "
                                          f"{b['O']:g}", event=ev_label, market=market))
            if "U" in a and "U" in b and a["U"] < b["U"]:
                bad.update({(market, lo), (market, hi)})
                out.append(Issue("error", f"impossible prices: under {hi:g} @ {b['U']:g} is longer than under {lo:g} "
                                          f"@ {a['U']:g}", event=ev_label, market=market))
    return bad, out


def _similar(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a, b).ratio()


def _official(db: Database, event_id: int, source: str) -> bool:
    """Is the kick-off of this event known from an automatic source?"""
    return source not in (SOURCE, SIM_SOURCE) or bool(db.one(
        "SELECT 1 FROM event_links WHERE event_id=? AND provider NOT IN (?,?)", (event_id, SOURCE, SIM_SOURCE)))


def _known_fixture(db: Database, sport: str, league: str | None, home: str, away: str, start: datetime, mapper) -> dict | None:
    """The fixture of an automatic source with the same two teams within DUPLICATE_DAYS, by name or by their identity in the
    results data."""
    lo, hi = (_to_utc_iso(start + timedelta(days=s * DUPLICATE_DAYS)) for s in (-1, 1))
    rows = db.query("SELECT e.id, e.sport, e.home, e.away, e.start_time, e.status, e.source, m.league d_league, m.home d_home, "
                    "m.away d_away FROM events e LEFT JOIN event_mapping m ON m.event_id=e.id WHERE e.sport=? AND e.status="
                    "'scheduled' AND e.duplicate_of IS NULL AND e.start_time BETWEEN ? AND ?", (sport, lo, hi))
    aliases = load_user_aliases().get("teams", {})
    me = (canonical_team(home, aliases), canonical_team(away, aliases))
    mapped = mapper.football({"league": league, "home": home, "away": away})[0] if mapper and sport == "football" else None
    hit = [r for r in rows if (canonical_team(r["home"], aliases), canonical_team(r["away"], aliases)) == me
           or (mapped and (r["d_league"], r["d_home"], r["d_away"]) == (mapped["league"], mapped["home"], mapped["away"]))]
    hit = [r for r in hit if _official(db, r["id"], r["source"])]
    return min(hit, key=lambda r: abs(datetime.fromisoformat(r["start_time"]) - start)) if hit else None


def _match_existing(db: Database, sport: str, home: str, away: str, start: datetime, league: str | None = None,
                    mapper=None) -> tuple[dict | None, list[str]]:
    """Existing event that is the same match, plus warnings about probable duplicates (never merged)."""
    known = _known_fixture(db, sport, league, home, away, start, mapper)
    if known:
        same_names = normalize(known["home"]) == normalize(home) and normalize(known["away"]) == normalize(away)
        return known, [] if same_names else [f"recognised as fixture #{known['id']} {known['home']} - {known['away']}: check that it is "
                                             "the same match"]
    lo = _to_utc_iso(start - timedelta(hours=SIMILAR_EVENT_WINDOW_H))
    hi = _to_utc_iso(start + timedelta(hours=SIMILAR_EVENT_WINDOW_H))
    cands = db.query("SELECT id, sport, home, away, start_time, status, source FROM events WHERE sport=? AND start_time "
                     "BETWEEN ? AND ?", (sport, lo, hi))
    aliases = load_user_aliases().get("teams", {})
    nh, na = canonical_team(home, aliases), canonical_team(away, aliases)      # "Man United" = "Manchester United"
    same, notes = [], []
    for c in cands:
        dt_h = abs((datetime.fromisoformat(c["start_time"]) - start).total_seconds()) / 3600
        ch, ca = canonical_team(c["home"], aliases), canonical_team(c["away"], aliases)
        if (ch, ca) == (nh, na):
            if dt_h <= SAME_EVENT_WINDOW_H:
                same.append((dt_h, c))
            else:
                notes.append(f"the same teams were imported for {c['start_time'][:16]} UTC (event #{c['id']}): treated "
                             "as a different event, check the start time. Only one of the two is analysed")
        elif (ch, ca) == (na, nh) and dt_h <= SAME_EVENT_WINDOW_H:
            notes.append(f"home and away are swapped compared with event #{c['id']} ({c['home']} - {c['away']}): "
                         "imported as a separate event")
        elif dt_h <= SAME_EVENT_WINDOW_H and (_similar(f"{nh}|{na}", f"{ch}|{ca}") >= NAME_SIMILARITY_WARN or look_alike(
                {"home": home, "away": away, "start_time": _to_utc_iso(start)}, c)):
            notes.append(f"probable duplicate of event #{c['id']} ({c['home']} - {c['away']}) under different names: "
                         "imported as a separate event. If it is the same match, use the same names")
    same.sort(key=lambda t: t[0])
    if len(same) > 1:
        notes.append(f"{len(same)} existing events match these teams within {SAME_EVENT_WINDOW_H:g} h: prices are "
                     f"attached to the closest one (#{same[0][1]['id']})")
    return (same[0][1] if same else None), notes


def analyse(db: Database, text: str, fmt: str = "csv", now: datetime | None = None, mapper=None,
            simulated: bool = False) -> dict:
    """Parse and check an import without writing anything. Returns the plan used by commit(). `mapper` (pipeline.daily.Mapper)
    recognises a known fixture under another spelling of the team names."""
    now = now or datetime.now(timezone.utc)
    if not text or not text.strip():
        raise ImportError_("nothing to import")
    raw = _rows_from_text(text, fmt)
    if len(raw) > MAX_ROWS:
        raise ImportError_(f"too many rows ({len(raw)}); the limit is {MAX_ROWS} per import")
    issues: list[Issue] = []
    rows: list[Row] = []
    for i, r in enumerate(raw, start=1):
        try:
            rows.append(_parse_row(i, r, now))
        except (KeyError, ValueError) as e:
            issues.append(Issue("error", str(e), row=i))

    if any(r.simulated for r in rows) and not simulated:
        simulated = True
        issues.append(Issue("warning", "the text is marked as simulated: the whole import is stored as test data and never used as "
                                       "a real price"))
    by_event: dict[tuple, list[Row]] = defaultdict(list)
    for r in rows:
        by_event[r.event_key].append(r)

    # the same teams appearing under different start times inside this import
    teams: dict[tuple, set] = defaultdict(set)
    for k in by_event:
        teams[k[:3]].add(k[3])
    for k, starts in teams.items():
        if len(starts) > 1:
            issues.append(Issue("warning", f"the same teams appear with {len(starts)} different start times in this "
                                           f"import: {', '.join(sorted(s[:16] for s in starts))} (UTC)",
                                event=f"{k[1]} - {k[2]}"))

    content_hash = hashlib.sha256(text.strip().encode("utf-8")).hexdigest()
    prev = db.one("SELECT id, created_at FROM import_log WHERE content_hash=? AND status='committed' ORDER BY id "
                  "DESC LIMIT 1", (content_hash,))
    if prev:
        issues.append(Issue("warning", f"identical text was already imported at {prev['created_at'][:16]} UTC "
                                       f"(import #{prev['id']}): importing it again only records that the prices "
                                       "were still on offer"))

    events: list[dict] = []
    for key, ev_rows in by_event.items():
        first = ev_rows[0]
        label = first.label
        ev_issues: list[Issue] = []
        if first.start <= now:
            ev_issues.append(Issue("error", "event has already started: prices can only be imported before the start",
                                   event=label))
            issues.extend(ev_issues)
            events.append({"key": list(key), "label": label, "start_time": _to_utc_iso(first.start),
                           "sport": first.sport, "rejected": True, "snapshots": [], "existing_event_id": None})
            continue
        if first.start > now + timedelta(days=MAX_FUTURE_DAYS):
            ev_issues.append(Issue("warning", f"start is more than {MAX_FUTURE_DAYS} days ahead: check the date",
                                   event=label))
        # duplicates and conflicting prices at the same seen_at time
        per_sel: dict[tuple, list[Row]] = defaultdict(list)
        for r in ev_rows:
            per_sel[(r.seen_at, r.market, r.selection, r.line)].append(r)
        reject_sel: set = set()
        for (seen, m, s, ln), rs in per_sel.items():
            prices = {r.odds for r in rs}
            if len(prices) > 1:
                reject_sel.add((seen, m, ln))
                ev_issues.append(Issue("error", f"conflicting prices {sorted(prices)} for the same selection "
                                                f"(rows {', '.join(str(r.row) for r in rs)})",
                                       event=label, market=m + (f" {ln:g}" if ln is not None else "")))
            elif len(rs) > 1:
                ev_issues.append(Issue("warning", f"duplicate rows {', '.join(str(r.row) for r in rs)} (same price): "
                                                  "kept once", event=label))
        # market checks per seen_at time
        by_time: dict[datetime, dict[tuple, dict[str, float]]] = defaultdict(lambda: defaultdict(dict))
        for (seen, m, s, ln), rs in per_sel.items():
            by_time[seen][(m, ln)][s] = rs[0].odds
        reject: set = set()
        for seen, groups in by_time.items():
            bad, mi = _market_checks(label, groups)
            reject |= {(seen, m, ln) for (m, ln) in bad}
            ev_issues.extend(mi)
        reject |= reject_sel
        for r in ev_rows:
            if r.odds > LONG_ODDS_WARN:
                ev_issues.append(Issue("warning", f"very long odds {r.odds:g}: check", row=r.row, event=label))
                break
        existing, notes = _match_existing(db, first.sport, first.home, first.away, first.start, first.league, mapper)
        ev_issues.extend(Issue("warning", n, event=label) for n in notes)
        official = bool(existing) and _official(db, existing["id"], existing["source"])
        if official:
            off = datetime.fromisoformat(existing["start_time"])
            if off <= now:
                ev_issues.append(Issue("error", f"the match started at {existing['start_time'][:16]} UTC according to {existing['source']}: "
                                                "prices can only be imported before the start", event=label))
                issues.extend(ev_issues)
                events.append({"key": list(key), "label": label, "start_time": _to_utc_iso(first.start), "sport": first.sport,
                               "rejected": True, "snapshots": [], "existing_event_id": existing["id"]})
                continue
            if abs(off - first.start) > timedelta(minutes=1):
                ev_issues.append(Issue("warning", f"kick-off of fixture #{existing['id']} stays {existing['start_time'][:16]} UTC (from "
                                                  f"{existing['source']}); the imported {_to_utc_iso(first.start)[:16]} is not used", event=label))
        elif existing and existing["start_time"] != _to_utc_iso(first.start):
            ev_issues.append(Issue("warning", f"start time of event #{existing['id']} changes from "
                                              f"{existing['start_time'][:16]} to {_to_utc_iso(first.start)[:16]} UTC",
                                   event=label))
        snaps = []
        seen_keys = set()
        for r in sorted(ev_rows, key=lambda r: (r.seen_at, r.row)):
            k = (r.seen_at, r.market, r.selection, r.line)
            if (r.seen_at, r.market, r.line) in reject or k in seen_keys:
                continue
            seen_keys.add(k)
            snaps.append({"row": r.row, "market": r.market, "selection": r.selection, "line": r.line, "odds": r.odds,
                          "seen_at": _to_utc_iso(r.seen_at)})
        n_rejected = sum(1 for r in ev_rows if (r.seen_at, r.market, r.line) in reject)
        issues.extend(ev_issues)
        events.append({"key": list(key), "label": label, "sport": first.sport, "league": first.league,
                       "start_time": _to_utc_iso(first.start), "home": first.home, "away": first.away,
                       "extra": first.extra, "rejected": False, "snapshots": snaps, "rejected_odds": n_rejected,
                       "existing_event_id": existing["id"] if existing else None, "keep_start": official})

    accepted = sum(len(e["snapshots"]) for e in events)
    errors = [asdict(i) for i in issues if i.level == "error"]
    warnings = [asdict(i) for i in issues if i.level == "warning"]
    return {"format": fmt, "content_hash": content_hash, "rows": len(raw), "events": events,
            "odds_accepted": accepted, "odds_rejected": len(raw) - accepted - _duplicates(events, rows),
            "errors": errors, "warnings": warnings, "checked_at": _to_utc_iso(now), "simulated": bool(simulated)}


def _duplicates(events: list[dict], rows: list[Row]) -> int:
    """Rows that are exact duplicates (kept once) are neither accepted nor rejected."""
    kept = {(tuple(e["key"]), s["seen_at"], s["market"], s["selection"], s["line"]) for e in events if not e["rejected"]
            for s in e["snapshots"]}
    n = 0
    seen: set = set()
    for r in rows:
        k = (r.event_key, _to_utc_iso(r.seen_at), r.market, r.selection, r.line)
        if k in kept:
            if k in seen:
                n += 1
            seen.add(k)
    return n


def preview(db: Database, text: str, fmt: str = "csv", now: datetime | None = None, mapper=None,
            simulated: bool = False) -> dict:
    plan = analyse(db, text, fmt, now, mapper, simulated)
    plan["committed"] = False
    for e in plan["events"]:
        e["action"] = ("rejected" if e["rejected"] else
                       f"add prices to existing event #{e['existing_event_id']}" if e["existing_event_id"] else
                       "create new event")
    return plan


def commit(db: Database, text: str, fmt: str = "csv", now: datetime | None = None, mapper=None,
           simulated: bool = False) -> dict:
    """Check, then write every accepted price and one append-only import_log record in a single transaction."""
    plan = analyse(db, text, fmt, now, mapper, simulated)
    sim = plan["simulated"]
    origin, ev_source = ("simulated", SIM_SOURCE) if sim else ("manual", SOURCE)
    collected = utcnow()
    new_events = new_snaps = seen_only = 0
    with db.tx():
        import_id = db.insert("import_log", dict(
            created_at=collected, source=SOURCE, format=fmt, content_hash=plan["content_hash"], rows=plan["rows"],
            odds_accepted=plan["odds_accepted"], odds_rejected=plan["odds_rejected"],
            errors_json=json.dumps(plan["errors"]), warnings_json=json.dumps(plan["warnings"]),
            simulated=int(sim), status="committed" if plan["odds_accepted"] else "rejected"))
        for e in plan["events"]:
            if e["rejected"] or not e["snapshots"]:
                continue
            if e["existing_event_id"]:
                eid = int(e["existing_event_id"])
                if not e["keep_start"] and not sim:
                    db.execute("UPDATE events SET start_time=?, league=COALESCE(?, league) WHERE id=?",
                               (e["start_time"], e["league"], eid))
            else:
                sid = "|".join((e["sport"], e["home"].lower(), e["away"].lower(), e["start_time"]))
                row = db.one("SELECT id FROM events WHERE source=? AND source_event_id=?", (ev_source, sid))
                if row:
                    eid = int(row["id"])
                else:
                    eid = db.insert("events", dict(sport=e["sport"], league=e["league"], start_time=e["start_time"],
                                                   home=e["home"], away=e["away"], source=ev_source, source_event_id=sid,
                                                   created_at=collected))
                    new_events += 1
            e["event_id"] = eid
            for k, v in (e.get("extra") or {}).items():
                db.execute("INSERT OR REPLACE INTO event_extra(event_id, key, value) VALUES (?,?,?)", (eid, k, str(v)))
            for s in e["snapshots"]:
                prev = db.one("SELECT id, odds, captured_at, last_seen_at, withdrawn_at FROM odds_snapshots WHERE event_id=? AND "
                              "market=? AND selection=? AND IFNULL(line,-999)=IFNULL(?,-999) AND captured_at<=? AND "
                              "(origin='simulated')=? ORDER BY captured_at DESC, id DESC LIMIT 1",
                              (eid, s["market"], s["selection"], s["line"], s["seen_at"], sim))
                if prev and not prev["withdrawn_at"] and abs(prev["odds"] - s["odds"]) < 1e-9:
                    if s["seen_at"] > (prev["last_seen_at"] or prev["captured_at"]):
                        db.execute("UPDATE odds_snapshots SET last_seen_at=? WHERE id=?", (s["seen_at"], prev["id"]))
                    seen_only += 1
                    continue
                db.insert("odds_snapshots", dict(event_id=eid, source=SOURCE, market=s["market"],
                                                 selection=s["selection"], line=s["line"], odds=float(s["odds"]),
                                                 captured_at=s["seen_at"], collected_at=collected,
                                                 last_seen_at=s["seen_at"], import_id=import_id, provider=SOURCE,
                                                 origin=origin, response_id=f"import:{import_id}"))
                new_snaps += 1
    plan["duplicates"] = mark_duplicates(db, now)
    plan.update(committed=True, import_id=import_id,
                stored={"events": sum(1 for e in plan["events"] if e.get("event_id")), "new_events": new_events,
                        "new_odds_snapshots": new_snaps, "unchanged_prices_seen": seen_only, "captured_at": collected})
    return plan


def recent_imports(db: Database, limit: int = 20) -> list[dict]:
    rows = db.query("SELECT * FROM import_log ORDER BY id DESC LIMIT ?", (int(limit),))
    for r in rows:
        r["errors"] = json.loads(r.pop("errors_json") or "[]")
        r["warnings"] = json.loads(r.pop("warnings_json") or "[]")
    return rows
