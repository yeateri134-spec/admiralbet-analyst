"""Core infrastructure: local API protection, migrations, backup/restore, secrets policy, sidecar token mode."""
import sqlite3

import pytest
from fastapi.testclient import TestClient

from app.core import backup, migrations, secrets
from app.core.security import check_request
from app.db import Database, set_db


def test_host_allow_list_blocks_dns_rebinding():
    assert check_request("GET", "/api/overview", {"host": "127.0.0.1:8000"})[0]
    assert check_request("GET", "/api/overview", {"host": "localhost:5173"})[0]
    assert not check_request("GET", "/api/overview", {"host": "evil.example.com"})[0]
    # audit phase 7: the host allow-list now covers static files too (DNS rebinding could read them before)
    assert not check_request("GET", "/", {"host": "evil.example.com"})[0]
    assert check_request("GET", "/", {"host": "127.0.0.1:8000"})[0]           # no token needed for the files


def test_cross_site_writes_refused():
    h = {"host": "127.0.0.1:8000"}
    assert not check_request("POST", "/api/system/stop", {**h, "origin": "https://evil.example.com"})[0]
    assert not check_request("POST", "/api/system/stop", {**h, "sec-fetch-site": "cross-site"})[0]
    assert check_request("POST", "/api/system/stop", {**h, "origin": "http://127.0.0.1:8000"})[0]
    assert check_request("POST", "/api/system/stop", {**h, "origin": "http://tauri.localhost"})[0]
    # reads from another origin are not blocked here (browsers' same-origin policy hides the response)
    assert check_request("GET", "/api/overview", {**h, "origin": "https://evil.example.com"})[0]


def test_token_required_in_desktop_mode(monkeypatch):
    monkeypatch.setenv("ABA_API_TOKEN", "s3cr3t-token")
    h = {"host": "127.0.0.1:8000"}
    assert not check_request("GET", "/api/overview", h)[0]
    assert not check_request("GET", "/api/overview", {**h, "x-aba-token": "wrong"})[0]
    assert check_request("GET", "/api/overview", {**h, "x-aba-token": "s3cr3t-token"})[0]
    assert check_request("GET", "/api/health", h)[0]


def test_migrations_idempotent(tmp_path):
    db = Database(tmp_path / "m.sqlite3")
    assert migrations.current_version(db._conn) == migrations.LATEST
    assert migrations.migrate(db._conn) == []
    cols = {r[1] for r in db._conn.execute("PRAGMA table_info(predictions)")}
    assert {"calibrated_prob", "data_sources_json"} <= cols
    db.close()
    db2 = Database(tmp_path / "m.sqlite3")                       # reopen: nothing re-applied
    assert db2.applied_migrations == []


def test_migrates_old_database(tmp_path):
    from app.db import SCHEMA
    p = tmp_path / "old.sqlite3"
    c = sqlite3.connect(p)
    c.executescript(SCHEMA)
    c.close()
    db = Database(p)
    assert db.applied_migrations == [v for v, _ in migrations.MIGRATIONS]


def test_backup_and_restore(tmp_path):
    db = Database(tmp_path / "b.sqlite3")
    db.set_settings({"risk.max_budget": 100.0})
    b = backup.create_backup(db._conn)
    db.set_settings({"risk.max_budget": 999.0})
    r = backup.restore_backup(db._conn, b["name"])
    assert db.get_settings()["risk.max_budget"] == 100.0
    assert r["safety_backup"].endswith("pre-restore.sqlite3")
    with pytest.raises(ValueError):
        backup.restore_backup(db._conn, "../etc/passwd")
    assert backup.auto_backup_if_due(db._conn) is None             # a backup exists from just now


def test_secrets_policy(monkeypatch):
    with pytest.raises(ValueError):
        secrets.set_secret("admiralbet_password", "x")
    monkeypatch.setenv("API_FOOTBALL_KEY", "abc")
    st = {s["name"]: s for s in secrets.status()}
    assert st["api_football"]["configured"] and "abc" not in str(st)


def test_api_token_mode_end_to_end(tmp_path, monkeypatch):
    set_db(Database(tmp_path / "t.sqlite3"))
    monkeypatch.setenv("ABA_API_TOKEN", "tok123")
    from app.api.main import app
    with TestClient(app, base_url="http://127.0.0.1:8000") as c:
        assert c.get("/api/health").status_code == 200
        assert c.get("/api/system/info").status_code == 403
        r = c.get("/api/system/info", headers={"X-ABA-Token": "tok123"})
        assert r.status_code == 200 and r.json()["desktop_mode"] is True
        assert c.post("/api/system/stop", headers={"X-ABA-Token": "tok123",
                                                   "Origin": "https://evil.example.com"}).status_code == 403
        s = c.get("/api/secrets", headers={"X-ABA-Token": "tok123"}).json()
        assert all("value" not in x for x in s["secrets"])
