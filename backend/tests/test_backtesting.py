"""Backtest tests on SIMULATED leagues with known truth (never shown as real data)."""
import json
import numpy as np
import pandas as pd
import pytest

from app.backtesting.football import run_football_backtest
from app.backtesting.metrics import betting_summary, max_drawdown, optimal_blend_weight
from app.probability_engine.football.dixon_coles import markets_from_matrix, score_matrix


def simulate_with_odds(seed=0, seasons=("2122", "2223", "2324", "2425"), n_teams=18, margin=0.05, noise=0.0):
    rng = np.random.default_rng(seed)
    teams = [f"T{i}" for i in range(n_teams)]
    att = rng.normal(0, 0.3, n_teams); de = rng.normal(0, 0.25, n_teams)
    rows = []
    for si, s in enumerate(seasons):
        att = att * 0.8 + rng.normal(0, 0.12, n_teams)
        de = de * 0.8 + rng.normal(0, 0.1, n_teams)
        start = pd.Timestamp(f"20{s[:2]}-08-10")
        k = 0
        for rnd in range(2 * (n_teams - 1)):
            perm = rng.permutation(n_teams)
            for j in range(0, n_teams, 2):
                h, a = perm[j], perm[j + 1]
                lam = np.exp(0.12 + att[h] + de[a] + 0.25); mu = np.exp(0.12 + att[a] + de[h])
                p = markets_from_matrix(score_matrix(lam, mu, -0.05))
                true = np.array([p[("1X2", "1", None)], p[("1X2", "X", None)], p[("1X2", "2", None)]])
                mkt = true * np.exp(rng.normal(0, noise, 3)); mkt /= mkt.sum()
                o = 1 / (mkt * (1 + margin))
                po = p[("OU", "O", 2.5)]
                hg, ag = rng.poisson(lam), rng.poisson(mu)
                rows.append(dict(league="SIM", season=s, date=start + pd.Timedelta(days=7 * rnd + (j % 3)),
                                 home=teams[h], away=teams[a], hg=hg, ag=ag,
                                 hst=rng.poisson(lam * 3), ast=rng.poisson(mu * 3), hs=rng.poisson(lam * 9),
                                 **{"as": rng.poisson(mu * 9)},
                                 bk_1=o[0], bk_x=o[1], bk_2=o[2], pinc_1=1 / true[0] / 1.02, pinc_x=1 / true[1] / 1.02,
                                 pinc_2=1 / true[2] / 1.02, bk_o25=1 / (po * (1 + margin)),
                                 bk_u25=1 / ((1 - po) * (1 + margin)), pinc_o25=1 / po / 1.02,
                                 pinc_u25=1 / (1 - po) / 1.02))
    return pd.DataFrame(rows)


def test_metrics_basics():
    assert max_drawdown(np.array([1, -2, -3, 4]), 10)["max_drawdown_units"] == 5
    s = betting_summary([{"stake": 1, "odds": 2.0, "won": True, "clv": 0.02},
                         {"stake": 1, "odds": 2.0, "won": False, "clv": -0.01}])
    assert s["yield"] == 0 and s["n_bets"] == 2 and "INSUFFICIENT SAMPLE" in s["verdict"]
    rng = np.random.default_rng(0)
    truth = rng.uniform(0.2, 0.8, 20000); y = rng.random(20000) < truth
    market = np.clip(truth + rng.normal(0, 0.08, 20000), 0.05, 0.95)
    assert optimal_blend_weight(truth, market, y)["w"] > 0.7         # perfect model -> trust model
    assert optimal_blend_weight(market, truth, y)["w"] < 0.3         # noisy model vs perfect market


@pytest.fixture(scope="module")
def bt_efficient_market():
    df = simulate_with_odds(noise=0.0)
    return run_football_backtest(df, ["2223", "2324", "2425"], kinds=("lr",), log=lambda *a: None)


def test_backtest_runs_and_reports(bt_efficient_market):
    rep = bt_efficient_market.report
    assert rep["eval_seasons"] == ["2324", "2425"]
    assert set(rep["model_comparison_1x2"]) >= {"dc", "dc_cal", "elo_lr", "lr"}
    assert rep["calibration"]["1X2_home"]["n"] == rep["n_eval_matches"]
    assert "leakage_controls" in rep


def test_efficient_market_gives_no_edge(bt_efficient_market):
    """Market priced at the TRUE probabilities (+margin): an honest system must not find profitable value."""
    rep = bt_efficient_market.report
    w = rep["evidence"]["1X2"]["optimal_blend_weight"]
    assert w <= 0.3, w     # the model cannot beat a perfectly informed market
    b = rep["betting"]["overall"]
    assert b["n_bets"] < 0.05 * rep["n_eval_matches"]


def test_noisy_market_model_gets_weight():
    df = simulate_with_odds(seed=1, noise=0.35, seasons=("2021", "2122", "2223", "2324", "2425"))
    res = run_football_backtest(df, ["2122", "2223", "2324", "2425"], kinds=("lr",), log=lambda *a: None)
    rep = res.report
    assert rep["evidence"]["1X2"]["optimal_blend_weight"] >= 0.4
    assert rep["model_comparison_1x2"]["dc_cal"]["log_loss"] < rep["market_baselines_1x2"]["bet365_prematch"]["log_loss"]
    assert res.artifact.evidence["1X2"]["n"] > 500
    assert rep["chosen_1x2_model"] in ("dc", "dc_cal", "lr")


def test_tennis_backtest_on_simulation():
    from app.backtesting.tennis import run_tennis_backtest
    rng = np.random.default_rng(9)
    n = 60
    skill = rng.normal(0, 220, n)
    rows = []
    for i in range(12000):
        a, b = rng.choice(n, 2, replace=False)
        pa = 1 / (1 + 10 ** (-(skill[a] - skill[b]) / 400))
        aw = rng.random() < pa
        w, l = (a, b) if aw else (b, a)
        pw = pa if aw else 1 - pa
        rows.append(dict(date=pd.Timestamp("2021-01-01") + pd.Timedelta(days=i // 10), tour="atp",
                         surface=rng.choice(["Hard", "Clay"]), best_of=3, winner=f"P{w}", loser=f"P{l}",
                         comment="Completed", bk_w=1 / (pw * 1.05), bk_l=1 / ((1 - pw) * 1.05),
                         pin_w=1 / (pw * 1.02), pin_l=1 / ((1 - pw) * 1.02)))
        skill += rng.normal(0, 1.0, n)
    df = pd.DataFrame(rows)
    rep = run_tennis_backtest(df, [2023, 2024], log=lambda *a: None)
    assert rep["model_comparison"]["n"] > 1000
    # market priced at truth -> model must not be trusted over it
    assert rep["evidence"]["ML"]["optimal_blend_weight"] <= 0.35
    assert rep["betting"]["overall"]["n_bets"] < 0.05 * rep["model_comparison"]["n"]
    # audit phase 1: honest nested calibration score, significance-gated evidence, CLV labelled as a benchmark
    assert rep["model_comparison"]["nested"]["log_loss"] > 0
    # the evidence carries a bootstrap CI and a significance flag (the production gate reads them). Note: this
    # simulated book uses a proportional margin while the system de-vigs with the power method, so the de-vigged
    # "market" is slightly biased and the blend weight can be significant here; that is a de-vig effect (finding M11)
    assert "w_ci95" in rep["evidence"]["ML"] and "significant" in rep["evidence"]["ML"]
    # audit phase 7 (M10): the same-source Pinnacle benchmark is never reported under a CLV key
    ov = rep["betting"]["overall"]
    assert rep["betting"]["benchmark_key"] == "edge_vs_pinnacle"
    assert "not CLV" in rep["betting"]["benchmark_definition"]
    assert not any(k.startswith("clv") for k in ov), ov.keys()
    if ov["n_bets"]:
        assert "edge_vs_pinnacle_mean" in ov
    assert all("clv" not in b and "edge_vs_pinnacle" in b for b in rep["bets_sample"])
