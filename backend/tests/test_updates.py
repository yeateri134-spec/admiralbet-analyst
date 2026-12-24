"""Update of the installed app (0.5.3): what the backend does right before an installer starts, and the fixed settings of
the desktop updater. The update itself (download, signature, installation, restart) is tested on Windows by
desktop/scripts/windows-update-test.ps1."""
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
CONF = json.loads((ROOT / "desktop/src-tauri/tauri.conf.json").read_text(encoding="utf-8"))


@pytest.fixture
def db(tmp_path):
    from app.db import Database, set_db
    d = Database(tmp_path / "u.sqlite3")
    set_db(d)
    return d


@pytest.fixture
def client(db, monkeypatch):
    from app.api.main import app
    monkeypatch.delenv("ABA_API_TOKEN", raising=False)
    return TestClient(app, base_url="http://127.0.0.1:8000")          # without start-up: no scheduler, no jobs of its own


def test_before_an_update_a_verified_backup_is_stored(client):
    r = client.post("/api/system/update/prepare")
    assert r.status_code == 200, r.text
    row = next(b for b in client.get("/api/system/backups").json() if b["name"] == r.json()["backup"])
    assert row["reason"] == "pre-update" and row["sha256"]
    assert client.post(f"/api/system/backups/{row['name']}/verify").json()["status"] == "ok"


def test_no_update_while_a_job_is_running(client, db):
    db.execute("INSERT INTO jobs(id, kind, status, created_at) VALUES('u1','collect','running','2027-01-01T00:00:00+00:00')")
    before = client.get("/api/system/backups").json()
    r = client.post("/api/system/update/prepare")
    assert r.status_code == 409 and "collect" in r.json()["detail"]
    assert client.get("/api/system/backups").json() == before
    db.execute("UPDATE jobs SET status='done' WHERE kind='collect'")
    assert client.post("/api/system/update/prepare").status_code == 200


def test_no_update_without_a_backup(client, monkeypatch):
    from app.core import backup
    def broken(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(backup, "create_backup", broken)
    r = client.post("/api/system/update/prepare")
    assert r.status_code == 500 and "disk full" in r.json()["detail"]


def test_the_updater_accepts_only_signed_releases_of_this_project():
    from app.config import DEFAULT_SETTINGS
    up = CONF["plugins"]["updater"]
    assert up["endpoints"] == [f"https://github.com/{DEFAULT_SETTINGS['update.repo']}/releases/latest/download/latest.json"]
    assert up["pubkey"] and up["requireSignedVersion"] is True
    assert not [k for k in up if k.lower().startswith("dangerous") or k == "allowDowngrades"]


def test_one_version_number_everywhere():
    import re
    from app.config import APP_VERSION
    cargo = (ROOT / "desktop/src-tauri/Cargo.toml").read_text(encoding="utf-8")
    lock = (ROOT / "desktop/src-tauri/Cargo.lock").read_text(encoding="utf-8")
    pkg = json.loads((ROOT / "desktop/package.json").read_text(encoding="utf-8"))
    pkg_lock = json.loads((ROOT / "desktop/package-lock.json").read_text(encoding="utf-8"))
    assert {CONF["version"], pkg["version"], pkg_lock["version"], pkg_lock["packages"][""]["version"],
            re.search(r'^version = "(.+?)"', cargo, re.M)[1],
            re.search(r'name = "admiralbet-analyst"\nversion = "(.+?)"', lock)[1]} == {APP_VERSION}


def test_a_release_is_published_only_after_every_windows_test():
    import re
    from app.config import APP_VERSION
    text = (ROOT / ".github/workflows/desktop-windows.yml").read_text(encoding="utf-8")
    head, body = text.split("\njobs:\n")
    parts = re.split(r"^  ([a-z-]+):$", body, flags=re.M)
    jobs = dict(zip(parts[1::2], parts[2::2]))
    pub, check = jobs.pop("publish"), jobs.pop("release-check")
    assert set(jobs) == {"windows-installer", "windows-update-test", "windows-user-test"}
    assert set(re.search(r"^    needs: \[(.+)\]$", pub, re.M)[1].split(", ")) == {*jobs, "release-check"}
    for t in (pub, check):
        assert "    if: startsWith(github.ref, 'refs/tags/v') || startsWith(github.ref, 'refs/heads/claude/release-')\n" in t
    # only the publish job can write to the repository, and only the signing steps get the key
    assert "contents: read" in head and "contents: write" not in head
    assert "permissions:" not in check and not [j for j, t in jobs.items() if "permissions:" in t or "secrets." in t]
    steps = re.split(r"^      - ", check + pub, flags=re.M)
    assert [s.splitlines()[0] for s in steps if "secrets." in s] == [
        "name: The saved key belongs to the key in the app (a small file is signed and checked)",
        "name: Sign the installer and check the signature against the key in the app"]
    # the test build with a local address and another key is made after the product installer has been stored
    build = jobs["windows-installer"]
    assert build.index("name: AdmiralBet-Analyst-Windows-installer\n") < build.index("name: Older test build for the update test")
    assert (ROOT / f"desktop/release-notes/{APP_VERSION}.txt").read_text(encoding="utf-8").strip()


def test_no_private_signing_key_in_the_repository():
    """The key that signs releases exists only as a GitHub secret. A minisign secret key starts with this text (base64)."""
    import subprocess
    r = subprocess.run(["git", "grep", "-lI", "dW50cnVzdGVkIGNvbW1lbnQ6IHJzaWduIGVuY3J5cHRlZ" + "CBzZWNyZXQga2V5"], cwd=ROOT,
                       capture_output=True, text=True)
    if r.returncode not in (0, 1):
        pytest.skip("not a git checkout")
    assert r.stdout == ""
