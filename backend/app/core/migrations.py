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


def _m5(conn: sqlite3.Connection) -> None:
    """Correctness fixes of the quant audit (phase 1): audit log, price last-seen times, settlement day of
    user bets, a hash-chained settlement ledger for paper bets, versioned paper-bet hashes, model
    validation data. Removes the former 'filter.require_backtest' switch (the gate is always on)."""
    _script(conn, """
    CREATE TABLE IF NOT EXISTS audit_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at TEXT NOT NULL,
        action TEXT NOT NULL,                 -- settings.update | user_bet.correct | model.promote ...
        reason TEXT,
        payload_json TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS ix_audit_log_action ON audit_log(action, created_at);
    CREATE TABLE IF NOT EXISTS paper_settlements (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        paper_bet_id INTEGER NOT NULL UNIQUE REFERENCES paper_bets(id),
        settled_at TEXT NOT NULL,
        status TEXT NOT NULL,                 -- won | lost | void
        result_source TEXT,
        closing_odds REAL, closing_fair_prob REAL, closing_captured_at TEXT, closing_source TEXT,
        clv REAL, pnl_flat REAL NOT NULL,
        prev_hash TEXT NOT NULL, hash TEXT NOT NULL
    )
    """)
    _add_column(conn, "odds_snapshots", "last_seen_at", "TEXT")
    conn.execute("UPDATE odds_snapshots SET last_seen_at = captured_at WHERE last_seen_at IS NULL")
    _add_column(conn, "user_bets", "settled_at", "TEXT")
    _add_column(conn, "paper_bets", "hash_version", "INTEGER NOT NULL DEFAULT 1")
    _add_column(conn, "paper_bets", "conservative_prob", "REAL")
    _add_column(conn, "paper_bets", "devig_method", "TEXT")
    _add_column(conn, "paper_bets", "fair_odds", "REAL")
    _add_column(conn, "paper_bets", "closing_captured_at", "TEXT")
    _add_column(conn, "model_versions", "oos_scores_json", "TEXT")
    _add_column(conn, "model_versions", "validation_json", "TEXT")
    conn.execute("DELETE FROM settings WHERE key = 'filter.require_backtest'")
    # triggers are single statements with an inner ';' and must not go through _script
    for trig in (
        # one paper bet per event: selections of the same match are correlated, the ledger is not a parlay
        """CREATE TRIGGER IF NOT EXISTS paper_bets_one_per_event BEFORE INSERT ON paper_bets
           WHEN EXISTS (SELECT 1 FROM paper_bets WHERE event_id = NEW.event_id)
           BEGIN SELECT RAISE(ABORT, 'paper ledger already has a bet on this event'); END""",
        # recorded at least 10 minutes before the start (pre-match only, no back-filling after kick-off)
        """CREATE TRIGGER IF NOT EXISTS paper_bets_pre_kickoff BEFORE INSERT ON paper_bets
           WHEN julianday(NEW.created_at) > julianday(NEW.start_time) - 10.0 / 1440
           BEGIN SELECT RAISE(ABORT, 'paper bets must be recorded at least 10 minutes before the start'); END""",
        # settlement happens once; a settled paper bet can never be re-settled or edited
        """CREATE TRIGGER IF NOT EXISTS paper_bets_settle_once BEFORE UPDATE OF status, settled_at, closing_odds,
           closing_fair_prob, clv, pnl_flat, closing_captured_at ON paper_bets WHEN OLD.status <> 'open'
           BEGIN SELECT RAISE(ABORT, 'settled paper bets are immutable'); END""",
        """CREATE TRIGGER IF NOT EXISTS paper_bets_immutable_v2 BEFORE UPDATE OF hash_version, conservative_prob,
           devig_method, fair_odds, kelly_fraction, stake_flat, model_version, fair_market_prob, confidence,
           data_quality, source, start_time, sport, league, event_label ON paper_bets
           BEGIN SELECT RAISE(ABORT, 'paper bets are immutable'); END""",
        """CREATE TRIGGER IF NOT EXISTS paper_settlements_immutable BEFORE UPDATE ON paper_settlements
           BEGIN SELECT RAISE(ABORT, 'paper settlements are immutable'); END""",
        """CREATE TRIGGER IF NOT EXISTS paper_settlements_no_delete BEFORE DELETE ON paper_settlements
           BEGIN SELECT RAISE(ABORT, 'paper settlements cannot be deleted'); END""",
        """CREATE TRIGGER IF NOT EXISTS audit_log_immutable BEFORE UPDATE ON audit_log
           BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END""",
        """CREATE TRIGGER IF NOT EXISTS audit_log_no_delete BEFORE DELETE ON audit_log
           BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END""",
    ):
        conn.execute(trig)


MIGRATIONS = [(2, _m2), (3, _m3), (4, _m4), (5, _m5)]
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
