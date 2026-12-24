"""FastAPI application: REST API + static dashboard.

READ-ONLY with respect to bookmakers: no endpoint places bets, deposits or
withdraws. 'Accept ticket' only records the user's own manual decision.
"""
from __future__ import annotations

import json
import re
import sqlite3
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Body, FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from ..config import (APP_VERSION, CONFIG, DEFAULT_SETTINGS, SETTING_BOUNDS, SETTING_CHOICES, SettingsError,
                      validate_settings)
from ..agents.orchestrator import mark_interrupted
from ..core.audit import audit
from ..data_collection.admiralbet.providers import AdmiralBetWebProvider, ManualImportProvider
from ..data_collection.sports_data.football_data_uk import FootballDataUK, seasons_for
from ..data_collection.sports_data.tennis_data_uk import TennisDataUK
from ..data_collection.admiralbet import importer
from ..data_collection.archive import complete_market, consensus
from ..data_collection.coverage import closing_coverage, source_comparison
from ..data_collection import odds_quality
from ..data_collection.store import upcoming_events
from ..db import get_db
from ..domain import MARKETS, selection_label
from ..learning.registry import promote, shown_validation
from ..learning.reports import INSUFFICIENT, performance
from ..odds_monitor.monitor import detect_moves, odds_history
from ..pipeline import context
from ..pipeline import automation as automation_mod
from ..pipeline import tasks
from ..pipeline.jobs import RUNNER, get_job, list_jobs, start_job
from ..providers.admiralbet_feed import status as feed_status
from ..pipeline.training import train_football, train_tennis
from ..risk_management.risk import AlreadySettled, RiskManager
from ..ticket_builder.builder import RESEARCH_LABEL
from ..core import backup as backup_mod
from ..core import instance_lock
from ..core import secrets as secrets_mod
from ..core.backup import auto_backup_if_due
from ..core.logging_setup import get_logger, setup_logging, tail as log_tail
from ..core.migrations import current_version
from ..core.security import LocalOnlyMiddleware, SecurityHeadersMiddleware, api_token
from . import dashboard
from .routes_agents import router as agents_router
from .routes_automation import router as automation_router
from .routes_feed import router as feed_router
from .routes_intel import router as intel_router
from .routes_lab import router as lab_router
from .routes_ui import _real_bets, router as ui_router

automation: automation_mod.Automation | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global automation
    setup_logging()
    log_ = get_logger("api")
    waited = instance_lock.take_over()          # before the database is touched: a background run may be using it
    if waited:
        log_.info(f"waited for {waited} to finish before starting")
    db = get_db()
    log_.info(f"backend starting, data dir {CONFIG.data_dir}, desktop mode {api_token() is not None}")
    try:
        b = auto_backup_if_due(db._conn)
        if b:
            log_.info(f"automatic backup {b['name']}")
    except Exception as e:  # noqa: BLE001
        log_.warning(f"automatic backup failed: {e}")
    n = mark_interrupted(db)
    if n:
        log_.warning(f"{n} analysis run(s) were interrupted when the app last closed; marked as interrupted")
    automation_mod.register_jobs()
    rec = RUNNER.recover()
    if rec["interrupted"] or rec["retries_rearmed"]:
        log_.warning(f"jobs after restart: {rec['interrupted']} interrupted, resumed {rec['resumed']}, "
                     f"{rec['retries_rearmed']} retries re-armed")
    automation = automation_mod.Automation(db)
    automation_mod.CURRENT = automation
    yield
    automation.shutdown()
    automation_mod.CURRENT = None
    instance_lock.release()
    log_.info("backend stopped")


# Audit phase 7: no /docs or /redoc (Swagger/ReDoc load scripts from a CDN, which the CSP blocks anyway) and the
# OpenAPI schema lives under /api, so the host check and, in desktop mode, the per-launch token protect it.
app = FastAPI(title="AdmiralBet Analyst", version=APP_VERSION, lifespan=lifespan,
              docs_url=None, redoc_url=None, openapi_url="/api/openapi.json")
app.include_router(agents_router)
app.include_router(automation_router)
app.include_router(feed_router)
app.include_router(intel_router)
app.include_router(lab_router)
app.include_router(ui_router)
app.add_middleware(LocalOnlyMiddleware)
app.add_middleware(SecurityHeadersMiddleware)   # outermost: also covers the 403s from LocalOnly


def _j(s: str | None, default: Any = None):
    return json.loads(s) if s else default


def _pred_row(p: dict) -> dict:
    p = dict(p)
    p["reasons"] = _j(p.pop("reasons_json", None), {})
    p["details"] = _j(p.pop("details_json", None), {})
    p["selection_label"] = selection_label(p["market"], p["selection"], p["line"])
    return p


# ---------------------------------------------------------------- overview
@app.get("/api/health")
def health():
    return {"ok": True, "read_only": True, "version": APP_VERSION}


# ---------------------------------------------------------------- system (desktop)
def _schema_version(db) -> int:
    with db._lock:
        return current_version(db._conn)


@app.get("/api/system/info")
def system_info():
    db = get_db()
    return {"version": APP_VERSION, "schema_version": _schema_version(db), "data_dir": str(CONFIG.data_dir),
            "db_bytes": CONFIG.db_path.stat().st_size if CONFIG.db_path.exists() else 0,
            "desktop_mode": api_token() is not None, "secure_store": secrets_mod.store_available(),
            "read_only": True}


def _version_tuple(v: str) -> tuple:
    return tuple(int(x) if x.isdigit() else 0 for x in re.split(r"[.+-]", v.lstrip("vV"))[:3])


@app.get("/api/system/update-check")
def update_check():
    """Update check for a browser or Linux: the latest release page of the configured GitHub repository. Never downloads or
    installs anything. The installed Windows app updates itself instead (desktop/src-tauri/src/updates.rs)."""
    import requests
    repo = str(get_db().get_settings().get("update.repo") or "")
    base = {"current": APP_VERSION, "repo": repo,
            "note": "Here a new version is installed by hand from the release page. The installed Windows app "
                    "updates itself after a click."}
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
        return {**base, "status": "not_configured", "message": "update.repo must look like owner/name"}
    try:
        r = requests.get(f"https://api.github.com/repos/{repo}/releases/latest", timeout=8,
                         headers={"Accept": "application/vnd.github+json", "User-Agent": "AdmiralBetAnalyst-desktop"})
    except requests.RequestException as e:
        return {**base, "status": "unreachable", "message": f"{type(e).__name__}"}
    if r.status_code == 404:
        return {**base, "status": "no_release",
                "message": "No published release found (or the repository is private)."}
    if r.status_code != 200:
        return {**base, "status": "error", "message": f"HTTP {r.status_code}"}
    rel = r.json()
    latest = str(rel.get("tag_name", "")).lstrip("vV")
    newer = _version_tuple(latest) > _version_tuple(APP_VERSION)
    # only a release page of the configured repository on github.com is ever offered as a link
    url = str(rel.get("html_url") or "")
    if not url.startswith(f"https://github.com/{repo}/releases/"):
        url = None
    assets = [{"name": a.get("name"), "bytes": a.get("size")} for a in rel.get("assets") or []
              if str(a.get("name", "")).endswith((".exe", ".sha256", ".deb"))]
    return {**base, "status": "update_available" if newer else "up_to_date", "latest": latest,
            "url": url, "published_at": rel.get("published_at"), "assets": assets,
            "how_to": ["Download the installer and its .sha256 file from the release page.",
                       "Check the checksum: (Get-FileHash <installer> -Algorithm SHA256).Hash.ToLower() must equal "
                       "the value in the .sha256 file.",
                       "Close the app and run the installer: it updates in place and keeps your data.",
                       "The first start of the new version backs up the database before it changes the schema "
                       "(Settings, Backups: 'pre-migrate')."]}


@app.get("/api/system/selftest")
def system_selftest():
    """Runs the numeric engine end to end on synthetic data (verifies an installed build works)."""
    import time

    import numpy as np
    import pandas as pd
    checks = []

    def run(name, fn):
        t = time.perf_counter()
        try:
            detail = fn()
            checks.append({"check": name, "ok": True, "ms": round((time.perf_counter() - t) * 1000), "detail": detail})
        except Exception as e:  # noqa: BLE001
            checks.append({"check": name, "ok": False, "ms": round((time.perf_counter() - t) * 1000),
                           "detail": f"{type(e).__name__}: {e}"})

    def dixon_coles():
        from ..probability_engine.football.dixon_coles import fit_dixon_coles, markets_from_matrix
        rng = np.random.default_rng(0)
        teams = [f"T{i}" for i in range(8)]
        rows = [{"date": pd.Timestamp("2025-01-01") + pd.Timedelta(days=i), "home": teams[i % 8],
                 "away": teams[(i * 3 + 1) % 8] if teams[(i * 3 + 1) % 8] != teams[i % 8] else teams[(i + 1) % 8],
                 "hg": int(rng.poisson(1.5)), "ag": int(rng.poisson(1.1))} for i in range(200)]
        fit = fit_dixon_coles(pd.DataFrame(rows), pd.Timestamp("2025-08-01"))
        p = markets_from_matrix(fit.score_matrix("T0", "T1"))
        s = p[("1X2", "1", None)] + p[("1X2", "X", None)] + p[("1X2", "2", None)]
        assert abs(s - 1) < 1e-6, s
        return f"1X2 sums to {s:.6f}"

    def sklearn_lr():
        from sklearn.linear_model import LogisticRegression
        X = np.random.default_rng(1).normal(size=(200, 3)); y = (X[:, 0] > 0).astype(int)
        return f"accuracy {LogisticRegression().fit(X, y).score(X, y):.2f}"

    def xgb():
        from xgboost import XGBClassifier
        X = np.random.default_rng(2).normal(size=(200, 3)); y = (X[:, 1] > 0).astype(int)
        m = XGBClassifier(n_estimators=10, max_depth=2, verbosity=0, n_jobs=1).fit(X, y)
        return f"accuracy {m.score(X, y):.2f}"

    def db_rw():
        db = get_db()
        db.query("SELECT COUNT(*) FROM predictions")
        return f"schema v{_schema_version(db)}"

    def ai_client():
        # The optional AI-summary client is bundled and its guard works; no request is sent.
        import anthropic

        from ..agents.llm_explainer import check_reply
        anthropic.Anthropic(api_key="selftest-no-request")
        assert check_reply("Odds 2.10 imply 47.6%.", "Odds 2.10, implied 47.6%") == []
        assert check_reply("About 49%.", "Odds 2.10, implied 47.6%")
        return f"anthropic SDK {anthropic.__version__}; numeric guard ok"

    def data_files():
        # files the program reads next to its code; a build without them starts, but pages or strategies are missing
        from ..intelligence import catalogue
        from ..probability_engine.football import closing_model
        from ..research import lab
        n = len(catalogue()["sources"])
        assert n, "the catalogue of data sources is empty"
        assert closing_model.load() is not None, "the closing price model is missing or changed"
        for k in ("football_quant", "market_residual", "tennis_features", "experiments_ae"):
            assert lab.published(k), f"the published study {k} is missing"
        return f"{n} data sources, closing price model {closing_model.load()['model']['version']}, 4 studies"

    def future_test():
        # the locked files are complete and unchanged, and this computer gets the same predictions from them as on the day of the lock
        from ..research.holdout import protocol
        p = protocol.load()
        return f"{p['name']} locked on {p['locked_on']}, largest difference {protocol.check_behaviour():.1e}"

    def first_page():
        o = overview()
        return f"{o['football']['matches_found']} matches, {len(o['providers'])} providers"

    run("database", db_rw)
    run("data_files", data_files)
    run("future_test", future_test)
    run("first_page", first_page)
    run("ai_client", ai_client)
    run("dixon_coles", dixon_coles)
    run("scikit_learn", sklearn_lr)
    run("xgboost", xgb)
    return {"ok": all(c["ok"] for c in checks), "checks": checks}


def _backup_now(reason: str) -> dict:
    """A backup asked for by the user. Any failure is logged and its reason reaches the page."""
    try:
        with get_db().own_connection() as conn:
            return backup_mod.create_backup(conn, reason)
    except (RuntimeError, OSError, sqlite3.Error) as e:
        get_logger("backup").exception("backup (%s) failed", reason)
        raise HTTPException(500, f"The backup was not made: {type(e).__name__}: {e}")


@app.post("/api/system/update/prepare")
def update_prepare():
    """Called by the desktop shell right before it starts the installer of a new version (after the user's click): refuses
    while a job is running and stores a verified backup. The app is not updated without both."""
    db = get_db()
    busy = db.query("SELECT kind FROM jobs WHERE status='running'")
    if busy:
        raise HTTPException(409, "Waiting for a running job to finish: " + ", ".join(sorted({b["kind"] for b in busy})))
    return {"ok": True, "backup": _backup_now("pre-update")["name"]}


@app.get("/api/system/backups")
def backups_list():
    with get_db().own_connection() as conn:
        return backup_mod.list_backups(conn)


@app.post("/api/system/backups")
def backups_create():
    return _backup_now("manual")


@app.post("/api/system/backups/verify")
def backups_verify_all():
    with get_db().own_connection() as conn:
        return [backup_mod.verify_backup(conn, b["name"]) for b in backup_mod.list_backups(conn, check=False)]


@app.post("/api/system/backups/{name}/verify")
def backups_verify(name: str):
    try:
        with get_db().own_connection() as conn:
            return backup_mod.verify_backup(conn, name)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except FileNotFoundError:
        raise HTTPException(404, "no such backup")


@app.post("/api/system/backups/{name}/restore")
def backups_restore(name: str):
    db = get_db()
    try:
        with db._lock:          # no other thread uses the connection, so no job can start until the restore is done
            busy = db.query("SELECT kind FROM jobs WHERE status='running'")
            if busy:
                raise HTTPException(409, "a background job is running (" + ", ".join(sorted({b["kind"] for b in busy}))
                                    + "); wait for it to finish or cancel it, then restore")
            r = backup_mod.restore_backup(db._conn, name)
            # a backup can be made while a job works. Its copy then says "running" for a job nobody is doing, and that would
            # block every new job of the same kind until the next start of the app
            mark_interrupted(db)
            left_over = RUNNER.interrupt_left_over("this backup was made while the job was running")
    except ValueError as e:
        raise HTTPException(400, str(e))
    except FileNotFoundError:
        raise HTTPException(404, "no such backup")
    context.invalidate()
    if automation_mod.CURRENT is not None:
        automation_mod.CURRENT.reconfigure()    # the restored database carries its own automation settings
    RUNNER.recover(left_over)
    audit(db, "backup.restore", {k: r[k] for k in ("restored", "safety_backup", "backup_status", "migrations_applied",
                                                "holdout_results_kept", "paper_bets_missing", "paper_bets_missing_settled")})
    return r


@app.get("/api/system/logs")
def system_logs(n: int = 200):
    return log_tail(max(1, min(n, 2000)))


@app.get("/api/secrets")
def secrets_status():
    return {"store_available": secrets_mod.store_available(), "secrets": secrets_mod.status(),
            "note": "Values are never shown. Bookmaker passwords are not accepted."}


@app.put("/api/secrets/{name}")
def secrets_set(name: str, body: dict):
    try:
        secrets_mod.set_secret(name, str(body.get("value", "")))
    except (ValueError, RuntimeError) as e:
        raise HTTPException(400, str(e))
    return {"name": name, "configured": True}


@app.delete("/api/secrets/{name}")
def secrets_delete(name: str):
    secrets_mod.delete_secret(name)
    return {"name": name, "deleted": True}


@app.get("/api/overview")
def overview():
    db = get_db()
    last = db.one("SELECT * FROM analysis_runs WHERE status='ok' ORDER BY id DESC LIMIT 1")
    last_summary = _j(last["summary_json"], {}) if last else None
    perf = performance(db)
    models = db.query("SELECT sport, version, status, created_at, metrics_json, validation_json FROM model_versions "
                      "WHERE status='active' AND sport='football'")
    from ..learning.paper import paper_stats
    ps = paper_stats(db)
    paper_settled, data = ps["n_settled"], context.dataset_status()
    return {
        "last_run": {"id": last["id"], "finished_at": last["finished_at"], **(last_summary or {})} if last else None,
        "matches_analysed": last_summary.get("events_analysed") if last_summary else None,
        "qualified_bets": last_summary.get("qualified_bets") if last_summary else None,
        "avg_model_confidence": last_summary.get("avg_model_confidence") if last_summary else None,
        # three tracks, never mixed: TRACKED predictions, PAPER bets, REAL user bets (risk)
        "tracked": {"label": "TRACKED - last pre-match state of the system's selections, flat 1 unit, not money",
                    "win_rate": perf.get("win_rate", INSUFFICIENT), "roi": perf.get("roi", INSUFFICIENT),
                    "yield": perf.get("yield", INSUFFICIENT), "settled": perf["settled_qualified"]},
        "paper": {"label": "PAPER - simulated bets recorded before kick-off, never placed",
                  "settled": paper_settled, "open": ps["n_open"],
                  "yield": ps["flat"]["yield"] if "flat" in ps else INSUFFICIENT,
                  "clv_mean": (ps.get("clv") or {}).get("mean") if "clv" in ps else None,
                  "verdict": ps["verdict"], "validation": ps["validation"]["status"],
                  "validation_failed": ps["validation"]["failed"], "chain_ok": ps["chain"]["ok"]},
        "total_predictions": perf["total_predictions"], "settled_qualified": perf["settled_qualified"],
        "recent_results": perf["recent_results"][:10],
        "active_models": [{**m, "metrics": _j(m.pop("metrics_json"), {}), "validation": shown_validation(db, m["version"], m.pop("validation_json"))}
                          for m in models],
        "data": data,
        "risk": RiskManager(db).status(),
        "unread_alerts": db.one("SELECT COUNT(*) n FROM alerts WHERE is_read=0")["n"],
        "sources": sources_status(),
        "feed": feed_status(db), "missing_prices_48h": len(tasks.missing_prices(db)),
        "upcoming_72h": tasks.upcoming_events_n(db), "upcoming_priced_72h": tasks.upcoming_priced_events(db),
        "automation": dashboard.automation_summary(db), "providers": dashboard.provider_summary(db),
        "football": dashboard.football_counts(db, last_summary, data),
        "model_quality": dashboard.model_quality(db), "tracks": dashboard.tracks(db, perf, _real_bets(db)),
    }


# ---------------------------------------------------------------- matches / analysis
@app.get("/api/matches")
def matches(hours: int = 72):
    db = get_db()
    out = []
    for e in upcoming_events(db, hours, sport="football"):
        preds = db.query("SELECT market, selection, line, qualified, ev, confidence, data_quality, model_prob, odds "
                         "FROM predictions WHERE event_id=?", (e["id"],))
        mapping = db.one("SELECT * FROM event_mapping WHERE event_id=?", (e["id"],))
        best = max(preds, key=lambda p: (p["qualified"], p["ev"]), default=None)
        ref = db.one("SELECT at, price_status, payload_json FROM event_analyses WHERE event_id=? ORDER BY id DESC LIMIT 1",
                     (e["id"],))
        cons = consensus(db, e["id"])
        q = odds_quality.assess(db, e, reference=cons)
        n_odds = len(q.offered())
        rel = {r["reliability"]: r["n"] for r in db.query("SELECT reliability, COUNT(*) n FROM player_reports WHERE event_id=? "
                                                          "GROUP BY reliability", (e["id"],))}
        out.append({**e, "n_odds": n_odds, "analysed": bool(preds), "complete_market": complete_market(db, e["id"], cons),
                    "reference_books": len(cons["books"]) if cons else 0, "player_reports": rel,
                    "price_status": q.status, "price_age_hours": q.age_hours,
                    "reference": {**_j(ref["payload_json"], {}), "at": ref["at"]} if ref else None,
                    "mapped": bool(mapping), "n_qualified": sum(p["qualified"] for p in preds),
                    "best": None if not best else {**best, "label": selection_label(best["market"], best["selection"],
                                                                                    best["line"])},
                    "confidence": preds[0]["confidence"] if preds else None,
                    "data_quality": preds[0]["data_quality"] if preds else None})
    return out


@app.get("/api/matches/{event_id}")
def match_detail(event_id: int):
    db = get_db()
    e = db.one("SELECT * FROM events WHERE id=?", (event_id,))
    if not e:
        raise HTTPException(404, "event not found")
    m = db.one("SELECT * FROM event_mapping WHERE event_id=?", (event_id,))
    preds = [_pred_row(p) for p in db.query("SELECT * FROM predictions WHERE event_id=? ORDER BY qualified DESC, ev DESC",
                                            (event_id,))]
    return {"event": {**e, "label": f"{e['home']} - {e['away']}"},
            "mapping": _j(m["match_info_json"], {}) if m else None, "predictions": preds,
            "odds_history": odds_history(db, event_id),
            "reference_analyses": [{"at": r["at"], "price_status": r["price_status"], **_j(r["payload_json"], {})}
                                   for r in db.query("SELECT * FROM event_analyses WHERE event_id=? ORDER BY id DESC "
                                                     "LIMIT 20", (event_id,))],
            "model_details": preds[0]["details"] if preds else None}


@app.get("/api/value-bets")
def value_bets(qualified_only: bool = True, limit: int = 200):
    db = get_db()
    sql = ("SELECT p.* FROM predictions p JOIN events e ON e.id=p.event_id WHERE e.status='scheduled' AND e.sport='football' "
           "AND p.start_time >= strftime('%Y-%m-%dT%H:%M:%S','now')")
    if qualified_only:
        sql += " AND p.qualified=1"
    # conservative ranking (audit phase 4): the EV at the lower end of the uncertainty interval first
    rows = [_pred_row(p) for p in db.query(sql + " ORDER BY p.qualified DESC, COALESCE(p.ev_conservative, -9) DESC, "
                                                 "p.ev DESC LIMIT ?", (limit,))]
    return {"items": rows, "message": None if rows or not qualified_only else "NO QUALIFIED BETS TODAY."}


# ---------------------------------------------------------------- tickets / bets
@app.get("/api/tickets")
def tickets(run_id: int | None = None):
    db = get_db()
    if run_id is None:
        r = db.one("SELECT id, summary_json FROM analysis_runs WHERE status='ok' ORDER BY id DESC LIMIT 1")
        run_id = r["id"] if r else -1
        msg = (_j(r["summary_json"], {}) or {}).get("message") if r else "No analysis has been run yet."
    else:
        msg = None
    rows = db.query("SELECT * FROM tickets WHERE run_id=? ORDER BY category, id", (run_id,))
    out = {"conservative": [], "balanced": [], "research": []}       # runs before 0.5.0 also have "higher_risk"
    for t in rows:
        out.setdefault(t["category"], []).append({**t, "legs": _j(t.pop("legs_json"), []), "risks": _j(t.pop("risks_json"), {})})
    return {"run_id": run_id, "message": msg, "tickets": out, "risk": RiskManager(db).status(),
            "report": _ticket_report(db, run_id), "research": _ticket_report(db, run_id, "research"),
            "labels": {"research": RESEARCH_LABEL}}


@app.post("/api/tickets/check")
def ticket_check(body: dict = Body(...)):
    """Joint probability of the user's own combination, also for several selections of one match. Never a recommendation."""
    from ..ticket_builder.check import CheckError, check
    try:
        return check(get_db(), body.get("selections") or [])
    except CheckError as e:
        raise HTTPException(422, str(e)) from None


def _ticket_report(db, run_id: int, part: str = "report") -> dict | None:
    """Why combinations were rejected in that run (ticket optimizer step of the agent run), or None."""
    r = db.one("SELECT summary_json FROM analysis_runs WHERE id=?", (run_id,))
    agent_run = (_j(r["summary_json"], {}) or {}).get("agent_run_id") if r else None
    if agent_run is None:
        return None
    st = db.one("SELECT output_json FROM agent_steps WHERE run_id=? AND agent='ticket_optimizer'", (agent_run,))
    return (_j(st["output_json"], {}) or {}).get(part) if st else None


class Decision(BaseModel):
    decision: str   # accepted_by_user | rejected_by_user


@app.post("/api/tickets/{ticket_id}/decision")
def ticket_decision(ticket_id: int, d: Decision):
    if d.decision not in ("accepted_by_user", "rejected_by_user"):
        raise HTTPException(400, "invalid decision")
    # only an open, unsettled ticket can be decided on: a settled one is final, and a superseded proposal was
    # replaced by a newer analysis of the same matches (decide on the newer ticket instead)
    n = get_db().execute("UPDATE tickets SET status=? WHERE id=? AND result IS NULL AND status IN "
                         "('proposed','accepted_by_user','rejected_by_user')", (d.decision, ticket_id)).rowcount
    if n != 1:
        row = get_db().one("SELECT status, result FROM tickets WHERE id=?", (ticket_id,))
        if not row:
            raise HTTPException(404, "ticket not found")
        raise HTTPException(409, f"ticket is {row['result'] or row['status']}; it can no longer be decided on")
    return {"ok": True, "note": "Recorded only. Place the ticket yourself on AdmiralBet if you decide to play it."}


class UserBet(BaseModel):
    ticket_id: int | None = None
    stake: float
    total_odds: float


@app.post("/api/bets")
def record_bet(b: UserBet):
    rm = RiskManager(get_db())
    st = rm.status()
    try:
        bid = rm.record_user_bet(b.ticket_id, b.stake, b.total_odds)
    except ValueError as e:
        raise HTTPException(400, str(e))
    warn = []
    if st["budget"] > 0 and b.stake > st["budget"] * float(get_db().get_settings()["risk.max_stake_pct"]) / 100:
        warn.append("Stake exceeds your max % per ticket.")
    if st["daily_limit_reached"]:
        warn.append("Daily loss limit already reached.")
    return {"id": bid, "warnings": warn}


@app.get("/api/bets")
def list_bets():
    return get_db().query("SELECT * FROM user_bets ORDER BY id DESC")


@app.post("/api/bets/{bet_id}/settle")
def settle_bet(bet_id: int, status: str = Body(..., embed=True), payout_odds: float | None = Body(None, embed=True)):
    if status not in ("won", "lost", "void"):
        raise HTTPException(400, "status must be won|lost|void")
    try:
        RiskManager(get_db()).settle_user_bet(bet_id, status, payout_odds)
    except KeyError:
        raise HTTPException(404, "unknown bet")
    except ValueError as e:
        raise HTTPException(400, str(e))
    except AlreadySettled as e:
        raise HTTPException(409, f"{e}. Use the correction (with a reason) instead.")
    return RiskManager(get_db()).status()


@app.post("/api/bets/{bet_id}/correct")
def correct_bet(bet_id: int, status: str = Body(...), reason: str = Body(...),
                payout_odds: float | None = Body(None)):
    try:
        return RiskManager(get_db()).correct_user_bet(bet_id, status, reason, payout_odds)
    except KeyError:
        raise HTTPException(404, "unknown bet")
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/audit-log")
def audit_log(limit: int = 200):
    from ..core.audit import recent
    return recent(get_db(), max(1, min(int(limit), 1000)))


# ---------------------------------------------------------------- odds monitor / alerts
@app.get("/api/odds-monitor")
def odds_monitor():
    db = get_db()
    return {"moves": detect_moves(db),
            "alerts": db.query("SELECT * FROM alerts ORDER BY id DESC LIMIT 100"),
            "note": "A price move is a market signal, not proof that an outcome became more or less likely."}


@app.post("/api/alerts/read")
def alerts_read():
    get_db().execute("UPDATE alerts SET is_read=1")
    return {"ok": True}


# ---------------------------------------------------------------- history / performance / backtests
@app.get("/api/predictions")
def predictions(status: str = Query("all"), qualified_only: bool = False, limit: int = 500, offset: int = 0,
                sport: str = "football"):
    """Football by default. sport=all also returns the stored predictions of the sports that are no longer analysed."""
    sql, params = "SELECT * FROM predictions WHERE 1=1", []
    if sport != "all":
        sql += " AND sport=?"
        params.append(sport)
    if status == "settled":
        sql += " AND result IS NOT NULL"
    elif status == "open":
        sql += " AND result IS NULL"
    if qualified_only:
        sql += " AND qualified=1"
    rows = get_db().query(sql + " ORDER BY start_time DESC LIMIT ? OFFSET ?", (*params, limit, offset))
    return [_pred_row(r) for r in rows]


@app.get("/api/performance")
def perf():
    return performance(get_db())


@app.get("/api/paper")
def paper(limit: int = 500):
    from ..learning.consensus_strategy import CLOSE_RULE_TEXT, RULE_TEXT
    from ..learning.paper import CONSENSUS_PRICE, PREDICTED_CLOSE, STRATEGIES, paper_stats, shown_status
    db = get_db()
    rows = db.query("SELECT * FROM paper_bets ORDER BY id DESC LIMIT ?", (limit,))
    for r in rows:
        r["shown_status"], r["strategy_name"] = shown_status(r), STRATEGIES[r["strategy"]]
        r["context"] = _j(r.pop("context_json"), None)
    return {"stats": paper_stats(db), "bets": rows,
            "consensus": {"stats": paper_stats(db, strategy=CONSENSUS_PRICE), "rule": RULE_TEXT},
            "predicted_close": {"stats": paper_stats(db, strategy=PREDICTED_CLOSE), "rule": CLOSE_RULE_TEXT},
            "note": "Paper bets are simulated, recorded before kick-off and never placed with any bookmaker."}


@app.get("/api/paper/verify")
def paper_verify():
    from ..learning.paper import verify_chain
    return verify_chain(get_db())


@app.get("/api/backtests")
def backtests():
    rows = get_db().query("SELECT id, created_at, sport, model_version, metrics_json FROM backtest_runs ORDER BY id DESC")
    return [{**r, "metrics": _j(r.pop("metrics_json"), {})} for r in rows]


@app.get("/api/backtests/{bid}")
def backtest(bid: int):
    r = get_db().one("SELECT * FROM backtest_runs WHERE id=?", (bid,))
    if not r:
        raise HTTPException(404)
    return {**r, "report": _j(r.pop("report_json"), {}), "config": _j(r.pop("config_json"), {}),
            "metrics": _j(r.pop("metrics_json"), {})}


@app.get("/api/models")
def models():
    rows = get_db().query("SELECT sport, version, status, created_at, metrics_json, validation_json FROM model_versions "
                          "ORDER BY id DESC")
    for r in rows:
        r["validation"] = shown_validation(get_db(), r["version"], r.pop("validation_json"))
    return rows


@app.post("/api/models/{sport}/{version}/promote")
def promote_model(sport: str, version: str, reason: str = Body("", embed=True)):
    try:
        promote(get_db(), sport, version, reason)
    except KeyError:
        raise HTTPException(404, "unknown version")
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


# ---------------------------------------------------------------- settings / risk
@app.get("/api/settings")
def get_settings():
    return {"values": get_db().get_settings(), "defaults": DEFAULT_SETTINGS, "markets": MARKETS,
            "bounds": SETTING_BOUNDS, "choices": SETTING_CHOICES}


@app.put("/api/settings")
def put_settings(values: dict = Body(...)):
    db = get_db()
    try:
        clean = validate_settings(values, db.get_settings())
        before = db.get_settings()
        out = db.set_settings(clean)
    except SettingsError as e:
        raise HTTPException(400, str(e))
    changed = {k: {"from": before.get(k), "to": v} for k, v in clean.items() if before.get(k) != v}
    if changed:
        audit(db, "settings.update", {"changed": changed})
    if automation:
        automation.reconfigure()
    return out


@app.get("/api/risk")
def risk_status():
    return RiskManager(get_db()).status()


@app.post("/api/system/stop")
def stop():
    st = RiskManager(get_db()).set_stopped(True)
    st["jobs_cancelled"] = RUNNER.cancel_all("system stopped (kill switch)")
    if automation:
        automation.reconfigure()
    return st


@app.post("/api/system/start")
def start():
    st = RiskManager(get_db()).set_stopped(False)
    if automation:
        automation.reconfigure()
    return st


# ---------------------------------------------------------------- jobs: analysis / training / data
@app.post("/api/analysis/run")
def analysis_run(hours: int = 72):
    if get_db().get_settings()["risk.system_stopped"]:
        raise HTTPException(409, "System is stopped (kill switch).")
    s = get_db().get_settings()
    return start_job("analysis", tasks.analysis_fn(hours, "manual"), timeout_s=float(s["agents.max_run_seconds"]) + 120)


@app.get("/api/analysis/runs")
def analysis_runs():
    rows = get_db().query("SELECT id, started_at, finished_at, status, summary_json FROM analysis_runs "
                          "ORDER BY id DESC LIMIT 30")
    return [{**r, "summary": _j(r.pop("summary_json"), {})} for r in rows]


@app.get("/api/analysis/runs/{rid}")
def analysis_run_detail(rid: int):
    r = get_db().one("SELECT * FROM analysis_runs WHERE id=?", (rid,))
    if not r:
        raise HTTPException(404)
    return {**r, "summary": _j(r.pop("summary_json"), {})}


@app.post("/api/training/{sport}")
def training(sport: str, download: bool = True):
    fns = {"football": train_football, "tennis": train_tennis}
    if sport not in fns:
        raise HTTPException(400, "training available for football and tennis")
    return start_job(f"training-{sport}", lambda log: fns[sport](get_db(), download=download, log=log))


@app.post("/api/research/studies/run")
def research_run():
    from ..pipeline.training import run_research
    return start_job("research-studies", lambda log: run_research(get_db(), log=log))


@app.get("/api/research/studies")
def research_studies():
    """Latest stored de-vig and correlation studies (football), condensed for display."""
    from ..research.studies import latest_study
    db = get_db()
    out = {}
    dv = latest_study(db, "devig", "football")
    if dv:
        r = dv["result"]
        from ..research.devig_study import BOOKS
        books = {}
        stored = r.get("books", {})
        for book in [b for b in BOOKS if b in stored] + [b for b in stored if b not in BOOKS]:
            mk = stored[book]
            books[book] = {}
            for name, x in mk.items():
                if x.get("status") != "ok":
                    books[book][name] = {"status": x.get("status")}
                    continue
                books[book][name] = {"n": x["n_evaluated"], "mean_margin": x["mean_margin"],
                                     "best": x["best_log_loss"],
                                     "methods": {m: {"log_loss": e["log_loss"],
                                                     "vs_power": e.get("vs_power_log_loss")}
                                                 for m, e in x["methods"].items()}}
        out["devig"] = {"id": dv["id"], "created_at": dv["created_at"], "integrity_ok": dv["integrity_ok"],
                        "data": r.get("data"), "decision_rule": r.get("decision_rule"), "decision": r.get("decision"),
                        "gate_effect": r.get("gate_effect"), "books": books}
    co = latest_study(db, "correlation", "football")
    if co:
        r = co["result"]
        main_pairs = ("H|H", "D|D", "A|A", "O25|O25", "H|A", "H|O25")
        out["correlation"] = {"id": co["id"], "created_at": co["created_at"], "integrity_ok": co["integrity_ok"],
                              "data": r.get("data"), "summary": r.get("summary"), "use_in_tickets": r.get("use_in_tickets"),
                              "pairs": {rel: {k: tab[k] for k in main_pairs if k in tab}
                                        for rel, tab in r.get("relations", {}).items()}}
    return out


@app.post("/api/settle")
def settle_now():
    if get_db().get_settings()["risk.system_stopped"]:
        raise HTTPException(409, "System is stopped (kill switch).")
    return start_job("settlement", tasks.settlement_fn)


@app.get("/api/jobs")
def jobs(limit: int = 50, kind: str | None = None):
    return list_jobs(limit, kind)


@app.post("/api/jobs/{jid}/cancel")
def job_cancel(jid: str):
    j = RUNNER.cancel(jid)
    if not j:
        raise HTTPException(404)
    audit(get_db(), "job.cancel", {"job": jid, "kind": j["kind"]})
    return j


@app.get("/api/jobs/{jid}")
def job(jid: str):
    j = get_job(jid)
    if not j:
        raise HTTPException(404)
    return j


@app.post("/api/data/download/{sport}")
def data_download(sport: str):
    db = get_db()
    s = db.get_settings()
    if sport == "football":
        fn = lambda log: {"files": FootballDataUK().download(list(s["sources.football_leagues"]),
                                                             seasons_for(int(s["sources.football_seasons_back"]) + 1),
                                                             log=log)}
    elif sport == "tennis":
        from datetime import date
        y = date.today().year
        fn = lambda log: {"files": TennisDataUK().download(list(range(y - int(s["sources.tennis_years_back"]) - 1, y + 1)),
                                                           log=log)}
    else:
        raise HTTPException(400, "football or tennis")

    def run(log):
        from ..core import api_usage
        r = fn(log)
        api_usage.charge(get_db(), "football_data_uk" if sport == "football" else "tennis_data_uk", len(r["files"]))
        context.invalidate()
        return r
    return start_job(f"download-{sport}", run)


@app.get("/api/data/status")
def data_status():
    return context.dataset_status()


# ---------------------------------------------------------------- sources / import
def sources_status() -> dict:
    s = get_db().get_settings()
    return {"admiralbet_manual": ManualImportProvider().status(),
            "admiralbet_web": AdmiralBetWebProvider(s).status(),
            "football_data_uk": {"ready": True, "kind": "historical results + odds", **FootballDataUK().available()},
            "tennis_data_uk": {"ready": True, "kind": "historical results + odds"},
            "basketball": {"ready": context.basketball_games_path().exists(),
                           "note": f"Place a games CSV at {context.basketball_games_path()} (date,league,home,away,"
                                   "home_pts,away_pts). Model is experimental and never qualifies bets."}}


@app.get("/api/sources")
def sources():
    return sources_status()


@app.post("/api/sources/admiralbet/probe")
def probe():
    return AdmiralBetWebProvider(get_db().get_settings()).probe()


class ImportBody(BaseModel):
    text: str
    format: str = "csv"
    simulated: bool = False            # test data: stored as SIMULATED for good


def _import_mapper():
    """Team names of the results data, to recognise a fixture under another spelling. None when no results are downloaded."""
    from ..pipeline import context as data_ctx
    from ..pipeline.daily import Mapper
    try:
        data = data_ctx.load_datasets()
        return None if data["football"].empty else Mapper(data)
    except Exception as e:                       # the import must work without the results data
        get_logger("import").warning("import without name mapping: %s", type(e).__name__)
        return None


def _import_response(plan: dict) -> dict:
    ok_events = [e for e in plan["events"] if not e["rejected"] and e["snapshots"]]
    return {**plan, "parsed_events": len(ok_events), "parsed_odds": plan["odds_accepted"],
            "stored": plan.get("stored") or {"events": 0, "new_odds_snapshots": 0}}


@app.post("/api/import/odds/preview")
def import_odds_preview(body: ImportBody):
    """Check an import without writing anything."""
    try:
        return _import_response(importer.preview(get_db(), body.text, body.format, mapper=_import_mapper(),
                                                 simulated=body.simulated))
    except importer.ImportError_ as e:
        raise HTTPException(400, f"Could not read input: {e}")


@app.post("/api/import/odds")
def import_odds(body: ImportBody):
    """Check and store: invalid rows/markets are dropped, the rest is stored with an import_log record."""
    try:
        return _import_response(importer.commit(get_db(), body.text, body.format, mapper=_import_mapper(),
                                                simulated=body.simulated))
    except importer.ImportError_ as e:
        raise HTTPException(400, f"Could not read input: {e}")


@app.get("/api/import/log")
def import_log(limit: int = 20):
    return importer.recent_imports(get_db(), max(1, min(int(limit), 200)))


@app.get("/api/odds/closing-coverage")
def odds_closing_coverage(hours: float = 48):
    s = get_db().get_settings()
    return closing_coverage(get_db(), float(s["settlement.max_closing_gap_minutes"]), max(1.0, min(hours, 168.0)))


@app.get("/api/matches/{event_id}/sources")
def match_sources(event_id: int):
    db = get_db()
    if not db.one("SELECT id FROM events WHERE id=?", (event_id,)):
        raise HTTPException(404, "event not found")
    return source_comparison(db, event_id, db.get_settings()["filter.devig_method"])


@app.get("/api/import/template")
def import_template():
    return {"csv": "sport,league,start_time,home,away,market,selection,line,odds,surface,best_of,seen_at\n"
                   "football,Premier League,2026-12-20 16:00,Arsenal,Chelsea,,1,,2.10,,,\n"
                   "football,Premier League,2026-12-20 16:00,Arsenal,Chelsea,,X,,3.40,,,\n"
                   "football,Premier League,2026-12-20 16:00,Arsenal,Chelsea,,2,,3.60,,,\n"
                   "football,Premier League,2026-12-20 16:00,Arsenal,Chelsea,,3+,,1.85,,,\n"
                   "football,Premier League,2026-12-20 16:00,Arsenal,Chelsea,,0-2,,1.95,,,\n",
            "note": "Example rows only (format illustration) - replace with the odds you see on admiralbet.rs. "
                    "start_time and seen_at are Belgrade local time; seen_at (optional) is when you saw the price, "
                    "default now. Use '.' as decimal separator. Use Preview to check before storing."}


# ---------------------------------------------------------------- static dashboard
if CONFIG.frontend_dist.exists():
    app.mount("/assets", StaticFiles(directory=CONFIG.frontend_dist / "assets"), name="assets")

    _dist = CONFIG.frontend_dist.resolve()

    @app.get("/{path:path}")
    def spa(path: str):
        if path.startswith("api/"):
            raise HTTPException(404)
        f = (_dist / path).resolve()
        # top-level static files of the build (logo, icons); never anything outside the build folder
        if path and f.parent == _dist and f.is_file():
            return FileResponse(f)
        return FileResponse(_dist / "index.html")
