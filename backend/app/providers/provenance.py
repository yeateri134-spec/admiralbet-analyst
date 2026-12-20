"""Provenance for every externally sourced fact: source, reference, source timestamp, collection time,
validation status and a content hash (identical facts are stored once)."""
from __future__ import annotations

import hashlib
import json

from ..db import Database, utcnow


def content_hash(payload) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


def record(db: Database, kind: str, source: str, payload, *, event_id: int | None = None,
           source_ref: str | None = None, source_ts: str | None = None, validation_status: str = "valid",
           validation_notes: str | None = None) -> int:
    if validation_status not in ("valid", "invalid", "unverified"):
        raise ValueError("validation_status must be valid | invalid | unverified")
    h = content_hash({"event_id": event_id, "ref": source_ref, "payload": payload})
    db.execute("INSERT OR IGNORE INTO data_points(kind, event_id, source, source_ref, source_ts, collected_at, "
               "validation_status, validation_notes, payload_json, content_hash) VALUES (?,?,?,?,?,?,?,?,?,?)",
               (kind, event_id, source, source_ref, source_ts, utcnow(), validation_status, validation_notes,
                json.dumps(payload, default=str), h))
    row = db.one("SELECT id FROM data_points WHERE kind=? AND source=? AND content_hash=?", (kind, source, h))
    return int(row["id"])


def for_event(db: Database, event_id: int, kind: str | None = None, valid_only: bool = True) -> list[dict]:
    sql = "SELECT * FROM data_points WHERE event_id=?"
    args: list = [event_id]
    if kind:
        sql += " AND kind=?"
        args.append(kind)
    if valid_only:
        sql += " AND validation_status='valid'"
    rows = db.query(sql + " ORDER BY id DESC", tuple(args))
    for r in rows:
        r["payload"] = json.loads(r.pop("payload_json"))
    return rows


def latest(db: Database, kind: str, source: str, source_ref: str) -> dict | None:
    r = db.one("SELECT * FROM data_points WHERE kind=? AND source=? AND source_ref=? AND validation_status='valid' "
               "ORDER BY id DESC LIMIT 1", (kind, source, source_ref))
    if r:
        r["payload"] = json.loads(r.pop("payload_json"))
    return r
