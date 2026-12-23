"""Experiments A-E of 0.5.2: does a single piece of information correct the market price? Protocol: QUANT_RESEARCH_A_E.md,
committed before the first run. HISTORICAL RESEARCH ONLY: nothing here feeds a recommendation.

Each feature is tested alone:  P(k) ~ market_k * exp(x . b_k)  without an intercept, so that a feature cannot win by a general
recalibration of the price. Season S is predicted from seasons before S; the ridge strength (or "leave the price as it is") is
chosen on the last training season. A feature passes only with a Holm-corrected p < 0.05 in discovery AND in confirmation.

python -m app.research.quant.experiments --part A --features <quant_features.pkl> --lineup <ae_lineup.pkl> --out <json>
"""
from __future__ import annotations

import argparse
import json
import math
import time
from collections import defaultdict
from statistics import NormalDist

import numpy as np
import pandas as pd

from ...backtesting.metrics import block_bootstrap_means
from .. import residual_data as rd
from .. import residual_lab as rl
from ..football_lab import holm
from . import study

DISCOVERY, CONFIRMATION = study.DISCOVERY, study.CONFIRMATION
PIN_SEASONS = [s for s in CONFIRMATION if s <= "2425"]        # Pinnacle prices are not reliable after 2025-07-23
N_BOOT = 4000
ALPHA = 0.05
MIN_BOOKS = 4
JUMP = 0.10                     # log difference that counts as a sudden change
# leagues per country, highest first; a new team of the lowest one in the data can only have been promoted
PYRAMID = [["E0", "E1", "E2", "E3", "EC"], ["SC0", "SC1", "SC2", "SC3"], ["D1", "D2"], ["I1", "I2"], ["SP1", "SP2"], ["F1", "F2"],
           ["N1"], ["B1"], ["P1"], ["T1"], ["G1"]]


# ------------------------------------------------------------------------------------------------ model
class Tilt:
    """Market price corrected by a few centred features, ridge penalty, no intercept. Newton's method."""

    def __init__(self, l2: float):
        self.l2 = l2

    def fit(self, X, off, y):
        self.mu, self.sd = X.mean(0), X.std(0) + 1e-9
        Z, K = (X - self.mu) / self.sd, off.shape[1]
        m, J = Z.shape[1], K - 1
        b = np.zeros((m, J))
        Y = np.eye(K)[y][:, 1:]
        for _ in range(30):
            P = rl._soft(off + np.hstack([np.zeros((len(Z), 1)), Z @ b]))[:, 1:]
            g = (Z.T @ (P - Y) + self.l2 * b).T.ravel()
            H = np.zeros((m * J, m * J))
            for i in range(J):
                for j in range(i, J):
                    w = P[:, i] * ((i == j) - P[:, j])
                    B = (Z * w[:, None]).T @ Z
                    H[i * m:(i + 1) * m, j * m:(j + 1) * m] = B
                    H[j * m:(j + 1) * m, i * m:(i + 1) * m] = B
            step = np.linalg.solve(H + self.l2 * np.eye(m * J), g).reshape(J, m).T
            b -= step
            if np.abs(step).max() < 1e-8:
                break
        self.b = b
        return self

    def predict(self, X, off):
        return rl._soft(off + np.hstack([np.zeros((len(X), 1)), (X - self.mu) / self.sd @ self.b]))


def walk_forward(X, off, y, seas, tests) -> tuple[np.ndarray, dict]:
    out, choice = np.full(off.shape, np.nan), {}
    base = rl.ll_rows(rl._soft(off), y)
    for S in tests:
        te = seas == S
        if not te.any() or len(set(seas[seas < S])) < 2:
            continue
        fit, val, tr = study.split(seas, S)
        best, l2 = base[val].mean(), math.inf
        for g in rl.L2_GRID:
            v = rl.ll_rows(Tilt(g).fit(X[fit], off[fit], y[fit]).predict(X[val], off[val]), y[val]).mean()
            if v < best:
                best, l2 = v, g
        choice[S] = "price unchanged" if math.isinf(l2) else l2
        out[te] = rl._soft(off[te]) if math.isinf(l2) else Tilt(l2).fit(X[tr], off[tr], y[tr]).predict(X[te], off[te])
    return out, choice


def detectable(n: int, alpha: float, power: float = 0.8) -> float | None:
    """Smallest true improvement of the log loss per match that n matches show with this power, if the strength of the feature
    were known exactly. An improvement of D has a per-match standard deviation of sqrt(2 D)."""
    if n <= 0:
        return None
    q = NormalDist().inv_cdf
    return 2 * (q(1 - alpha) + q(power)) ** 2 / n


# ------------------------------------------------------------------------------------------------ features
def _pair(a, b) -> np.ndarray:
    a, b = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    return np.stack([a - b, a + b], 1)


def rating_parts(d: pd.DataFrame) -> pd.DataFrame:
    """Attack and defence ratings of both teams (goals), the parts of goals_sup / goals_tot. All matches of a day are read
    before any of them updates the state."""
    R, out = rd.OnlineRatings(rd.FeatureState().k["goals"]), np.full((len(d), 4), np.nan)
    pos = 0
    for _, day in d.groupby("date", sort=True):
        rows = list(day[["home", "away", "league", "season", "hg", "ag"]].itertuples(index=False, name=None))
        for i, (h, a, lg, *_x) in enumerate(rows):
            if R.level.get(lg) is not None:
                out[pos + i] = R.att.get(h, 0.0), R.att.get(a, 0.0), R.dfn.get(h, 0.0), R.dfn.get(a, 0.0)
        for h, a, lg, s, hg, ag in rows:
            R.update(h, a, lg, s, float(hg), float(ag), rd.SCALES["goals"])
        pos += len(rows)
    return pd.DataFrame(out, columns=["att_h", "att_a", "dfn_h", "dfn_a"], index=d.index)


def recent(d: pd.DataFrame, home: dict, away: dict, n: int = 10, least: int = 5) -> pd.DataFrame:
    """Mean of the given per-team statistics over the last n matches before the day of the match. home/away: name -> column of
    values seen from the home side and from the away side."""
    long = pd.concat([pd.DataFrame({"i": d.index, "side": s, "team": d[t], "date": d["date"], **{k: np.asarray(v, dtype=float) for k, v in x.items()}})
                      for s, t, x in (("h", "home", home), ("a", "away", away))]).sort_values(["team", "date", "i"])
    g, out = long.groupby("team", sort=False), pd.DataFrame(index=d.index)
    names = {}
    for k in home:
        names[k] = f"_{k}"
        long[f"_{k}"] = g[k].transform(lambda s: s.shift(1).rolling(n, min_periods=least).mean())
        long[f"_{k}"] = long.groupby(["team", "date"], sort=False)[f"_{k}"].transform("first")
    for s in "ha":
        x = long[long["side"] == s].set_index("i")
        for k, c in names.items():
            out[f"{k}_{s}"] = x[c]
    return out


def transitions(d: pd.DataFrame) -> pd.DataFrame:
    """1 if the team came up from a lower league (promo) or down from a higher one (releg) since last season and has played
    fewer than 10 matches of this season."""
    tier = {lg: (i, j) for i, p in enumerate(PYRAMID) for j, lg in enumerate(p)}
    where: dict = defaultdict(dict)
    for s, lg, t in pd.concat([d[["season", "league", c]].set_axis(["season", "league", "team"], axis=1)
                               for c in ("home", "away")]).drop_duplicates().itertuples(index=False, name=None):
        where[s][(tier[lg][0], t)] = tier[lg][1]
    order = sorted(where)
    known = {s: {(i, j) for (i, _), j in where[s].items()} for s in order}
    before = dict(zip(order[1:], order))

    def move(s, lg, t) -> int:
        i, j = tier[lg]
        p = before.get(s)
        if p is None or (i, j) not in known[p]:
            return 0
        was = where[p].get((i, t))
        if was is None:
            return 1 if j == len(PYRAMID[i]) - 1 else 0       # from below the lowest league of the data
        return int(was > j) - int(was < j)
    cache: dict = {}
    out = {}
    for side, c in (("h", "home"), ("a", "away")):
        m = np.array([cache.setdefault(k, move(*k)) for k in zip(d["season"], d["league"], d[c])])
        early = d[f"played_{side}"].to_numpy() < 10
        out[f"promo_{side}"], out[f"releg_{side}"] = ((m > 0) & early).astype(float), ((m < 0) & early).astype(float)
    return pd.DataFrame(out, index=d.index)


def keeper_rate(d: pd.DataFrame) -> np.ndarray:
    """Goals per shot on target in the league's EARLIER seasons (all leagues together when the league has none)."""
    g, s = d["hg"] + d["ag"], (d["hst"] + d["ast"]).where(d["hst"].notna() & d["ast"].notna())
    ok = s.notna() & g.notna()
    t = pd.DataFrame({"lg": d["league"], "s": d["season"], "g": g.where(ok, 0.0), "n": s.where(ok, 0.0)})
    a = t.groupby(["lg", "s"])[["g", "n"]].sum().groupby(level=0).cumsum().groupby(level=0).shift(1)
    b = t.groupby("s")[["g", "n"]].sum().cumsum()
    first = b.iloc[0]
    b = b.shift(1).fillna(first)                      # the first season is never tested
    r = {k: v.g / v.n for k, v in a.iterrows() if v.n and v.n > 500}
    return np.array([r.get((lg, s), b.loc[s, "g"] / b.loc[s, "n"]) for lg, s in zip(d["league"], d["season"])])


def lr(P) -> np.ndarray:
    """Log odds of the later outcomes against the first one."""
    q = np.log(np.clip(P, 1e-9, 1))
    return q[:, 1:] - q[:, :1]


def features_a(d) -> dict:
    p, t = rating_parts(d), transitions(d)
    ok = d["goals_sup"].notna().to_numpy()
    return {
        "A1 attack strength": np.where(ok[:, None], _pair(p["att_h"], p["att_a"]), np.nan),
        "A2 defence strength": np.where(ok[:, None], _pair(p["dfn_h"], p["dfn_a"]), np.nan),
        "A3 team home advantage": (d["elo_venue"] - d["elo_margin"]).to_numpy()[:, None],
        "A4 opponent-adjusted form": np.stack([(d["form_att_h"] - d["form_def_h"]) - (d["form_att_a"] - d["form_def_a"]),
                                               d["form_att_h"] + d["form_def_h"] + d["form_att_a"] + d["form_def_a"]], 1),
        "A5 strength of schedule": _pair(d["sos_h"], d["sos_a"]),
        "A6 league transition": np.hstack([_pair(t["promo_h"], t["promo_a"]), _pair(t["releg_h"], t["releg_a"])]),
        "A7 new manager": _pair(d["new_manager_h"], d["new_manager_a"]),
    }


def features_b(d) -> dict:
    q = lambda x, s: np.where(s > 0, x / s.where(s > 0), np.nan)
    hq, aq, r = q(d["hpxg"], d["hs"]), q(d["apxg"], d["as"]), keeper_rate(d)
    hk, ak = d["ag"] - r * d["ast"], d["hg"] - r * d["hst"]          # conceded beyond what the shots on target predict
    x = recent(d, {"qf": hq, "qa": aq, "gk": hk, "gt": d["hg"] + d["ag"] - d["hpxg"] - d["apxg"]},
               {"qf": aq, "qa": hq, "gk": ak, "gt": d["hg"] + d["ag"] - d["hpxg"] - d["apxg"]})
    shots = (d["has_shots"] == 1).to_numpy()[:, None]
    only = lambda v: np.where(shots, v, np.nan)
    return {
        "B1 xG and xGA from shots": only(d[["pxg_sup", "pxg_tot"]].to_numpy(dtype=float)),
        "B4 shot quality": only(np.stack([(x["qf_h"] - x["qa_h"]) - (x["qf_a"] - x["qa_a"]),
                                          x["qf_h"] + x["qa_h"] + x["qf_a"] + x["qa_a"]], 1)),
        "B6 corners": only(d[["corners_sup", "corners_tot"]].to_numpy(dtype=float)),
        "B7 goalkeeper": only(_pair(x["gk_h"], x["gk_a"])),
        "B8 goals minus xG": only(np.stack([d["luck_h"] - d["luck_a"], x["gt_h"] + x["gt_a"]], 1)),
    }


def features_c(d) -> dict:
    p = lambda c: _pair(d[f"{c}_h"], d[f"{c}_a"])
    return {"C2 missing regulars": p("missing"), "C3 suspended": p("suspended"), "C7 player importance": p("importance")}


def features_c_lineup(d) -> dict:
    p = lambda c: _pair(d[f"{c}_h"], d[f"{c}_a"])
    return {"C1 line-up value": p("lu"), "C4 first goalkeeper out": p("gk_out"), "C5 attackers out": p("attack_out"),
            "C6 rotation": p("rotation")}


def features_d(d) -> dict:
    p = lambda c: _pair(d[f"{c}_h"], d[f"{c}_a"])
    tight = lambda s, o: ((d[f"rest_all_{s}"] <= 3) & (d[f"rest_all_{o}"] >= 5)).where(d[f"rest_all_{s}"].notna()).astype(float)
    return {"D1 rest days": p("rest_all"), "D2 matches in 7 days": p("all7"), "D3 matches in 14 days": p("all14"),
            "D4 matches in 30 days": p("all30"), "D5 European match before": p("europe_before"),
            "D7 tight schedule": _pair(tight("h", "a"), tight("a", "h")), "D8 rotation risk": p("rot_risk")}


def pinnacle(d: pd.DataFrame, closing: bool) -> np.ndarray:
    q = rd.fair(d, "pinnacle", closing=closing)
    q[(d["date"] >= study.PIN_UNRELIABLE).to_numpy()] = np.nan
    return q


def features_e(d, P) -> dict:
    pin, b365 = pinnacle(d, False), rd.fair(d, "b365")
    H = np.stack([np.log(1 / d[f"o_{b}_1"].to_numpy(dtype=float)) - np.log(1 / d[f"o_{b}_2"].to_numpy(dtype=float)) for b in rd.BOOKS], 1)
    n = np.isfinite(H).sum(1)
    mid = np.nansum(H, 1) / np.maximum(n, 1)
    spread = np.where(n >= MIN_BOOKS, np.sqrt(np.nansum((H - mid[:, None]) ** 2, 1) / np.maximum(n, 1)), np.nan)
    best = np.log(d[[f"o_max_{s}" for s in "1x2"]].to_numpy(dtype=float) / d[[f"o_avg_{s}" for s in "1x2"]].to_numpy(dtype=float))
    return {"E3 consensus against Bet365": lr(b365) - lr(P), "E3 Pinnacle against consensus": lr(pin) - lr(P),
            "E4 bookmaker disagreement": np.stack([spread * (P[:, 0] - P[:, 2]), spread], 1), "E7 best price against average": best}


def features_e_move(d) -> dict:
    m = lr(pinnacle(d, True)) - lr(pinnacle(d, False))
    big = np.abs(m).max(1, keepdims=True) > JUMP
    return {"E5 price movement": m, "E6 sudden price change": np.where(np.isfinite(m), np.where(big, m, 0.0), np.nan)}


# ------------------------------------------------------------------------------------------------ one feature
def run(name: str, X: np.ndarray, P: np.ndarray, y: np.ndarray, d: pd.DataFrame, phases: dict, first: str | None = None) -> dict:
    """first: first season with data (the two seasons before the first test are for training only)."""
    ok = np.isfinite(X).all(1) & np.isfinite(P).all(1) & d["hg"].notna().to_numpy()
    if first:
        ok &= (d["season"] >= first).to_numpy()
    X, P, y, seas, wk = X[ok], P[ok], y[ok], d["season"].to_numpy()[ok], rl.weeks(d["date"])[ok]
    off, out = np.log(np.clip(P, 1e-9, 1)), {"feature": name, "columns": int(X.shape[1]), "phases": {}}
    Q, out["choice"] = walk_forward(X, off, y, seas, [s for ss in phases.values() for s in ss])
    base = rl.ll_rows(P, y)
    for ph, ss in phases.items():
        m = np.isin(seas, ss) & np.isfinite(Q[:, 0])
        r = {"n": int(m.sum()), "seasons": [s for s in ss if (seas[m] == s).any()]}
        if r["n"]:
            diff = rl.ll_rows(Q[m], y[m]) - base[m]
            b = block_bootstrap_means(diff, wk[m], n_boot=N_BOOT, seed=5)
            r.update(delta=float(diff.mean()), ci95=[float(v) for v in np.percentile(b, [2.5, 97.5])],
                     p=float((np.sum(b - b.mean() <= diff.mean()) + 1) / (len(b) + 1)))
            # direction: effect of one standard deviation of the first column, fitted inside this phase
            r["direction"] = [round(float(v), 4) for v in Tilt(1.0).fit(X[m], off[m], y[m]).b[0]]
        out["phases"][ph] = r
    # how much a fit flatters itself: the same unpenalised model on its own data and on the next phase
    a, b = (np.isin(seas, ss) for ss in list(phases.values())[:2])
    if a.sum() > 1000 and b.sum() > 1000:
        t = Tilt(1.0).fit(X[a], off[a], y[a])
        out["training_illusion"] = {"own_data": float((rl.ll_rows(t.predict(X[a], off[a]), y[a]) - base[a]).mean()),
                                    "next_phase": float((rl.ll_rows(t.predict(X[b], off[b]), y[b]) - base[b]).mean())}
    return out


def shuffled(X: np.ndarray, d: pd.DataFrame, seed: int) -> np.ndarray:
    """The same values given to the wrong matches of the same season."""
    rng, out = np.random.default_rng(seed), X.copy()
    ok, seas = np.isfinite(X).all(1), d["season"].to_numpy()
    for s in np.unique(seas):
        ix = np.flatnonzero(ok & (seas == s))
        out[ix] = X[rng.permutation(ix)]
    return out


def judge(rows: list[dict], phases: list[str]) -> dict:
    """Holm over every real test of the experiment, per phase. Controls are not part of the family."""
    real = [r for r in rows if not r.get("control")]
    fam = {ph: {i: r["phases"][ph]["p"] for i, r in enumerate(real) if "p" in r["phases"].get(ph, {})} for ph in phases}
    win = {ph: holm(p, ALPHA) for ph, p in fam.items()}
    for i, r in enumerate(real):
        for ph in phases:
            if i in win[ph]:
                r["phases"][ph].update(passes=win[ph][i], detectable=detectable(r["phases"][ph]["n"], ALPHA / len(fam[ph])))
        got = [r["phases"][ph].get("passes") for ph in phases]
        r["verdict"] = "candidate" if all(got) else "one phase only" if None in got else "not proven"
    return {"tests": {ph: len(p) for ph, p in fam.items()}, "candidates": [f"{r['feature']} ({r['market']})" for r in real if r["verdict"] == "candidate"]}


# ------------------------------------------------------------------------------------------------ parts
PHASES = {"discovery": DISCOVERY, "confirmation": CONFIRMATION}
LATER = {"discovery": DISCOVERY[1:], "confirmation": CONFIRMATION}            # data that start in 2013/14


def _both(feats: dict, d, phases, first=None, log=print) -> list[dict]:
    rows = []
    for market in ("1x2", "ou25"):
        P, y = rd.fair(d, "avg", market), (d["y"] if market == "1x2" else d["y_ou"]).to_numpy()
        for i, (n, X) in enumerate(feats.items()):
            rows.append({"market": market, "against": "average price before the match", **run(n, X, P, y, d, phases, first)})
            if i == 0:
                rows.append({"market": market, "control": "negative", "against": "average price before the match",
                             **run(f"control: {n}, shuffled", shuffled(X, d, 11), P, y, d, phases, first)})
            log(market, n)
    return rows


def part_a(d, log=print) -> list[dict]:
    return _both(features_a(d), d, PHASES, log=log)


def part_b(d, log=print) -> list[dict]:
    return _both(features_b(d), d, PHASES, log=log)


def part_c(d, log=print) -> list[dict]:
    rows = _both(features_c(d), d, LATER, "1314", log)
    F = features_c_lineup(d)
    pin = {"discovery": DISCOVERY[1:], "confirmation": PIN_SEASONS}
    jobs = [("1x2", pinnacle(d, True), d["y"].to_numpy(), pin, "Pinnacle closing price")]
    # closing prices of the goals market start in 2019/20: only the confirmation seasons can be tested
    jobs.append(("ou25", rd.fair(d, "avg", "ou25", closing=True), d["y_ou"].to_numpy(), {"discovery": [], "confirmation": CONFIRMATION},
                 "average closing price"))
    for market, P, y, ph, against in jobs:
        for i, (n, X) in enumerate(F.items()):
            rows.append({"market": market, "against": against, **run(n, X, P, y, d, ph, "1314")})
            if i == 0:
                rows.append({"market": market, "control": "negative", "against": against,
                             **run(f"control: {n}, shuffled", shuffled(X, d, 11), P, y, d, ph, "1314")})
            log(market, n)
    return rows


def part_d(d, log=print) -> list[dict]:
    return _both(features_d(d), d, LATER, "1314", log)


def part_e(d, log=print) -> list[dict]:
    P, y, rows = rd.fair(d, "avg"), d["y"].to_numpy(), []
    F = features_e(d, P)
    pin = {"discovery": DISCOVERY, "confirmation": PIN_SEASONS}
    for i, (n, X) in enumerate(F.items()):
        ph = pin if "Pinnacle" in n else PHASES
        rows.append({"market": "1x2", "against": "average price before the match", **run(n, X, P, y, d, ph)})
        if i == 0:
            rows.append({"market": "1x2", "control": "negative", "against": "average price before the match",
                         **run(f"control: {n}, shuffled", shuffled(X, d, 11), P, y, d, ph)})
        log(n)
    M, close, early = features_e_move(d), pinnacle(d, True), pinnacle(d, False)
    for n, X in M.items():
        rows.append({"market": "1x2", "against": "Pinnacle closing price", **run(n, X, close, y, d, pin)})
        log(n)
    rows.append({"market": "1x2", "control": "positive", "against": "Pinnacle price before the match",
                 **run("control: movement against the price before it", M["E5 price movement"], early, y, d, pin)})
    return rows


def real_xg(d: pd.DataFrame, cut: str = "2026-11-01") -> dict:
    """B2, exploratory: real xG exist for one season only. Ratings with real xG against ratings with the estimate, both started
    from the same state; the correction is fitted before `cut` and tested after it."""
    new = (d["season"] == "2627").to_numpy()
    R = {k: rd.OnlineRatings(0.05) for k in ("real", "estimate")}
    diff = np.full((len(d), 2), np.nan)
    seen: dict = defaultdict(int)
    ho, ao, hx, ax = (d[c].to_numpy(dtype=float) for c in ("hpxg", "apxg", "hxg", "axg"))
    names, pos = d[["home", "away", "league", "season"]].to_numpy(), np.arange(len(d))
    for _, ix in pd.Series(pos).groupby(d["date"].to_numpy(), sort=True):
        ix = ix.to_numpy()
        for i in ix[new[ix]]:
            h, a, lg, _s = names[i]
            if seen[h] >= 5 and seen[a] >= 5:
                e = {k: r.expect(h, a, lg) for k, r in R.items()}
                s = [e["real"][j] - e["estimate"][j] for j in (0, 1)]
                diff[i] = s[0] - s[1], (s[0] + s[1]) / 2
        for i in ix:
            h, a, lg, s = names[i]
            real = np.isfinite(hx[i]) and np.isfinite(ax[i])
            R["estimate"].update(h, a, lg, s, ho[i], ao[i], 1.4)
            R["real"].update(h, a, lg, s, hx[i] if real else ho[i], ax[i] if real else ao[i], 1.4)
            if real and new[i]:
                seen[h] += 1
                seen[a] += 1
    out = {"seasons": ["2627"], "cut": cut, "status": "exploratory: one season, no confirmation possible"}
    after = (d["date"] >= cut).to_numpy()
    for market in ("1x2", "ou25"):
        P, y = rd.fair(d, "avg", market), (d["y"] if market == "1x2" else d["y_ou"]).to_numpy()
        ok = np.isfinite(diff).all(1) & np.isfinite(P).all(1) & d["hg"].notna().to_numpy()
        tr, te = ok & ~after, ok & after
        off = np.log(np.clip(P, 1e-9, 1))
        Q = Tilt(100.0).fit(diff[tr], off[tr], y[tr]).predict(diff[te], off[te])
        z = rl.ll_rows(Q, y[te]) - rl.ll_rows(P[te], y[te])
        b = block_bootstrap_means(z, rl.weeks(d["date"])[te], n_boot=N_BOOT, seed=5)
        out[market] = {"train": int(tr.sum()), "n": int(te.sum()), "delta": float(z.mean()), "ci95": [float(v) for v in np.percentile(b, [2.5, 97.5])],
                       "detectable": detectable(int(te.sum()), ALPHA)}
    return out


PARTS = {"A": part_a, "B": part_b, "C": part_c, "D": part_d, "E": part_e}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--part", required=True, choices=sorted(PARTS))
    ap.add_argument("--features", required=True, help="pickle written by app.research.quant.build")
    ap.add_argument("--lineup", required=True, help="pickle with the columns of lineup_features (same rows)")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    t0 = time.time()
    d, lu = pd.read_pickle(a.features), pd.read_pickle(a.lineup)
    if not d.index.equals(lu.index):
        raise SystemExit("the line-up features belong to another version of the match table")
    sha = rd.dataset_fingerprint(d)
    d = pd.concat([d, lu], axis=1)
    rows = PARTS[a.part](d, lambda *x: print(f"[{time.time() - t0:.0f} s]", *x, flush=True))
    out = {"part": a.part, **judge(rows, ["discovery", "confirmation"]), "rows": rows}
    if a.part == "B":
        out["B2 real xG"] = real_xg(d)
    out["meta"] = {"dataset_sha256": sha, "matches": int(len(d)), "bootstrap": N_BOOT, "seconds": round(time.time() - t0, 1)}
    with open(a.out, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=1)
    print(f"written {a.out} ({out['meta']['seconds']} s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
