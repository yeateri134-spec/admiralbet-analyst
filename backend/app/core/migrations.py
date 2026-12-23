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


def _m6(conn: sqlite3.Connection) -> None:
    """Data infrastructure (quant audit phase 2): an append-only log of odds imports with a content hash, the import
    each price came from, immutable price snapshots (only `last_seen_at` may move forward), and an append-only
    history of every state of a prediction so that the original is never lost (finding H8)."""
    _script(conn, """
    CREATE TABLE IF NOT EXISTS import_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at TEXT NOT NULL,
        source TEXT NOT NULL,
        format TEXT NOT NULL,
        content_hash TEXT NOT NULL,           -- SHA-256 of the pasted text
        rows INTEGER NOT NULL,
        odds_accepted INTEGER NOT NULL,
        odds_rejected INTEGER NOT NULL,
        errors_json TEXT NOT NULL,
        warnings_json TEXT NOT NULL,
        status TEXT NOT NULL                  -- committed | rejected (nothing accepted)
    );
    CREATE INDEX IF NOT EXISTS ix_import_log_hash ON import_log(content_hash);
    CREATE TABLE IF NOT EXISTS prediction_history (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        prediction_id INTEGER NOT NULL REFERENCES predictions(id),
        recorded_at TEXT NOT NULL,
        run_id INTEGER,
        odds REAL NOT NULL,
        implied_prob REAL NOT NULL,
        fair_market_prob REAL,
        model_prob REAL NOT NULL,
        adjusted_prob REAL NOT NULL,
        ev REAL NOT NULL,
        confidence REAL NOT NULL,
        data_quality REAL NOT NULL,
        qualified INTEGER NOT NULL,
        model_version TEXT NOT NULL,
        reasons_json TEXT
    );
    CREATE INDEX IF NOT EXISTS ix_prediction_history ON prediction_history(prediction_id, id)
    """)
    _add_column(conn, "odds_snapshots", "import_id", "INTEGER REFERENCES import_log(id)")
    # existing predictions: their current row is the earliest state still known; record it as the first history row
    conn.execute("""INSERT INTO prediction_history (prediction_id, recorded_at, run_id, odds, implied_prob,
                    fair_market_prob, model_prob, adjusted_prob, ev, confidence, data_quality, qualified, model_version,
                    reasons_json)
                    SELECT id, COALESCE(updated_at, created_at), run_id, odds, implied_prob, fair_market_prob,
                    model_prob, adjusted_prob, ev, confidence, data_quality, qualified, model_version, reasons_json
                    FROM predictions""")
    for trig in (
        """CREATE TRIGGER IF NOT EXISTS import_log_immutable BEFORE UPDATE ON import_log
           BEGIN SELECT RAISE(ABORT, 'import log is append-only'); END""",
        """CREATE TRIGGER IF NOT EXISTS import_log_no_delete BEFORE DELETE ON import_log
           BEGIN SELECT RAISE(ABORT, 'import log is append-only'); END""",
        """CREATE TRIGGER IF NOT EXISTS prediction_history_immutable BEFORE UPDATE ON prediction_history
           BEGIN SELECT RAISE(ABORT, 'prediction history is append-only'); END""",
        """CREATE TRIGGER IF NOT EXISTS prediction_history_no_delete BEFORE DELETE ON prediction_history
           BEGIN SELECT RAISE(ABORT, 'prediction history is append-only'); END""",
        # a recorded price never changes; a later observation of the same price only moves last_seen_at forward
        """CREATE TRIGGER IF NOT EXISTS odds_snapshots_immutable BEFORE UPDATE OF event_id, source, market, selection,
           line, odds, captured_at, collected_at, import_id ON odds_snapshots
           BEGIN SELECT RAISE(ABORT, 'odds snapshots are immutable'); END""",
        """CREATE TRIGGER IF NOT EXISTS odds_snapshots_seen_forward BEFORE UPDATE OF last_seen_at ON odds_snapshots
           WHEN NEW.last_seen_at < OLD.last_seen_at
           BEGIN SELECT RAISE(ABORT, 'last_seen_at can only move forward'); END""",
        """CREATE TRIGGER IF NOT EXISTS odds_snapshots_no_delete BEFORE DELETE ON odds_snapshots
           BEGIN SELECT RAISE(ABORT, 'odds snapshots cannot be deleted'); END""",
        # the identity and the first-qualified record of a prediction are written once
        """CREATE TRIGGER IF NOT EXISTS predictions_original_immutable BEFORE UPDATE OF event_id, market, selection,
           line, created_at, first_qualified_at, first_qualified_odds ON predictions
           WHEN NEW.event_id IS NOT OLD.event_id OR NEW.market IS NOT OLD.market OR NEW.selection IS NOT OLD.selection
             OR NEW.line IS NOT OLD.line OR NEW.created_at IS NOT OLD.created_at
             OR (OLD.first_qualified_at IS NOT NULL AND NEW.first_qualified_at IS NOT OLD.first_qualified_at)
             OR (OLD.first_qualified_odds IS NOT NULL AND NEW.first_qualified_odds IS NOT OLD.first_qualified_odds)
           BEGIN SELECT RAISE(ABORT, 'the original record of a prediction is immutable'); END""",
        """CREATE TRIGGER IF NOT EXISTS predictions_settled_frozen BEFORE UPDATE ON predictions
           WHEN OLD.result IS NOT NULL
           BEGIN SELECT RAISE(ABORT, 'settled predictions are immutable'); END""",
        """CREATE TRIGGER IF NOT EXISTS predictions_no_delete BEFORE DELETE ON predictions
           BEGIN SELECT RAISE(ABORT, 'predictions cannot be deleted'); END""",
    ):
        conn.execute(trig)


def _m7(conn: sqlite3.Connection) -> None:
    """Quant research (audit phase 3): an append-only store of research studies (de-vig comparison, correlation of
    outcomes between matches) whose results production reads, and the payout odds of tickets and user bets once
    a leg is void (finding L3: a push leg pays at odds 1, so the ticket pays the product of the other legs)."""
    _script(conn, """
    CREATE TABLE IF NOT EXISTS research_studies (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at TEXT NOT NULL,
        kind TEXT NOT NULL,                   -- devig | correlation
        sport TEXT NOT NULL,
        data_json TEXT NOT NULL,              -- what the study was run on (rows, leagues, period)
        result_json TEXT NOT NULL,
        result_sha256 TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS ix_research_studies ON research_studies(kind, sport, id)
    """)
    _add_column(conn, "tickets", "payout_odds", "REAL")
    _add_column(conn, "user_bets", "payout_odds", "REAL")
    for trig in (
        """CREATE TRIGGER IF NOT EXISTS research_studies_immutable BEFORE UPDATE ON research_studies
           BEGIN SELECT RAISE(ABORT, 'research studies are append-only'); END""",
        """CREATE TRIGGER IF NOT EXISTS research_studies_no_delete BEFORE DELETE ON research_studies
           BEGIN SELECT RAISE(ABORT, 'research studies are append-only'); END""",
    ):
        conn.execute(trig)


def _m8(conn: sqlite3.Connection) -> None:
    """Value and ticket engine (audit phase 4): the conservative probability and the conservative EV (lower end of
    the uncertainty interval) are part of a prediction's record and of its append-only history. Older rows keep
    NULL: the value was not computed then and is not reconstructed."""
    for table in ("predictions", "prediction_history"):
        _add_column(conn, table, "conservative_prob", "REAL")
        _add_column(conn, table, "ev_conservative", "REAL")


def _m9(conn: sqlite3.Connection) -> None:
    """Automation (audit phase 5, finding M7): background jobs are persisted with their state, attempts, log and an
    idempotency key; the database itself allows one active job per kind and one job per idempotency key. External
    calls are counted per local day. Alerts become notifications (title, de-duplication key, desktop delivery).
    Daily reports are append-only, one per local day."""
    _script(conn, """
    CREATE TABLE IF NOT EXISTS jobs (
        id TEXT PRIMARY KEY,
        kind TEXT NOT NULL,
        trigger TEXT NOT NULL DEFAULT 'manual',   -- manual | scheduled | resume
        status TEXT NOT NULL,                     -- running | retry_wait | done | failed | timeout | cancelled | interrupted
        attempt INTEGER NOT NULL DEFAULT 1,
        max_attempts INTEGER NOT NULL DEFAULT 1,
        idempotency_key TEXT,
        created_at TEXT NOT NULL,
        started_at TEXT, finished_at TEXT, heartbeat_at TEXT, next_retry_at TEXT,
        timeout_s REAL,
        cancel_requested INTEGER NOT NULL DEFAULT 0,
        result_json TEXT, error TEXT, log TEXT
    );
    CREATE UNIQUE INDEX IF NOT EXISTS ux_jobs_one_active_per_kind ON jobs(kind) WHERE status IN ('running', 'retry_wait');
    CREATE UNIQUE INDEX IF NOT EXISTS ux_jobs_idempotency ON jobs(idempotency_key) WHERE idempotency_key IS NOT NULL;
    CREATE INDEX IF NOT EXISTS ix_jobs_created ON jobs(created_at);
    CREATE TABLE IF NOT EXISTS api_usage (
        day TEXT NOT NULL,                        -- local day (Europe/Belgrade)
        source TEXT NOT NULL,
        calls INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (day, source)
    );
    CREATE TABLE IF NOT EXISTS daily_reports (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        day TEXT NOT NULL UNIQUE,
        created_at TEXT NOT NULL,
        report_json TEXT NOT NULL,
        sha256 TEXT NOT NULL
    )
    """)
    for col, decl in (("title", "TEXT"), ("dedup_key", "TEXT"), ("delivered_at", "TEXT"), ("link", "TEXT")):
        _add_column(conn, "alerts", col, decl)
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_alerts_dedup ON alerts(dedup_key) WHERE dedup_key IS NOT NULL")
    for trig in (
        """CREATE TRIGGER IF NOT EXISTS daily_reports_immutable BEFORE UPDATE ON daily_reports
           BEGIN SELECT RAISE(ABORT, 'daily reports are append-only'); END""",
        """CREATE TRIGGER IF NOT EXISTS daily_reports_no_delete BEFORE DELETE ON daily_reports
           BEGIN SELECT RAISE(ABORT, 'daily reports are append-only'); END""",
    ):
        conn.execute(trig)


def _m10(conn: sqlite3.Connection) -> None:
    """Phase 6: model artifacts (pickles) are only loaded when their SHA-256 matches the one recorded at
    registration. Rows registered before this column existed stay NULL and are reported as unverified.
    Plus two indexes on tickets (by run, open tickets)."""
    _add_column(conn, "model_versions", "artifact_sha256", "TEXT")
    # performance: the ticket page and settlement look tickets up by run and by open status
    conn.execute("CREATE INDEX IF NOT EXISTS ix_tickets_run ON tickets(run_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS ix_tickets_open ON tickets(status) WHERE result IS NULL")


def _m11(conn: sqlite3.Connection) -> None:
    """Automatic odds collection (quant engine, phase 1).

    * odds_snapshots (AdmiralBet prices only) learns which provider delivered a price, the provider's own time of the
      last change and when the price was withdrawn from the offer;
    * market_odds is the archive of OTHER bookmakers' prices and averages. A CHECK constraint makes it impossible to
      store an AdmiralBet price there, and nothing copies a row from it into odds_snapshots;
    * event_links connects one match to its identifiers at each provider;
    * provider_requests logs every request to an external provider (no URL parameters, no keys);
    * provider_contracts holds the results of contract tests and the user's price confirmations (append-only);
    * paper_bets gets a strategy: every strategy is measured and validated on its own;
    * event_analyses holds the reference analysis of matches, also when AdmiralBet's price is missing (append-only)."""
    _add_column(conn, "odds_snapshots", "bookmaker", "TEXT NOT NULL DEFAULT 'admiralbet.rs'")
    _add_column(conn, "odds_snapshots", "provider", "TEXT")
    _add_column(conn, "odds_snapshots", "source_ts", "TEXT")
    _add_column(conn, "odds_snapshots", "withdrawn_at", "TEXT")
    _script(conn, """
    CREATE TABLE IF NOT EXISTS market_odds (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        event_id INTEGER NOT NULL REFERENCES events(id),
        provider TEXT NOT NULL,
        bookmaker TEXT NOT NULL CHECK (lower(bookmaker) NOT LIKE '%admiral%'),
        market TEXT NOT NULL, selection TEXT NOT NULL, line REAL,
        odds REAL NOT NULL CHECK (odds > 1.0),
        source_ts TEXT,                       -- publication time given by the source
        captured_at TEXT NOT NULL,            -- first time this price was collected
        last_seen_at TEXT NOT NULL,           -- latest time the source is known to have shown it (file: publication time)
        validation_status TEXT NOT NULL DEFAULT 'valid'
    );
    CREATE INDEX IF NOT EXISTS ix_market_odds ON market_odds(event_id, bookmaker, market, selection, line, id);
    CREATE TABLE IF NOT EXISTS event_links (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        event_id INTEGER NOT NULL REFERENCES events(id),
        provider TEXT NOT NULL,
        provider_event_id TEXT NOT NULL,
        method TEXT NOT NULL,                 -- created | dataset_names | normalised_names
        linked_at TEXT NOT NULL,
        UNIQUE(provider, provider_event_id)
    );
    CREATE INDEX IF NOT EXISTS ix_event_links ON event_links(event_id, provider);
    CREATE TABLE IF NOT EXISTS provider_requests (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        at TEXT NOT NULL,
        provider TEXT NOT NULL,
        endpoint TEXT NOT NULL,               -- path only
        status INTEGER,                       -- HTTP status, NULL when there was no answer
        ok INTEGER NOT NULL,
        error_code TEXT,
        latency_ms INTEGER,
        billable INTEGER NOT NULL DEFAULT 1,
        items INTEGER
    );
    CREATE INDEX IF NOT EXISTS ix_provider_requests ON provider_requests(provider, at);
    CREATE TABLE IF NOT EXISTS provider_contracts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        at TEXT NOT NULL,
        provider TEXT NOT NULL,
        kind TEXT NOT NULL,                   -- contract | confirmation
        ok INTEGER NOT NULL,
        app_version TEXT,
        ref_id INTEGER,                       -- confirmation: the contract test whose sample was compared
        report_json TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS ix_provider_contracts ON provider_contracts(provider, kind, id);
    CREATE TABLE IF NOT EXISTS provider_cache (
        provider TEXT NOT NULL, key TEXT NOT NULL,
        fetched_at TEXT NOT NULL, payload_json TEXT NOT NULL,
        PRIMARY KEY (provider, key)
    );
    CREATE TABLE IF NOT EXISTS event_analyses (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        at TEXT NOT NULL,
        run_id INTEGER,
        event_id INTEGER NOT NULL REFERENCES events(id),
        price_status TEXT NOT NULL,           -- PRICED | ADMIRALBET PRICE MISSING | ADMIRALBET PRICE STALE
        payload_json TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS ix_event_analyses ON event_analyses(event_id, id)
    """)
    # paper ledger: more than one strategy, each with its own statistics. One bet per match and STRATEGY.
    _add_column(conn, "paper_bets", "strategy", "TEXT NOT NULL DEFAULT 'model_value'")
    _add_column(conn, "paper_bets", "context_json", "TEXT")
    conn.execute("DROP INDEX IF EXISTS ux_paper_sel")
    conn.execute("CREATE UNIQUE INDEX ux_paper_sel ON paper_bets(strategy, event_id, market, selection, "
                 "IFNULL(line,-999))")
    conn.execute("DROP TRIGGER IF EXISTS paper_bets_one_per_event")
    for trig in (
        """CREATE TRIGGER paper_bets_one_per_event BEFORE INSERT ON paper_bets
           WHEN EXISTS (SELECT 1 FROM paper_bets WHERE event_id = NEW.event_id AND strategy = NEW.strategy)
           BEGIN SELECT RAISE(ABORT, 'paper ledger already has a bet of this strategy on this event'); END""",
        """CREATE TRIGGER IF NOT EXISTS paper_bets_strategy_immutable BEFORE UPDATE OF strategy, context_json ON paper_bets
           BEGIN SELECT RAISE(ABORT, 'paper bets are immutable'); END""",
        """CREATE TRIGGER IF NOT EXISTS odds_snapshots_origin_immutable BEFORE UPDATE OF bookmaker, provider, source_ts
           ON odds_snapshots BEGIN SELECT RAISE(ABORT, 'odds snapshots are immutable'); END""",
        """CREATE TRIGGER IF NOT EXISTS odds_snapshots_withdrawn_once BEFORE UPDATE OF withdrawn_at ON odds_snapshots
           WHEN OLD.withdrawn_at IS NOT NULL AND NEW.withdrawn_at IS NOT OLD.withdrawn_at
           BEGIN SELECT RAISE(ABORT, 'a withdrawal time is written once'); END""",
        """CREATE TRIGGER IF NOT EXISTS odds_snapshots_only_admiralbet BEFORE INSERT ON odds_snapshots
           WHEN lower(NEW.bookmaker) NOT LIKE 'admiralbet%'
           BEGIN SELECT RAISE(ABORT, 'odds_snapshots holds AdmiralBet prices only'); END""",
        """CREATE TRIGGER IF NOT EXISTS market_odds_immutable BEFORE UPDATE OF event_id, provider, bookmaker, market,
           selection, line, odds, source_ts, captured_at, validation_status ON market_odds
           BEGIN SELECT RAISE(ABORT, 'market odds are immutable'); END""",
        """CREATE TRIGGER IF NOT EXISTS market_odds_seen_forward BEFORE UPDATE OF last_seen_at ON market_odds
           WHEN NEW.last_seen_at < OLD.last_seen_at
           BEGIN SELECT RAISE(ABORT, 'last_seen_at can only move forward'); END""",
        """CREATE TRIGGER IF NOT EXISTS market_odds_no_delete BEFORE DELETE ON market_odds
           BEGIN SELECT RAISE(ABORT, 'market odds cannot be deleted'); END""",
        """CREATE TRIGGER IF NOT EXISTS provider_contracts_immutable BEFORE UPDATE ON provider_contracts
           BEGIN SELECT RAISE(ABORT, 'provider contracts are append-only'); END""",
        """CREATE TRIGGER IF NOT EXISTS provider_contracts_no_delete BEFORE DELETE ON provider_contracts
           BEGIN SELECT RAISE(ABORT, 'provider contracts are append-only'); END""",
        """CREATE TRIGGER IF NOT EXISTS event_analyses_immutable BEFORE UPDATE ON event_analyses
           BEGIN SELECT RAISE(ABORT, 'event analyses are append-only'); END""",
        """CREATE TRIGGER IF NOT EXISTS event_analyses_no_delete BEFORE DELETE ON event_analyses
           BEGIN SELECT RAISE(ABORT, 'event analyses are append-only'); END""",
    ):
        conn.execute(trig)


def _m12(conn: sqlite3.Connection) -> None:
    """0.5.0 football intelligence: sources of public tips, their tips and settled outcomes, and reports about players.
    Everything a source said is append-only: a tip cannot be edited or removed after the match."""
    _script(conn, """
    CREATE TABLE IF NOT EXISTS intel_sources (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL UNIQUE,
        url TEXT,
        type TEXT NOT NULL,                   -- see intelligence.sources.TYPES
        copies_of INTEGER REFERENCES intel_sources(id),   -- declared: republishes the tips of another source
        history_complete INTEGER NOT NULL DEFAULT 0,      -- the user confirms that EVERY tip since tracked_from is entered
        tracked_from TEXT,
        note TEXT,
        created_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS intel_tips (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        source_id INTEGER NOT NULL REFERENCES intel_sources(id),
        event_id INTEGER NOT NULL REFERENCES events(id),
        published_at TEXT NOT NULL,           -- as stated by the source
        collected_at TEXT NOT NULL,           -- when the app stored it (never editable)
        market TEXT NOT NULL,
        selection TEXT NOT NULL,
        line REAL,
        odds REAL,                            -- as claimed by the source, NULL = not stated
        reference_odds REAL,                  -- highest archived price of other bookmakers known when the tip was stored
        reason TEXT,
        original_text TEXT,
        url TEXT,
        copy_of INTEGER REFERENCES intel_tips(id),        -- earliest tip with the same content (automatic)
        content_hash TEXT NOT NULL UNIQUE
    );
    CREATE INDEX IF NOT EXISTS ix_intel_tips_event ON intel_tips(event_id);
    CREATE INDEX IF NOT EXISTS ix_intel_tips_source ON intel_tips(source_id);
    CREATE TABLE IF NOT EXISTS intel_tip_results (
        tip_id INTEGER PRIMARY KEY REFERENCES intel_tips(id),
        settled_at TEXT NOT NULL,
        result TEXT NOT NULL CHECK (result IN ('won','lost','push')),
        odds_used REAL,                       -- min(claimed, reference): NULL = return not computable
        pnl REAL,
        closing_prob REAL,                    -- de-vigged consensus of other bookmakers just before the start
        clv REAL
    );
    CREATE TABLE IF NOT EXISTS player_reports (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        event_id INTEGER NOT NULL REFERENCES events(id),
        side TEXT NOT NULL CHECK (side IN ('home','away')),
        player TEXT NOT NULL,
        availability TEXT NOT NULL CHECK (availability IN ('out','doubtful','available','starting','bench')),
        cause TEXT NOT NULL,                  -- injury | suspension | line-up | return | other
        reliability TEXT NOT NULL CHECK (reliability IN ('confirmed','probable','rumour','unknown')),
        position TEXT,
        minutes_share REAL,                   -- share of the team's league minutes this season, 0-1
        goals_share REAL,                     -- share of the team's goals and assists this season, 0-1
        source_type TEXT NOT NULL,
        source TEXT NOT NULL,
        source_url TEXT,
        published_at TEXT,
        collected_at TEXT NOT NULL,
        note TEXT,
        content_hash TEXT NOT NULL UNIQUE
    );
    CREATE INDEX IF NOT EXISTS ix_player_reports ON player_reports(event_id, id)
    """)
    for t in ("intel_tips", "intel_tip_results", "player_reports"):
        for op in ("UPDATE", "DELETE"):
            conn.execute(f"CREATE TRIGGER IF NOT EXISTS {t}_no_{op.lower()} BEFORE {op} ON {t} "
                         f"BEGIN SELECT RAISE(ABORT, '{t} is append-only'); END")
    conn.execute("CREATE TRIGGER IF NOT EXISTS intel_sources_no_delete BEFORE DELETE ON intel_sources "
                 "BEGIN SELECT RAISE(ABORT, 'sources cannot be deleted: their record would disappear'); END")
    conn.execute("CREATE TRIGGER IF NOT EXISTS intel_sources_identity BEFORE UPDATE OF name, created_at ON intel_sources "
                 "BEGIN SELECT RAISE(ABORT, 'the name of a source cannot be changed'); END")


def _m13(conn: sqlite3.Connection) -> None:
    """0.5.2 odds data quality (data_collection/odds_quality.py). Only additions; no stored price or result changes.

    * origin: how a price got here: feed (answer of an API), file (published data file), manual (typed or pasted by the
      user), simulated (test data), unknown. Set once at insert; existing rows get it from the source they already name;
    * response_id: the provider's own id of the record the price came from, or the import it belongs to;
    * events.duplicate_of: the same real match stored twice. The row stays, but only one of them is analysed and counted;
    * event_start_history: every change of a kick-off time, written by a trigger;
    * price_checks: what the user really saw at AdmiralBet for a stored price (published against available)."""
    for t in ("odds_snapshots", "market_odds"):
        _add_column(conn, t, "origin", "TEXT NOT NULL DEFAULT 'unknown' CHECK (origin IN "
                                       "('feed','file','manual','simulated','unknown'))")
        _add_column(conn, t, "response_id", "TEXT")
    _add_column(conn, "events", "duplicate_of", "INTEGER REFERENCES events(id)")
    _add_column(conn, "import_log", "simulated", "INTEGER NOT NULL DEFAULT 0")
    conn.execute("UPDATE odds_snapshots SET origin='manual', response_id=CASE WHEN import_id IS NULL THEN NULL ELSE 'import:' || "
                 "import_id END WHERE source='admiralbet_manual' OR import_id IS NOT NULL")
    conn.execute("UPDATE odds_snapshots SET origin='feed' WHERE origin='unknown' AND provider='oddspapi'")
    conn.execute("UPDATE market_odds SET origin='feed' WHERE provider IN ('oddspapi','the_odds_api')")
    conn.execute("UPDATE market_odds SET origin='file' WHERE provider='football-data.co.uk'")
    _script(conn, """
    CREATE TABLE IF NOT EXISTS event_start_history (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        event_id INTEGER NOT NULL REFERENCES events(id),
        changed_at TEXT NOT NULL,
        old_start TEXT NOT NULL,
        new_start TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS price_checks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        snapshot_id INTEGER NOT NULL REFERENCES odds_snapshots(id),
        event_id INTEGER NOT NULL REFERENCES events(id),
        checked_at TEXT NOT NULL,
        published_odds REAL NOT NULL,
        outcome TEXT NOT NULL CHECK (outcome IN ('same','changed','not_available')),
        actual_odds REAL,                     -- NULL when the selection was not on offer
        note TEXT
    );
    CREATE INDEX IF NOT EXISTS ix_price_checks ON price_checks(snapshot_id, id);
    CREATE INDEX IF NOT EXISTS ix_events_duplicate ON events(duplicate_of)
    """)
    conn.execute("CREATE TRIGGER IF NOT EXISTS events_start_history AFTER UPDATE OF start_time ON events "
                 "WHEN OLD.start_time <> NEW.start_time BEGIN INSERT INTO event_start_history(event_id, changed_at, old_start, "
                 "new_start) VALUES (OLD.id, strftime('%Y-%m-%dT%H:%M:%S+00:00','now'), OLD.start_time, NEW.start_time); END")
    for t in ("odds_snapshots", "market_odds"):
        conn.execute(f"CREATE TRIGGER IF NOT EXISTS {t}_quality_immutable BEFORE UPDATE OF origin, response_id ON {t} "
                     f"BEGIN SELECT RAISE(ABORT, 'the origin of a price cannot be changed'); END")
    for t in ("price_checks", "event_start_history"):
        for op in ("UPDATE", "DELETE"):
            conn.execute(f"CREATE TRIGGER IF NOT EXISTS {t}_no_{op.lower()} BEFORE {op} ON {t} "
                         f"BEGIN SELECT RAISE(ABORT, '{t} is append-only'); END")


def _m14(conn: sqlite3.Connection) -> None:
    """0.5.2: results of the locked future holdout. Every run is kept, also refused and incomplete ones; a checkpoint has one result."""
    _script(conn, """
    CREATE TABLE IF NOT EXISTS holdout_runs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at TEXT NOT NULL,
        protocol TEXT NOT NULL,
        protocol_sha256 TEXT NOT NULL,
        checkpoint INTEGER,
        status TEXT NOT NULL CHECK (status IN ('EVALUATED','INCOMPLETE','REFUSED')),
        app_version TEXT NOT NULL,
        result_json TEXT NOT NULL
    );
    CREATE UNIQUE INDEX IF NOT EXISTS ux_holdout_once ON holdout_runs(protocol, checkpoint) WHERE status='EVALUATED'
    """)
    for op in ("UPDATE", "DELETE"):
        conn.execute(f"CREATE TRIGGER IF NOT EXISTS holdout_runs_no_{op.lower()} BEFORE {op} ON holdout_runs "
                     "BEGIN SELECT RAISE(ABORT, 'holdout_runs is append-only'); END")


def _m15(conn: sqlite3.Connection) -> None:
    """0.5.2 football information: the number of tips a source itself shows (to check that a record is complete) and reports
    about a team: change of manager, matches outside the league, other news. Both append-only."""
    _script(conn, """
    CREATE TABLE IF NOT EXISTS intel_source_counts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        source_id INTEGER NOT NULL REFERENCES intel_sources(id),
        counted_at TEXT NOT NULL,             -- when the number was read at the source
        published_total INTEGER NOT NULL CHECK (published_total >= 0),
        collected_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS ix_intel_counts ON intel_source_counts(source_id);
    CREATE TABLE IF NOT EXISTS team_reports (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        team TEXT NOT NULL,                   -- as shown in the app
        team_key TEXT NOT NULL,               -- normalised name, joins the matches of the team
        kind TEXT NOT NULL CHECK (kind IN ('manager_change','extra_match','news')),
        happened_on TEXT NOT NULL,            -- date
        text TEXT,
        reliability TEXT NOT NULL CHECK (reliability IN ('confirmed','probable','rumour','unknown')),
        source_type TEXT NOT NULL,
        source TEXT NOT NULL,
        source_url TEXT,
        published_at TEXT,
        collected_at TEXT NOT NULL,
        content_hash TEXT NOT NULL UNIQUE
    );
    CREATE INDEX IF NOT EXISTS ix_team_reports ON team_reports(team_key, happened_on)
    """)
    for t in ("intel_source_counts", "team_reports"):
        for op in ("UPDATE", "DELETE"):
            conn.execute(f"CREATE TRIGGER IF NOT EXISTS {t}_no_{op.lower()} BEFORE {op} ON {t} "
                         f"BEGIN SELECT RAISE(ABORT, '{t} is append-only'); END")


MIGRATIONS = [(2, _m2), (3, _m3), (4, _m4), (5, _m5), (6, _m6), (7, _m7), (8, _m8), (9, _m9), (10, _m10),
              (11, _m11), (12, _m12), (13, _m13), (14, _m14), (15, _m15)]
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
