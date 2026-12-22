"""Dashboard summary: sources, problems, model quality and the four separate records."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from app.api import dashboard
from app.api.routes_ui import _real_bets
from app.db import Database, set_db, utcnow
from app.learning.reports import performance
from app.providers.base import log_request


@pytest.fixture
def db(tmp_path):
    d = Database(tmp_path / "dash.sqlite3")
    set_db(d)
    return d


def job(db, jid, kind, status, error=None, result=None, minutes_ago=10):
    at = (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).isoformat()
    db.insert("jobs", dict(id=jid, kind=kind, status=status, error=error, result_json=json.dumps(result or {}),
                           created_at=at, started_at=at, finished_at=at))


def test_a_problem_disappears_only_after_a_later_success(db):
    job(db, "a", "fixtures", "failed", "file not available", minutes_ago=30)
    job(db, "b", "admiralbet_feed", "done", result={"error": "quota used up"}, minutes_ago=20)
    job(db, "c", "analysis", "done", minutes_ago=15)
    s = dashboard.automation_summary(db)
    assert {p["kind"]: p["error"] for p in s["problems"]} == {"fixtures": "file not available",
                                                              "admiralbet_feed": "quota used up"}
    job(db, "d", "fixtures", "done", minutes_ago=5)
    job(db, "e", "admiralbet_feed", "skipped", minutes_ago=4)          # a skipped check proves nothing
    s = dashboard.automation_summary(db)
    assert [p["kind"] for p in s["problems"]] == ["admiralbet_feed"]
    assert s["last_success"]["kind"] == "fixtures"


def test_provider_error_state_follows_the_newest_answer(db):
    def state():
        return {p["key"]: p["state"] for p in dashboard.provider_summary(db)}["football_data_uk"]
    log_request(db, "football_data_uk", "/fixtures.csv", status=200, ok=True)
    assert state() == "on"
    log_request(db, "football_data_uk", "/fixtures.csv", status=None, ok=False, error_code="unreachable")
    assert state() == "error"
    log_request(db, "football_data_uk", "/fixtures.csv", status=200, ok=True)
    assert state() == "on"


def test_model_quality_shows_the_market_next_to_the_model_and_prefers_the_nested_number(db):
    db.insert("model_versions", dict(sport="football", version="v1", created_at=utcnow(), status="active",
                                     metrics_json="{}", params_json="{}"))
    assert dashboard.model_quality(db)[0]["rows"] == []
    rep = {"chosen_1x2_model": "lr", "n_eval_matches": 900,
           "model_comparison_1x2": {"lr": {"log_loss": 0.95, "brier": 0.56, "n": 900},
                                    "nested_selection": {"log_loss": 0.99, "brier": 0.59, "n": 900}},
           "market_baselines_1x2": {"bet365_prematch": {"log_loss": 0.97, "brier": 0.58, "n": 900}}}
    db.insert("backtest_runs", dict(created_at=utcnow(), sport="football", model_version="v1", config_json="{}",
                                    metrics_json="{}", report_json=json.dumps(rep)))
    q = dashboard.model_quality(db)[0]
    assert q["nested"] and q["rows"][0]["log_loss"] == 0.99 and q["rows"][0]["market_log_loss"] == 0.97


def test_records_are_separate_and_never_summed(db):
    t = dashboard.tracks(db, performance(db), _real_bets(db))
    assert [x["track"] for x in t] == ["TRACKED", "PAPER", "PAPER", "PAPER", "REAL"] and len({x["name"] for x in t}) == 5
    assert all(x["settled"] == 0 and x["win_rate"] is None and x["yield"] is None for x in t)
