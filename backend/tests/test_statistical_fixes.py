"""Tests for the statistical fixes: blend-weight uncertainty, significance gating, tennis guard,
shots-on-target blend in production."""
import numpy as np
import pandas as pd

from app.backtesting.metrics import blend_evidence
from app.config import DEFAULT_SETTINGS
from app.probability_engine.football.dixon_coles import blend_rates, sot_conversion
from app.probability_engine.football.model import FootballArtifact, FootballModel
from app.probability_engine.tennis.model import MIN_MATCHES, TennisModel
from app.value_detection.engine import model_weight
from test_backtesting import simulate_with_odds


def _sim(n, informative, seed=0):
    rng = np.random.default_rng(seed)
    true = rng.uniform(0.2, 0.8, n)
    y = (rng.uniform(size=n) < true).astype(int)
    market = np.clip(true + rng.normal(0, 0.12, n), 0.05, 0.95)        # noisy market
    model = np.clip(true + rng.normal(0, 0.03, n), 0.05, 0.95) if informative else np.clip(
        market + rng.normal(0, 0.05, n), 0.05, 0.95)                    # model = market + noise
    dates = pd.date_range("2020-01-01", periods=n, freq="6h")
    return model, market, y, dates


def test_blend_evidence_significant_only_when_informative():
    m, k, y, d = _sim(4000, informative=True)
    ev = blend_evidence(m, k, y, dates=d, n_boot=100)
    assert ev["significant"] and ev["w_ci95"][0] > 0
    m, k, y, d = _sim(4000, informative=False)
    ev = blend_evidence(m, k, y, dates=d, n_boot=100)
    assert not ev["significant"] and ev["w_ci95"][0] == 0


def test_blend_evidence_multiclass():
    rng = np.random.default_rng(1)
    P = rng.dirichlet([3, 2, 3], 2000)
    y = np.array([rng.choice(3, p=p) for p in P])
    noisy = P * np.exp(rng.normal(0, 0.4, P.shape)); noisy /= noisy.sum(1, keepdims=True)
    ev = blend_evidence(P, noisy, y, n_boot=50)
    assert ev["method"] == "multiclass" and ev["w"] > 0.5


def test_model_weight_zero_when_not_significant():
    s = dict(DEFAULT_SETTINGS)
    evid = {"1X2": {"n": 5000, "optimal_blend_weight": 0.3, "w_ci95": [0.0, 0.6], "significant": False}}
    wi = model_weight(s, evid, "1X2", 100.0)
    assert wi.w == 0.0 and wi.status == "not_significant" and not wi.validated and "includes 0" in wi.source
    evid["1X2"]["significant"] = True
    evid["1X2"]["w_ci95"] = [0.1, 0.5]
    wi = model_weight(s, evid, "1X2", 100.0)                 # old matches alone: shown, never used for a value
    assert wi.w == 0.3 and wi.w_lo == 0.0 and wi.status == "backtest_only" and not wi.validated
    evid["1X2"]["holdout"] = {"passed": True}
    wi = model_weight(s, evid, "1X2", 100.0)
    assert wi.w == 0.3 and wi.w_lo == 0.1 and wi.validated
    # legacy evidence without a bootstrap interval is NOT validated (point estimate shown for research only)
    wi = model_weight(s, {"1X2": {"n": 5000, "optimal_blend_weight": 0.3}}, "1X2", 100.0)
    assert wi.w == 0.3 and wi.w_lo == 0.0 and wi.status == "no_interval" and not wi.validated


def test_tennis_requires_min_matches():
    rows = []
    d = pd.Timestamp("2020-01-01")
    for i in range(MIN_MATCHES + 5):
        rows.append({"date": d + pd.Timedelta(days=i), "tour": "atp", "winner": "A", "loser": "B",
                     "surface": "Hard", "best_of": 3, "comment": "Completed"})
    rows.append({"date": d + pd.Timedelta(days=40), "tour": "atp", "winner": "A", "loser": "C",
                 "surface": "Hard", "best_of": 3, "comment": "Completed"})
    m = TennisModel(pd.DataFrame(rows))
    m.prepare(pd.Timestamp("2021-01-01"))
    assert m.predict(None, "A", "B", pd.Timestamp("2021-01-02"), surface="Hard") is not None
    assert m.predict(None, "A", "C", pd.Timestamp("2021-01-02"), surface="Hard") is None   # C: 1 match


def test_sot_blend_used_for_goal_markets_only():
    df = simulate_with_odds(seed=3, seasons=("2122", "2223"))
    as_of = df["date"].max() + pd.Timedelta(days=1)
    assert sot_conversion(df, as_of) is not None
    lam, mu = blend_rates(1.5, 1.0, 5.0, 3.0, 0.3, 0.5)
    assert abs(lam - np.sqrt(1.5 * 1.5)) < 1e-9 and abs(mu - np.sqrt(1.0 * 0.9)) < 1e-9
    with_blend = FootballModel(df, FootballArtifact())
    goals_only = FootballModel(df, FootballArtifact(goal_sot_beta=0.0))
    for m in (with_blend, goals_only):
        m.prepare(as_of)
    a = with_blend.predict("SIM", "T0", "T1", as_of)
    b = goals_only.predict("SIM", "T0", "T1", as_of)
    assert a.probs[("1X2", "1", None)] == b.probs[("1X2", "1", None)]
    assert a.probs[("OU", "O", 2.5)] != b.probs[("OU", "O", 2.5)]
    assert "sot_blend" in a.details["goal_markets_model"]
    assert b.details["goal_markets_model"] == "dixon_coles_goals"


def test_old_artifacts_load_without_blend():
    import pickle
    art = FootballArtifact()
    state = dict(art.__dict__)
    state.pop("goal_sot_beta")
    obj = FootballArtifact.__new__(FootballArtifact)
    obj.__setstate__(state)
    assert obj.goal_sot_beta == 0.0
    assert pickle.loads(pickle.dumps(art)).goal_sot_beta == art.goal_sot_beta
