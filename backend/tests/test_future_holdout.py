"""Locked test on future matches (research/holdout). All matches here are invented; no test says anything about real results.
What is tested: the lock, the ban on old matches and on early looks, one result per checkpoint, every success criterion, and that
nothing else in the app can give MARKET-VALIDATED."""
from __future__ import annotations

import copy
import json
import os
import sqlite3
from datetime import date

import numpy as np
import pandas as pd
import pytest

from app.config import CONFIG, DEFAULT_SETTINGS
from app.db import Database
from app.learning import paper, registry
from app.research import residual_data as rd
from app.research.holdout import evaluate as ev
from app.research.holdout import job, models, protocol, trees
from app.research.quant import ratings, study
from app.value_detection.engine import model_weight

ROOT = models.LOCKED.parents[4]


@pytest.fixture
def db(tmp_path):
    return Database(tmp_path / "t.sqlite3")


@pytest.fixture(scope="module")
def locked():
    return protocol.load(), models.load(protocol.CURRENT)


def league(lg: str, days: int, start: str, seed: int, season=lambda d: "2324" if d < pd.Timestamp("2024-07-01") else "2425" if
           d < pd.Timestamp("2025-07-01") else "2526" if d < pd.Timestamp("2026-07-01") else "2627") -> list[dict]:
    """SIMULATED matches with consistent prices: 12 invented teams, one round every seven days."""
    r, t, rows = np.random.default_rng(seed), [f"Sim {lg} {i}" for i in range(12)], []
    q = dict(zip(t, r.normal(0, 0.25, 12)))
    for k in range(days):
        d, o = pd.Timestamp(start) + pd.Timedelta(days=7 * k), r.permutation(12)
        for h, a in zip(o[:6], o[6:]):
            h, a = t[h], t[a]
            lh, la = np.exp(0.35 + q[h] - q[a]), np.exp(0.1 + q[a] - q[h])
            hg, ag, hst, ast = r.poisson([lh, la, 3.2 * lh, 3.2 * la])
            M = study.sd.score_matrices(lh, la, "poisson")
            p, o25 = study.sd.p_1x2(M)[0], float(study.sd.p_over(M, 2.5)[0])
            x = {"league": lg, "season": season(d), "date": str(d.date()), "home": h, "away": a, "hg": hg, "ag": ag, "hst": hst + hg, "ast": ast + ag,
                 "hs": 2 * hst + hg + 3, "as": 2 * ast + ag + 3, "hc": r.poisson(5), "ac": r.poisson(4)}
            for b, noise, m in (("avg", 0, 1.05), ("max", 0, 1.0), ("b365", .02, 1.05), ("bwin", .02, 1.06), ("betvictor", .02, 1.05), ("exchange", .02, 1.02)):
                z = p * np.exp(r.normal(0, noise, 3)) if noise else p
                x.update({f"o_{b}_{s}": float(np.clip(1 / (v * m), 1.02, 60)) for s, v in zip("1x2", z / z.sum())})
                x.update({f"c_{b}_{s}": x[f"o_{b}_{s}"] for s in "1x2"})
            x.update(o_avg_o=1 / (o25 * 1.05), o_avg_u=1 / ((1 - o25) * 1.05))
            rows.append(x)
    return rows


@pytest.fixture(scope="module")
def small(locked):
    """A shortened protocol (2 invented leagues) and three and a half simulated years. The real protocol is never edited."""
    p = copy.deepcopy(locked[0])
    p["leagues"] = ["E0", "SP1"]
    for c in p["checkpoints"]:
        c.update(min_matches=200, min_leagues=2)
    p["statistics"]["n_boot"] = 500
    return p, models.table(league("E0", 180, "2023-12-02", 1) + league("SP1", 180, "2023-12-02", 2))


@pytest.fixture(scope="module")
def first(small):
    return ev.compute(small[1], small[0], small[0]["checkpoints"][0])


# ------------------------------------------------------------------------------------------------ the lock
def test_the_locked_files_and_the_protocol_are_unchanged(locked):
    p, (P0, arrays, state, gold) = locked
    assert protocol.digest(p) == protocol.LOCKS[p["name"]] and set(p["files"]) == set(models.FILES)
    assert p["first_match_day"] > p["locked_on"] > p["trained_on"]["period"][1]
    assert max(state["last_match"].values()) == p["trained_on"]["period"][1]          # the ratings know nothing later
    assert protocol.LOCKS[p["name"]] in (ROOT / "FUTURE_HOLDOUT_PROTOCOL.md").read_text(encoding="utf-8")
    assert "locked/** -text" in (ROOT / ".gitattributes").read_text(encoding="utf-8")


def test_the_code_still_gives_the_predictions_of_the_lock():
    assert protocol.check_behaviour() < 1e-4


@pytest.mark.parametrize("change", ["success", "alpha", "date", "file"])
def test_a_changed_protocol_or_model_file_is_refused(change, tmp_path, monkeypatch):
    d = tmp_path / "holdout-1"
    d.mkdir()
    for f in (*models.FILES, "protocol.json"):
        (d / f).write_bytes((models.LOCKED / "holdout-1" / f).read_bytes())
    x = json.loads((d / "protocol.json").read_text(encoding="utf-8"))
    if change == "file":
        (d / "models.json").write_bytes((d / "models.json").read_bytes().replace(b"0", b"1", 1))
    else:
        if change == "success":
            x["protocol"]["success"]["ece_excess_at_most"] = 0.5
        elif change == "alpha":
            x["protocol"]["alpha"]["primary"] = 0.5
        else:
            x["protocol"]["first_match_day"] = "2026-08-01"
        x["sha256"] = protocol.digest(x["protocol"])                                  # even with a matching digest inside the file
        (d / "protocol.json").write_text(json.dumps(x), encoding="utf-8")
    monkeypatch.setattr(models, "LOCKED", tmp_path)
    protocol.load.cache_clear()
    try:
        with pytest.raises(protocol.HoldoutError, match="changed after the lock"):
            protocol.load()
    finally:
        protocol.load.cache_clear()


def test_locking_the_same_name_twice_is_refused():
    from app.research.holdout import lock
    with pytest.raises(SystemExit, match="is locked"):
        lock.write("unused", ROOT, "2030-01-01", "holdout-1")


def test_tree_arrays_equal_the_library_and_a_wrong_array_is_refused():
    from app.research import residual_lab as rl
    r = np.random.default_rng(0)
    X = r.normal(size=(1500, 6))
    y = (X[:, 0] + r.normal(size=1500) > 0).astype(int)
    z = np.zeros((1500, 2))
    m, _ = rl.boost_fit("xgb", X[:1000], z[:1000], y[:1000], X[1000:], z[1000:], y[1000:], X, z, y, 2, 40)
    native = rl.boost_predict("xgb", m, X, z)
    A = trees.export("xgb", m, X, native)
    assert np.abs(trees.predict(A, X, "xgb") - native).max() < 1e-6
    with pytest.raises(ValueError, match="differ from the library"):
        trees.export("xgb", m, X, native[::-1])


def test_ratings_continued_from_a_saved_state_equal_the_full_calculation():
    w = models.table(league("E0", 110, "2024-08-01", 3) + league("SP1", 110, "2024-08-01", 4))
    c, cut = rd.pseudo_xg_coef(w), pd.Timestamp("2025-06-01")                         # the later part starts before a new season
    whole = ratings.prepare(w, None, c)
    st = (rd.FeatureState(), ratings.RatingState())
    ratings.prepare(w[w["date"] <= cut].reset_index(drop=True), st, c)
    x = json.loads(json.dumps([s.to_dict() for s in st]))
    later = ratings.prepare(w[w["date"] > cut].reset_index(drop=True), (rd.FeatureState.from_dict(x[0]), ratings.RatingState.from_dict(x[1])), c)
    f = study.cols(study.TEAM)
    assert np.allclose(later[f].to_numpy(), whole.loc[whole["date"] > cut, f].to_numpy(), atol=1e-12)


# ------------------------------------------------------------------------------------------------ which matches count
def test_only_matches_after_the_lock_are_scored(small, first):
    p, w = small
    f = w.assign(y=0)
    r = ev.holdout_rows(f, p, "2027-06-30")
    assert r["date"].min() >= pd.Timestamp(p["first_match_day"]) and r["date"].max() <= pd.Timestamp("2027-06-30") and len(r) < len(w)
    assert first["matches"] == len(r)
    with pytest.raises(protocol.HoldoutError, match="after the training data"):
        ev.holdout_rows(f, {**p, "first_match_day": "2026-12-01"}, "2027-06-30")
    with pytest.raises(protocol.HoldoutError, match="appear twice"):
        ev.holdout_rows(pd.concat([f, f.tail(1)]), p, "2027-06-30")
    assert set(ev.holdout_rows(pd.concat([f, f.tail(1).assign(league="X9")]), p, "2027-06-30")["league"]) == {"E0", "SP1"}


def test_later_results_do_not_change_an_earlier_prediction(small, locked):
    p, w = small
    P0, arrays, state, _ = locked[1]
    day = pd.Timestamp("2027-02-06")
    a = models.features(w, state, P0)
    alt = w.copy()
    alt.loc[alt["date"] >= day, ["hg", "ag", "hst", "ast"]] = 9.0
    b = models.features(alt, state, P0)
    m = (a["date"] <= day) & (a["date"] >= pd.Timestamp("2027-01-20"))
    qa, qb = models.predict(a[m].reset_index(drop=True), w, P0, arrays), models.predict(b[m].reset_index(drop=True), alt, P0, arrays)
    for mk, v in qa.items():
        for n in v:
            assert np.allclose(v[n], qb[mk][n], atol=1e-9, equal_nan=True), (mk, n)


def test_every_model_is_compared_on_the_same_matches_with_all_measures(small, first):
    p = small[0]
    assert first["status"] == "EVALUATED"
    for m, names in models.MODELS.items():
        r = first["markets"][m]
        assert set(r["models"]) == {"market", *names} and r["n"] >= 200
        for n in names:
            x = r["models"][n]
            assert {"log_loss", "brier", "ece", "accuracy", "calibration", "by_league", "vs_market", "criteria", "status"} <= set(x)
            assert x["vs_market"]["n"] == r["n"] and abs(x["vs_market"]["delta"] - (x["log_loss"] - r["models"]["market"]["log_loss"])) < 1e-9
            assert set(x["by_league"]) == {"E0", "SP1"}
    assert {h["id"] for h in p["hypotheses"]} == {x["hypothesis"] for r in first["markets"].values() for x in r["models"].values() if "hypothesis" in x}
    # invented results follow the prices: no team model can beat the price here
    assert all(x["status"] == "NOT MARKET-VALIDATED" for r in first["markets"].values() for x in r["models"].values() if "status" in x)
    assert set(first["price_rules"]) == {"P1", "P2"} and first["price_rules"]["P1"]["status"] == "NOT VALIDATED"


def test_too_few_matches_or_missing_history_give_no_numbers(small):
    p, w = small
    few = copy.deepcopy(p)
    few["checkpoints"][0]["min_matches"] = 5000
    r = ev.compute(w, few, few["checkpoints"][0])
    assert r["status"] == "INCOMPLETE" and all(not x["models"] for x in r["markets"].values()) and "price_rules" not in r
    with pytest.raises(protocol.HoldoutError, match="earlier seasons are missing"):
        ev.compute(w[w["date"] > "2026-01-01"], p, p["checkpoints"][0])


# ------------------------------------------------------------------------------------------------ the judgement
GOOD = {"test": {"ci95": [-0.002, -0.0005], "delta": -0.001}, "own": {"brier": 0.59, "ece": 0.006}, "bench": {"brier": 0.60, "ece": 0.005},
        "parts": {"halves": [-0.001, -0.001], "without_league": {"E0": -0.001, "SP1": -0.0005}}, "holm_ok": True}


@pytest.mark.parametrize("missing,change", [
    (None, {}), ("holm", {"holm_ok": False}), ("ci95_high_below", {"test": {"ci95": [-0.002, 0.0001], "delta": -0.001}}),
    ("brier_delta_below", {"own": {"brier": 0.61, "ece": 0.006}}), ("ece_excess_at_most", {"own": {"brier": 0.59, "ece": 0.02}}),
    ("both_halves_better", {"parts": {**GOOD["parts"], "halves": [-0.003, 0.001]}}),
    ("without_any_league_better", {"parts": {**GOOD["parts"], "without_league": {"E0": 0.0002, "SP1": -0.002}}})])
def test_one_missing_criterion_is_enough_to_refuse(missing, change, locked):
    r = ev.judge(**{**GOOD, **change}, rule=locked[0]["success"])
    assert [k for k, v in r["criteria"].items() if not v] == ([missing] if missing else [])
    assert r["status"] == ("NOT MARKET-VALIDATED" if missing else "MARKET-VALIDATED")


def test_a_worthless_difference_is_rarely_called_better():
    r, wk = np.random.default_rng(5), np.repeat(np.arange(24), 40).astype(str)
    p = [ev.paired_test(r.normal(0, .03, 960) + np.repeat(r.normal(0, .003, 24), 40), np.zeros(960), wk, 400, 1)["p"] for _ in range(300)]
    assert np.mean(np.array(p) < 0.05) < 0.085
    assert ev.paired_test(r.normal(-.02, .03, 960), np.zeros(960), wk, 400, 1)["p"] < 0.01


# ------------------------------------------------------------------------------------------------ one look per checkpoint
def _use(monkeypatch, small, result=None):
    monkeypatch.setattr(ev.protocol, "load", lambda name=protocol.CURRENT: small[0])
    monkeypatch.setattr(ev.protocol, "check_behaviour", lambda name=protocol.CURRENT: 0.0)
    if result is not None:
        monkeypatch.setattr(ev, "compute", lambda wide, p, cp: {**copy.deepcopy(result), "checkpoint": cp["id"]})


def test_no_result_before_the_checkpoint_and_only_one_after_it(db, small, first, monkeypatch):
    _use(monkeypatch, small, first)
    st = ev.status(db, small[1], date(2027, 3, 1))
    assert st["matches_collected"] > 0 and st["evaluated"] == 0 and "log_loss" not in json.dumps(st)     # a count, never a result
    assert all(v["status"] == "NOT MARKET-VALIDATED" and v["why"] == "not evaluated yet" for v in st["verdicts"])
    with pytest.raises(protocol.HoldoutError, match="no checkpoint is due"):
        ev.evaluate(db, small[1], date(2027, 7, 9))
    assert not ev.runs(db)
    r = ev.evaluate(db, small[1], date(2027, 7, 10))
    assert r["status"] == "EVALUATED" and r["checkpoint"] == 1 and len(ev.runs(db)) == 1
    with pytest.raises(protocol.HoldoutError, match="evaluated from 2028-07-10"):
        ev.evaluate(db, small[1], date(2027, 8, 1))
    for sql in ("UPDATE holdout_runs SET status='EVALUATED'", "DELETE FROM holdout_runs"):
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            db.execute(sql)
    with pytest.raises(sqlite3.IntegrityError):                                       # a second result of the same checkpoint
        ev._store(db, small[0], 1, "EVALUATED", first)


def test_a_failed_evaluation_is_kept_once_and_can_be_repeated_when_the_data_are_complete(db, small, first, monkeypatch):
    _use(monkeypatch, small, {"status": "INCOMPLETE", "reason": "too few"})
    assert ev.evaluate(db, small[1], date(2027, 7, 10))["stored"] and not ev.evaluate(db, small[1], date(2027, 7, 17))["stored"]
    _use(monkeypatch, small, first)
    assert ev.evaluate(db, small[1], date(2027, 7, 24))["status"] == "EVALUATED"
    assert [r["status"] for r in ev.runs(db)] == ["INCOMPLETE", "EVALUATED"]
    monkeypatch.setattr(ev.protocol, "check_behaviour", lambda name=protocol.CURRENT: (_ for _ in ()).throw(protocol.HoldoutError("other code")))
    r = ev.evaluate(db, small[1], date(2028, 7, 10))
    assert r["status"] == "REFUSED" and r["reason"] == "other code" and len(ev.runs(db)) == 3


def _won(first, model="ensemble", market="1x2", delta=-0.001, status="MARKET-VALIDATED"):
    r = copy.deepcopy(first)
    x = r["markets"][market]["models"][model]
    x["status"], x["vs_market"]["delta"] = status, delta
    return r


# ------------------------------------------------------------------------------------------------ what the app may conclude
EVIDENCE = {"1X2": {"n": 5000, "optimal_blend_weight": 0.6, "w_ci95": [0.4, 0.8], "significant": True}}


def test_a_backtest_alone_never_validates_a_model(db):
    forged = {"1X2": {**EVIDENCE["1X2"], "holdout": {"passed": True}}}
    v = registry.market_validation(ev.attach(db, "football-20270101", forged))         # a proof inside the model file is ignored
    assert v["status"] == "NOT MARKET-VALIDATED" and v["significant_markets"] == ["1X2"] and "old matches only" in v["note"]
    w = model_weight(dict(DEFAULT_SETTINGS), ev.attach(db, "football-20270101", forged), "1X2", 100.0)
    assert w.status == "backtest_only" and w.w_lo == 0.0 and not w.validated
    d = registry.register(db, "football", "football-20270101", {"log_loss": 0.9, "n_eval": 9000}, evidence=forged)
    assert d["validation"] == "NOT MARKET-VALIDATED"


def test_better_than_the_previous_model_is_not_market_validated(db):
    day = lambda i: str(pd.Timestamp("2026-01-01") + pd.Timedelta(days=i // 5))
    old, new = ({f"m{i}": {"ll": x + 0.01 * np.sin(i), "date": day(i)} for i in range(1500)} for x in (1.0, 0.9))
    registry.register(db, "football", "v1", {"log_loss": 1.0, "n_eval": 1500}, oos_scores=old)
    d = registry.register(db, "football", "v2", {"log_loss": 0.9, "n_eval": 1500}, oos_scores=new)
    assert d["status"] == "active" and d["validation"] == "NOT MARKET-VALIDATED"


def test_an_old_market_validated_record_is_shown_as_not_validated(db):
    raw = json.dumps({"status": "MARKET-VALIDATED", "significant_markets": ["1X2"]})
    v = registry.shown_validation(db, "football-old", raw)
    assert v["status"] == "NOT MARKET-VALIDATED" and v["status_at_registration"] == "MARKET-VALIDATED"
    assert registry.shown_validation(db, "x", None)["status"] == registry.shown_validation(db, "x", "{broken")["status"] == "NOT MARKET-VALIDATED"


def test_a_passed_test_counts_only_for_that_version_and_market_and_can_be_lost(db, small, first, monkeypatch):
    _use(monkeypatch, small, _won(first))
    ev.evaluate(db, small[1], date(2027, 7, 10))
    assert set(ev.proofs(db, "holdout-1/ensemble")) == {"1X2"}
    assert ev.proofs(db, "holdout-1/elo") == ev.proofs(db, "football-20270101") == ev.proofs(db, None) == {}
    e = ev.attach(db, "holdout-1/ensemble", {**EVIDENCE, "OU:2.5": EVIDENCE["1X2"]})
    assert model_weight(dict(DEFAULT_SETTINGS), e, "1X2", 100.0).validated and not model_weight(dict(DEFAULT_SETTINGS), e, "OU", 100.0, 2.5).validated
    assert registry.market_validation(e)["validated_markets"] == ["1X2"]
    _use(monkeypatch, small, _won(first, delta=0.0004, status="NOT MARKET-VALIDATED"))
    ev.evaluate(db, small[1], date(2028, 7, 10))                                     # the next look: no longer better
    assert ev.proofs(db, "holdout-1/ensemble") == {} and "no longer better" in next(v for v in ev.verdicts(db) if v["model"] == "ensemble")["why"]


# ------------------------------------------------------------------------------------------------ the weekly job
class FakeSource:
    def __init__(self, folder):
        self.dir, self.asked = folder, []
        folder.mkdir(parents=True, exist_ok=True)

    def download(self, leagues, seasons, refresh_current=True, log=print, newer_than=None):
        for s in seasons:
            for lg in leagues:
                f = self.dir / f"{lg}_{s}.csv"
                if s == "2627" or not f.exists():
                    f.write_text("Date,HomeTeam,AwayTeam\n", encoding="utf-8")
                    log(f.name)
        self.asked += seasons


def test_the_job_collects_one_older_season_per_week_and_shows_only_counts(db, tmp_path, locked):
    src = FakeSource(tmp_path / "h")
    for week, old in enumerate(["2526", "2425", "2324", None]):
        r = job.run(db, lambda m: None, date(2027, 1, 4 + 7 * week), src)
        assert r["evaluated"] is None and src.asked[-1] == "2627" and (old is None or src.asked[-2] == old)
        assert r["downloaded"] == (44 if old else 22)
    p, cp = locked[0], locked[0]["checkpoints"][0]
    assert job.files_to_get(p, date(2027, 3, 1), None, src.dir) == 22
    os.utime(src.dir / "E0_2627.csv", (0, 0))
    plan = job.plan(p, date(2027, 7, 20), cp, src.dir)
    assert set(plan) == {"2324", "2425", "2526", "2627", "2728"} and plan["2627"] and plan["2526"] is None      # the scored season once more
    v = job.view(db, date(2027, 2, 1))
    assert v["sha256"] == protocol.LOCKS["holdout-1"] and v["runs"] == [] and v["next_checkpoint"]["id"] == 1


def test_the_job_waits_a_week_and_obeys_the_switch(db):
    from datetime import datetime, timezone

    from app.pipeline import automation
    now = datetime(2027, 2, 1, tzinfo=timezone.utc)
    assert job.due(db, now)[0] and not job.due(db, datetime(2026, 12, 23, tzinfo=timezone.utc))[0]
    db.insert("jobs", {"id": "h1", "kind": "holdout", "status": "done", "created_at": "2027-01-30T00:00:00+00:00",
                       "finished_at": "2027-01-30T00:00:00+00:00", "result_json": json.dumps({"matches_collected": 41})})
    assert not job.due(db, now)[0] and job.view(db)["matches_collected"] == 41
    s = db.get_settings()
    assert automation.enabled("holdout", s) and not automation.enabled("holdout", {**s, "automation.holdout": False})


# ------------------------------------------------------------------------------------------------ paper trading: fixed checkpoints
def _bets(n, win, seed=0, clv=0.03, odds=2.2):
    r = np.random.default_rng(seed)
    return [{"id": i + 1, "odds_taken": odds, "status": "won" if r.random() < win else "lost", "league": ["E0", "D1", "SP1"][i % 3],
             "start_time": str(pd.Timestamp("2027-01-01") + pd.Timedelta(days=i // 4)), "settled_at": str(pd.Timestamp("2027-01-02") + pd.Timedelta(days=i // 4)),
             "clv": clv + r.normal(0, 0.02), "fair_market_prob": 0.44} for i in range(n)]


def test_paper_results_are_judged_only_at_fixed_numbers_of_bets():
    b = _bets(1300, 0.60)
    a, c = paper.validation_status(b[:999]), paper.validation_status(b[:500])
    assert a["checkpoint"] == 500 and a["next_checkpoint"] == 1000 and a["checks"][1:] == c["checks"][1:]      # 499 later bets change nothing
    assert paper.validation_status(b)["checkpoint"] == 1000
    assert paper.validation_status(b[:499])["status"] == "NOT VALIDATED" and paper.validation_status(b[:499])["checkpoint"] is None


def test_paper_validation_needs_the_closing_value_beyond_chance_too():
    good = paper.validation_status(_bets(500, 0.62))
    assert good["status"] == "PASSED MINIMUM CRITERIA", good["failed"]
    noisy, z = _bets(500, 0.62), np.random.default_rng(3).normal(0, 0.3, 500)
    for x, e in zip(noisy, z - z.mean()):
        x["clv"] = 0.002 + e                                  # the mean is above zero, the uncertainty is much larger
    assert paper.validation_status(noisy)["failed"] == ["clv_ci_above_zero"]
    assert paper.VALIDATION_ALPHA < 0.0025


def test_the_feature_folder_of_the_test_is_separate():
    assert job.source().dir == CONFIG.raw_dir / "holdout" != CONFIG.raw_dir / "football"
