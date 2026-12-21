"""The automation's jobs (audit phase 5). Each returns a JSON-able dict; {"skipped": reason} when there was nothing
to do. All of them are idempotent: running one twice does not duplicate a prediction, a settlement, a paper bet,
a ticket in the statistics, a report or a notification.

* analysis        the multi-agent run: match discovery from the stored offer, model inference, value detection,
                  final decision, tickets and paper bets (one per event). Ends at prepared tickets.
* settlement      downloads results (football-data.co.uk, only when a finished match is waiting) and settles
                  predictions, tickets and paper bets; CLV is computed at settlement from the closing price.
* odds_watch      local checks only (no external call): matches that need fresh AdmiralBet prices before kick-off
                  (closing capture), value that disappeared after a price change, significant price moves on
                  selections the system follows, the daily loss limit.
* provider_health one request per enabled provider with a key; nothing when none is configured.
* daily_report    one report per local day.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from ..core import api_usage
from ..db import get_db
from ..notifications import notify

SETTLE_AFTER_HOURS = 3      # a match is due for settlement this long after its start


# ------------------------------------------------------------------------------------------------ helpers
def _now() -> datetime:
    return datetime.now(timezone.utc)


def upcoming_priced_events(db, hours: int = 72) -> int:
    lo = (_now() + timedelta(minutes=10)).isoformat()
    hi = (_now() + timedelta(hours=hours)).isoformat()
    return db.one("SELECT COUNT(*) n FROM events e WHERE e.status='scheduled' AND e.start_time > ? AND "
                  "e.start_time <= ? AND EXISTS (SELECT 1 FROM odds_snapshots o WHERE o.event_id=e.id)",
                  (lo, hi))["n"]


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
    import json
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
        summary = run_daily_analysis(db, hours, log=log, trigger=trigger)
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
        return summary
    return fn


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
    return {**out, "downloaded_files": downloaded, "due": due}


# ------------------------------------------------------------------------------------------------ odds watch
def odds_watch_fn(log) -> dict:
    from ..data_collection.coverage import closing_coverage
    from ..odds_monitor.monitor import check_value_changes, detect_moves
    from ..risk_management.risk import RiskManager
    db = get_db()
    s = db.get_settings()
    out = {"closing_capture": 0, "value_changes": 0, "moves": 0, "limits": 0}
    cov = closing_coverage(db, float(s.get("settlement.max_closing_gap_minutes", 90)), hours_ahead=6)
    for it in cov["items"]:
        if it["status"] != "needed_now":
            continue
        why = "an open paper bet" if it["open_paper_bet"] else f"{it['qualified_selections']} qualified selection(s)"
        if notify(db, "closing_capture", "warning", "Import prices before kick-off",
                  f"{it['label']} starts at {it['start_time'][:16]} UTC and has {why}. Import the current AdmiralBet "
                  "prices now so the closing line (CLV) can be measured.",
                  dedup_key=f"closing:{it['event_id']}:{it['window_opens'][:16]}", event_id=it["event_id"],
                  link="/odds"):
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
                  event_id=m["event_id"], link="/odds"):
            out["moves"] += 1
    risk = RiskManager(db).status()
    if risk["daily_limit_reached"]:
        if notify(db, "risk", "critical", "Daily loss limit reached",
                  "No stake suggestions until tomorrow. The limit cannot be raised for today's losses.",
                  dedup_key=f"daily_limit:{api_usage.today()}", link="/settings"):
            out["limits"] += 1
    log(f"closing capture {out['closing_capture']}, value changes {out['value_changes']}, moves {out['moves']}")
    return out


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
        if trigger == "scheduled":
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
