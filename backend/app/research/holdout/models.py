"""Predictions of the locked models. Everything comes from the locked files: no fitting here, except the weekly refit of the static
Dixon-Coles model, which is that model's own definition (matches before the Monday of the week, fixed settings)."""
from __future__ import annotations

import gzip
import json
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

from ...probability_engine.football import closing_model as cm
from ...probability_engine.football.dixon_coles import fit_dixon_coles
from .. import residual_data as rd
from .. import residual_lab as rl
from ..quant import ratings, study
from . import trees

LOCKED = Path(__file__).with_name("locked")
FILES = ("models.json", "trees.npz", "state.json.gz", "golden.json")
DIXON_COLES = {"xi": 0.0019, "ridge": 2.0, "lookback_days": 1095}
SEL = {"1x2": ("1", "x", "2"), "ou25": ("o", "u")}
MODELS = {"1x2": ("dixon_coles", "elo", "ensemble", "market_plus_model", "market_plus_information"),
          "ou25": ("dixon_coles", "elo", "ensemble", "market_plus_model")}


def table(rows: list[dict]) -> pd.DataFrame:
    """Rows of the golden file as a table like residual_data.load_wide makes it (missing prices are NaN)."""
    d = pd.DataFrame(rows).assign(date=lambda x: pd.to_datetime(x["date"]))
    miss = [c for pre in ("o", "c") for b in [*rd.BOOKS, *rd.SHARP, *rd.AGG] for s in ("1", "x", "2", "o", "u") if (c := f"{pre}_{b}_{s}") not in d]
    d = pd.concat([d, pd.DataFrame(np.nan, index=d.index, columns=miss)], axis=1)
    num = [c for c in d.columns if c not in ("league", "season", "date", "home", "away")]
    return d.astype({c: float for c in num}).sort_values(["date", "league", "home"]).reset_index(drop=True)


@lru_cache(maxsize=2)
def load(name: str) -> tuple[dict, dict, dict, dict]:
    """(parameters, tree arrays, state, golden)"""
    d = LOCKED / name
    with np.load(d / "trees.npz") as z:
        arrays = {k: z[k] for k in z.files}
    return (json.loads((d / "models.json").read_text(encoding="utf-8")), arrays,
            json.loads(gzip.decompress((d / "state.json.gz").read_bytes())), json.loads((d / "golden.json").read_text(encoding="utf-8")))


def features(wide: pd.DataFrame, state: dict, P0: dict) -> pd.DataFrame:
    """Pre-match features of the matches the locked state has not seen. The state is read from the file every time."""
    last = wide["league"].map({k: pd.Timestamp(v) for k, v in state["last_match"].items()})
    new = wide[last.notna() & (wide["date"] > last)].sort_values(["date", "league", "home"]).reset_index(drop=True)
    s = (rd.FeatureState.from_dict(state["features"]), ratings.RatingState.from_dict(state["ratings"]))
    return ratings.prepare(new, s, tuple(P0["pseudo_xg"]))


def tree_inputs(team: np.ndarray, dyn: np.ndarray) -> np.ndarray:
    L = np.log(np.clip(np.where(np.isfinite(dyn), dyn, 1 / dyn.shape[1]), 1e-4, 1))
    return np.hstack([team, L[:, 1:] - L[:, :1]])


def _logit(m: dict, X: np.ndarray, off: np.ndarray) -> np.ndarray:
    Z = np.hstack([np.ones((len(X), 1)), (X - np.asarray(m["mean"])) / np.asarray(m["sd"])])
    return rl._soft(off + Z @ np.asarray(m["coef"]))


def static_dixon_coles(f: pd.DataFrame, history: pd.DataFrame, setting: dict) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """One fit per league and week on matches before that Monday. NaN where a team has no earlier match in the league."""
    lam, mu, rho = (np.full(len(f), np.nan) for _ in range(3))
    monday = (f["date"] - pd.to_timedelta(f["date"].dt.weekday, unit="D")).dt.normalize()
    h, a = f["home"].to_numpy(), f["away"].to_numpy()
    past = {lg: g for lg, g in history.groupby("league")}
    for (lg, t), ix in f.groupby([f["league"], monday]).indices.items():
        fit = fit_dixon_coles(past[lg], t, **setting) if lg in past else None
        for i in ix if fit is not None else ():
            e = fit.expected_goals(h[i], a[i])
            if e is not None:
                lam[i], mu[i], rho[i] = e[0], e[1], fit.rho
    return lam, mu, rho


def information(f: pd.DataFrame, avg: np.ndarray, model: dict) -> np.ndarray:
    """The expected closing price of probability_engine/football/closing_model.py, with the coefficients of the lock."""
    B = {b: rd.fair(f, c) for b, c in cm.BOOKS.items()}
    r = f[["o_max_1", "o_max_x", "o_max_2"]].to_numpy(dtype=float) / f[["o_avg_1", "o_avg_x", "o_avg_2"]].to_numpy(dtype=float)
    ok = np.isfinite(avg[:, 0]) & (sum(np.isfinite(x[:, 0]).astype(int) for x in B.values()) >= cm.MIN_BOOKS)
    out = np.full(avg.shape, np.nan)
    if ok.any():
        out[ok] = cm.apply(model, avg[ok], cm.feature_matrix(avg[ok], {b: x[ok] for b, x in B.items()}, np.nan_to_num(r[ok], nan=1.0)))
    return out


def predict(f: pd.DataFrame, history: pd.DataFrame, P0: dict, arrays: dict) -> dict[str, dict[str, np.ndarray]]:
    """market -> model -> probabilities, one row per row of f. NaN where a model has no opinion. `market` is the benchmark: the
    de-vigged average price before the match."""
    out: dict = {}
    team = f[study.cols(study.TEAM)].to_numpy(dtype=float)
    full = np.isfinite(team).all(1)
    H, A = study.dynamic_design(f)
    dl, dm, dr = static_dixon_coles(f, history, P0["dixon_coles"])
    has_dc = np.isfinite(dl)
    for m, K in (("1x2", 3), ("ou25", 2)):
        p, blank = P0["markets"][m], lambda: np.full((len(f), K), np.nan)
        avg = rd.fair(f, "avg", m)
        q: dict[str, np.ndarray] = {"market": avg, "dixon_coles": blank(), "elo": blank(), "ensemble": blank(), "market_plus_model": blank()}
        if has_dc.any():
            q["dixon_coles"][has_dc] = study.to_market(study.sd.score_matrices(dl[has_dc], dm[has_dc], "dixon_coles", dr[has_dc]), m)
        if full.any():
            zero = np.zeros((int(full.sum()), K))
            q["elo"][full] = _logit(p["elo"], f.loc[full, p["elo"]["columns"]].to_numpy(dtype=float), zero)
            d = p["dynamic"]
            dyn = study.to_market(study.sd.score_matrices(study.poisson_rates(H[full], d), study.poisson_rates(A[full], d), "dixon_coles", d["rho"]), m)
            X = tree_inputs(team[full], dyn)
            member = {"dynamic": dyn, "logistic": _logit(p["logistic"], team[full], zero)}
            for k in p["ensemble"]["trees"]:
                member[k] = trees.predict({a: arrays[f"{m}_{k}_{a}"] for a in ("root", "feature", "thr", "left", "right", "value")}, X, k)
            G = np.stack([np.log(np.clip(member[n], 1e-9, 1)) for n in p["ensemble"]["members"]])
            q["ensemble"][full] = rl._soft(np.tensordot(np.asarray(p["ensemble"]["weights"]), G, 1))
        both = full & np.isfinite(avg[:, 0])
        if both.any():
            q["market_plus_model"][both] = _logit(p["market_plus_model"], team[both], np.log(np.clip(avg[both], 1e-9, 1)))
        if m == "1x2":
            q["market_plus_information"] = information(f, avg, P0["closing"])
        out[m] = q
    return out
