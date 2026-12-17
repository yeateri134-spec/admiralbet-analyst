"""Dixon-Coles (1997) bivariate Poisson model with time decay and a ridge prior.

* attack/defence per team, a home-advantage term and the low-score correction rho
* exponential time-decay weights (xi per day) so recent matches count more
* a Gaussian (ridge) prior on attack/defence: teams with little data are shrunk
  towards the league average instead of getting extreme ratings. This is the
  Bayesian MAP estimate under N(0, 1/ridge) priors and also fixes identifiability.
* analytic gradient -> fast enough for walk-forward refits every matchweek.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from scipy.optimize import minimize
from scipy.special import gammaln

MAX_GOALS = 10


@dataclass
class DixonColesFit:
    teams: list[str]
    attack: np.ndarray
    defence: np.ndarray
    intercept: float
    home: float
    rho: float
    as_of: pd.Timestamp
    n_matches: int
    team_weight: dict[str, float] = field(default_factory=dict)   # effective (decayed) match count per team
    team_last_match: dict[str, pd.Timestamp] = field(default_factory=dict)
    converged: bool = True

    def index(self, team: str) -> int | None:
        if not hasattr(self, "_idx"):
            self._idx = {t: i for i, t in enumerate(self.teams)}
        return self._idx.get(team)

    def expected_goals(self, home: str, away: str) -> tuple[float, float] | None:
        i, j = self.index(home), self.index(away)
        if i is None or j is None:
            return None
        lam = float(np.exp(self.intercept + self.attack[i] + self.defence[j] + self.home))
        mu = float(np.exp(self.intercept + self.attack[j] + self.defence[i]))
        return lam, mu

    def score_matrix(self, home: str, away: str) -> np.ndarray | None:
        eg = self.expected_goals(home, away)
        if eg is None:
            return None
        return score_matrix(eg[0], eg[1], self.rho)


def poisson_pmf_vec(lam: float, n: int = MAX_GOALS) -> np.ndarray:
    k = np.arange(n + 1)
    return np.exp(k * np.log(lam) - lam - gammaln(k + 1))


def score_matrix(lam: float, mu: float, rho: float, n: int = MAX_GOALS) -> np.ndarray:
    m = np.outer(poisson_pmf_vec(lam, n), poisson_pmf_vec(mu, n))
    m[0, 0] *= max(1 - lam * mu * rho, 1e-10)
    m[0, 1] *= max(1 + lam * rho, 1e-10)
    m[1, 0] *= max(1 + mu * rho, 1e-10)
    m[1, 1] *= max(1 - rho, 1e-10)
    return m / m.sum()


def markets_from_matrix(m: np.ndarray) -> dict[tuple, float]:
    """Derive all supported football markets from a score matrix (home goals x away goals)."""
    n = m.shape[0]
    hg = np.arange(n)[:, None]
    ag = np.arange(n)[None, :]
    p_home = float(m[hg > ag].sum())
    p_draw = float(np.trace(m))
    p_away = float(m[hg < ag].sum())
    out: dict[tuple, float] = {
        ("1X2", "1", None): p_home, ("1X2", "X", None): p_draw, ("1X2", "2", None): p_away,
        ("DC", "1X", None): p_home + p_draw, ("DC", "X2", None): p_draw + p_away,
        ("DC", "12", None): p_home + p_away,
    }
    total = hg + ag
    for line in (0.5, 1.5, 2.5, 3.5, 4.5, 5.5):
        p_over = float(m[total > line].sum())
        out[("OU", "O", line)] = p_over
        out[("OU", "U", line)] = 1.0 - p_over
    p_btts = float(m[1:, 1:].sum())
    out[("BTTS", "Y", None)] = p_btts
    out[("BTTS", "N", None)] = 1.0 - p_btts
    return out


def fit_dixon_coles(matches: pd.DataFrame, as_of: pd.Timestamp, xi: float = 0.0019,
                    ridge: float = 2.0, lookback_days: int = 3 * 365,
                    init: DixonColesFit | None = None) -> DixonColesFit | None:
    """Fit on matches strictly before `as_of`.

    matches: columns date, home, away, hg, ag.
    """
    df = matches[(matches["date"] < as_of) & (matches["date"] >= as_of - pd.Timedelta(days=lookback_days))]
    df = df.dropna(subset=["hg", "ag"])
    if len(df) < 60:
        return None
    teams = sorted(set(df["home"]) | set(df["away"]))
    idx = {t: i for i, t in enumerate(teams)}
    n = len(teams)
    hi = df["home"].map(idx).to_numpy()
    ai = df["away"].map(idx).to_numpy()
    hg = df["hg"].to_numpy(dtype=float)
    ag = df["ag"].to_numpy(dtype=float)
    days = (as_of - df["date"]).dt.days.to_numpy(dtype=float)
    w = np.exp(-xi * days)
    w = w / w.mean()  # keeps the ridge strength comparable across sample sizes

    m00 = (hg == 0) & (ag == 0)
    m01 = (hg == 0) & (ag == 1)
    m10 = (hg == 1) & (ag == 0)
    m11 = (hg == 1) & (ag == 1)
    const = gammaln(hg + 1) + gammaln(ag + 1)

    def nll(theta: np.ndarray):
        att, dfn = theta[:n], theta[n:2 * n]
        home, rho, c = theta[2 * n], theta[2 * n + 1], theta[2 * n + 2]
        log_lam = c + att[hi] + dfn[ai] + home
        log_mu = c + att[ai] + dfn[hi]
        lam, mu = np.exp(log_lam), np.exp(log_mu)
        tau = np.ones_like(lam)
        tau[m00] = 1 - lam[m00] * mu[m00] * rho
        tau[m01] = 1 + lam[m01] * rho
        tau[m10] = 1 + mu[m10] * rho
        tau[m11] = 1 - rho
        tau = np.maximum(tau, 1e-10)
        ll = np.log(tau) + hg * log_lam - lam + ag * log_mu - mu - const
        obj = -(w * ll).sum() + 0.5 * ridge * (att @ att + dfn @ dfn)

        g_ll = hg - lam
        g_lm = ag - mu
        g_rho = np.zeros_like(lam)
        t = tau
        g_ll[m00] += -lam[m00] * mu[m00] * rho / t[m00]
        g_lm[m00] += -lam[m00] * mu[m00] * rho / t[m00]
        g_rho[m00] = -lam[m00] * mu[m00] / t[m00]
        g_ll[m01] += lam[m01] * rho / t[m01]
        g_rho[m01] = lam[m01] / t[m01]
        g_lm[m10] += mu[m10] * rho / t[m10]
        g_rho[m10] = mu[m10] / t[m10]
        g_rho[m11] = -1.0 / t[m11]
        g_ll *= w
        g_lm *= w
        g_att = np.bincount(hi, g_ll, n) + np.bincount(ai, g_lm, n)
        g_def = np.bincount(ai, g_ll, n) + np.bincount(hi, g_lm, n)
        grad = np.concatenate([-g_att + ridge * att, -g_def + ridge * dfn,
                               [-g_ll.sum(), -(g_rho * w).sum(), -(g_ll.sum() + g_lm.sum())]])
        return obj, grad

    theta0 = np.zeros(2 * n + 3)
    theta0[2 * n] = 0.25
    theta0[2 * n + 1] = -0.05
    theta0[2 * n + 2] = np.log(max((hg.mean() + ag.mean()) / 2, 0.3))
    if init is not None:
        for t, i in idx.items():
            j = init.index(t)
            if j is not None:
                theta0[i] = init.attack[j]
                theta0[n + i] = init.defence[j]
        theta0[2 * n], theta0[2 * n + 1], theta0[2 * n + 2] = init.home, init.rho, init.intercept
    bounds = [(-3, 3)] * (2 * n) + [(-1, 1), (-0.25, 0.25), (-3, 3)]
    res = minimize(nll, theta0, jac=True, method="L-BFGS-B", bounds=bounds,
                   options={"maxiter": 500})
    th = res.x
    team_weight = pd.Series(np.concatenate([w, w]), index=np.concatenate([df["home"], df["away"]]))
    tw = team_weight.groupby(level=0).sum().to_dict()
    last = pd.concat([df[["date", "home"]].rename(columns={"home": "t"}),
                      df[["date", "away"]].rename(columns={"away": "t"})]).groupby("t")["date"].max().to_dict()
    return DixonColesFit(teams=teams, attack=th[:n].copy(), defence=th[n:2 * n].copy(),
                         intercept=float(th[2 * n + 2]), home=float(th[2 * n]), rho=float(th[2 * n + 1]), as_of=as_of,
                         n_matches=len(df), team_weight=tw, team_last_match=last,
                         converged=bool(res.success))
