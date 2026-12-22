"""Automation, notifications, daily reports and external-call usage (audit phase 5)."""
from __future__ import annotations

from fastapi import APIRouter, Body, HTTPException
from fastapi.responses import PlainTextResponse

from ..core import api_usage
from ..core.audit import audit
from ..db import get_db
from ..learning import daily_report
from ..notifications import listing, mark_read, take_for_desktop
from ..pipeline import automation as automation_mod
from ..pipeline import autopilot

router = APIRouter()


def _auto() -> automation_mod.Automation:
    a = automation_mod.CURRENT
    if a is None:                         # e.g. a test client without the app's lifespan
        a = automation_mod.Automation(start=False)
    return a


@router.get("/api/automation")
def automation_status():
    return _auto().status()


def _set_paused(paused: bool) -> dict:
    db = get_db()
    before = bool(db.get_settings()["automation.paused"])
    db.set_settings({"automation.paused": paused})
    if before != paused:
        audit(db, "automation.pause" if paused else "automation.resume", {})
    a = automation_mod.CURRENT
    return a.reconfigure() if a else _auto().status()


@router.post("/api/automation/pause")
def automation_pause():
    """No scheduled job starts while paused. Jobs already running finish; manual runs stay possible."""
    return _set_paused(True)


@router.post("/api/automation/resume")
def automation_resume():
    return _set_paused(False)


@router.post("/api/automation/run/{task}")
def automation_run(task: str):
    try:
        r = _auto().run_now(task)
    except KeyError:
        raise HTTPException(404, f"unknown task; choose one of {sorted(automation_mod.TASKS)}")
    if not r["started"] and "job" not in r:
        raise HTTPException(409, r["reason"])
    return r["job"]


@router.get("/api/autopilot")
def autopilot_status():
    return autopilot.status(get_db())


@router.post("/api/autopilot/start")
def autopilot_start():
    """Started by the user: turns on the schedule and background runs, then runs the jobs of a first day in order."""
    try:
        return autopilot.start(get_db())
    except autopilot.Stopped as e:
        raise HTTPException(409, str(e))


@router.get("/api/api-usage")
def usage():
    db = get_db()
    return {**api_usage.summary(db, db.get_settings()),
            "last_days": db.query("SELECT day, SUM(calls) calls FROM api_usage GROUP BY day ORDER BY day DESC LIMIT 14")}


# ---------------------------------------------------------------- notifications
@router.get("/api/notifications")
def notifications(limit: int = 50, unread_only: bool = False):
    return listing(get_db(), limit, unread_only)


@router.post("/api/notifications/read")
def notifications_read(body: dict | None = Body(None)):
    ids = (body or {}).get("ids")
    if ids is not None and not (isinstance(ids, list) and all(isinstance(i, int) for i in ids)):
        raise HTTPException(400, "ids must be a list of integers")
    return {"marked": mark_read(get_db(), ids)}


@router.post("/api/notifications/desktop")
def notifications_desktop():
    """Notifications to show as desktop pop-ups now; each is returned once."""
    db = get_db()
    return take_for_desktop(db, db.get_settings())


# ---------------------------------------------------------------- daily reports
@router.get("/api/reports/daily")
def reports_daily():
    return daily_report.listing(get_db())


@router.get("/api/reports/daily/{day}")
def report_daily(day: str):
    if day.endswith(".md"):
        r = daily_report.get(get_db(), day[:-3])
        if not r:
            raise HTTPException(404)
        return PlainTextResponse(daily_report.to_markdown(r["report"]), media_type="text/markdown",
                                 headers={"Content-Disposition": f'attachment; filename="daily-report-{r["day"]}.md"'})
    r = daily_report.get(get_db(), day)
    if not r:
        raise HTTPException(404)
    return r


@router.post("/api/reports/daily/{day}/save")
def report_daily_save(day: str):
    """Desktop: writes the report as Markdown into the app's exports folder."""
    from .routes_ui import _save
    r = daily_report.get(get_db(), day)
    if not r:
        raise HTTPException(404)
    return _save(f"daily-report-{r['day']}.md", daily_report.to_markdown(r["report"]).encode("utf-8"))
