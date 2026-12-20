"""Versioned schema migrations.

Version 1 is the original schema (created by db.SCHEMA with CREATE ... IF NOT EXISTS). Every later change is a
numbered migration applied exactly once, inside a transaction, and recorded in `schema_version`.
Never edit a published migration: add a new one.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone


def _script(conn: sqlite3.Connection, sql: str) -> None:
    """Run DDL statements one by one (executescript would COMMIT the surrounding migration transaction)."""
    for stmt in sql.split(";"):
        if stmt.strip():
            conn.execute(stmt)


def _add_column(conn: sqlite3.Connection, table: str, col: str, decl: str) -> None:
    cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
    if col not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")


def _m2(conn: sqlite3.Connection) -> None:
    """Agent orchestration, provider health and data provenance."""
    _script(conn, """
    CREATE TABLE IF NOT EXISTS agent_runs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        started_at TEXT NOT NULL, finished_at TEXT,
        status TEXT NOT NULL,                 -- running | done | failed | cancelled
        trigger TEXT NOT NULL DEFAULT 'manual',
        budget_json TEXT, usage_json TEXT, decision_json TEXT, analysis_run_id INTEGER
    );
    CREATE TABLE IF NOT EXISTS agent_steps (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        run_id INTEGER NOT NULL REFERENCES agent_runs(id),
        agent TEXT NOT NULL, seq INTEGER NOT NULL,
        status TEXT NOT NULL,                 -- pending | running | ok | warning | failed | skipped | timeout
        started_at TEXT, finished_at TEXT, duration_ms INTEGER,
        output_json TEXT, warnings_json TEXT, error TEXT, api_calls INTEGER NOT NULL DEFAULT 0
    );
    CREATE INDEX IF NOT EXISTS ix_agent_steps_run ON agent_steps(run_id, seq);
    CREATE TABLE IF NOT EXISTS provider_health (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        provider TEXT NOT NULL, checked_at TEXT NOT NULL,
        status TEXT NOT NULL,                 -- ok | degraded | down | not_configured | blocked
        latency_ms INTEGER, message TEXT
    );
    CREATE INDEX IF NOT EXISTS ix_provider_health ON provider_health(provider, checked_at);
    CREATE TABLE IF NOT EXISTS data_points (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        kind TEXT NOT NULL,                   -- injury | lineup | news | fixture | stat ...
        event_id INTEGER REFERENCES events(id),
        source TEXT NOT NULL, source_ref TEXT,
        source_ts TEXT,                       -- timestamp the source gives for the fact
        collected_at TEXT NOT NULL,
        validation_status TEXT NOT NULL,      -- valid | invalid | unverified
        validation_notes TEXT,
        payload_json TEXT NOT NULL,
        content_hash TEXT NOT NULL,
        UNIQUE(kind, source, content_hash)
    );
    CREATE INDEX IF NOT EXISTS ix_data_points_event ON data_points(event_id, kind);
    """)
    _add_column(conn, "odds_snapshots", "collected_at", "TEXT")
    _add_column(conn, "odds_snapshots", "validation_status", "TEXT NOT NULL DEFAULT 'valid'")
    _add_column(conn, "predictions", "calibrated_prob", "REAL")
    _add_column(conn, "predictions", "data_sources_json", "TEXT")


def _m3(conn: sqlite3.Connection) -> None:
    """Saved items (matches / reports) for the desktop app."""
    _script(conn, """
    CREATE TABLE IF NOT EXISTS saved_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        kind TEXT NOT NULL,                   -- match | report
        ref_id INTEGER, title TEXT NOT NULL, payload_json TEXT, created_at TEXT NOT NULL,
        UNIQUE(kind, ref_id)
    );
    """)


def _m4(conn: sqlite3.Connection) -> None:
    """Log of optional AI-summary requests (cost cap, cache, audit)."""
    _script(conn, """
    CREATE TABLE IF NOT EXISTS llm_calls (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at TEXT NOT NULL, purpose TEXT NOT NULL, ref_id INTEGER, input_hash TEXT NOT NULL,
        called_api INTEGER NOT NULL,          -- 1 = a request was sent (counts toward the daily cap)
        status TEXT NOT NULL,                 -- ok | guard_failed | refused | truncated | error
        model TEXT, text TEXT, error TEXT, usage_json TEXT
    );
    CREATE INDEX IF NOT EXISTS ix_llm_calls_ref ON llm_calls(purpose, ref_id, input_hash)
    """)


MIGRATIONS = [(2, _m2), (3, _m3), (4, _m4)]
LATEST = MIGRATIONS[-1][0]


def migrate(conn: sqlite3.Connection) -> list[int]:
    conn.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)")
    have = {r[0] for r in conn.execute("SELECT version FROM schema_version")}
    if 1 not in have:
        conn.execute("INSERT INTO schema_version VALUES (1, ?)", (datetime.now(timezone.utc).isoformat(),))
    applied = []
    for v, fn in MIGRATIONS:
        if v in have:
            continue
        conn.execute("BEGIN")
        try:
            fn(conn)
            conn.execute("INSERT INTO schema_version VALUES (?, ?)", (v, datetime.now(timezone.utc).isoformat()))
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        applied.append(v)
    return applied


def current_version(conn: sqlite3.Connection) -> int:
    r = conn.execute("SELECT MAX(version) FROM schema_version").fetchone()
    return int(r[0] or 0)
