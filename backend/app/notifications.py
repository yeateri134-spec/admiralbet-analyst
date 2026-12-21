"""Notifications (audit phase 5): what the background jobs want the user to see.

They are stored in the `alerts` table (older alerts keep working). A de-duplication key makes a notification
appear once however often a job finds the same thing. The desktop app shows a pop-up for notifications at or
above `notifications.min_level` and marks them delivered, so each pop-up is shown once.

Levels: info (for the record), warning (needs your attention: review, import prices), critical (a safety limit
was reached or a job keeps failing). A notification never contains credentials and never recommends a stake.
"""
from __future__ import annotations

import sqlite3

from .db import Database, utcnow

LEVELS = ("info", "warning", "critical")


def level_rank(level: str) -> int:
    return LEVELS.index(level) if level in LEVELS else 0


def notify(db: Database, kind: str, level: str, title: str, message: str, *, dedup_key: str | None = None,
           event_id: int | None = None, link: str | None = None) -> int | None:
    """Stores a notification. Returns its id, or None when one with the same de-duplication key exists."""
    if level not in LEVELS:
        raise ValueError(f"unknown level {level}")
    row = dict(created_at=utcnow(), level=level, kind=kind, title=title[:160], message=message[:1000],
               event_id=event_id, dedup_key=dedup_key, link=link)
    try:
        return db.insert("alerts", row)
    except sqlite3.IntegrityError:
        return None


def listing(db: Database, limit: int = 50, unread_only: bool = False) -> dict:
    where = "WHERE is_read=0" if unread_only else ""
    rows = db.query(f"SELECT id, created_at, level, kind, COALESCE(title, kind) AS title, message, event_id, link, "
                    f"is_read FROM alerts {where} ORDER BY id DESC LIMIT ?", (max(1, min(int(limit), 500)),))
    unread = db.one("SELECT COUNT(*) n FROM alerts WHERE is_read=0")["n"]
    by_level = {r["level"]: r["n"] for r in db.query("SELECT level, COUNT(*) n FROM alerts WHERE is_read=0 "
                                                      "GROUP BY level")}
    return {"unread": unread, "unread_by_level": by_level, "items": rows}


def mark_read(db: Database, ids: list[int] | None = None) -> int:
    if ids is None:
        return db.execute("UPDATE alerts SET is_read=1 WHERE is_read=0").rowcount
    if not ids:
        return 0
    ph = ",".join("?" for _ in ids)
    return db.execute(f"UPDATE alerts SET is_read=1 WHERE id IN ({ph})", tuple(int(i) for i in ids)).rowcount


def take_for_desktop(db: Database, settings: dict, limit: int = 5) -> list[dict]:
    """Notifications not yet shown as a desktop pop-up, at or above the configured level. They are marked delivered
    in the same transaction, so a second caller does not show them again. Older undelivered ones below the level
    are marked delivered too (they stay in the list in the app)."""
    if not settings.get("notifications.desktop", True):
        return []
    min_rank = level_rank(str(settings.get("notifications.min_level", "warning")))
    now = utcnow()
    with db.tx() as c:
        rows = [dict(r) for r in c.execute(
            "SELECT id, created_at, level, kind, COALESCE(title, kind) AS title, message FROM alerts "
            "WHERE delivered_at IS NULL AND created_at >= ? ORDER BY id", (_since_days(2),)).fetchall()]
        c.execute("UPDATE alerts SET delivered_at=? WHERE delivered_at IS NULL", (now,))
    show = [r for r in rows if level_rank(r["level"]) >= min_rank]
    if len(show) > limit:
        rest = len(show) - (limit - 1)
        show = show[-(limit - 1):] + [{"id": None, "level": "info", "kind": "summary", "title": "More notifications",
                                      "message": f"{rest} more; open the app to see them all."}]
    return show


def _since_days(days: int) -> str:
    from datetime import datetime, timedelta, timezone
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
