"""External calls per local day (audit phase 5): a ledger and a cap for scheduled jobs.

Every external request the automation makes is charged here (analysis-run providers, result downloads, provider
checks). Scheduled jobs check the cap BEFORE they start: a job that could exceed it is skipped, never half-run.
Manual actions are counted too, but the user can always start them (the per-run caps still apply).
"""
from __future__ import annotations

from datetime import datetime, timezone

from ..db import Database
from ..risk_management.risk import local_date


def today(now: datetime | None = None) -> str:
    return local_date(now or datetime.now(timezone.utc)).isoformat()


def charge(db: Database, source: str, n: int = 1, now: datetime | None = None) -> None:
    n = int(n)
    if n <= 0:
        return
    db.execute("INSERT INTO api_usage (day, source, calls) VALUES (?, ?, ?) "
               "ON CONFLICT(day, source) DO UPDATE SET calls = calls + excluded.calls", (today(now), source, n))


def used(db: Database, day: str | None = None) -> int:
    r = db.one("SELECT COALESCE(SUM(calls), 0) n FROM api_usage WHERE day=?", (day or today(),))
    return int(r["n"])


def by_source(db: Database, day: str | None = None) -> dict[str, int]:
    return {r["source"]: r["calls"] for r in db.query("SELECT source, calls FROM api_usage WHERE day=? ORDER BY "
                                                       "source", (day or today(),))}


def allows(db: Database, settings: dict, needed: int) -> tuple[bool, str]:
    """May a scheduled job that can make up to `needed` external calls start now?"""
    cap = int(settings.get("automation.max_api_calls_per_day", 0))
    if needed <= 0:
        return True, "no external calls"
    u = used(db)
    if u + needed > cap:
        return False, (f"daily external-call cap: {u} used today + up to {needed} for this job > {cap} "
                       "(automation.max_api_calls_per_day)")
    return True, f"{u} of {cap} external calls used today"


def summary(db: Database, settings: dict) -> dict:
    return {"day": today(), "used": used(db), "cap": int(settings.get("automation.max_api_calls_per_day", 0)),
            "by_source": by_source(db), "day_basis": "local day, Europe/Belgrade"}
