"""Daily report (audit phase 5): one per local day (Europe/Belgrade), append-only, with a SHA-256 of its content.

The three tracks are reported separately and never added up: TRACKED (the system's selections, flat 1 unit, not
money), PAPER (simulated bets recorded before kick-off) and REAL (bets the user recorded as placed). Backtests
are not part of it. Rates below the minimum sample are shown as Insufficient Data. Nothing in it is a
recommendation to bet, and no number in it is a promise of profit.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timedelta, timezone

from ..db import Database, utcnow
from .reports import COUNTS, INSUFFICIENT

DISCLAIMER = ("Read-only research report. The system never places bets. Past results, paper or real, do not "
              "guarantee future profit.")


def _j(s, default=None):
    return json.loads(s) if s else default


def build(db: Database, day: str, now: datetime | None = None) -> dict:
    from ..core import api_usage
    from ..data_collection.coverage import closing_coverage
    from ..pipeline import context
    from ..providers.base import latest_health
    from ..risk_management.risk import RiskManager
    from .paper import paper_stats
    from .reports import performance

    now = now or datetime.now(timezone.utc)
    since = (now - timedelta(hours=24)).isoformat()
    s = db.get_settings()

    runs = db.query("SELECT id, started_at, status, summary_json FROM analysis_runs WHERE started_at >= ? "
                    "ORDER BY id", (since,))
    agent_triggers = {r["analysis_run_id"]: r["trigger"] for r in db.query(
        "SELECT analysis_run_id, trigger FROM agent_runs WHERE started_at >= ?", (since,))}
    last = _j(runs[-1]["summary_json"], {}) if runs else None
    analysis = {
        "runs_24h": len(runs),
        "scheduled_24h": sum(1 for r in runs if agent_triggers.get(r["id"]) == "scheduled"),
        "failed_24h": sum(1 for r in runs if r["status"] != "ok"),
        "last": None if last is None else {
            "started_at": runs[-1]["started_at"], "status": runs[-1]["status"],
            "events_analysed": last.get("events_analysed"), "selections_evaluated": last.get("selections_evaluated"),
            "qualified_bets": last.get("qualified_bets"), "tickets": last.get("tickets"),
            "no_bet": last.get("no_bet"), "message": last.get("message") or last.get("error")},
    }

    perf = performance(db)
    tracked = {"label": "TRACKED - the system's selections (last pre-match state), flat 1 unit, not money",
               "qualified_predictions": perf["qualified_predictions"], "settled": perf["settled_qualified"],
               "yield": perf.get("yield", INSUFFICIENT), "win_rate": perf.get("win_rate", INSUFFICIENT),
               "settled_24h": db.one(f"SELECT COUNT(*) n FROM predictions WHERE qualified=1 AND settled_at >= ? AND {COUNTS}",
                                     (since,))["n"]}

    ps = paper_stats(db)
    flat = ps.get("flat") or {}
    paper = {"label": "PAPER - simulated bets recorded before kick-off, never placed",
             "open": ps["n_open"], "settled": ps["n_settled"],
             "yield": flat.get("yield", INSUFFICIENT), "yield_ci95": flat.get("yield_ci95"),
             "clv_mean": (ps.get("clv") or {}).get("mean"), "clv_n": (ps.get("clv") or {}).get("n"),
             "validation": ps["validation"]["status"],
             "validation_failed": [c.get("detail") or c.get("criterion") for c in ps["validation"].get("checks", [])
                                   if not c.get("passed")],
             "chain_ok": ps["chain"]["ok"], "verdict": ps["verdict"] if "verdict" in ps else None,
             "settled_24h": db.one("SELECT COUNT(*) n FROM paper_settlements WHERE settled_at >= ?",
                                   (since,))["n"]}

    risk = RiskManager(db).status()
    real = {"label": "REAL - bets you recorded as placed", "open_exposure": risk["open_exposure"],
            "realised_pnl": risk["realised_pnl"], "today_pnl": risk["today_pnl"],
            "daily_loss_limit": risk["daily_loss_limit"], "daily_limit_reached": risk["daily_limit_reached"],
            "system_stopped": risk["system_stopped"],
            "open_bets": db.one("SELECT COUNT(*) n FROM user_bets WHERE status='open'")["n"]}

    cov = closing_coverage(db, float(s.get("settlement.max_closing_gap_minutes", 90)), hours_ahead=48, now=now)
    # the report's own job is still running while the report is built: it is not counted
    jobs = db.query("SELECT kind, status, COUNT(*) n FROM jobs WHERE created_at >= ? AND NOT (kind='daily_report' "
                    "AND status='running') GROUP BY kind, status", (since,))
    failures = db.query("SELECT kind, error, finished_at FROM jobs WHERE created_at >= ? AND status IN "
                        "('failed','timeout','interrupted') ORDER BY created_at DESC LIMIT 10", (since,))
    health = latest_health(db)
    try:
        data = context.dataset_status()
    except Exception as e:  # noqa: BLE001 - a report must not fail because a dataset cannot be read
        data = {"error": str(e)}
    attention = []
    if cov["needed_now"]:
        attention.append(f"{cov['needed_now']} match(es) need fresh AdmiralBet prices before kick-off (closing "
                         "capture).")
    if real["daily_limit_reached"]:
        attention.append("Daily loss limit reached: no stake suggestions today.")
    if real["system_stopped"]:
        attention.append("The system is stopped (kill switch).")
    if failures:
        attention.append(f"{len(failures)} job(s) failed, timed out or were interrupted in the last 24 h.")
    if not paper["chain_ok"]:
        attention.append("The paper ledger hash chain does not verify: records were changed outside the app.")
    return {
        "day": day, "generated_at": now.isoformat(), "period": {"from": since, "to": now.isoformat()},
        "analysis": analysis, "tracked": tracked, "paper": paper, "real": real,
        "closing_capture": {"needed_now": cov["needed_now"], "upcoming": len(cov["items"]) - cov["needed_now"],
                            "settled_paper_with_valid_closing": cov["settled_paper"]},
        "automation": {"paused": bool(s.get("automation.paused")), "jobs_24h": jobs, "failures": failures,
                       "api_usage": api_usage.summary(db, s)},
        "providers": {k: {"status": v["status"], "checked_at": v["checked_at"], "message": v.get("message")}
                      for k, v in health.items()},
        "data": data, "attention": attention, "disclaimer": DISCLAIMER,
        "never_mixed": "TRACKED, PAPER and REAL are separate records and are never added together.",
    }


def store(db: Database, day: str, report: dict) -> tuple[int, bool]:
    """Stores the report for `day`. Returns (id, created). A second report for the same day is not written."""
    from ..pipeline.training import to_jsonable
    text = json.dumps(to_jsonable(report), sort_keys=True)
    try:
        rid = db.insert("daily_reports", dict(day=day, created_at=utcnow(), report_json=text,
                                              sha256=hashlib.sha256(text.encode()).hexdigest()))
        return rid, True
    except sqlite3.IntegrityError:
        return db.one("SELECT id FROM daily_reports WHERE day=?", (day,))["id"], False


def get(db: Database, day: str) -> dict | None:
    r = db.one("SELECT * FROM daily_reports WHERE day=?", (day,))
    if not r:
        return None
    ok = hashlib.sha256(r["report_json"].encode()).hexdigest() == r["sha256"]
    return {"id": r["id"], "day": r["day"], "created_at": r["created_at"], "integrity_ok": ok,
            "report": json.loads(r["report_json"])}


def listing(db: Database, limit: int = 60) -> list[dict]:
    return db.query("SELECT id, day, created_at FROM daily_reports ORDER BY day DESC LIMIT ?",
                    (max(1, min(limit, 400)),))


def _pct(x) -> str:
    if x is None:
        return "-"
    if isinstance(x, str):
        return x
    return f"{x * 100:+.1f}%"


def to_markdown(rep: dict) -> str:
    a, t, p, r = rep["analysis"], rep["tracked"], rep["paper"], rep["real"]
    L = [f"# AdmiralBet Analyst - daily report {rep['day']}", "", f"_{rep['disclaimer']}_", "",
         f"Period: {rep['period']['from'][:16]} to {rep['period']['to'][:16]} UTC", ""]
    if rep["attention"]:
        L += ["## Needs attention", ""] + [f"* {x}" for x in rep["attention"]] + [""]
    L += ["## Analysis", "", f"* Runs in 24 h: {a['runs_24h']} (scheduled {a['scheduled_24h']}, failed "
                             f"{a['failed_24h']})"]
    if a["last"]:
        x = a["last"]
        L.append(f"* Last run {x['started_at'][:16]} UTC: {x['events_analysed']} events, {x['qualified_bets']} "
                 f"qualified, {x['tickets']} tickets. {x['message'] or ''}".rstrip())
    L += ["", f"## {t['label']}", "", f"* Qualified predictions: {t['qualified_predictions']}, settled {t['settled']} "
          f"(+{t['settled_24h']} in 24 h)", f"* Yield: {_pct(t['yield'])}, win rate: {_pct(t['win_rate'])}", "",
          f"## {p['label']}", "", f"* Open {p['open']}, settled {p['settled']} (+{p['settled_24h']} in 24 h)",
          f"* Yield: {_pct(p['yield'])}" + (f" (95% CI {_pct(p['yield_ci95'][0])} to {_pct(p['yield_ci95'][1])})"
                                             if p.get("yield_ci95") else ""),
          f"* Mean CLV: {_pct(p['clv_mean'])} on {p['clv_n'] or 0} bets with a valid closing price",
          f"* Strategy: **{p['validation']}**; ledger hash chain {'verified' if p['chain_ok'] else 'BROKEN'}", "",
          f"## {r['label']}", "", f"* Open bets {r['open_bets']}, open exposure {r['open_exposure']:.2f}",
          f"* Realised P&L {r['realised_pnl']:+.2f}, today {r['today_pnl']:+.2f}"
          + (" - daily loss limit reached" if r["daily_limit_reached"] else ""), "",
          "## Automation", ""]
    u = rep["automation"]["api_usage"]
    L.append(f"* Paused: {'yes' if rep['automation']['paused'] else 'no'}; external calls today {u['used']} of "
             f"{u['cap']}")
    for f in rep["automation"]["failures"]:
        L.append(f"* {f['kind']}: {f['error']}")
    L += ["", rep["never_mixed"], ""]
    return "\n".join(L)
