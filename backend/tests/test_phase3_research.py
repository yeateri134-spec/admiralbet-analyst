"""Quant audit phase 3: research studies and the rules built on them. All inputs here are SIMULATED (made-up
leagues, teams, prices and outcomes with a known generating process); a passing test shows that a method recovers
a planted effect and that a rule is enforced, not that any real-data finding holds. The real-data runs are
reported in documentation (TESTING_REPORT.md, MODELS_AND_VALIDATION.md)."""
from __future__ import annotations

import json
import math
import sqlite3

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient
from scipy.optimize import brentq
from scipy.stats import norm

from app.backtesting.metrics import betting_summary, block_bootstrap_ci, bootstrap_ci, paired_difference
from app.db import Database
from app.learning.reports import benjamini_hochberg, error_patterns
from app.learning.settlement import settle
from app.probability_engine.monte_carlo import latent_correlation, ticket_win_probability
from app.research import correlation_study, devig_study
from app.research.studies import correlation_studies, latest_study, store_study
from app.risk_management.risk import RiskManager
from app.ticket_builder.builder import build_tickets, evaluate_combo, pair_dependence
from app.value_detection.devig import devig_additive, fair_matrix, fair_probabilities_ex
from app.value_detection.engine import BetCandidate


@pytest.fixture
def db(tmp_path):
    return Database(tmp_path / "p3.sqlite3")


# ----------------------------------------------------------------------------- vectorised de-vig
def _books(rng, n, k):
    p = rng.dirichlet(np.ones(k) * 2, size=n)
    margin = rng.uniform(1.0, 1.25, n)
    return np.round(np.clip(1 / (p * margin[:, None]), 1.01, 300), 2)


@pytest.mark.parametrize("k", [2, 3])
def test_fair_matrix_equals_production_devig(k):
    """The study's vectorised de-vig must give the production numbers, including the fallbacks."""
    O = _books(np.random.default_rng(k), 1500, k)
    for m in ("power", "shin", "multiplicative"):
        P, used = fair_matrix(O, m)
        for i in range(len(O)):
            ref, how = fair_probabilities_ex(list(O[i]), m)
            assert used[i] == how
            assert np.allclose(P[i], ref, atol=1e-10)


def test_additive_failure_is_reported_not_clipped():
    with pytest.raises(ValueError):
        devig_additive([1.30, 3.90, 101.0])
    P, used = fair_matrix(np.array([[1.30, 3.90, 101.0], [2.0, 3.4, 3.9], [np.nan, 2.0, 2.0]]), "additive")
    assert used[0] == "failed" and np.isnan(P[0]).all()
    assert used[1] == "additive" and P[1].sum() == pytest.approx(1.0)
    assert used[2] == "invalid"


# ----------------------------------------------------------------------------- de-vig study on simulated books
SCORES = {(0, 1): (3, 0), (0, 0): (1, 0), (1, 1): (2, 2), (1, 0): (0, 0), (2, 1): (0, 3), (2, 0): (0, 1)}


def _simulated_matches(margin_kind: str, n: int = 30000, seed: int = 3) -> pd.DataFrame:
    """SIMULATED: true 1X2 / over-2.5 probabilities, outcomes drawn from them, and a bookmaker that adds its
    margin either multiplicatively (q = p * 1.08) or as a power (q = p ** c, sum q = 1.08)."""
    rng = np.random.default_rng(seed)
    p = rng.dirichlet([4, 2.5, 3], size=n)
    po = rng.uniform(0.35, 0.65, n)

    def book(P):
        if margin_kind == "multiplicative":
            return 1 / (P * 1.08)
        c = np.array([brentq(lambda c: (row ** c).sum() - 1.08, 0.3, 1.0) for row in P])
        return 1 / (P ** c[:, None])
    O1 = book(p)
    Oo = book(np.column_stack([po, 1 - po]))
    y = np.array([rng.choice(3, p=row) for row in p])
    over = (rng.random(n) < po).astype(int)
    hg, ag = zip(*(SCORES[(a, b)] for a, b in zip(y, over)))
    dates = pd.Timestamp("2022-01-01") + pd.to_timedelta(np.arange(n) // 120, unit="D")
    return pd.DataFrame({"league": "SIM", "date": dates, "hg": hg, "ag": ag,
                         "bk_1": O1[:, 0], "bk_x": O1[:, 1], "bk_2": O1[:, 2], "bk_o25": Oo[:, 0], "bk_u25": Oo[:, 1]})


def test_devig_study_finds_the_generating_method_and_decides_by_the_rule():
    res = devig_study.run(_simulated_matches("multiplicative"), log=lambda *_: None)
    x = res["books"]["bet365_prematch"]["1X2"]
    assert x["status"] == "ok" and x["best_log_loss"] == "multiplicative"
    d = x["methods"]["multiplicative"]["vs_power_log_loss"]
    assert d["ci95"][1] < 0                                  # significantly better than power on this book
    assert res["decision"]["change"] is True and res["decision"]["default"] == "multiplicative"
    assert res["gate_effect"]["status"].startswith("not run")  # no research cache passed

    res = devig_study.run(_simulated_matches("power"), log=lambda *_: None)
    assert res["books"]["bet365_prematch"]["1X2"]["best_log_loss"] in ("power", "additive")
    assert res["decision"] == {**res["decision"], "change": False, "default": "power"}


def test_devig_decision_keeps_default_when_not_significant():
    def book(diff_ci):
        return {"status": "ok", "methods": {
            "power": {"log_loss": 1.0}, "multiplicative": {"log_loss": 1.01, "vs_power_log_loss": {"mean": 0.01, "ci95": [0.0, 0.02]}},
            "shin": {"log_loss": 0.9999, "vs_power_log_loss": {"mean": -0.0001, "ci95": diff_ci}}}}
    res = {"books": {"bet365_prematch": {"1X2": book([-0.0003, 0.0001]), "OU2.5": book([-0.001, 0.001])}}}
    dec = devig_study.decide(res)
    assert dec["change"] is False and dec["default"] == "power" and "includes 0" in dec["reason"]
    res = {"books": {"bet365_prematch": {"1X2": book([-0.0003, -0.0001]), "OU2.5": book([0.0001, 0.001])}}}
    dec = devig_study.decide(res)                            # better on 1X2 but significantly worse on O/U
    assert dec["change"] is False and "O/U" in dec["reason"]
    assert devig_study.decide({"books": {}})["change"] is False


# ----------------------------------------------------------------------------- correlation study
def _correlated_matches(shock_sd: float, n_days: int = 400, leagues: int = 4, per_league: int = 6, seed: int = 5):
    """SIMULATED: on every (day, league) a shock u ~ N(0, shock_sd) shifts every home team's true win chance;
    the market prices the un-shocked probability. shock_sd = 0 -> outcomes of different matches independent."""
    rng = np.random.default_rng(seed)
    rows = []
    for d in range(n_days):
        day = pd.Timestamp("2022-01-01") + pd.Timedelta(days=d)
        for lg in range(leagues):
            u = rng.normal(0, shock_sd) if shock_sd > 0 else 0.0
            teams = rng.permutation(40)
            for m in range(per_league):
                ph = rng.uniform(0.3, 0.6)
                pd_ = 0.27
                pa = 1 - ph - pd_
                true_h = norm.cdf(norm.ppf(ph) + u)
                scale = (1 - true_h) / (pd_ + pa)
                y = rng.choice(3, p=[true_h, pd_ * scale, pa * scale])
                po = rng.uniform(0.4, 0.6)
                over = int(rng.random() < po)
                hg, ag = SCORES[(y, over)]
                rows.append({"league": f"L{lg}", "date": day, "hg": hg, "ag": ag, "home": f"L{lg}T{teams[2 * m]}", "away": f"L{lg}T{teams[2 * m + 1]}",
                             "pinc_1": 1 / (ph * 1.03), "pinc_x": 1 / (pd_ * 1.03), "pinc_2": 1 / (pa * 1.03),
                             "pinc_o25": 1 / (po * 1.03), "pinc_u25": 1 / ((1 - po) * 1.03)})
    return pd.DataFrame(rows)


def test_correlation_study_detects_a_planted_same_league_shock():
    res = correlation_study.run(_correlated_matches(0.35), log=lambda *_: None)
    hh = res["relations"]["same_league_same_day"]["H|H"]
    assert hh["phi"] > 0.02 and hh["ci95"][0] > 0          # planted positive dependence found
    cross = res["relations"]["cross_league_same_day"]["H|H"]
    assert cross["ci95"][0] <= 0 <= cross["ci95"][1]        # different leagues share no shock
    near = res["relations"]["same_league_near_days"]["H|H"]
    assert abs(near["phi"]) < hh["phi"] / 4                 # the shock lasts one day, so other days do not show it
    same = res["relations"]["same_league_same_day"]
    assert same["H|U25"]["derived_from"] == "U25 = -O25" and same["H|U25"]["phi"] == -same["H|O25"]["phi"]
    assert same["X2|H"]["phi"] == -hh["phi"] and same["X2|X2"]["phi"] == hh["phi"]


def test_correlation_study_on_independent_outcomes_finds_nothing_large():
    res = correlation_study.run(_correlated_matches(0.0), log=lambda *_: None)
    for rel in correlation_study.RELATIONS:
        for k, v in res["relations"][rel].items():
            assert abs(v["phi"]) < 0.03, (rel, k, v)
    assert all(abs(z - 1) < 0.05 for z in res["data"]["mean_z_squared"])


def test_selection_types():
    st = correlation_study.selection_type
    assert st("1X2", "1", None) == "H" and st("1X2", "X", None) == "D" and st("OU", "U", 2.5) == "U25"
    assert st("DC", "1X", None) == "1X" and st("DC", "12", None) == "12"
    assert st("OU", "O", 3.5) is None and st("BTTS", "Y", None) is None and st("ML", "1", None) is None


# ----------------------------------------------------------------------------- copula
def test_latent_correlation_reproduces_the_pair_correlation():
    for phi in (-0.01, 0.0, 0.05, 0.2):
        for pa, pb in ((0.55, 0.48), (0.3, 0.7)):
            r = latent_correlation(phi, pa, pb)
            C = np.array([[1, r], [r, 1]])
            joint = ticket_win_probability([pa, pb], C)["p_all"] if r else pa * pb
            assert joint == pytest.approx(pa * pb + phi * math.sqrt(pa * (1 - pa) * pb * (1 - pb)), abs=2e-6)


def test_exact_copula_agrees_with_monte_carlo():
    C = np.array([[1, -0.05, 0.02], [-0.05, 1, 0.01], [0.02, 0.01, 1]])
    a = ticket_win_probability([0.5, 0.6, 0.55], C)
    b = ticket_win_probability([0.5, 0.6, 0.55], C, method="mc", n=400_000)
    assert a["method"] == "gaussian-copula-genz" and abs(a["p_all"] - b["p_all"]) < 4 * b["se"]


# ----------------------------------------------------------------------------- ticket builder dependence rules
def cand(eid, home, away, league="E0", start="2026-12-21T15:00:00+00:00", sel="1", market="1X2", line=None,
         p=0.62, odds=1.9):
    return BetCandidate(event_id=eid, event_label=f"{home} - {away}", sport="football", league=league,
                        start_time=start, market=market, selection=sel, line=line, selection_label=sel, odds=odds,
                        implied_prob=1 / odds, fair_market_prob=p - 0.04, market_margin=0.05, model_prob=p + 0.02,
                        model_weight=0.4, adjusted_prob=p, ev_raw=0.1, ev=p * odds - 1, edge=0.04, confidence=85,
                        data_quality=90, probability_score=60, value_score=50, risk_score=20, rank_score=1.0 + eid / 100,
                        odds_movement_pct=None, model_version="sim", qualified=True, conservative_prob=p - 0.01,
                        home=home, away=away)


def study(lo, hi, phi=None, sufficient=True):
    e = {"phi": (lo + hi) / 2 if phi is None else phi, "ci95": [lo, hi], "n_pairs": 50000, "sufficient": sufficient}
    tab = {f"{a}|{b}": e for a in correlation_study.ALL_TYPES for b in correlation_study.ALL_TYPES}
    return {"football": {"relations": {r: tab for r in correlation_study.RELATIONS}}}


def test_legs_sharing_a_team_are_never_combined():
    a = cand(1, "Arsenal", "Chelsea", start="2026-12-21T15:00:00+00:00")
    b = cand(2, "Chelsea F.C.", "Spurs", league="E1", start="2026-12-26T15:00:00+00:00")
    assert pair_dependence(a, b, None)["relation"] == "shared_team"
    r = build_tickets([a, b], {})
    assert all(len(t.legs) == 1 for ts in r["tickets"].values() for t in ts)
    assert r["rejected_pairs"] and "same team" in r["rejected_pairs"][0]["reason"]


def test_same_league_same_day_needs_evidence():
    a, b = cand(1, "A", "B"), cand(2, "C", "D", start="2026-12-21T17:30:00+00:00")
    d = pair_dependence(a, b, None)
    assert d["ok"] is False and d["relation"] == "same_league_same_day"
    assert all(len(t.legs) == 1 for ts in build_tickets([a, b], {})["tickets"].values() for t in ts)
    # unmeasured market pair (O/U 3.5) is rejected even with a study
    c = cand(3, "E", "F", sel="O", market="OU", line=3.5)
    assert pair_dependence(a, c, study(-0.01, 0.01))["ok"] is False
    # an insufficient measurement is not evidence
    assert pair_dependence(a, b, study(-0.01, 0.01, sufficient=False))["ok"] is False
    # a measured pair is allowed and its interval's lower bound lowers the joint probability
    d = pair_dependence(a, b, study(-0.01, 0.01))
    assert d["ok"] and d["phi"] == -0.01 and d["rho"] < 0
    r = build_tickets([a, b], {}, correlation=study(-0.01, 0.01))
    doubles = [t for ts in r["tickets"].values() for t in ts if len(t.legs) == 2]
    assert doubles
    t = doubles[0]
    assert t.prob_method == "gaussian-copula-genz" and t.est_prob < 0.62 * 0.62
    assert any("measured outcome correlation" in x for x in t.assumptions)


def test_positive_correlation_never_raises_the_ticket_probability():
    a, b = cand(1, "A", "B"), cand(2, "C", "D")
    d = pair_dependence(a, b, study(0.02, 0.05))
    assert d["ok"] and d["phi"] == 0.0 and d["rho"] == 0.0
    r = build_tickets([a, b], {}, correlation=study(0.02, 0.05))
    for t in (t for ts in r["tickets"].values() for t in ts if len(t.legs) == 2):
        assert t.est_prob == pytest.approx(0.62 * 0.62, rel=1e-6)


def test_cross_league_and_different_days_need_a_measurement_too():
    a = cand(1, "A", "B")
    b = cand(2, "C", "D", league="SP1")
    c = cand(3, "E", "F", league="I1", start="2026-12-23T19:00:00+00:00")
    for x, rel in ((b, "cross_league_same_day"), (c, "cross_league_near_days")):
        d = pair_dependence(a, x, None)
        assert d["ok"] is False and d["basis"] == "unmeasured" and d["relation"] == rel and "Independence is not assumed" in d["note"]
        assert pair_dependence(a, x, study(-0.01, 0.01))["basis"] == "measured"
    e = evaluate_combo([a, b])
    assert e["p"] == pytest.approx(0.62 * 0.62) and e["method"] == "independent-product"


# ----------------------------------------------------------------------------- M4 multiple testing
def _insert_pred(db, i, league, odds, p, won, conf=70.0):
    eid = db.upsert_event("football", league, "2026-01-01T15:00:00+00:00", f"H{i}", f"A{i}", "sim", str(i))
    db.insert("predictions", dict(event_id=eid, created_at="2026-01-01", sport="football", league=league,
                                  event_label=f"H{i} - A{i}", start_time="2026-01-01T15:00:00+00:00", market="1X2",
                                  selection="1", line=None, odds=odds, implied_prob=1 / odds, fair_market_prob=p,
                                  model_prob=p, adjusted_prob=p, ev=0.0, confidence=conf, data_quality=80,
                                  risk_score=30, value_score=0, qualified=1, model_version="sim",
                                  result="won" if won else "lost", won=int(won)))


def test_error_patterns_on_noise_report_nothing(db):
    """SIMULATED: outcomes drawn from the model's own probabilities in 30 leagues -> no real pattern exists."""
    rng = np.random.default_rng(1)
    i = 0
    for lg in range(30):
        for _ in range(60):
            p = rng.uniform(0.3, 0.7)
            _insert_pred(db, i, f"L{lg}", 1 / p * 0.95, p, rng.random() < p, conf=rng.uniform(50, 90))
            i += 1
    out = error_patterns(db, with_tests=True)
    assert out["n_tested"] >= 30 and out["findings"] == []


def test_error_patterns_find_a_real_deviation(db):
    rng = np.random.default_rng(2)
    i = 0
    for lg in range(10):
        for _ in range(80):
            p = 0.6
            true = 0.35 if lg == 0 else 0.6        # league L0: model badly overestimates
            _insert_pred(db, i, f"L{lg}", 1.6, p, rng.random() < true)
            i += 1
    found = error_patterns(db)
    assert any(f["bucket"] == "L0" and f["q_value"] <= 0.05 and "OVERestimates" in f["finding"] for f in found)


def test_bh_q_values():
    q = benjamini_hochberg([0.01, 0.04, 0.03, 0.5])
    # sorted p: 0.01, 0.03, 0.04, 0.5 -> p*m/rank: 0.04, 0.06, 0.0533, 0.5 -> running minimum from the top
    assert q == pytest.approx([0.04, 0.0533333, 0.0533333, 0.5], rel=1e-4)


# ----------------------------------------------------------------------------- L3 push legs
def test_system_ticket_with_push_leg_pays_reduced_odds(db):
    legs = []
    for i, (res, odds) in enumerate((("won", 1.8), ("push", 1.9), ("won", 2.0))):
        eid = db.upsert_event("football", "E0", "2026-01-01T15:00:00+00:00", f"H{i}", f"A{i}", "sim", f"t{i}")
        db.insert("predictions", dict(event_id=eid, created_at="x", sport="football", league="E0", event_label="x",
                                      start_time="2026-01-01T15:00:00+00:00", market="OU", selection="O", line=2.0,
                                      odds=odds, implied_prob=1 / odds, fair_market_prob=0.5, model_prob=0.5,
                                      adjusted_prob=0.5, ev=0, confidence=70, data_quality=80, risk_score=30,
                                      value_score=0, qualified=1, model_version="sim", result=res,
                                      won=None if res == "push" else 1))
        legs.append({"event_id": eid, "market": "OU", "selection": "O", "line": 2.0, "odds": odds})
    tid = db.insert("tickets", dict(created_at="x", category="balanced", legs_json=json.dumps(legs),
                                    total_odds=1.8 * 1.9 * 2.0, est_prob=0.1, est_ev=0.1))
    settle(db, None, None, log=lambda *_: None)
    t = db.one("SELECT * FROM tickets WHERE id=?", (tid,))
    assert t["result"] == "won" and t["payout_odds"] == pytest.approx(1.8 * 2.0)


def test_user_bet_payout_odds(db):
    rm = RiskManager(db)
    db.set_settings({"risk.max_budget": 1000})
    b = rm.record_user_bet(None, 10, 3.6)
    with pytest.raises(ValueError):
        rm.settle_user_bet(b, "won", payout_odds=4.0)        # more than recorded
    with pytest.raises(ValueError):
        rm.settle_user_bet(b, "lost", payout_odds=1.8)       # payout odds only for a won bet
    rm.settle_user_bet(b, "won", payout_odds=1.8)
    r = db.one("SELECT * FROM user_bets WHERE id=?", (b,))
    assert r["pnl"] == pytest.approx(8.0) and r["payout_odds"] == 1.8
    rm.correct_user_bet(b, "won", "bookmaker paid full odds after review", payout_odds=3.6)
    r = db.one("SELECT * FROM user_bets WHERE id=?", (b,))
    assert r["pnl"] == pytest.approx(26.0)
    log = db.query("SELECT * FROM audit_log WHERE action='user_bet.correct'")
    assert log and json.loads(log[-1]["payload_json"])["from"]["payout_odds"] == 1.8


# ----------------------------------------------------------------------------- L4 + metrics
def test_weekly_block_ci_is_wider_for_clustered_bets():
    """SIMULATED: every bet of a week wins or loses together (extreme dependence)."""
    rng = np.random.default_rng(4)
    bets = []
    for w in range(60):
        won = rng.random() < 0.5
        for d in range(10):
            bets.append({"stake": 1.0, "odds": 2.0, "won": won,
                         "date": str((pd.Timestamp("2025-01-06") + pd.Timedelta(weeks=w, days=d % 5)).date())})
    s = betting_summary(bets)
    assert s["yield_ci_method"] == "weekly block bootstrap"
    pnl = np.array([1.0 if b["won"] else -1.0 for b in bets])
    iid = bootstrap_ci(pnl)
    assert (s["yield_ci95"][1] - s["yield_ci95"][0]) > 2 * (iid[1] - iid[0])
    nodate = betting_summary([{k: v for k, v in b.items() if k != "date"} for b in bets])
    assert nodate["yield_ci_method"].startswith("iid")


def test_profit_factor_avg_edge_and_p_value():
    bets = [{"stake": 1, "odds": 2.0, "won": True, "p": 0.55}, {"stake": 1, "odds": 2.0, "won": False, "p": 0.55},
            {"stake": 1, "odds": 3.0, "won": True, "p": 0.40}, {"stake": 1, "odds": 3.0, "won": False, "p": 0.40}]
    s = betting_summary(bets)
    assert s["profit_factor"] == pytest.approx((1 + 2) / 2)
    assert s["avg_edge"] == pytest.approx(((0.55 * 2 - 1) + (0.4 * 3 - 1)) / 2)
    rng = np.random.default_rng(9)
    good = [{"stake": 1, "odds": 2.0, "won": rng.random() < 0.6, "date": f"2025-{1 + i // 120:02d}-{1 + i % 28:02d}"}
            for i in range(1200)]
    fair = [{"stake": 1, "odds": 2.0, "won": rng.random() < 0.5, "date": f"2025-{1 + i // 120:02d}-{1 + i % 28:02d}"}
            for i in range(1200)]
    assert betting_summary(good)["yield_p_value"] < 0.01
    assert betting_summary(fair)["yield_p_value"] > 0.05


def test_paired_difference_and_block_ci():
    rng = np.random.default_rng(0)
    d = rng.normal(-0.01, 0.05, 4000)
    blocks = np.arange(4000) // 20
    r = paired_difference(d, blocks)
    assert r["ci95"][1] < 0 and r["p_two_sided"] < 0.01 and r["n_blocks"] == 200
    lo, hi = block_bootstrap_ci(d, blocks)
    assert lo == pytest.approx(r["ci95"][0], abs=0.002)


# ----------------------------------------------------------------------------- storage (migration v7)
def test_studies_are_append_only_and_checked(db):
    sid = store_study(db, "correlation", "football", study(-0.01, 0.01)["football"] | {"data": {"matches": 1}})
    got = latest_study(db, "correlation", "football")
    assert got["id"] == sid and got["integrity_ok"] and "football" in correlation_studies(db)
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE research_studies SET result_json='{}' WHERE id=?", (sid,))
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("DELETE FROM research_studies WHERE id=?", (sid,))
    # a tampered row (trigger removed first) fails the hash check and is not used by the ticket builder
    db.execute("DROP TRIGGER research_studies_immutable")
    db.execute("UPDATE research_studies SET result_json=? WHERE id=?", (json.dumps({"relations": {}}), sid))
    assert latest_study(db, "correlation", "football")["integrity_ok"] is False
    assert correlation_studies(db) == {}
    with pytest.raises(ValueError):
        store_study(db, "other", "football", {})


def test_api_research_and_payout(tmp_path, monkeypatch):
    import app.db as dbmod
    d = Database(tmp_path / "api.sqlite3")
    monkeypatch.setattr(dbmod, "_db", d)
    from app.api.main import app
    client = TestClient(app)
    assert client.get("/api/research/studies").json() == {}
    store_study(d, "correlation", "football", {**study(-0.01, 0.01)["football"], "data": {"matches": 5}, "summary": {}})
    out = client.get("/api/research/studies").json()
    assert out["correlation"]["integrity_ok"] and "H|H" in out["correlation"]["pairs"]["same_league_same_day"]
    bid = RiskManager(d).record_user_bet(None, 10, 3.0)
    assert client.post(f"/api/bets/{bid}/settle", json={"status": "won", "payout_odds": 5}).status_code == 400
    assert client.post(f"/api/bets/{bid}/settle", json={"status": "won", "payout_odds": 1.5}).status_code == 200
    real = client.get("/api/performance/center").json()["real"]["stats"]
    assert real["profit"] == pytest.approx(5.0)
