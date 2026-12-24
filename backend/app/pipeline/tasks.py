"""The automation's jobs (audit phase 5). Each returns a JSON-able dict; {"skipped": reason} when there was nothing
to do. All of them are idempotent: running one twice does not duplicate a prediction, a settlement, a paper bet,
a ticket in the statistics, a report or a notification.

* analysis        the multi-agent run: match discovery from the stored offer, model inference, value detection,
                  final decision, tickets and paper bets (one per event). Ends at prepared tickets.
* fixtures        the coming round from the public fixtures file: matches and other bookmakers' prices.
* admiralbet_feed AdmiralBet prices through the licensed aggregator; only after its contract test passed with the
                  user's key, and only within the monthly quota. Also the last price before kick-off (closing line).
* data_refresh    new results and statistics of the current season (and missing earlier seasons) for the models.
* settlement      downloads results (football-data.co.uk, only when a finished match is waiting) and settles
                  predictions, tickets and paper bets; CLV is computed at settlement from the closing price.
* odds_watch      local checks only (no external call): matches that need fresh AdmiralBet prices before kick-off
                  (closing capture), value that disappeared after a price change, significant price moves on
                  selections the system follows, the daily loss limit.
* provider_health one request per enabled provider with a key; nothing when none is configured.
* research        Research Lab: one experiment when it is due (drift check, market study, candidate model). It stores
                  results and never activates a model.
* daily_report    one report per local day.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone

from ..core import api_usage
from ..db import get_db
from ..notifications import notify

SETTLE_AFTER_HOURS = 3      # a match is due for settlement this long after its start


# ------------------------------------------------------------------------------------------------ helpers
def _now() -> datetime:
    return datetime.now(timezone.utc)


def upcoming_priced_events(db, hours: int = 72) -> int:
    """Upcoming matches with a real AdmiralBet price that can be used now: fresh, on offer, from a confirmed feed or entered by
    the user. An old, simulated or contradicted price does not make a match "priced"."""
    from ..data_collection.odds_quality import usable_event_ids
    return len(usable_event_ids(db, hours=hours))


def _upcoming(db, hours: int) -> list[dict]:
    from ..data_collection.odds_quality import SIM_SOURCE
    lo, hi = (_now() + timedelta(minutes=10)).isoformat(), (_now() + timedelta(hours=hours)).isoformat()
    return db.query("SELECT id FROM events WHERE status='scheduled' AND sport='football' AND duplicate_of IS NULL AND "
                    "source<>? AND start_time > ? AND start_time <= ?", (SIM_SOURCE, lo, hi))


def upcoming_events_n(db, hours: int = 72) -> int:
    """Upcoming real matches. A match that exists only because of a test import does not start any automatic work."""
    return len(_upcoming(db, hours))


def upcoming_with_reference(db, hours: int = 72) -> int:
    """How many of those matches have a market priced by enough other bookmakers (the number on the dashboard)."""
    from ..data_collection.archive import consensus
    return sum(consensus(db, e["id"], now=_now()) is not None for e in _upcoming(db, hours))


def input_state(db) -> dict:
    """What an analysis depends on. An unchanged state means a new run would repeat the previous one."""
    from ..data_collection.sports_data.football_data_uk import FootballDataUK
    files = _file_mtimes(FootballDataUK().dir)
    return {"admiralbet": db.one("SELECT COALESCE(MAX(id), 0) n FROM odds_snapshots")["n"],
            "withdrawn": db.one("SELECT COUNT(*) n FROM odds_snapshots WHERE withdrawn_at IS NOT NULL")["n"],
            "market": db.one("SELECT COALESCE(MAX(id), 0) n FROM market_odds")["n"],
            "models": db.one("SELECT COALESCE(MAX(id), 0) n FROM model_versions WHERE status='active'")["n"],
            "data": round(max(files.values()), 0) if files else 0,
            "last_match": db.one("SELECT MAX(start_time) t FROM events WHERE status='scheduled' AND start_time <= ?",
                                 ((_now() + timedelta(hours=72)).isoformat(),))["t"],
            "settings": hashlib.sha256(json.dumps({k: v for k, v in db.get_settings().items() if k.split(".")[0] in
                                                   ("filter", "decision", "tickets", "risk", "paper")},
                                                  sort_keys=True).encode()).hexdigest()[:12]}


def settlement_due(db) -> dict:
    cut = (_now() - timedelta(hours=SETTLE_AFTER_HOURS)).isoformat()
    ev = db.query("SELECT e.id, e.sport FROM events e JOIN event_mapping m ON m.event_id=e.id "
                  "WHERE e.status='scheduled' AND e.start_time < ?", (cut,))
    paper = db.one("SELECT COUNT(*) n FROM paper_bets WHERE status='open' AND start_time < ?", (cut,))["n"]
    return {"events": len(ev), "football_events": sum(1 for e in ev if e["sport"] == "football"),
            "open_paper_bets": paper}


def analysis_external_calls(settings: dict) -> int:
    """Upper bound of external calls one analysis run can make (0 when no external provider is enabled)."""
    if settings.get("providers.the_odds_api.enabled") or settings.get("providers.api_football.enabled"):
        return int(settings.get("agents.max_api_calls_per_run", 0))
    return 0


def stop_active_analysis() -> None:
    from ..agents.orchestrator import request_stop
    for r in get_db().query("SELECT id FROM agent_runs WHERE status='running'"):
        request_stop(int(r["id"]))


def _charge_run_usage(db, agent_run_id) -> int:
    if not agent_run_id:
        return 0
    r = db.one("SELECT usage_json FROM agent_runs WHERE id=?", (agent_run_id,))
    usage = json.loads(r["usage_json"] or "{}") if r else {}
    n = 0
    for provider, k in (usage.get("api_calls_by_provider") or {}).items():
        api_usage.charge(db, provider, int(k))
        n += int(k)
    return n


# ------------------------------------------------------------------------------------------------ analysis
def analysis_fn(hours: int = 72, trigger: str = "manual"):
    def fn(log):
        from .daily import run_daily_analysis
        db = get_db()
        state = input_state(db)
        summary = run_daily_analysis(db, hours, log=log, trigger=trigger)
        if not summary.get("error"):
            summary["input_state"] = state
        calls = _charge_run_usage(db, summary.get("agent_run_id"))
        if calls:
            log(f"{calls} external call(s) counted for today")
        if trigger == "scheduled":
            rid = summary.get("agent_run_id")
            if summary.get("error"):
                notify(db, "analysis", "warning", "Scheduled analysis ended without a recommendation",
                       str(summary["error"])[:300], dedup_key=f"analysis:{rid}", link="/agents")
            elif summary.get("qualified_bets"):
                notify(db, "analysis", "warning", "Review needed",
                       f"{summary['qualified_bets']} qualified selection(s) and {summary.get('tickets', 0)} "
                       "ticket(s) were prepared. Nothing is placed: review each one yourself.",
                       dedup_key=f"analysis:{rid}", link="/value-bets")
            else:
                n = summary.get("events_analysed") or 0
                notify(db, "analysis", "info", "Analysis finished: no qualified tickets",
                       f"{n} match(es) analysed. No selection passed every check; the reasons are listed for each match." if n
                       else "No upcoming match could be checked for value. The analysis lists the reason for each match, for "
                       "example a missing AdmiralBet price.", dedup_key=f"analysis:{rid}", link="/value-bets")
        return summary
    return fn


# ------------------------------------------------------------------------------------------------ matches and prices
def fixtures_fn(log) -> dict:
    from ..data_collection.discovery import discover_football
    from ..data_collection.http import SourceBlocked, SourceError
    from ..providers.base import log_request
    from .jobs import RetryableError
    db = get_db()
    leagues = list(db.get_settings()["sources.football_leagues"])
    try:
        out = discover_football(db, leagues, max_age_s=1800, log=log)
    except SourceBlocked as e:
        log_request(db, "football_data_uk", "/fixtures.csv", status=None, ok=False, error_code="blocked")
        notify(db, "provider", "warning", "Match list not available", f"football-data.co.uk refused the request: {e}",
               dedup_key=f"fixtures:{api_usage.today()}", link="/providers")
        return {"error": f"refused, not retrying: {e}"}
    except SourceError as e:
        log_request(db, "football_data_uk", "/fixtures.csv", status=None, ok=False, error_code="unreachable")
        raise RetryableError(f"fixtures file not available: {e}") from e
    log_request(db, "football_data_uk", "/fixtures.csv", status=200, ok=True, items=out["fixtures"])
    api_usage.charge(db, "football_data_uk", 1)
    return out


def feed_fn(purpose: str | None = None):
    def fn(log) -> dict:
        from ..providers import admiralbet_feed as feed
        from ..providers.base import ProviderError, QuotaExceeded
        from . import context
        from .daily import Mapper
        db = get_db()
        s = db.get_settings()
        why = ""
        p = purpose
        if p is None:
            p, why = feed.due(db, s)
            if p is None:
                return {"skipped": why}
        before = feed.request_usage(db, "oddspapi")["requests_this_month"]
        try:
            out = feed.refresh(db, purpose=p, mapper=Mapper(context.load_datasets()), log=log)
        except (QuotaExceeded, ProviderError) as e:
            notify(db, "provider", "warning", "AdmiralBet prices were not refreshed", str(e),
                   dedup_key=f"feed:{api_usage.today()}:{type(e).__name__}", link="/providers")
            return {"error": str(e)}
        finally:
            api_usage.charge(db, "oddspapi", feed.request_usage(db, "oddspapi")["requests_this_month"] - before)
        return out
    return fn


def data_refresh_fn(log) -> dict:
    """Results and statistics of the chosen leagues: missing seasons once, the current season when older than 6 h."""
    from ..data_collection.http import SourceBlocked, SourceError
    from ..data_collection.sports_data.football_data_uk import FootballDataUK, seasons_for
    from . import context
    from .jobs import RetryableError
    db = get_db()
    s = db.get_settings()
    fd = FootballDataUK()
    got: list[str] = []

    def count(msg):
        got.append(msg)
        log(msg)

    try:
        fd.download(list(s["sources.football_leagues"]), seasons_for(int(s["sources.football_seasons_back"])), log=count)
    except SourceBlocked as e:
        return {"error": f"refused, not retrying: {e}", "downloaded": len(got)}
    except SourceError as e:
        raise RetryableError(f"results download failed: {e}") from e
    finally:
        api_usage.charge(db, "football_data_uk", len(got))
        if got:
            context.invalidate()
    return {"downloaded": len(got), "files": fd.available()["n_files"]}


def holdout_fn(log) -> dict:
    """Locked test on future matches: collect, and evaluate a checkpoint on its day (research/holdout)."""
    from ..data_collection.http import SourceBlocked, SourceError
    from ..research.holdout import job
    from ..research.holdout.protocol import HoldoutError
    from .jobs import RetryableError
    try:
        return job.run(get_db(), log)
    except SourceBlocked as e:
        return {"error": f"refused, not retrying: {e}"}
    except SourceError as e:
        raise RetryableError(f"results download failed: {e}") from e
    except HoldoutError as e:
        return {"error": str(e)}


# ------------------------------------------------------------------------------------------------ settlement
def _file_mtimes(d) -> dict:
    return {p.name: p.stat().st_mtime for p in d.glob("*.csv")}


def settlement_fn(log) -> dict:
    from ..data_collection.http import SourceBlocked, SourceError
    from ..data_collection.sports_data.football_data_uk import FootballDataUK, seasons_for
    from ..learning.settlement import settle
    from . import context
    from .jobs import RetryableError
    db = get_db()
    s = db.get_settings()
    due = settlement_due(db)
    if not due["events"] and not due["open_paper_bets"]:
        return {"skipped": "nothing to settle: no finished match is waiting for a result", **due}
    downloaded = 0
    if due["football_events"]:
        fd = FootballDataUK()
        before = _file_mtimes(fd.dir)
        try:
            fd.download(list(s["sources.football_leagues"]), seasons_for(0), log=log)
        except SourceBlocked as e:
            log(f"results source refused the request, not retrying: {e}")
        except SourceError as e:
            if not getattr(log, "is_last_attempt", True):
                raise RetryableError(f"results download failed: {e}") from e
            log(f"results download failed again ({e}); settling with the files already on disk")
        finally:
            after = _file_mtimes(fd.dir)
            downloaded = sum(1 for k, v in after.items() if before.get(k) != v)
            api_usage.charge(db, "football_data_uk", downloaded)
        context.invalidate()
    d = context.load_datasets()
    out = settle(db, d["football"], d["tennis"], log=log)
    if out["predictions"] or out["paper_bets"] or out["tickets"]:
        notify(db, "settlement", "info", "Results settled",
               f"{out['predictions']} prediction(s), {out['tickets']} ticket(s) and {out['paper_bets']} paper bet(s) "
               "settled from real results.", dedup_key=f"settlement:{_now().isoformat()[:16]}", link="/paper")
    from ..learning.paper import verify_chain
    chain = verify_chain(db)
    if not chain["ok"]:
        notify(db, "integrity", "critical", "The paper record was changed outside the app",
               f"Entry {chain.get('broken_at_id') or chain.get('broken_at_settlement')}: {chain['reason']}. The paper statistics "
               "cannot be trusted until a backup is restored.", dedup_key=f"paper-chain:{chain.get('broken_at_id')}:"
               f"{chain.get('broken_at_settlement')}", link="/paper")
    return {**out, "downloaded_files": downloaded, "due": due, "paper_ledger_ok": chain["ok"]}


# ------------------------------------------------------------------------------------------------ odds watch
def odds_watch_fn(log) -> dict:
    from ..data_collection.coverage import closing_coverage
    from ..odds_monitor.monitor import check_value_changes, detect_moves
    from ..risk_management.risk import RiskManager
    db = get_db()
    s = db.get_settings()
    out = {"closing_capture": 0, "value_changes": 0, "moves": 0, "limits": 0, "stale": 0}
    cov = closing_coverage(db, float(s.get("settlement.max_closing_gap_minutes", 90)), hours_ahead=6)
    from ..providers import admiralbet_feed
    automatic = admiralbet_feed.usable(db, s)[0]
    for it in cov["items"]:
        if it["status"] != "needed_now":
            continue
        if automatic and it["open_paper_bet"] and db.one("SELECT 1 FROM event_links WHERE event_id=? AND provider="
                                                         "'oddspapi'", (it["event_id"],)):
            continue                            # the feed task reads this closing price itself
        why = "an open paper bet" if it["open_paper_bet"] else f"{it['qualified_selections']} qualified selection(s)"
        if notify(db, "closing_capture", "warning", "Import prices before kick-off",
                  f"{it['label']} starts at {it['start_time'][:16]} UTC and has {why}. Import the current AdmiralBet "
                  "prices now so the closing line (CLV) can be measured.",
                  dedup_key=f"closing:{it['event_id']}:{it['window_opens'][:16]}", event_id=it["event_id"],
                  link="/market"):
            out["closing_capture"] += 1
    out["value_changes"] = len(check_value_changes(db, float(s["filter.min_ev"])))
    followed = {r["event_id"] for r in db.query(
        "SELECT DISTINCT event_id FROM predictions WHERE qualified=1 AND result IS NULL UNION "
        "SELECT DISTINCT event_id FROM paper_bets WHERE status='open'")}
    for m in detect_moves(db):
        if m["event_id"] not in followed:
            continue
        line = "" if m["line"] is None else f" {m['line']:g}"
        if notify(db, "odds_move", "info", "Price moved",
                  f"{m['event']} {m['market']} {m['selection']}{line}: {m['opening']} at opening, now {m['current']} "
                  f"({m['since_open_pct']:+.1f}%). A move is a market signal, not proof.",
                  dedup_key=f"move:{m['event_id']}:{m['market']}:{m['selection']}:{m['line']}:{m['current']}",
                  event_id=m["event_id"], link="/market"):
            out["moves"] += 1
    out["missing_prices"] = _missing_prices_alert(db, s, admiralbet_feed.status(db, s))
    out["stale"] = _stale_alerts(db, s, admiralbet_feed.status(db, s), automatic)
    from ..ticket_builder.builder import open_exposure
    used, cap = 100 * open_exposure(db)["open"].get("all", 0.0), float(s["risk.max_open_exposure_pct"])
    if cap > 0 and used >= cap - 1e-9:
        if notify(db, "risk", "warning", "Exposure limit reached",
                  f"Open ticket proposals add up to {used:.1f}% of the bankroll (limit {cap:g}%). New tickets get no stake "
                  "suggestion until some of them are settled or rejected.",
                  dedup_key=f"exposure:{api_usage.today()}", link="/tickets"):
            out["limits"] += 1
    risk = RiskManager(db).status()
    if risk["daily_limit_reached"]:
        if notify(db, "risk", "critical", "Daily loss limit reached",
                  "No stake suggestions until tomorrow. The limit cannot be raised for today's losses.",
                  dedup_key=f"daily_limit:{api_usage.today()}", link="/settings"):
            out["limits"] += 1
    log(f"closing capture {out['closing_capture']}, value changes {out['value_changes']}, moves {out['moves']}")
    return out


def _stale_alerts(db, s: dict, feed: dict, automatic: bool) -> int:
    """Prices that are too old to rely on: the whole feed is silent, or a proposed ticket rests on an old price."""
    n, max_h = 0, float(s["decision.max_odds_age_hours"])
    if automatic and int(s["automation.feed_hours"]) > 0 and feed["state"] == "DEGRADED":
        n += notify(db, "feed", "critical", "AdmiralBet price feed lost",
                    f"{feed['reason'][0].upper()}{feed['reason'][1:]}. Selections with old prices cannot qualify.",
                    dedup_key=f"feed_lost:{api_usage.today()}", link="/providers") is not None
    old = {}
    for t in db.query("SELECT legs_json FROM tickets WHERE status='proposed' AND result IS NULL"):
        for leg in json.loads(t["legs_json"]):
            if leg["event_id"] in old or _utc(leg["start_time"]) <= _now():
                continue
            p = db.one("SELECT MAX(COALESCE(last_seen_at, captured_at)) t FROM odds_snapshots WHERE event_id=?", (leg["event_id"],))["t"]
            if p is None or (_now() - _utc(p)).total_seconds() / 3600 > max_h:
                old[leg["event_id"]] = leg.get("event") or f"match {leg['event_id']}"
    if old:
        n += notify(db, "odds_stale", "warning", "Old prices on proposed tickets",
                    f"{'; '.join(list(old.values())[:5])}: the stored AdmiralBet price is older than {max_h:g} h. Check the current "
                    "price before you use the ticket.", dedup_key=f"odds_stale:{api_usage.today()}", link="/tickets") is not None
    return n


def _utc(t: str) -> datetime:
    d = datetime.fromisoformat(str(t).replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def missing_prices(db, hours: float = 48) -> list[dict]:
    """Upcoming matches the app knows about for which no AdmiralBet price is stored."""
    rows = db.query("SELECT e.id, e.sport, e.league, e.home, e.away, e.start_time FROM events e WHERE e.status='scheduled' "
                    "AND e.sport='football' AND e.start_time > ? AND e.start_time <= ? AND NOT EXISTS (SELECT 1 FROM odds_snapshots o WHERE "
                    "o.event_id=e.id AND o.withdrawn_at IS NULL) ORDER BY e.start_time",
                    ((_now() + timedelta(minutes=10)).isoformat(), (_now() + timedelta(hours=hours)).isoformat()))
    return [{**r, "label": f"{r['home']} - {r['away']}"} for r in rows]


def _missing_prices_alert(db, s: dict, feed: dict) -> int:
    """One digest per local day, not one message per match."""
    miss = missing_prices(db)
    if not miss:
        return 0
    how = ("The automatic feed is connected; these matches are not in its offer yet." if feed["state"] != "UNAVAILABLE"
           else f"{feed['text']}: {feed['reason']}. Import the prices by hand if you want these matches analysed for value.")
    notify(db, "price_missing", "info", f"AdmiralBet price missing for {len(miss)} match(es)",
           "; ".join(m["label"] for m in miss[:6]) + (f" and {len(miss) - 6} more. " if len(miss) > 6 else ". ") + how,
           dedup_key=f"price_missing:{api_usage.today()}", link="/matches")
    return len(miss)


# ------------------------------------------------------------------------------------------------ providers
def provider_health_fn(log) -> dict:
    from ..providers import registry
    db = get_db()
    s = db.get_settings()
    trigger = getattr(log, "trigger", "manual")
    out = {}
    for key in registry.CHECKABLE:
        if not registry.configured_and_enabled(db, key):
            out[key] = {"status": "not configured or disabled", "calls": 0}
            continue
        if trigger != "manual":
            ok, why = api_usage.allows(db, s, 1)
            if not ok:
                out[key] = {"status": "skipped", "reason": why, "calls": 0}
                continue
        r = registry.check(db, key)
        api_usage.charge(db, key, r.get("calls", 0))
        out[key] = {"status": "ok" if r["ok"] else "error", "message": r["message"], "calls": r.get("calls", 0)}
        if not r["ok"]:
            notify(db, "provider", "warning", f"{registry.BY_KEY[key].name} check failed", r["message"],
                   dedup_key=f"provider:{key}:{api_usage.today()}", link="/providers")
        log(f"{key}: {out[key]['status']}")
    from ..data_collection.sports_data.football_data_uk import FootballDataUK
    files = list(FootballDataUK().dir.glob("*.csv"))
    if files:
        age_days = (datetime.now().timestamp() - max(f.stat().st_mtime for f in files)) / 86400
        out["football_data_uk"] = {"status": "local files", "newest_file_age_days": round(age_days, 1), "calls": 0}
    else:
        out["football_data_uk"] = {"status": "no local files", "calls": 0}
    return {"providers": out, "external_calls": sum(v.get("calls", 0) for v in out.values())}


# ------------------------------------------------------------------------------------------------ daily report
def daily_report_fn(day: str | None = None):
    def fn(log):
        from ..learning import daily_report
        from .jobs import RUNNER
        db = get_db()
        d = day or api_usage.today()
        existing = daily_report.get(db, d)
        if existing:
            return {"skipped": f"the report for {d} exists", "day": d, "id": existing["id"]}
        rep = daily_report.build(db, d)
        rid, created = daily_report.store(db, d, rep)
        pruned = RUNNER.prune()
        if created:
            notify(db, "report", "info", f"Daily report {d}",
                   "; ".join(rep["attention"]) or "Nothing needs attention.", dedup_key=f"report:{d}",
                   link="/automation")
        log(f"report {d} stored (id {rid}); {pruned} old job record(s) pruned")
        return {"day": d, "id": rid, "created": created, "attention": rep["attention"]}
    return fn


def research_fn(trigger: str = "scheduled"):
    def fn(log) -> dict:
        from ..research import lab
        db = get_db()
        key, why = lab.due(db, db.get_settings())
        if key is None:
            return {"skipped": why}
        log(f"{lab.EXPERIMENTS[key].title}: {why}")
        return lab.run(db, key, trigger if trigger != "resume" else "scheduled", log)
    return fn
