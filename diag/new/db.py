"""SQLite persistence layer (stdlib sqlite3, WAL mode).

SQLite is enough for a single-user research tool and keeps deployment trivial;
the SQL is plain enough to move to PostgreSQL later if needed.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from .config import CONFIG, DEFAULT_SETTINGS, validate_settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sport TEXT NOT NULL,
    league TEXT,
    start_time TEXT NOT NULL,
    home TEXT NOT NULL,
    away TEXT NOT NULL,
    source TEXT NOT NULL,
    source_event_id TEXT,
    status TEXT NOT NULL DEFAULT 'scheduled',
    home_score REAL,
    away_score REAL,
    created_at TEXT NOT NULL,
    UNIQUE(source, source_event_id)
);
CREATE INDEX IF NOT EXISTS ix_events_start ON events(start_time);

CREATE TABLE IF NOT EXISTS event_extra (
    event_id INTEGER NOT NULL REFERENCES events(id),
    key TEXT NOT NULL,
    value TEXT,
    PRIMARY KEY(event_id, key)
);

CREATE TABLE IF NOT EXISTS event_mapping (
    event_id INTEGER PRIMARY KEY REFERENCES events(id),
    dataset TEXT,
    league TEXT,
    home TEXT,
    away TEXT,
    match_info_json TEXT
);

CREATE TABLE IF NOT EXISTS odds_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id INTEGER NOT NULL REFERENCES events(id),
    source TEXT NOT NULL,
    market TEXT NOT NULL,
    selection TEXT NOT NULL,
    line REAL,
    odds REAL NOT NULL,
    captured_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_odds_event ON odds_snapshots(event_id, market, selection, line, captured_at);

CREATE TABLE IF NOT EXISTS analysis_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL,
    summary_json TEXT,
    log TEXT
);

CREATE TABLE IF NOT EXISTS predictions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER REFERENCES analysis_runs(id),
    event_id INTEGER NOT NULL REFERENCES events(id),
    created_at TEXT NOT NULL,
    sport TEXT NOT NULL,
    league TEXT,
    event_label TEXT NOT NULL,
    start_time TEXT NOT NULL,
    market TEXT NOT NULL,
    selection TEXT NOT NULL,
    line REAL,
    odds REAL NOT NULL,
    implied_prob REAL NOT NULL,
    fair_market_prob REAL,
    model_prob REAL NOT NULL,
    adjusted_prob REAL NOT NULL,
    ev REAL NOT NULL,
    confidence REAL NOT NULL,
    data_quality REAL NOT NULL,
    risk_score REAL NOT NULL,
    value_score REAL NOT NULL,
    qualified INTEGER NOT NULL,
    reasons_json TEXT,
    details_json TEXT,
    model_version TEXT NOT NULL,
    first_qualified_at TEXT,
    first_qualified_odds REAL,
    updated_at TEXT,
    closing_odds REAL,
    result TEXT,
    won INTEGER,
    settled_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_pred_sel ON predictions(event_id, market, selection, IFNULL(line, -999));

CREATE TABLE IF NOT EXISTS tickets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER REFERENCES analysis_runs(id),
    created_at TEXT NOT NULL,
    category TEXT NOT NULL,
    legs_json TEXT NOT NULL,
    total_odds REAL NOT NULL,
    est_prob REAL NOT NULL,
    est_ev REAL NOT NULL,
    suggested_stake REAL,
    risks_json TEXT,
    status TEXT NOT NULL DEFAULT 'proposed',   -- proposed | accepted_by_user | rejected_by_user | settled
    result TEXT,
    settled_at TEXT
);

CREATE TABLE IF NOT EXISTS alerts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    level TEXT NOT NULL,
    kind TEXT NOT NULL,
    message TEXT NOT NULL,
    event_id INTEGER,
    is_read INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS model_versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sport TEXT NOT NULL,
    version TEXT NOT NULL,
    created_at TEXT NOT NULL,
    status TEXT NOT NULL,             -- candidate | active | retired | rejected
    metrics_json TEXT,
    params_json TEXT,
    UNIQUE(sport, version)
);

CREATE TABLE IF NOT EXISTS backtest_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    sport TEXT NOT NULL,
    model_version TEXT,
    config_json TEXT,
    metrics_json TEXT,
    report_json TEXT
);

-- Paper bets: frozen at decision time, hash-chained, settled from real results. Never placed anywhere.
CREATE TABLE IF NOT EXISTS paper_bets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    event_id INTEGER NOT NULL REFERENCES events(id),
    sport TEXT, league TEXT, event_label TEXT, start_time TEXT NOT NULL,
    market TEXT NOT NULL, selection TEXT NOT NULL, line REAL,
    odds_taken REAL NOT NULL, model_version TEXT, model_prob REAL, adjusted_prob REAL, fair_market_prob REAL,
    ev REAL, confidence REAL, data_quality REAL,
    stake_flat REAL NOT NULL DEFAULT 1.0, kelly_fraction REAL NOT NULL DEFAULT 0,
    source TEXT NOT NULL DEFAULT 'auto_qualified',
    prev_hash TEXT NOT NULL, hash TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',          -- open | won | lost | void
    settled_at TEXT, closing_odds REAL, closing_fair_prob REAL, clv REAL, pnl_flat REAL
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_paper_sel ON paper_bets(event_id, market, selection, IFNULL(line,-999));
-- Frozen fields may never change once written (settlement fields may).
CREATE TRIGGER IF NOT EXISTS paper_bets_immutable BEFORE UPDATE OF created_at, event_id, market, selection, line,
    odds_taken, model_prob, adjusted_prob, ev, hash, prev_hash ON paper_bets
BEGIN SELECT RAISE(ABORT, 'paper bets are immutable'); END;
CREATE TRIGGER IF NOT EXISTS paper_bets_no_delete BEFORE DELETE ON paper_bets
BEGIN SELECT RAISE(ABORT, 'paper bets cannot be deleted'); END;

CREATE TABLE IF NOT EXISTS user_bets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_id INTEGER REFERENCES tickets(id),
    created_at TEXT NOT NULL,
    stake REAL NOT NULL,
    total_odds REAL NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',   -- open | won | lost | void
    pnl REAL
);
"""


def utcnow() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class Database:
    def __init__(self, path: Path | str | None = None):
        self.path = Path(path) if path else CONFIG.db_path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        existed = self.path.exists() and self.path.stat().st_size > 0
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self.pre_migration_backup = self._backup_before_migrations() if existed else None
        self._conn.executescript(SCHEMA)
        from .core.migrations import migrate
        self.applied_migrations = migrate(self._conn)

    def _backup_before_migrations(self) -> str | None:
        """An app update that brings schema migrations first copies the database as it was (upgrade safety:
        the copy can be restored with the previous app version if the new one misbehaves)."""
        from .core.backup import create_backup
        from .core.migrations import LATEST
        c = self._conn
        if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' LIMIT 1").fetchone():
            return None                                   # empty file: nothing to protect
        has_versions = c.execute("SELECT 1 FROM sqlite_master WHERE name='schema_version'").fetchone()
        cur = int(c.execute("SELECT MAX(version) FROM schema_version").fetchone()[0] or 0) if has_versions else 0
        if cur >= LATEST:
            return None
        return create_backup(c, f"pre-migrate-v{cur}")["name"]

    # -- low level -----------------------------------------------------------
    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._conn.execute("BEGIN")
            try:
                yield self._conn
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    @contextmanager
    def own_connection(self) -> Iterator[sqlite3.Connection]:
        """A connection of its own for work that must not hold the lock (backups can take long). `_conn` is shared by every
        thread and may be used only under `_lock`: two threads running the same SQL on it at once share one prepared
        statement and read each other's rows."""
        c = sqlite3.connect(str(self.path), timeout=30, isolation_level=None)
        try:
            yield c
        finally:
            c.close()

    def execute(self, sql: str, params: tuple | dict = ()) -> sqlite3.Cursor:
        with self._lock:
            return self._conn.execute(sql, params)

    def query(self, sql: str, params: tuple | dict = ()) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._conn.execute(sql, params).fetchall()]

    def one(self, sql: str, params: tuple | dict = ()) -> dict | None:
        rows = self.query(sql, params)
        return rows[0] if rows else None

    def insert(self, table: str, row: dict) -> int:
        cols = ",".join(row.keys())
        ph = ",".join("?" for _ in row)
        cur = self.execute(f"INSERT INTO {table} ({cols}) VALUES ({ph})", tuple(row.values()))
        return int(cur.lastrowid)

    # -- settings ------------------------------------------------------------
    def get_settings(self) -> dict[str, Any]:
        out = dict(DEFAULT_SETTINGS)
        for r in self.query("SELECT key, value_json FROM settings"):
            if r["key"] in DEFAULT_SETTINGS:     # removed settings stored by older versions are ignored
                out[r["key"]] = json.loads(r["value_json"])
        return out

    def set_settings(self, values: dict[str, Any]) -> dict[str, Any]:
        unknown = [k for k in values if k not in DEFAULT_SETTINGS]
        if unknown:
            raise KeyError(f"Unknown settings: {unknown}")
        values = validate_settings(values, self.get_settings())
        with self.tx() as c:
            for k, v in values.items():
                c.execute(
                    "INSERT INTO settings(key, value_json) VALUES(?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json",
                    (k, json.dumps(v)),
                )
        return self.get_settings()

    # -- events / odds -------------------------------------------------------
    def upsert_event(self, sport: str, league: str | None, start_time: str, home: str, away: str,
                     source: str, source_event_id: str) -> int:
        row = self.one("SELECT id FROM events WHERE source=? AND source_event_id=?", (source, source_event_id))
        if row:
            self.execute("UPDATE events SET start_time=?, league=?, home=?, away=? WHERE id=?",
                         (start_time, league, home, away, row["id"]))
            return int(row["id"])
        return self.insert("events", dict(sport=sport, league=league, start_time=start_time, home=home,
                                          away=away, source=source, source_event_id=source_event_id,
                                          created_at=utcnow()))

    def add_odds_snapshot(self, event_id: int, source: str, market: str, selection: str,
                          line: float | None, odds: float, captured_at: str | None = None, origin: str | None = None) -> None:
        """Low-level writer used by tests and the file provider. Production prices go through the checked import or the feed."""
        from .domain import MARKETS
        if market not in MARKETS or selection not in MARKETS[market]["selections"]:
            raise ValueError(f"unknown selection {market} {selection}")
        if not 1.0 < float(odds) <= 1000:
            raise ValueError(f"impossible odds {odds}")
        now = utcnow()
        self.insert("odds_snapshots", dict(event_id=event_id, source=source, market=market,
                                           selection=selection, line=line, odds=float(odds),
                                           captured_at=captured_at or now, collected_at=now,
                                           last_seen_at=captured_at or now,
                                           origin=origin or ("manual" if source == "admiralbet_manual" else "unknown")))

    def add_alert(self, level: str, kind: str, message: str, event_id: int | None = None) -> None:
        self.insert("alerts", dict(created_at=utcnow(), level=level, kind=kind, message=message,
                                   event_id=event_id))

    def close(self) -> None:
        self._conn.close()


_db: Database | None = None


def get_db() -> Database:
    global _db
    if _db is None:
        _db = Database()
    return _db


def set_db(db: Database) -> None:
    global _db
    _db = db
