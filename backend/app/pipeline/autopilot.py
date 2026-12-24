"""Autopilot: one place that says what already runs by itself, what is still missing, and one button that starts the rest.

It adds no new rule. It turns on switches that exist, starts jobs that exist in the right order (matches, model, AdmiralBet
prices, analysis), and every gate of those jobs still applies. It never clears the kill switch, never accepts a price source
without its contract test, never lowers a threshold and never places a bet.
"""
from __future__ import annotations

import time
from datetime import datetime, timezone

from ..core import windows_task
from ..core.audit import audit
from ..db import Database, get_db
from . import automation as au
from . import tasks
from .jobs import RUNNER

KIND = "autopilot"
ACTIVE = ("running", "retry_wait")
MAX_S = 2 * 3600.0              # the whole first run; each job inside keeps its own time limit
POLL_S = 1.0


class Stopped(RuntimeError):
    """The kill switch is on. Only the user clears it, on its own page."""


def _auto() -> "au.Automation":
    return au.CURRENT or au.Automation(start=False)


def _active_model(db: Database) -> dict | None:
    return db.one("SELECT version FROM model_versions WHERE sport='football' AND status='active' ORDER BY id DESC LIMIT 1")


def _proof(db: Database) -> dict:
    from ..learning.paper import CONSENSUS_PRICE, PREDICTED_CLOSE, VALIDATION_MIN_BETS, paper_stats, strategy_validated
    n = {k: paper_stats(db, strategy=k) for k in (CONSENSUS_PRICE, PREDICTED_CLOSE)}
    n["model_value"] = paper_stats(db)
    best = max(n.values(), key=lambda s: s["n_settled"])
    return {"validated": bool(strategy_validated(db)), "settled": best["n_settled"], "needed": VALIDATION_MIN_BETS,
            "open": sum(s["n_open"] for s in n.values())}


def status(db: Database) -> dict:
    """state per step: ok | wait (the app does it) | you (only the user can) | off."""
    from ..providers import admiralbet_feed
    s = db.get_settings()
    stopped, paused = bool(s["risk.system_stopped"]), bool(s["automation.paused"])
    feed, model, bg, proof = admiralbet_feed.status(db, s), _active_model(db), windows_task.status(s), _proof(db)
    matches, priced = tasks.upcoming_events_n(db), tasks.upcoming_priced_events(db)
    compared = tasks.upcoming_with_reference(db) if matches else 0
    job = db.one("SELECT id, status, started_at, finished_at, error FROM jobs WHERE kind=? ORDER BY created_at DESC, rowid DESC LIMIT 1", (KIND,))
    running = bool(job and job["status"] in ACTIVE)
    steps = []

    def add(key, title, state, detail):
        steps.append({"key": key, "title": title, "state": state, "detail": detail})

    add("schedule", "Automatic schedule", "you" if stopped else "off" if paused else "ok",
        "the kill switch is on; only you can clear it in Settings" if stopped else "paused" if paused else
        "matches, results, analysis, settlement and reports start on time")
    add("matches", "Matches and prices of other bookmakers", "ok" if compared else "wait",
        "none found yet; looked up automatically" if not matches else
        f"{matches} match(es) in the next 72 h, " + (f"{compared} with prices of at least 3 other bookmakers" if compared else
                                                    "none with prices of 3 other bookmakers yet; looked up automatically"))
    add("model", "Football model", "ok" if model else "wait",
        f"{model['version']} is active" if model else "not trained yet; the start button trains it")
    if feed["state"] in ("CONNECTED", "CONFIRMED"):
        add("prices", "AdmiralBet prices", "wait" if feed["waiting"] and not priced else "ok", f"{priced} match(es) with a price" + (
            f"; {feed['waiting']}" if feed["waiting"] else "") + (
            "" if feed["state"] == "CONFIRMED" else "; compare the sample with admiralbet.rs on the Data Providers page"))
    elif feed["state"] == "DEGRADED":
        add("prices", "AdmiralBet prices", "wait", feed["reason"])
    else:
        add("prices", "AdmiralBet prices", "you", f"{feed['text']}: {feed['reason']}")
    if not bg["supported"]:
        add("background", "Work while the app is closed", "off", f"works {bg['reason']}")
    else:
        on = bg["enabled"] and bg["installed"]
        add("background", "Work while the app is closed", "ok" if on else "off", bg["error"] or (
            f"Windows starts a check every {bg['minutes']} minutes" if on else "off; the start button turns it on"))
    waiting = feed["state"] == "UNAVAILABLE" and not proof["open"]
    add("proof", "Proof that the bets make money", "ok" if proof["validated"] else "off" if waiting else "wait",
        "minimum criteria passed; still no guarantee of profit" if proof["validated"] else
        f"not proven: {proof['settled']} of at least {proof['needed']} settled paper bets, {proof['open']} open"
        + ("; new ones need AdmiralBet prices" if waiting else ""))
    by = {x["key"]: x["state"] for x in steps}
    startable = not stopped and not running and (by["schedule"] == "off" or by["model"] == "wait"
                                                 or (by["background"] == "off" and bg["supported"]))
    need = next((x["key"] for x in steps if x["state"] == "you"), None)
    state = "STOPPED" if stopped else "WORKING" if running else "OFF" if paused else "NEEDS YOU" if need else \
        "READY TO START" if startable else "RUNNING"
    return {"state": state, "steps": steps, "needs": need, "can_start": startable, "job": job, "key_stored": feed["configured"],
            "never": "Autopilot prepares, records and settles. It never places a bet: you do that yourself on the official site. "
                     "Most days the right answer is NO BET."}


# ------------------------------------------------------------------------------------------------ start
def _wait(job: dict, log, end: float) -> str:
    """Waits for a job. log.check() raises when Autopilot itself is cancelled, so nothing further is started then."""
    beat = time.monotonic()
    while job["status"] in ACTIVE:
        if time.monotonic() > end:
            return "still running"
        time.sleep(POLL_S)
        log.check()
        if time.monotonic() - beat > 15:
            beat = time.monotonic()
            log.flush()                      # also the heartbeat of this job
        job = RUNNER.get(job["id"]) or {"status": "missing"}
    return job["status"]


def _first_run(log) -> dict:
    """The jobs of a first day, one after another, because each needs the result of the one before."""
    from ..providers import admiralbet_feed
    from .training import train_football
    db, end, out, bad = get_db(), time.monotonic() + MAX_S, {}, []

    def run(name, start):
        if db.get_settings()["risk.system_stopped"]:
            out[name] = "not started: kill switch"
            return
        r = start()
        job = r.get("job", r)
        if job.get("id") and job.get("deduplicated"):      # the schedule was faster: that job began before this step's input was ready
            _wait(job, log, end)
            r = start()
            job = r.get("job", r)
        out[name] = _wait(job, log, end) if job.get("id") else f"not started: {r.get('reason')}"
        line = f"{name}: {out[name]}"
        if job.get("id") and out[name] not in ("done", "skipped"):
            line = f"{name}: {(RUNNER.get(job['id']) or {}).get('error') or out[name]}"
            bad.append(line)
        log(line)

    run("matches", lambda: _auto().run_now("fixtures"))
    if _active_model(db):
        run("results", lambda: _auto().run_now("data_refresh"))
    else:
        log("training the first football model on downloaded results; this takes a few minutes")
        run("model", lambda: RUNNER.start("training-football", lambda lg: train_football(get_db(), download=True, log=lg)))
    if admiralbet_feed.due(db, db.get_settings())[0]:
        run("prices", lambda: _auto().run_now("admiralbet_feed"))
    else:
        out["prices"] = "nothing due"
    run("analysis", lambda: _auto().run_now("analysis"))
    r = {"steps": out, "finished_at": datetime.now(timezone.utc).isoformat()}
    return r | {"error": "; ".join(bad)[:450]} if bad else r       # a run with a failed step is never shown as done


def start(db: Database) -> dict:
    s = db.get_settings()
    if s["risk.system_stopped"]:
        raise Stopped("The kill switch is on. Clear it in Settings first; Autopilot never does that for you.")
    change = {}
    if s["automation.paused"]:
        change["automation.paused"] = False
    if windows_task.supported()[0] and not s["automation.background"]:
        change["automation.background"] = True
    if change:
        db.set_settings(change)
    if au.CURRENT:
        au.CURRENT.reconfigure()
    job = RUNNER.start(KIND, _first_run, trigger="manual", timeout_s=MAX_S + 300)
    audit(db, "autopilot.start", {"changed": sorted(change), "job": job["id"], "already_active": bool(job.get("deduplicated"))})
    return status(db)
