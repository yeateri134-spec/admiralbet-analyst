"""Append-only audit log of user actions that change money-related state or validation status
(settings, corrections of settled bets, manual model promotion)."""
from __future__ import annotations

import json

from ..db import Database, utcnow


def audit(db: Database, action: str, payload: dict, reason: str | None = None) -> int:
    return db.insert("audit_log", dict(created_at=utcnow(), action=action, reason=reason,
                                       payload_json=json.dumps(payload, default=str, sort_keys=True)))


def recent(db: Database, limit: int = 200, action: str | None = None) -> list[dict]:
    sql = "SELECT * FROM audit_log" + (" WHERE action=?" if action else "") + " ORDER BY id DESC LIMIT ?"
    rows = db.query(sql, ((action, limit) if action else (limit,)))
    for r in rows:
        r["payload"] = json.loads(r.pop("payload_json") or "{}")
    return rows
