"""Dixon-Coles extensions: newcomer prior and alternative count columns."""
import numpy as np
import pandas as pd
import pytest
from scipy.optimize import check_grad

from app.probability_engine.football import dixon_coles as dcm


def _league(seed=3, weak_newcomers=True):
    rng = np.random.default_rng(seed)
    teams_s1 = [f"T{i}" for i in range(12)]
    teams_s2 = teams_s1[:10] + ["N1", "N2"]           # two promoted sides in season 2
    strength = {t: rng.normal(0, 0.25) for t in teams_s1}
    strength.update({"N1": -0.5, "N2": -0.45} if weak_newcomers else {"N1": 0.0, "N2": 0.0})
    rows, d = [], pd.Timestamp("2022-08-01")
    for season, teams in (("s1", teams_s1), ("s2", teams_s2)):
        for rnd in range(2):
            for h in teams:
                for a in teams:
                    if h == a:
                        continue
                    lam = np.exp(0.25 + strength[h] - strength[a] * 0.8 + 0.1)
                    mu = np.exp(0.1 + strength[a] - strength[h] * 0.8)
                    rows.append({"date": d, "season": season, "home": h, "away": a,
                                 "hg": rng.poisson(lam), "ag": rng.poisson(mu),
                                 "hst": rng.poisson(lam * 3), "ast": rng.poisson(mu * 3)})
                    d += pd.Timedelta(hours=6)
    return pd.DataFrame(rows)


def test_gradient_matches_finite_differences(monkeypatch):
    df = _league()
    captured = {}
    real_minimize = dcm.minimize

    def spy(fun, x0, **kw):
        captured["fun"], captured["x0"] = fun, x0
        return real_minimize(fun, x0, **kw)

    monkeypatch.setattr(dcm, "minimize", spy)
    as_of = df["date"].max() + pd.Timedelta(days=1)
    dcm.fit_dixon_coles(df, as_of, newcomer_prior=True)
    f, x0 = captured["fun"], captured["x0"].copy()
    rng = np.random.default_rng(0)
    x = x0 + rng.normal(0, 0.05, len(x0))
    x[-5] = 0.2; x[-4] = -0.05                     # home, rho in a sensible range
    err = check_grad(lambda t: f(t)[0], lambda t: f(t)[1], x, epsilon=1e-6)
    assert err / np.linalg.norm(f(x)[1]) < 1e-4


def test_newcomer_prior_learns_promoted_teams_are_weaker():
    df = _league()
    early = df[(df["season"] == "s1") | (df.index < df[df["season"] == "s2"].index.min() + 40)]
    as_of = early["date"].max() + pd.Timedelta(days=1)
    fit = dcm.fit_dixon_coles(early, as_of, newcomer_prior=True)
    assert fit.newcomer_prior is not None
    att_new, def_new = fit.newcomer_prior
    assert att_new < 0          # promoted sides score less than average
    base = dcm.fit_dixon_coles(early, as_of)
    assert base.newcomer_prior is None
    i = fit.index("N1")
    assert fit.attack[i] < base.attack[base.index("N1")]


def test_default_fit_unchanged_without_flag():
    df = _league()
    as_of = df["date"].max() + pd.Timedelta(days=1)
    a = dcm.fit_dixon_coles(df, as_of)
    b = dcm.fit_dixon_coles(df, as_of, newcomer_prior=False)
    assert np.allclose(a.attack, b.attack)


def test_shots_on_target_counts():
    df = _league()
    as_of = df["date"].max() + pd.Timedelta(days=1)
    fit = dcm.fit_dixon_coles(df, as_of, goal_cols=("hst", "ast"))
    lam, mu = fit.expected_goals("T0", "T1")
    assert lam > 1.0 and mu > 0.5     # SoT rates are ~3x goal rates
