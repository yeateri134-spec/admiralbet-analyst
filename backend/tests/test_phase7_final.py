"""Audit phase 7: final independent audit.

* L6: the former "Live Sports" page is an Event Board of imported events and every row says where the event came
  from and when it (and its latest odds) were imported.
* M10 is covered in test_backtesting.py (tennis benchmark never reported as CLV).

All events here are SIMULATED test rows (marked as such); they prove the mechanics only.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app.data_collection.store import store_offers
from app.db import Database, set_db
from app.domain import EventOffer, OfferedOdd

EMPTY = {"football": pd.DataFrame(), "tennis": pd.DataFrame(), "basketball": pd.DataFrame()}


@pytest.fixture
def db(tmp_path, monkeypatch):
    from app.config import CONFIG
    from app.pipeline import context
    monkeypatch.setattr(type(CONFIG), "data_dir", property(lambda self: tmp_path), raising=False)
    monkeypatch.setattr(context, "load_datasets", lambda force=False: EMPTY)
    d = Database(tmp_path / "p7.sqlite3")
    set_db(d)
    yield d


@pytest.fixture
def client(db):
    from app.api.main import app
    with TestClient(app) as c:
        yield c


def _offer(eid: str, start: datetime, odds: float = 2.1) -> EventOffer:
    # SIMULATED event (test only)
    return EventOffer(source="admiralbet_manual", source_event_id=eid, sport="football", league="SIM League",
                      start_time=start, home=f"Sim Home {eid}", away=f"Sim Away {eid}",
                      odds=[OfferedOdd("1X2", "1", None, odds)])


def test_l6_event_board_shows_source_and_import_time(client, db):
    now = datetime.now(timezone.utc)
    store_offers(db, [_offer("up", now + timedelta(hours=5))], captured_at="2026-01-01T10:00:00+00:00")
    store_offers(db, [_offer("up", now + timedelta(hours=5))], captured_at="2026-01-01T12:00:00+00:00")  # unchanged
    store_offers(db, [_offer("run", now - timedelta(hours=1))], captured_at="2026-01-01T09:00:00+00:00")
    db.upsert_event("football", "SIM League", (now + timedelta(hours=2)).isoformat(), "Sim A", "Sim B",
                    "admiralbet_manual", "noodds")
    r = client.get("/api/event-board?hours=24").json()
    assert r["live_scores"] is False and "Stored matches only" in r["note"] and r["generated_at"]
    up = {e["home"]: e for e in r["upcoming"]}
    e = up["Sim Home up"]
    assert e["source"] == "admiralbet_manual" and e["imported_at"]
    # an unchanged re-import still counts as the latest odds import
    assert e["last_odds_at"] == "2026-01-01T12:00:00+00:00" and e["last_odds_source"] == "admiralbet_manual"
    assert up["Sim A"]["last_odds_at"] is None
    assert [x["home"] for x in r["in_progress"]] == ["Sim Home run"]
    assert r["in_progress"][0]["source"] == "admiralbet_manual"
    # the pre-0.3.0 path still answers with the same board
    assert client.get("/api/live?hours=24").json()["upcoming"] == r["upcoming"]


def test_tennis_ranking_benchmark_does_not_depend_on_the_random_orientation():
    """Audit phase 7C: the benchmark used to fit an intercept on randomly oriented rows; the estimate was seed noise
    that moved every winner-side prediction the same way (0.6397 vs 0.6436 log loss between seeds on real data).
    SIMULATED rows: re-ordering them changes which rows get flipped, and must not change any prediction."""
    import numpy as np
    from app.research.tennis_lab import rank_benchmark
    rng = np.random.default_rng(5)
    n = 6000
    wr = rng.integers(1, 300, n).astype(float)
    lr = rng.integers(1, 300, n).astype(float)
    rows = pd.DataFrame({"wrank": wr, "lrank": lr, "year": np.repeat([2016, 2017, 2018], n // 3)})
    p1 = rank_benchmark(rows)
    perm = rng.permutation(n)
    p2 = np.empty(n)
    p2[perm] = rank_benchmark(rows.iloc[perm].reset_index(drop=True))
    m = ~np.isnan(p1)
    assert m.sum() >= 2000 and np.allclose(p1[m], p2[m], atol=1e-6)
    # no intercept: equal ranks give exactly 0.5
    eq = (wr == lr) & m
    assert eq.any() and np.allclose(p1[eq], 0.5)


# ------------------------------------------------------------------------------------------- 7D security review
def test_every_api_route_needs_the_token_and_a_loopback_host_in_desktop_mode(monkeypatch, db):
    """Route inventory: every registered /api route (all methods) answers 403 without the per-launch token, and every
    path, static files included, answers 403 to a foreign Host (DNS rebinding)."""
    from fastapi.routing import APIRoute
    from app.api.main import app
    monkeypatch.setenv("ABA_API_TOKEN", "phase7-token")
    c = TestClient(app)
    def walk(rs):          # FastAPI keeps included routers as wrappers around the original router
        for r in rs:
            if isinstance(r, APIRoute):
                yield from ((m, r.path) for m in r.methods)
            elif hasattr(r, "original_router"):
                yield from walk(r.original_router.routes)
    api = sorted({(m, p) for m, p in walk(app.routes) if p.startswith("/api")})
    schema = {(m.upper(), p) for p, ops in app.openapi()["paths"].items() for m in ops if p.startswith("/api")}
    assert schema <= set(api) and len(api) >= 90, (len(api), sorted(schema - set(api))[:5])
    fill = lambda p: "".join("1" if part.startswith("{") else part for part in __import__("re").split(r"(\{[^}]+\})", p))
    for m, p in api:
        r = c.request(m, fill(p))
        if p == "/api/health":
            assert r.status_code == 200
        else:
            assert r.status_code == 403, (m, p, r.status_code)
        assert c.request(m, fill(p), headers={"host": "rebind.example"}).status_code == 403, (m, p)
    for p in ("/", "/events", "/assets/x.js", "/api/openapi.json", "/openapi.json", "/docs"):
        assert c.get(p, headers={"host": "rebind.example"}).status_code == 403, p
    # with the token the API works and the schema is available, behind the token
    ok = c.get("/api/openapi.json", headers={"x-aba-token": "phase7-token"})
    assert ok.status_code == 200 and "/api/event-board" in ok.json()["paths"]


def test_no_public_schema_pages():
    """FastAPI's /docs, /redoc and /openapi.json are switched off (they were served without the token)."""
    from app.api.main import app
    assert app.docs_url is None and app.redoc_url is None and app.openapi_url == "/api/openapi.json"
    c = TestClient(app)
    for p in ("/docs", "/redoc", "/openapi.json"):
        r = c.get(p)
        assert "swagger" not in r.text.lower() and "redoc" not in r.text.lower() and '"openapi"' not in r.text


def test_tauri_capabilities_stay_minimal():
    import json
    from pathlib import Path
    cap = Path(__file__).resolve().parents[2] / "desktop" / "src-tauri" / "capabilities"
    caps = {}
    for f in cap.glob("*.json"):
        c = json.loads(f.read_text(encoding="utf-8"))
        caps[c["identifier"]] = c
    assert set(caps) == {"main-window", "loading-screen"}
    remote = caps["main-window"]
    assert remote["remote"]["urls"] == ["http://127.0.0.1:*/*"]
    # the dashboard (remote origin) may not restart the backend or read the loading screen's state
    assert set(remote["permissions"]) == {"core:default", "allow-desktop-info", "allow-desktop-notify",
                                          "allow-open-data-dir", "allow-update-state", "allow-update-check",
                                          "allow-update-install", "allow-update-cancel"}
    assert "remote" not in caps["loading-screen"]
    for c in caps.values():
        for perm in c["permissions"]:
            assert not perm.split(":")[0] in ("fs", "shell", "http", "process", "updater", "dialog"), perm


def test_research_cache_is_never_unpickled_without_a_matching_checksum(tmp_path, monkeypatch):
    import pickle
    from app.research import cache
    monkeypatch.setattr(cache, "DIR", tmp_path)
    cache.save("rates_x", {"a": 1})
    assert cache.status("rates_x") == "ok" and cache.load("rates_x") == {"a": 1}

    class Boom:                                     # a pickle that would run code when loaded
        def __reduce__(self):
            return (exec, ("raise SystemExit('pickle executed')",))
    (tmp_path / "rates_x.pkl").write_bytes(pickle.dumps(Boom()))
    assert cache.status("rates_x") == "checksum mismatch" and cache.load("rates_x") is None
    (tmp_path / "rates_x.pkl.sha256").unlink()      # a cache written before 0.3.0 has no checksum
    assert cache.status("rates_x") == "unverified (no checksum)" and cache.load("rates_x") is None
    assert cache.load("nothing") is None and cache.status("nothing") == "missing"


def test_no_secret_values_in_tracked_sources():
    """Static scan of the sources, docs and frontend build for real-looking credentials."""
    import re
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    pat = re.compile(r"(sk-ant-[A-Za-z0-9_-]{20,}|sk-[A-Za-z0-9]{32,}|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----"
                     r"|ghp_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{40,}|xox[bap]-[A-Za-z0-9-]{20,}|AIza[0-9A-Za-z_-]{35})")
    dirs = ["backend/app", "frontend/src", "frontend/dist", "desktop/src-tauri/src", "desktop/ui", "desktop/scripts",
            "documentation", ".github"]
    hits = []
    for d in dirs:
        for f in (root / d).rglob("*") if (root / d).exists() else []:
            if f.is_file() and f.suffix in {".py", ".ts", ".tsx", ".js", ".cjs", ".rs", ".md", ".json", ".yml", ".html",
                                            ".css", ".ps1", ".toml"} and "node_modules" not in f.parts:
                if pat.search(f.read_text(encoding="utf-8", errors="ignore")):
                    hits.append(str(f.relative_to(root)))
    assert hits == []


# ------------------------------------------------------------------------------------------- 7E documentation check
def test_documentation_references_exist():
    """Every test name, test prefix (test_x_*), repository path and `python -m app...` module that the reports and
    guides cite must exist, so the documentation cannot point at evidence that is not there."""
    import importlib.util
    import re
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    docs = [*root.glob("*.md"), *(root / "documentation").glob("*.md")]
    assert len(docs) >= 10
    src = "\n".join(p.read_text(encoding="utf-8") for p in (root / "backend" / "tests").glob("*.py"))
    defs = set(re.findall(r"^def (test_\w+)", src, re.M))
    problems = []
    for d in docs:
        t = d.read_text(encoding="utf-8")
        for name in set(re.findall(r"\b(test_[a-z0-9_]+)\b(?!\*)", t)):
            if name.endswith("_"):
                continue                                         # prefix, checked below
            if name not in defs and not (root / "backend" / "tests" / f"{name}.py").exists():
                problems.append(f"{d.name}: test {name}")
        for pre in set(re.findall(r"\b(test_[a-z0-9_]+_)\*", t)):
            if not any(x.startswith(pre) for x in defs):
                problems.append(f"{d.name}: test prefix {pre}*")
        for path in set(re.findall(r"`((?:backend|frontend|desktop|documentation|app|tests|\.github)/[\w./-]+"
                                   r"\.(?:py|tsx?|rs|json|md|yml|ps1|cjs|nsh|toml))(?::\d+)?`", t)):
            if not any((root / p).exists() for p in (path, f"backend/{path}", f"desktop/src-tauri/{path}")):
                problems.append(f"{d.name}: path {path}")
        for mod in set(re.findall(r"python -m (app(?:\.\w+)+)", t)):
            if importlib.util.find_spec(mod) is None:
                problems.append(f"{d.name}: module {mod}")
    # guides that the application itself sends the user to
    for p in [*(root / "backend" / "app").rglob("*.py"), *(root / "frontend" / "src").rglob("*.ts*")]:
        for ref in set(re.findall(r"\b(\w+/[A-Z_]+\.md)\b", p.read_text(encoding="utf-8"))):
            if not (root / ref).exists():
                problems.append(f"{p.name}: guide {ref}")
    assert problems == []


def test_api_key_goes_only_to_the_os_credential_store(client, db, tmp_path, monkeypatch):
    """A key saved in Settings goes to the OS credential store (here an in-memory stand-in for Windows Credential
    Manager, SIMULATED) and nowhere else: not in any API response, not in any file in the data folder (database,
    WAL, logs). Bookmaker passwords are refused, and without a credential store saving fails with a clear message."""
    from app.core import secrets

    class FakeStore:                                   # SIMULATED credential store
        def __init__(self):
            self.items = {}

        def get_password(self, service, name):
            return self.items.get((service, name))

        def set_password(self, service, name, value):
            self.items[(service, name)] = value

        def delete_password(self, service, name):
            self.items.pop((service, name), None)

    store = FakeStore()
    monkeypatch.setattr(secrets, "_keyring", lambda: store)
    monkeypatch.delenv("THE_ODDS_API_KEY", raising=False)
    value = "p7-simulated-key-5f1c9a"
    r = client.put("/api/secrets/the_odds_api", json={"value": value})
    assert r.status_code == 200 and value not in r.text
    assert store.items == {(secrets.SERVICE, "the_odds_api"): value}
    r = client.get("/api/secrets")
    row = next(s for s in r.json()["secrets"] if s["name"] == "the_odds_api")
    assert row["configured"] and row["source"] == "credential_store" and value not in r.text
    assert secrets.get_secret("the_odds_api") == value
    for name in ("admiralbet_password", "bookmaker_login", "unknown_key"):
        assert client.put(f"/api/secrets/{name}", json={"value": "x"}).status_code == 400
    db.execute("PRAGMA wal_checkpoint(FULL)")
    leaked = [p for p in tmp_path.rglob("*") if p.is_file() and value.encode() in p.read_bytes()]
    assert leaked == []
    assert client.delete("/api/secrets/the_odds_api").status_code == 200 and store.items == {}
    monkeypatch.setattr(secrets, "_keyring", lambda: None)
    r = client.put("/api/secrets/the_odds_api", json={"value": value})
    assert r.status_code == 400 and "THE_ODDS_API_KEY" in r.text
