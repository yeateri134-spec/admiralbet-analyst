"""Research Lab automation (Elite Quant Engine, phase 6): drift rule, schedule, records, no automatic activation.

All matches are SIMULATED. They test the method, not any result."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from app.config import DEFAULT_SETTINGS
from app.db import Database, set_db
from app.learning import registry
from app.pipeline import automation
from app.research import correlation_study, drift, lab
from app.research.studies import latest_study, store_study


@pytest.fixture
def db(tmp_path, monkeypatch):
    d = Database(tmp_path / "lab.sqlite3")
    set_db(d)
    monkeypatch.setattr(registry, "model_dir", lambda sport: tmp_path)
    return d


def _matches(n=3200, seed=3, start="2024-08-01"):
    """Matches with the true probabilities as market price (5% margin)."""
    rng = np.random.default_rng(seed)
    P = rng.dirichlet([6, 4, 4], n)
    y = np.array([rng.choice(3, p=p) for p in P])
    d = pd.DataFrame({"league": "E0", "date": pd.Timestamp(start) + pd.to_timedelta(np.arange(n) // 8, unit="D"),
                      "home": [f"H{i}" for i in range(n)], "away": [f"A{i}" for i in range(n)],
                      "hg": np.where(y == 0, 2.0, 1.0), "ag": np.where(y == 2, 2.0, 1.0)})
    d["season"] = np.where(d["date"] < "2025-07-01", "2425", "2526")
    d[["bk_1", "bk_x", "bk_2"]] = 1 / (P * 1.05)
    d[["p1", "px", "p2"]] = P
    return d, y


def _setup(noise_new=0.15):
    """The model = truth plus noise; on new matches the noise can be larger (a model that became worse)."""
    d, y = _matches()
    rng = np.random.default_rng(5)
    cut = d["date"].iloc[2400]
    old = (d["date"] <= cut).to_numpy()
    sc = np.where(old, 0.15, noise_new)[:, None]
    Q = np.exp(np.log(d[["p1", "px", "p2"]].to_numpy()) + rng.normal(0, 1, (len(d), 3)) * sc)
    Q /= Q.sum(1, keepdims=True)
    ll = -np.log(Q[np.arange(len(d)), y])
    from app.backtesting.football import match_key
    scores = {match_key(r): {"ll": float(ll[i]), "date": str(r["date"].date())}
              for i, r in enumerate(d.to_dict("records")) if old[i]}
    rows = d.copy()
    rows[["dc_h", "dc_d", "dc_a"]] = Q
    rows["y1x2"] = y
    art = SimpleNamespace(version="v1", metrics={"leagues": ["E0"]}, use_stacker=None, stacker=None, calibrator=None,
                          goal_sot_beta=0.0)
    return d, rows, scores, art


def test_drift_flags_a_model_that_became_worse_and_only_that():
    d, rows, scores, art = _setup(noise_new=0.15)
    ok = drift.run(d, art, scores, rows=rows, log=lambda *_: None)
    assert ok["status"] == "OK" and ok["n_new"] >= drift.MIN_NEW and ok["gap_change_ci95"][0] <= 0
    d, rows, scores, art = _setup(noise_new=0.8)
    bad = drift.run(d, art, scores, rows=rows, log=lambda *_: None)
    assert bad["status"] == "DEGRADED" and bad["gap_change_ci95"][0] > 0
    # new matches never overlap the matches the model has seen
    assert bad["period_new"][0] > bad["last_match_seen"]


def test_drift_says_insufficient_data_instead_of_guessing():
    d, rows, scores, art = _setup(noise_new=0.8)
    few = d[d["date"] <= pd.Timestamp(drift.last_seen(scores)) + pd.Timedelta(days=10)]
    r = drift.run(few, art, scores, rows=rows, log=lambda *_: None)
    assert r["status"] == "INSUFFICIENT DATA" and r["n_new"] < drift.MIN_NEW
    assert drift.run(d, art, None)["status"] == "NOT POSSIBLE"


def test_input_changes_are_corrected_for_many_tests():
    a, _ = _matches(1500, seed=1)
    b, _ = _matches(1500, seed=2)
    assert not any(x["changed_after_holm"] for x in drift.input_changes(a, b))
    b["hg"] += 1
    assert {x["input"] for x in drift.input_changes(a, b) if x["changed_after_holm"]} >= {"goals per match"}


def _scores(n, ll, shift=0.0):
    rng = np.random.default_rng(0)
    t0 = datetime(2024, 8, 1)
    return {f"m{i}": {"ll": float(ll + rng.normal(0, .05) + shift), "date": (t0 + timedelta(days=i // 10)).date().isoformat()}
            for i in range(n)}


def test_automatic_training_never_activates_and_every_activation_is_audited(db):
    m = {"log_loss": 0.99, "n_eval": 2000}
    registry.register(db, "football", "v1", m, oos_scores=_scores(2000, .99))
    a = db.one("SELECT * FROM audit_log WHERE action='model.activate'")
    p = json.loads(a["payload_json"])
    assert p["version"] == "v1" and p["criteria"]["min_eval_matches"] == registry.MIN_EVAL_N
    r = registry.register(db, "football", "v2", m, oos_scores=_scores(2000, .99, -0.02), allow_activation=False,
                          trigger="scheduled")
    assert r["status"] == "candidate" and r["passes_criteria"] is True
    assert registry.active_version(db, "football")["version"] == "v1"
    assert json.loads(db.one("SELECT payload_json p FROM audit_log WHERE action='model.candidate'")["p"])["trigger"] == "scheduled"
    # also the very first model of a sport stays a candidate in an automatic run
    assert registry.register(db, "tennis", "t1", m, oos_scores=_scores(2000, .6), allow_activation=False)["status"] == "candidate"


def test_the_lab_trains_candidates_without_the_right_to_activate(db, monkeypatch):
    seen = {}

    def fake(db_, download=True, log=print, *, allow_activation=True, trigger="manual"):
        seen.update(download=download, allow=allow_activation)
        raise RuntimeError("stop here")
    monkeypatch.setattr("app.pipeline.training.train_football", fake)
    for trig in ("manual", "scheduled"):
        with pytest.raises(RuntimeError, match="stop here"):
            lab.run_candidate(db, trig)
        assert seen == {"download": False, "allow": False}


def _drift_result(status="DEGRADED", version="v1", rows=3200):
    return {"status": status, "model_version": version, "reason": "x", "n_new": 800, "gap_change_ci95": [.01, .02],
            "gap_new": .03, "gap_reference": .01, "gap_change": .02, "data": {"local_rows": rows, "matches": rows,
                                                                            "period": ["2024-08-01", "2025-09-01"]},
            "headline": "Degraded: test"}


def test_a_degraded_model_is_blocked_until_a_better_result_or_a_new_version(db):
    registry.register(db, "football", "v1", {"log_loss": .99, "n_eval": 2000}, oos_scores=_scores(2000, .99))
    assert lab.degraded(db) is None
    store_study(db, "drift", "football", _drift_result())
    assert lab.degraded(db)["headline"] == "Degraded: test"
    store_study(db, "drift", "football", _drift_result("OK"))
    assert lab.degraded(db) is None
    store_study(db, "drift", "football", _drift_result(version="other"))       # belongs to another model
    assert lab.degraded(db) is None


def test_stored_results_cannot_be_changed(db):
    sid = store_study(db, "drift", "football", _drift_result("OK"))
    with pytest.raises(sqlite3.Error):
        db.execute("UPDATE research_studies SET result_json='{}' WHERE id=?", (sid,))
    with pytest.raises(sqlite3.Error):
        db.execute("DELETE FROM research_studies WHERE id=?", (sid,))


def test_run_stores_meta_that_makes_the_experiment_repeatable(db, monkeypatch):
    d, rows, scores, art = _setup()
    registry.register(db, "football", "v1", {"log_loss": .99, "n_eval": 2000}, oos_scores=scores)
    monkeypatch.setattr("app.pipeline.context.load_datasets", lambda: {"football": d})
    monkeypatch.setattr("app.pipeline.context.active_artifacts", lambda _db: {"football": {"artifact": art}})
    monkeypatch.setattr("app.backtesting.football.generate_oos", lambda *a, **k: rows)
    r = lab.run(db, "drift", "scheduled", log=lambda *_: None)
    s = latest_study(db, "drift", "football")
    m = s["result"]["meta"]
    assert s["id"] == r["id"] and s["integrity_ok"] and m["trigger"] == "scheduled" and m["model_version"] == "v1"
    assert m["code"]["source_sha256"] and m["dataset"]["sha256"] and m["periods"]["test"] and m["parameters"]["bootstrap"]
    r2 = lab.run(db, "drift", "scheduled", log=lambda *_: None)                # same data, same answer
    a, b = (json.loads(x["result_json"]) for x in db.query("SELECT result_json FROM research_studies ORDER BY id"))
    a["meta"].pop("seconds"), b["meta"].pop("seconds")
    assert r2["id"] != r["id"] and a == b


def test_schedule_waits_for_new_matches_and_runs_one_experiment_at_a_time(db, monkeypatch):
    d, rows, scores, art = _setup()
    d.loc[d["date"] < "2024-12-01", "season"] = "2324"                          # three seasons for the market study
    monkeypatch.setattr("app.pipeline.context.load_datasets", lambda: {"football": d})
    s = dict(DEFAULT_SETTINGS)
    registry.register(db, "football", "v1", {"log_loss": .99, "n_eval": 2000}, {"leagues": ["E0"]}, oos_scores=scores)
    assert lab.due(db, s)[0] == "correlation"                                    # without it most combinations are refused
    store_study(db, "correlation", "football", {"version": correlation_study.VERSION - 1})
    assert lab.due(db, s)[0] == "correlation"                                    # a study of an older form does not count
    store_study(db, "correlation", "football", {"version": correlation_study.VERSION})
    assert lab.due(db, s)[0] == "drift"
    store_study(db, "drift", "football", _drift_result("OK", rows=len(d)))
    assert lab.due(db, s)[0] == "market_residual"
    store_study(db, "market_residual", "football", {"data": {"local_rows": len(d)}})
    exp, why = lab.due(db, s)
    assert exp is None and "market study: 0 of 100" in why
    later = datetime.now(timezone.utc) + timedelta(days=40)                     # time alone is not a reason to repeat
    assert lab.due(db, s, later)[0] == "candidate"
    assert lab.due(db, {**s, "automation.candidate_days": 0}, later)[0] is None
    assert lab.due(db, {**s, "automation.candidate_days": 0, "automation.research_days": 0}, later) == (None, "switched off")
    ok, why = automation.gate("research", db, {**s, "automation.paused": True})
    assert not ok and why == "automation paused"
    assert not automation.enabled("research", {**s, "automation.candidate_days": 0, "automation.research_days": 0})


def test_a_model_without_stored_test_gets_a_candidate_to_compare_with(db, monkeypatch):
    d, *_ = _setup()
    monkeypatch.setattr("app.pipeline.context.load_datasets", lambda: {"football": d})
    registry.register(db, "football", "legacy", {"log_loss": .99, "n_eval": 2000})
    store_study(db, "correlation", "football", {"version": correlation_study.VERSION})
    store_study(db, "market_residual", "football", {"data": {"local_rows": len(d)}})
    assert lab.due(db, dict(DEFAULT_SETTINGS))[0] == "candidate"


def test_degraded_model_fails_the_validation_gate_of_every_football_selection(db, monkeypatch):
    from app.agents import pipeline as ap
    from app.value_detection import engine
    c = SimpleNamespace(qualified=True, reasons=[], gates={}, rank_score=1.0, ev=0.1, ev_conservative=0.1)
    monkeypatch.setattr(ap, "evaluate_event", lambda *a, **k: [c])
    monkeypatch.setattr(ap, "rank_candidates", lambda cs: cs)
    monkeypatch.setattr(ap, "first_seen_map", lambda *a: {})
    monkeypatch.setattr(lab, "degraded", lambda _db: {"study_id": 7, "at": "x", "headline": "Degraded: test"})
    ev = {"id": 1, "label": "A - B", "priced": True}
    ctx = SimpleNamespace(db=db, settings={}, contract=SimpleNamespace(optional=("preds:football",)), check=lambda: None,
                          opt=lambda k, dflt=None: [{"event": ev, "offered": [], "pred": None, "evidence": None}]
                          if k == "preds:football" else dflt)
    fn = getattr(ap.value_detection, "fn", ap.value_detection)
    r = fn(ctx)
    assert r.output["candidates"][0].qualified is False
    assert c.gates["model_validation"]["status"] == "fail" and "study #7" in c.reasons[0]
    assert engine.GATE_TITLES["model_validation"]


def test_lab_api(db, monkeypatch):
    from fastapi.testclient import TestClient

    from app.api.main import app
    d, *_ = _setup()
    monkeypatch.setattr("app.pipeline.context.load_datasets", lambda: {"football": d})
    sid = store_study(db, "drift", "football", _drift_result())
    c = TestClient(app)
    r = c.get("/api/lab").json()
    assert {e["key"] for e in r["experiments"]} == set(lab.EXPERIMENTS)
    full = c.get(f"/api/lab/{sid}").json()
    assert full["integrity_ok"] and full["result"]["status"] == "DEGRADED"
    assert c.get("/api/lab/999").status_code == 404 and c.post("/api/lab/nothing/run").status_code == 404
