"""Phase 6: desktop production hardening.

Covers: security headers / CSP on every response, backup checksums and restore safety, model artifact checksums,
and the orchestrator isolation invariants (M3). All data here is SIMULATED test data.
"""
import json
import os
import sqlite3
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.agents.base import Agent, Cancelled, Contract, StepResult
from app.agents.orchestrator import Orchestrator, run_detail
from app.core import backup, migrations
from app.core.security import content_security_policy, security_headers
from app.db import Database, set_db
from app.value_detection.engine import BetCandidate


# ----------------------------------------------------------------------------------------------- CSP / headers
def test_csp_is_strict_and_desktop_only_adds_the_tauri_ipc():
    web = content_security_policy(desktop=False)
    d = dict(x.split(" ", 1) for x in web.split("; "))
    assert d["script-src"] == "'self'" and "unsafe-inline" not in web and "unsafe-eval" not in web
    assert d["style-src"] == "'self'" and d["img-src"] == "'self'" and d["connect-src"] == "'self'"
    assert d["object-src"] == "'none'" and d["frame-ancestors"] == "'none'" and d["base-uri"] == "'none'"
    assert "ipc" not in web                                   # a plain browser never gets the IPC origin
    desk = dict(x.split(" ", 1) for x in content_security_policy(desktop=True).split("; "))
    assert desk["connect-src"] == "'self' ipc: http://ipc.localhost"
    assert desk["script-src"] == "'self'"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.delenv("ABA_API_TOKEN", raising=False)
    set_db(Database(tmp_path / "h.sqlite3"))
    from app.api.main import app
    with TestClient(app, base_url="http://127.0.0.1:8000") as c:
        yield c


def test_every_response_carries_the_security_headers(client):
    want = security_headers(desktop=False)
    for r in (client.get("/api/health"), client.get("/api/system/info"),
              client.get("/api/does-not-exist"),
              client.get("/api/system/info", headers={"host": "evil.example.com"})):     # LocalOnly 403
        for k, v in want.items():
            assert r.headers.get(k) == v, (r.request.url, k)
        assert r.headers.get("cache-control") == "no-store"
    assert client.get("/api/system/info", headers={"host": "evil.example.com"}).status_code == 403


def test_desktop_mode_headers_and_token(tmp_path, monkeypatch):
    set_db(Database(tmp_path / "d.sqlite3"))
    monkeypatch.setenv("ABA_API_TOKEN", "tok-6")
    from app.api.main import app
    with TestClient(app, base_url="http://127.0.0.1:8000") as c:
        r = c.get("/api/system/info")
        assert r.status_code == 403 and "ipc: http://ipc.localhost" in r.headers["content-security-policy"]


# ----------------------------------------------------------------------------------------------- backups
@pytest.fixture
def bdb(tmp_path):
    return Database(tmp_path / "b.sqlite3")


def test_backup_has_manifest_with_checksum_schema_and_chain_head(bdb):
    bdb.set_settings({"risk.max_budget": 100.0})
    b = backup.create_backup(bdb._conn)
    d = backup.backup_dir_for(bdb._conn)
    man = json.loads((d / b["name"]).with_suffix(".json").read_text())
    assert man["sha256"] == backup.sha256_file(d / b["name"]) == b["sha256"]
    assert man["integrity"] == "ok" and man["schema_version"] == migrations.LATEST
    assert man["paper_chain_head"] is None and man["paper_bets"] == 0
    assert not list(d.glob("*-wal")) and not list(d.glob("*-shm"))        # one self-contained file
    assert sqlite3.connect(d / b["name"]).execute("PRAGMA journal_mode").fetchone()[0] == "delete"
    row = backup.list_backups(bdb._conn)[0]
    assert row["status"] == "unverified" and row["sha256"] == b["sha256"]       # cheap listing
    assert backup.verify_backup(bdb._conn, b["name"])["status"] == "ok"
    assert backup.list_backups(bdb._conn)[0]["status"] == "ok"                  # cached full result


def test_changed_backup_is_detected_and_never_restored(bdb):
    bdb.set_settings({"risk.max_budget": 100.0})
    b = backup.create_backup(bdb._conn)
    p = backup.backup_dir_for(bdb._conn) / b["name"]
    c = sqlite3.connect(p)                       # someone edits the backup file (valid SQLite, other content)
    c.execute("UPDATE settings SET value_json='12345' WHERE key='risk.max_budget'")
    c.commit()
    c.close()
    assert backup.verify_backup(bdb._conn, b["name"])["status"] == "checksum mismatch"
    bdb.set_settings({"risk.max_budget": 7.0})
    with pytest.raises(ValueError, match="checksum mismatch"):
        backup.restore_backup(bdb._conn, b["name"])
    assert bdb.get_settings()["risk.max_budget"] == 7.0        # nothing replaced


def test_damaged_backup_is_refused(bdb):
    b = backup.create_backup(bdb._conn)
    p = backup.backup_dir_for(bdb._conn) / b["name"]
    p.write_bytes(b"not a database" * 100)
    assert backup.verify_backup(bdb._conn, b["name"])["status"] == "damaged"
    with pytest.raises(ValueError):
        backup.restore_backup(bdb._conn, b["name"])


def test_restoring_an_older_schema_backup_runs_the_migrations(bdb, tmp_path):
    """A backup from an older app version must be brought up to the current schema before the app uses it."""
    from app.db import SCHEMA
    d = backup.backup_dir_for(bdb._conn)
    old = d / "analyst-20250101-000000-000000-manual.sqlite3"
    c = sqlite3.connect(old)
    c.executescript(SCHEMA)
    c.execute("CREATE TABLE schema_version (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)")
    c.execute("INSERT INTO schema_version VALUES (1, '2025-01-01')")
    c.commit()
    c.close()
    assert backup.verify_backup(bdb._conn, old.name)["status"] == "legacy"      # no manifest: integrity only
    r = backup.restore_backup(bdb._conn, old.name)
    assert r["backup_status"] == "legacy" and r["migrations_applied"] == [v for v, _ in migrations.MIGRATIONS]
    assert migrations.current_version(bdb._conn) == migrations.LATEST and r["integrity_after"] == "ok"
    bdb.execute("SELECT COUNT(*) FROM jobs")                     # Phase 5 tables exist again


def test_backup_from_a_newer_app_is_refused(bdb):
    b = backup.create_backup(bdb._conn)
    p = backup.backup_dir_for(bdb._conn) / b["name"]
    c = sqlite3.connect(p)
    c.execute("INSERT INTO schema_version VALUES (?, '2099-01-01')", (migrations.LATEST + 5,))
    c.commit()
    c.close()
    (p.with_suffix(".json")).unlink()             # treat as legacy so the version check is what refuses it
    with pytest.raises(ValueError, match="newer version"):
        backup.restore_backup(bdb._conn, b["name"])


def test_paper_chain_head_recorded_in_the_manifest(bdb):
    from types import SimpleNamespace

    from app.db import utcnow
    from app.learning import paper

    def paper_cand(i, p=0.5, odds=2.2):        # simulated qualified selection
        return SimpleNamespace(event_id=i, sport="football", league="E0", event_label=f"A{i} - B{i}",
                               start_time="2030-01-01T15:00:00+00:00", market="1X2", selection="1", line=None,
                               odds=odds, model_version="test-v1", model_prob=p + 0.02, adjusted_prob=p,
                               fair_market_prob=p - 0.03, ev=p * odds - 1, confidence=80.0, data_quality=85.0,
                               qualified=True, rank_score=1.0, conservative_prob=p - 0.01, devig_method="power",
                               fair_odds=1 / (p - 0.03))
    for i in (1, 2):
        bdb.insert("events", dict(id=i, sport="football", league="E0", home=f"A{i}", away=f"B{i}",
                                  start_time="2030-01-01T15:00:00+00:00", status="scheduled", source="test",
                                  created_at=utcnow()))
    assert paper.record_qualified(bdb, [paper_cand(1), paper_cand(2)], {}) == 2
    head = paper.verify_chain(bdb)["head"]
    b = backup.create_backup(bdb._conn)
    assert b["paper_chain_head"] == head
    row = backup.list_backups(bdb._conn)[0]
    assert row["paper_chain_head"] == head and row["paper_bets"] == 2


def test_a_backup_does_not_wait_for_a_job_that_is_writing(bdb):
    """Seen in the Windows user test of 0.5.3: "Create backup now" gave no answer. The app has one database connection, and
    SQLite does not copy from a connection inside a write transaction, so a writing job kept the backup waiting."""
    import threading
    bdb.set_settings({"risk.max_budget": 111.0})
    inside, leave = threading.Event(), threading.Event()

    def job():
        with bdb.tx() as c:
            c.execute("UPDATE settings SET value_json='999.0' WHERE key='risk.max_budget'")
            inside.set()
            leave.wait(30)
    t = threading.Thread(target=job)
    t.start()
    assert inside.wait(10)
    done = {}
    b = threading.Thread(target=lambda: done.update(backup.create_backup(bdb._conn)))
    b.start()
    b.join(10)
    waited = b.is_alive()
    leave.set()
    t.join(10)
    b.join(10)
    assert not waited and done, "the backup waited for the job"
    # the copy has the last finished state, never half of the job's work
    c = sqlite3.connect(backup.backup_dir_for(bdb._conn) / done["name"])
    assert c.execute("SELECT value_json FROM settings WHERE key='risk.max_budget'").fetchone()[0] == "111.0"
    c.close()


def test_a_backup_that_cannot_be_made_says_why_and_leaves_no_file(client, monkeypatch):
    from app.db import get_db

    def locked(src, dst):
        dst.write_bytes(b"half a copy")
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(backup, "_copy", locked)
    r = client.post("/api/system/backups")
    assert r.status_code == 500 and "database is locked" in r.json()["detail"]
    assert [p for p in backup.backup_dir_for(get_db()._conn).iterdir() if "manual" in p.name] == []


def test_requests_at_the_same_time_do_not_mix_up_their_answers(client):
    """Settings asks for the version, the backup list and a new backup at once. They used the shared connection without its
    lock, so two of them could share one prepared statement: rows of the other query, or none, and error 500."""
    import threading

    from app.api import main
    errors, end = [], time.time() + 4

    def ask(fn, check):
        while time.time() < end and not errors:
            try:
                assert check(fn())
            except Exception as e:  # noqa: BLE001
                errors.append(f"{fn.__name__}: {type(e).__name__}: {getattr(e, 'detail', e)}")
    v = main.system_info()["schema_version"]
    jobs = [(main.backups_list, lambda r: isinstance(r, list))] * 4 + [(main.system_info, lambda r: r["schema_version"] == v)] * 3
    ts = [threading.Thread(target=ask, args=j) for j in [*jobs, (main.backups_create, lambda r: len(r["sha256"]) == 64)]]
    for t in ts:
        t.start()
    for t in ts:
        t.join(30)
    assert errors == []


def test_the_shared_connection_is_used_only_under_its_lock():
    app = Path(backup.__file__).parents[1]
    found = []
    for f in sorted(app.rglob("*.py")):
        lines = f.read_text(encoding="utf-8").splitlines()
        for i, x in enumerate(lines):
            if f.name != "db.py" and "._conn" in x and "with db._lock:" not in "".join(lines[max(0, i - 6):i]):
                found.append(f"{f.name}: {x.strip()}")
    assert found == ["main.py: b = auto_backup_if_due(db._conn)"]       # start-up, before any request or job


def test_a_backup_is_on_the_disk_before_its_manifest_says_it_is_good(bdb, monkeypatch):
    """The copy is written without waiting for the disk, so the one wait at the end must come before the manifest."""
    seen, real = [], os.fsync

    def fsync(fd):
        seen.append([p.suffix for p in backup.backup_dir_for(bdb._conn).iterdir()])
        real(fd)
    monkeypatch.setattr(backup.os, "fsync", fsync)
    name = backup.create_backup(bdb._conn)["name"]
    assert seen == [[".sqlite3"]]                   # one file, complete, no -wal or journal next to it, no manifest yet
    assert backup.check_backup(backup.backup_dir_for(bdb._conn) / name)["status"] == "ok"


def test_an_old_backup_that_cannot_be_deleted_does_not_fail_the_new_one(bdb, monkeypatch):
    """Windows refuses to delete a file that is open somewhere else."""
    old = backup.create_backup(bdb._conn)["name"]
    monkeypatch.setattr(backup, "KEEP", 1)
    monkeypatch.setattr(backup.prune, "__defaults__", (1,))
    real = Path.unlink

    def in_use(self, missing_ok=False):
        if self.name == old:
            raise PermissionError(13, "the file is used by another process")
        return real(self, missing_ok=missing_ok)
    monkeypatch.setattr(Path, "unlink", in_use)
    new = backup.create_backup(bdb._conn)["name"]
    rows = {r["name"]: r for r in backup.list_backups(bdb._conn)}
    assert set(rows) == {old, new} and rows[old]["sha256"]          # it stays whole, with its manifest
    monkeypatch.setattr(Path, "unlink", real)
    last = backup.create_backup(bdb._conn)["name"]
    assert [r["name"] for r in backup.list_backups(bdb._conn)] == [last]


def test_prune_removes_manifests_too(bdb):
    for _ in range(3):
        backup.create_backup(bdb._conn)
    d = backup.backup_dir_for(bdb._conn)
    backup.prune(d, keep=1)
    assert len(list(d.glob("*.sqlite3"))) == 1 and len(list(d.glob("*.json"))) == 1


def test_no_job_can_start_between_the_check_and_the_restore(client, monkeypatch):
    """The check and the replacement are one step for every other thread."""
    import threading
    import time

    from app.db import get_db
    db = get_db()
    name = client.post("/api/system/backups").json()["name"]
    seen, real, started = [], db.query, []

    def query(sql, params=()):
        rows = real(sql, params)
        if "FROM jobs WHERE status='running'" in sql and not started:
            started.append(threading.Thread(target=db.execute, daemon=True, args=(
                "INSERT INTO jobs(kind, trigger, status, created_at) VALUES ('late', 'test', 'running', '2026-01-01')",)))
            started[0].start()
            time.sleep(0.3)
        return rows

    def restore(conn, n):
        seen.append(conn.execute("SELECT COUNT(*) FROM jobs WHERE kind='late'").fetchone()[0])
        return {"restored": n, "safety_backup": "x", "backup_status": "ok", "migrations_applied": [], "holdout_results_kept": 0,
                "paper_bets_missing": 0, "paper_bets_missing_settled": 0}

    monkeypatch.setattr(db, "query", query)
    monkeypatch.setattr(backup, "restore_backup", restore)
    assert client.post(f"/api/system/backups/{name}/restore").status_code == 200
    assert seen == [0]
    started[0].join(5)
    assert real("SELECT kind FROM jobs WHERE status='running'") == [{"kind": "late"}]


def test_restore_api_refuses_while_a_job_runs_and_audits(client):
    from app.db import get_db
    db = get_db()
    name = client.post("/api/system/backups").json()["name"]
    db.execute("INSERT INTO jobs(kind, trigger, status, attempt, max_attempts, created_at, started_at) "
               "VALUES ('analysis','manual','running',1,1,'2026-12-21T00:00:00Z','2026-12-21T00:00:00Z')")
    r = client.post(f"/api/system/backups/{name}/restore")
    assert r.status_code == 409 and "analysis" in r.json()["detail"]
    db.execute("UPDATE jobs SET status='failed'")
    assert client.post(f"/api/system/backups/{name}/verify").json()["status"] == "ok"
    r = client.post(f"/api/system/backups/{name}/restore")
    assert r.status_code == 200 and r.json()["backup_status"] == "ok"
    assert db.one("SELECT action FROM audit_log WHERE action='backup.restore'")
    assert client.post("/api/system/backups/evil.sqlite3/verify").status_code == 400
    assert client.post("/api/system/backups/analyst-nope.sqlite3/verify").status_code == 404


def test_a_job_that_ran_during_the_backup_does_not_block_its_kind_after_the_restore(client):
    """Release run 51615727473: the copy was made while "Match discovery" was working. After the restore the database still
    said that it was running, so Autopilot waited for a job nobody was doing, and every new one of that kind was refused."""
    import time

    from app.db import get_db
    from app.pipeline.jobs import RUNNER
    db = get_db()
    row = ("INSERT INTO jobs(id, kind, trigger, status, attempt, max_attempts, created_at, started_at, next_retry_at) "
           "VALUES (?,?,'scheduled',?,1,3,'2026-12-24T16:03:46+00:00','2026-12-24T16:03:46+00:00',?)")
    db.execute(row, ("ghost1", "fixtures", "running", None))
    db.execute(row, ("ghost2", "provider_health", "retry_wait", "2026-12-24T16:05:00+00:00"))
    db.execute("INSERT INTO agent_runs(started_at, status, trigger) VALUES ('2026-12-24T16:03:46+00:00','running','manual')")
    name = client.post("/api/system/backups").json()["name"]
    db.execute("UPDATE jobs SET status='done'")
    db.execute("UPDATE agent_runs SET status='done'")
    assert client.post(f"/api/system/backups/{name}/restore").status_code == 200
    g = db.one("SELECT status, error, finished_at FROM jobs WHERE id='ghost1'")
    assert g["status"] == "interrupted" and "backup" in g["error"] and g["finished_at"]
    assert not db.one("SELECT 1 FROM agent_runs WHERE status='running'")
    j = RUNNER.start("fixtures", lambda log: {"ok": True})
    assert not j.get("deduplicated")
    # the one that waited for its next attempt gets it, instead of waiting for ever
    end = time.monotonic() + 15
    while time.monotonic() < end and db.one("SELECT status FROM jobs WHERE id='ghost2'")["status"] == "retry_wait":
        time.sleep(0.2)
    assert db.one("SELECT status FROM jobs WHERE id='ghost2'")["status"] != "retry_wait"
    assert client.post(f"/api/system/backups/{name}/restore").status_code in (200, 409)      # and it can be done again


# ----------------------------------------------------------------------------------------------- model artifacts
def test_model_artifact_checksum_is_recorded_and_enforced(tmp_path, monkeypatch):
    from app.config import CONFIG
    from app.learning import registry
    from app.pipeline import context
    monkeypatch.setattr(type(CONFIG), "models_dir", property(lambda self: tmp_path / "models"))
    db = Database(tmp_path / "m.sqlite3")
    registry.save_artifact("tennis", "v1", {"version": "v1", "calibrator": None, "evidence": {}})
    registry.register(db, "tennis", "v1", {"log_loss": 0.6, "n_eval": 5000})
    row = db.one("SELECT artifact_sha256 FROM model_versions WHERE version='v1'")
    assert row["artifact_sha256"] == registry.artifact_sha256("tennis", "v1")
    arts = context.active_artifacts(db)
    assert arts["tennis"]["integrity"] == "ok" and arts["tennis"]["artifact"]["version"] == "v1"
    # the file is swapped for another pickle: it is never unpickled, the sport has no model (NO BET)
    registry.save_artifact("tennis", "v1", {"version": "evil", "calibrator": None, "evidence": {}})
    arts = context.active_artifacts(db)
    assert arts["tennis"]["integrity"] == "checksum mismatch" and arts["tennis"]["artifact"] is None
    with pytest.raises(registry.ArtifactIntegrityError):
        registry.load_artifact("tennis", "v1", row["artifact_sha256"])
    # legacy row without a checksum still loads, reported as unverified
    db.execute("UPDATE model_versions SET artifact_sha256=NULL")
    assert context.active_artifacts(db)["tennis"]["integrity"] == "unverified (legacy)"


# ----------------------------------------------------------------------------------------------- orchestrator (M3)
def cand(**kw):
    base = dict(event_id=1, event_label="A - B", sport="football", league="E0", start_time="2026-12-21T15:00:00+00:00",
                market="1X2", selection="1", line=None, selection_label="Home win", odds=2.2, implied_prob=0.4545,
                fair_market_prob=0.44, market_margin=0.05, model_prob=0.5, model_weight=0.3, adjusted_prob=0.47,
                ev_raw=0.1, ev=0.034, edge=0.03, confidence=70, data_quality=80, probability_score=50,
                value_score=50, risk_score=30, rank_score=1.0, odds_movement_pct=None, model_version="t",
                qualified=False)
    base.update(kw)
    return BetCandidate(**base)


def mk(name, fn, **kw):
    return Agent(Contract(name=name, title=name, role="test", **kw), fn)


@pytest.fixture
def adb(tmp_path):
    return Database(tmp_path / "o.sqlite3")


def _spy(seen):
    def fn(ctx):
        seen["cands"] = [(c.selection_label, c.qualified, c.adjusted_prob) for c in ctx.get("candidates")]
        return StepResult(output={"summary": {}})
    return mk("spy", fn, requires=("candidates",), provides=("summary",))


def _maker():
    return mk("make", lambda ctx: StepResult(output={"candidates": [cand()]}), provides=("candidates",),
              sets_probabilities=True)


@pytest.mark.parametrize("qualified", [True, False])
def test_agent_that_adds_a_candidate_fails_and_nothing_is_applied(adb, qualified):
    def adder(ctx):
        cs = ctx.get("candidates")
        cs.append(cand(selection="2", selection_label="Away win", qualified=qualified, adjusted_prob=0.9))
        return StepResult(output={"x": 1})

    seen: dict = {}
    out = Orchestrator(adb, [_maker(), mk("adder", adder, requires=("candidates",), provides=("x",)),
                             _spy(seen)]).run()
    d = run_detail(adb, out["agent_run_id"])
    step = [s for s in d["steps"] if s["agent"] == "adder"][0]
    assert step["status"] == "failed" and "added" in step["error"]
    assert seen["cands"] == [("Home win", False, 0.47)]


def test_agent_that_returns_a_new_candidate_list_is_refused(adb):
    """A non-probability agent declaring 'candidates' as output still cannot introduce objects."""
    def rebuild(ctx):
        return StepResult(output={"candidates": [cand(qualified=True, adjusted_prob=0.8)]})

    seen: dict = {}
    out = Orchestrator(adb, [_maker(), mk("rebuild", rebuild, requires=("candidates",), provides=("candidates",)),
                             _spy(seen)]).run()
    step = [s for s in run_detail(adb, out["agent_run_id"])["steps"] if s["agent"] == "rebuild"][0]
    assert step["status"] == "failed" and "contract violation" in step["error"]
    assert seen["cands"] == [("Home win", False, 0.47)]


def test_final_must_be_qualified_candidates(adb):
    def bad_final(ctx):
        return StepResult(output={"final": [c for c in ctx.get("candidates")]})      # not qualified

    out = Orchestrator(adb, [_maker(), mk("fin", bad_final, requires=("candidates",), provides=("final",))]).run()
    step = run_detail(adb, out["agent_run_id"])["steps"][1]
    assert step["status"] == "failed" and "'final' holds" in step["error"]


def test_filtering_and_demoting_are_still_allowed(adb):
    def keep_first(ctx):
        cs = ctx.get("candidates")
        cs[0].notes.append("checked")
        return StepResult(output={"final": [c for c in cs if c.qualified]})

    two = mk("make2", lambda ctx: StepResult(output={"candidates": [cand(qualified=True),
                                                                    cand(selection="X", selection_label="Draw")]}),
             provides=("candidates",), sets_probabilities=True)
    seen: dict = {}
    out = Orchestrator(adb, [two, mk("fin", keep_first, requires=("candidates",), provides=("final",)),
                             _spy(seen)]).run()
    d = run_detail(adb, out["agent_run_id"])
    assert [s["status"] for s in d["steps"]] == ["ok", "ok", "ok"]
    assert seen["cands"] == [("Home win", True, 0.47), ("Draw", False, 0.47)]


def test_late_thread_after_timeout_cannot_touch_state_or_database(adb):
    box: dict = {}

    def stubborn(ctx):
        time.sleep(0.4)                                   # ignores ctx.check(): outlives its 0.1 s budget
        ctx.get("candidates")[0].adjusted_prob = 0.99     # only its private copy
        ctx.get("candidates")[0].qualified = True
        try:
            ctx.db.execute("INSERT INTO alerts(created_at, kind, message) VALUES ('t','x','late write')")
            box["wrote"] = True
        except Cancelled as e:
            box["refused"] = str(e)
        return StepResult(output={"x": 1})

    seen: dict = {}
    out = Orchestrator(adb, [_maker(), mk("stubborn", stubborn, requires=("candidates",), provides=("x",),
                                          timeout_s=0.1), _spy(seen)]).run()
    d = run_detail(adb, out["agent_run_id"])
    assert [s["status"] for s in d["steps"]] == ["ok", "timeout", "ok"]
    assert "refused" in box and "wrote" not in box
    assert adb.one("SELECT COUNT(*) n FROM alerts WHERE message='late write'")["n"] == 0
    assert seen["cands"] == [("Home win", False, 0.47)]


def test_agents_only_see_declared_state(adb):
    seen: dict = {}

    def nosy(ctx):
        seen["keys"] = sorted(ctx.state)
        return StepResult(output={"y": 1})

    Orchestrator(adb, [_maker(), mk("nosy", nosy, requires=("hours_ahead",), provides=("y",))]).run()
    assert seen["keys"] == ["hours_ahead"]


def test_backups_work_in_a_folder_with_spaces_hash_and_non_ascii_letters(tmp_path):
    # '#', '%' and '?' end the path part of a file URI; '?' is not allowed in Windows file names at all
    name = "Đorđe Petrović #1 %20 & (x)" + ("" if os.name == "nt" else " ?x")
    d = tmp_path / name
    d.mkdir()
    db = Database(d / "analyst.sqlite3")
    b = backup.create_backup(db._conn)
    assert backup.verify_backup(db._conn, b["name"])["status"] == "ok"
    assert backup.restore_backup(db._conn, b["name"])["integrity_after"] == "ok"


# ----------------------------------------------------------------------------------------------- upgrade safety
def test_database_is_backed_up_before_migrations_change_it(tmp_path):
    from app.db import SCHEMA
    p = tmp_path / "old.sqlite3"
    c = sqlite3.connect(p)
    c.executescript(SCHEMA)
    c.execute("CREATE TABLE schema_version (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)")
    c.execute("INSERT INTO schema_version VALUES (1, '2025-01-01')")
    c.execute("INSERT INTO settings VALUES ('risk.max_budget', '55.0')")
    c.commit()
    c.close()
    db = Database(p)
    assert db.pre_migration_backup and "-pre-migrate-v1" in db.pre_migration_backup
    bk = backup.backup_dir_for(db._conn) / db.pre_migration_backup
    chk = backup.check_backup(bk)
    assert chk["status"] == "ok" and chk["schema_version"] == 1          # the database as it was
    db.close()
    assert Database(p).pre_migration_backup is None                       # nothing pending: no copy
    assert Database(tmp_path / "fresh.sqlite3").pre_migration_backup is None


def test_prune_keeps_pre_migration_copies_apart(tmp_path):
    d = tmp_path / "backups"
    d.mkdir()
    for i in range(20):
        (d / f"analyst-2026010{i % 10}-{i:06d}-000000-auto.sqlite3").write_bytes(b"x")
    for i in range(5):
        (d / f"analyst-2025010{i}-000000-000000-pre-migrate-v{i}.sqlite3").write_bytes(b"x")
    backup.prune(d)
    names = [p.name for p in d.glob("*.sqlite3")]
    assert sum("-pre-migrate-" in n for n in names) == backup.KEEP_PRE_MIGRATE
    assert sum("-pre-migrate-" not in n for n in names) == backup.KEEP


class _Resp:
    def __init__(self, code, data):
        self.status_code, self._d = code, data

    def json(self):
        return self._d


def test_update_check_only_links_to_the_repository_release_page(client, monkeypatch):
    import requests
    client.put("/api/settings", json={"update.repo": "owner/app"})
    rel = {"tag_name": "v9.9.9", "html_url": "https://github.com/owner/app/releases/tag/v9.9.9",
           "published_at": "2027-01-01T00:00:00Z",
           "assets": [{"name": "AdmiralBet Analyst_9.9.9_x64-setup.exe", "size": 1},
                      {"name": "AdmiralBet Analyst_9.9.9_x64-setup.exe.sha256", "size": 2},
                      {"name": "notes.txt", "size": 3}]}
    monkeypatch.setattr(requests, "get", lambda *a, **k: _Resp(200, rel))
    r = client.get("/api/system/update-check").json()
    assert r["status"] == "update_available" and r["url"] == rel["html_url"]
    assert [a["name"] for a in r["assets"]] == [a["name"] for a in rel["assets"][:2]] and r["how_to"]
    monkeypatch.setattr(requests, "get", lambda *a, **k: _Resp(200, {**rel, "html_url": "https://evil.example/x"}))
    assert client.get("/api/system/update-check").json()["url"] is None
    monkeypatch.setattr(requests, "get", lambda *a, **k: _Resp(200, {**rel, "tag_name": "v0.0.1"}))
    assert client.get("/api/system/update-check").json()["status"] == "up_to_date"


# ----------------------------------------------------------------------------------------------- logs
def test_logs_never_contain_secret_values_even_in_tracebacks(monkeypatch):
    import logging

    from app.core import logging_setup, secrets
    monkeypatch.setenv("THE_ODDS_API_KEY", "sk-live-0123456789abcdef")
    assert secrets.get_secret("the_odds_api") == "sk-live-0123456789abcdef"      # registers the value
    fmt = logging_setup.JsonFormatter()
    try:
        raise ConnectionError("Max retries exceeded with url: /v4/sports/?regions=eu&apiKey=sk-live-0123456789abcdef")
    except ConnectionError:
        import sys
        rec = logging.LogRecord("aba.t", logging.ERROR, __file__, 1,
                                "request failed for key sk-live-0123456789abcdef (header X-Key: %s)",
                                ("sk-live-0123456789abcdef",), sys.exc_info())
    line = fmt.format(rec)
    assert "sk-live-0123456789abcdef" not in line and "***" in line
    assert "regions=eu" in line                         # the rest of the text is kept
