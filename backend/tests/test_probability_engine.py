"""Tests for the probability engine. All data here is SIMULATED with known
parameters, so we can check the models recover the truth. It is never shown in
the application as real data."""
import numpy as np
import pandas as pd
import pytest

from app.probability_engine.calibration import (MarketCalibrator, PlattCalibrator,
                                                expected_calibration_error, reliability_table)
from app.probability_engine.basketball.model import BasketballModel
from app.probability_engine.football.dixon_coles import (fit_dixon_coles, markets_from_matrix,
                                                         score_matrix)
from app.probability_engine.football.features import build_features
from app.probability_engine.football.model import FootballModel
from app.probability_engine.monte_carlo import bankroll_paths, ticket_win_probability
from app.probability_engine.tennis.model import (TennisModel, adjust_best_of, bo3_to_set_prob,
                                                 bo5_from_set_prob, run_elo)


def simulate_league(seed=0, n_teams=20, seasons=3, home=0.25, base=0.15):
    rng = np.random.default_rng(seed)
    teams = [f"T{i}" for i in range(n_teams)]
    att = rng.normal(0, 0.3, n_teams); att -= att.mean()
    de = rng.normal(0, 0.25, n_teams); de -= de.mean()
    rows = []
    d0 = pd.Timestamp("2021-08-01")
    for s in range(seasons):
        for k in range(380):
            h, a = rng.choice(n_teams, 2, replace=False)
            lam = np.exp(base + att[h] + de[a] + home)
            mu = np.exp(base + att[a] + de[h])
            hg, ag = rng.poisson(lam), rng.poisson(mu)
            rows.append(dict(league="SIM", season=f"S{s}", date=d0 + pd.Timedelta(days=int(s * 365 + k * 0.75)),
                             home=teams[h], away=teams[a], hg=hg, ag=ag,
                             hst=max(hg, rng.poisson(lam * 3)), ast=max(ag, rng.poisson(mu * 3)),
                             hs=rng.poisson(lam * 9), **{"as": rng.poisson(mu * 9)}))
    return pd.DataFrame(rows), dict(zip(teams, att)), dict(zip(teams, de))


def test_score_matrix_sums_to_one_and_markets_consistent():
    m = score_matrix(1.6, 1.1, -0.08)
    assert m.sum() == pytest.approx(1.0)
    p = markets_from_matrix(m)
    assert p[("1X2", "1", None)] + p[("1X2", "X", None)] + p[("1X2", "2", None)] == pytest.approx(1.0, abs=1e-9)
    assert p[("OU", "O", 2.5)] + p[("OU", "U", 2.5)] == pytest.approx(1.0)
    assert p[("OU", "O", 1.5)] > p[("OU", "O", 2.5)] > p[("OU", "O", 3.5)]
    assert p[("DC", "1X", None)] == pytest.approx(p[("1X2", "1", None)] + p[("1X2", "X", None)])


def test_dixon_coles_recovers_parameters():
    df, att, de = simulate_league()
    fit = fit_dixon_coles(df, pd.Timestamp("2024-09-01"), xi=0.0, ridge=0.5)
    assert fit is not None and fit.converged
    assert fit.home == pytest.approx(0.25, abs=0.06)
    est = np.array([fit.attack[fit.index(t)] for t in att])
    assert np.corrcoef(list(att.values()), est)[0, 1] > 0.9


def test_dixon_coles_uses_only_past_matches():
    df, _, _ = simulate_league()
    cutoff = pd.Timestamp("2022-06-01")
    fit = fit_dixon_coles(df, cutoff)
    assert fit.n_matches == int(((df["date"] < cutoff) & (df["date"] >= cutoff - pd.Timedelta(days=3 * 365))).sum())


def test_dixon_coles_needs_minimum_data():
    df, _, _ = simulate_league()
    assert fit_dixon_coles(df.head(30), pd.Timestamp("2030-01-01")) is None


def test_features_are_pre_match_only():
    df, _, _ = simulate_league(seasons=1)
    feats, state = build_features(df)
    first = feats.iloc[0]
    assert first["elo_h"] == 1500 and np.isnan(first["gf_h"])
    # changing a result must not change that match's own features
    df2 = df.copy()
    df2.loc[df2.index[100], "hg"] = 9
    f2, _ = build_features(df2)
    pd.testing.assert_series_equal(feats.loc[100, ["elo_h", "elo_a", "gf_h"]], f2.loc[100, ["elo_h", "elo_a", "gf_h"]])


def test_football_model_predicts_and_rejects_unknown_teams():
    df, _, _ = simulate_league()
    model = FootballModel(df)
    model.prepare(pd.Timestamp("2024-08-01"))
    pred = model.predict("SIM", "T0", "T1", pd.Timestamp("2024-08-03"))
    assert pred is not None
    s = pred.probs[("1X2", "1", None)] + pred.probs[("1X2", "X", None)] + pred.probs[("1X2", "2", None)]
    assert s == pytest.approx(1.0, abs=1e-6)
    assert 0 <= pred.confidence <= 100 and 0 <= pred.data_quality <= 100
    assert any("Line-ups" in w for w in pred.warnings)
    assert model.predict("SIM", "T0", "Unknown FC", pd.Timestamp("2024-08-03")) is None
    assert model.predict("OTHER", "T0", "T1", pd.Timestamp("2024-08-03")) is None


def test_platt_calibration_fixes_overconfidence():
    rng = np.random.default_rng(1)
    true_p = rng.uniform(0.2, 0.8, 20000)
    y = rng.random(20000) < true_p
    overconf = 1 / (1 + np.exp(-2.0 * np.log(true_p / (1 - true_p))))   # stretched logits
    before = expected_calibration_error(overconf, y)
    cal = PlattCalibrator().fit(overconf, y)
    after = expected_calibration_error(cal.predict(overconf), y)
    assert after < before / 3
    assert cal.a == pytest.approx(0.5, abs=0.05)


def test_market_calibrator_renormalises_complete_markets():
    rng = np.random.default_rng(2)
    recs = []
    for _ in range(3000):
        p = rng.uniform(0.3, 0.7)
        y = int(rng.random() < p)
        recs += [{"market": "OU", "selection": "O", "line": 2.5, "p": p, "y": y},
                 {"market": "OU", "selection": "U", "line": 2.5, "p": 1 - p, "y": 1 - y}]
    cal = MarketCalibrator(min_samples=500).fit(recs)
    out = cal.apply({("OU", "O", 2.5): 0.6, ("OU", "U", 2.5): 0.4})
    assert out[("OU", "O", 2.5)] + out[("OU", "U", 2.5)] == pytest.approx(1.0)


def test_reliability_table_counts():
    tab = reliability_table(np.array([0.05, 0.15, 0.95, 0.96]), np.array([0, 0, 1, 1]))
    assert sum(t["n"] for t in tab) == 4


def test_best_of_five_amplifies_favourite():
    s = bo3_to_set_prob(0.7)
    assert s * s * (3 - 2 * s) == pytest.approx(0.7, abs=1e-6)
    assert adjust_best_of(0.7, 5) > 0.7
    assert adjust_best_of(0.5, 5) == pytest.approx(0.5, abs=1e-6)
    assert bo5_from_set_prob(0.5) == pytest.approx(0.5)


def simulate_tennis(seed=3, n_players=40, n_matches=4000):
    rng = np.random.default_rng(seed)
    skill = rng.normal(0, 200, n_players)
    rows = []
    d0 = pd.Timestamp("2022-01-01")
    for i in range(n_matches):
        a, b = rng.choice(n_players, 2, replace=False)
        surface = rng.choice(["Hard", "Clay", "Grass"], p=[0.55, 0.35, 0.10])
        pa = 1 / (1 + 10 ** (-(skill[a] - skill[b]) / 400))
        w, l = (a, b) if rng.random() < pa else (b, a)
        rows.append(dict(date=d0 + pd.Timedelta(days=i // 6), surface=surface, best_of=3,
                         winner=f"P{w}", loser=f"P{l}", comment="Completed", tour="atp", tournament="SIM"))
    return pd.DataFrame(rows), skill


def test_tennis_elo_learns_skill_and_is_leakage_free():
    df, skill = simulate_tennis()
    state, rec = run_elo(df, record=True)
    ratings = np.array([state.overall[f"P{i}"] for i in range(len(skill))])
    assert np.corrcoef(skill, ratings)[0, 1] > 0.9
    assert rec.iloc[0]["p_winner_bo3"] == pytest.approx(0.5)   # nothing known before first match
    # pre-match probability on later matches should favour the winner more often than not
    assert (rec["p_winner_bo3"].iloc[2000:] > 0.5).mean() > 0.6
    model = TennisModel(df)
    model.prepare(df["date"].max() + pd.Timedelta(days=1))
    pred = model.predict("SIM", "P0", "P1", df["date"].max() + pd.Timedelta(days=2), surface="Hard")
    assert pred is not None and pred.probs[("ML", "1", None)] + pred.probs[("ML", "2", None)] == pytest.approx(1)
    assert model.predict("SIM", "P0", "Nobody", df["date"].max(), surface="Hard") is None
    assert model.predict("SIM", "P0", "P1", df["date"].max(), surface=None) is None


def test_basketball_model_margin_and_totals():
    rng = np.random.default_rng(5)
    teams = [f"B{i}" for i in range(10)]
    strength = dict(zip(teams, rng.normal(0, 5, 10)))
    rows = []
    d0 = pd.Timestamp("2023-10-01")
    for i in range(1500):
        h, a = rng.choice(teams, 2, replace=False)
        margin = strength[h] - strength[a] + 3 + rng.normal(0, 11)
        total = 220 + rng.normal(0, 15)
        rows.append(dict(date=d0 + pd.Timedelta(days=i // 5), league="SIM", home=h, away=a,
                         home_pts=round((total + margin) / 2), away_pts=round((total - margin) / 2)))
    df = pd.DataFrame(rows)
    m = BasketballModel(df)
    m.prepare(df["date"].max() + pd.Timedelta(days=1))
    best = max(strength, key=strength.get); worst = min(strength, key=strength.get)
    pred = m.predict("SIM", best, worst, df["date"].max() + pd.Timedelta(days=2),
                     lines={"TOTAL": [220.5], "SPREAD": [-5.5]})
    assert pred.probs[("ML", "1", None)] > 0.7
    assert pred.probs[("TOTAL", "O", 220.5)] == pytest.approx(0.5, abs=0.12)
    assert "EXPERIMENTAL" in pred.warnings[0]


def test_ticket_probability_independent_vs_correlated():
    ind = ticket_win_probability([0.6, 0.5])
    assert ind["p_all"] == pytest.approx(0.30)
    pos = ticket_win_probability([0.6, 0.5], np.array([[1, 0.5], [0.5, 1]]), n=100_000)
    neg = ticket_win_probability([0.6, 0.5], np.array([[1, -0.5], [-0.5, 1]]), n=100_000)
    assert pos["p_all"] > 0.33 and neg["p_all"] < 0.27


def test_bankroll_simulation_shapes():
    r = bankroll_paths([(10, 2.0, 0.5)] * 50, 1000, n_paths=2000)
    assert r["n_bets"] == 50 and abs(r["expected_final"] - 1000) < 15
