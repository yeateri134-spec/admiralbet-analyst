"""M2: are the outcomes of DIFFERENT matches correlated?

A ticket wins only if every leg wins. If leg outcomes are positively correlated the product of their
probabilities understates the joint probability; if negatively, it overstates it. This study measures the
correlation of outcome residuals between pairs of matches, separately for
* same_league_same_day   (common factors: weather, referee instructions, the round's context),
* cross_league_same_day  (different leagues, same date),
* same_league_near_days  (same league, 1 to 7 days apart, no team in both matches), and
* cross_league_near_days (different leagues, 1 to 7 days apart).
Pairs that share a team are measured too (shared_team_near_days), only for information: a ticket never combines them.
Matches further apart than 7 days are NOT measured.

Residual of a selection s in match i: z = (y - p) / sqrt(p (1 - p)), with y the outcome (1/0) and p the
de-vigged CLOSING market probability (Pinnacle closing, else Bet365 closing; power method). The statistic for a
pair of selection types (a, b) is the mean of z_a(i) * z_b(j) over all ordered pairs of different matches i, j in
the relation: a residual correlation ("phi"). Its 95% interval comes from a weekly block bootstrap (all pairs
of a week are resampled together; for matches on different days blocks of four weeks, by the earlier match).

Selection types: H (home win), D (draw), A (away win), O25 / U25 (over / under 2.5 goals), 1X, 12, X2 (double chance).
The residual of an opposite is the same number with the other sign: U25 = -O25, X2 = -H, 12 = -D, 1X = -A.
Other markets are NOT measured; the ticket builder treats them as "no evidence" and does not combine them.

Usage (from backend/):  python -m app.research.correlation_study [--out FILE]
"""
from __future__ import annotations

import argparse
import itertools
import json

import numpy as np
import pandas as pd

from ..value_detection.devig import fair_matrix

TYPES = ("H", "D", "A", "O25")
OPPOSITE = {"U25": "O25", "X2": "H", "12": "D", "1X": "A"}        # selection -> the measured type it is the exact opposite of
ALL_TYPES = TYPES + tuple(OPPOSITE)
RELATIONS = ("same_league_same_day", "cross_league_same_day", "same_league_near_days", "cross_league_near_days")
VERSION = 2                       # 2: matches on different days and double chance are measured
NEAR_DAYS = 7
METHOD = "power"
N_BOOT = 2000
MIN_PAIRS = 1000


def selection_type(market: str, selection: str, line) -> str | None:
    """Maps a selection to a measured residual type (None = not measured)."""
    if market == "1X2":
        return {"1": "H", "X": "D", "2": "A"}.get(selection)
    if market == "DC":
        return selection if selection in OPPOSITE else None
    if market == "OU" and line is not None and abs(float(line) - 2.5) < 1e-9:
        return {"O": "O25", "U": "U25"}.get(selection)
    return None


def _closing_probs(df: pd.DataFrame) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """1X2 and over-2.5 fair probabilities from closing prices, Pinnacle first, then Bet365."""
    P = np.full((len(df), 3), np.nan)
    po = np.full(len(df), np.nan)
    src = np.full(len(df), "", dtype=object)
    for name, c1, co in (("pinnacle_closing", ("pinc_1", "pinc_x", "pinc_2"), ("pinc_o25", "pinc_u25")),
                         ("bet365_closing", ("bkc_1", "bkc_x", "bkc_2"), ("bkc_o25", "bkc_u25"))):
        if not all(c in df.columns for c in c1 + co):
            continue
        Q, _ = fair_matrix(df[list(c1)].to_numpy(float), METHOD)
        R, _ = fair_matrix(df[list(co)].to_numpy(float), METHOD)
        take = ~np.isfinite(P).all(axis=1) & np.isfinite(Q).all(axis=1) & np.isfinite(R).all(axis=1)
        P[take], po[take], src[take] = Q[take], R[take, 0], name
    return P, po, src


def residuals(df: pd.DataFrame) -> pd.DataFrame:
    df = df.dropna(subset=["hg", "ag"]).copy()
    P, po, src = _closing_probs(df)
    ok = np.isfinite(P).all(axis=1) & np.isfinite(po)
    df, P, po, src = df[ok].copy(), P[ok], po[ok], src[ok]
    y = {"H": (df["hg"] > df["ag"]).to_numpy(float), "D": (df["hg"] == df["ag"]).to_numpy(float),
         "A": (df["hg"] < df["ag"]).to_numpy(float), "O25": ((df["hg"] + df["ag"]) > 2.5).to_numpy(float)}
    p = {"H": P[:, 0], "D": P[:, 1], "A": P[:, 2], "O25": po}
    for t in TYPES:
        df[f"z_{t}"] = (y[t] - p[t]) / np.sqrt(p[t] * (1 - p[t]))
    df["prob_source"] = src
    df["day"] = pd.to_datetime(df["date"]).dt.strftime("%Y-%m-%d")
    df["week"] = pd.to_datetime(df["date"]).dt.to_period("W").astype(str)
    return df


def _pair_sums(df: pd.DataFrame, keys: list[str]) -> pd.DataFrame:
    """Per group (keys) and per pair of types: sum over ordered pairs i != j of z_a(i) z_b(j), and the number
    of ordered pairs n(n-1). Returned per week so the bootstrap can resample weeks."""
    g = df.groupby(keys + ["week"]) if "week" not in keys else df.groupby(keys)
    agg = {f"S_{t}": (f"z_{t}", "sum") for t in TYPES}
    agg["n"] = ("z_H", "size")
    out = g.agg(**agg)
    for a, b in itertools.combinations_with_replacement(TYPES, 2):
        df[f"_p_{a}_{b}"] = df[f"z_{a}"] * df[f"z_{b}"]
    prods = g[[f"_p_{a}_{b}" for a, b in itertools.combinations_with_replacement(TYPES, 2)]].sum()
    out = out.join(prods)
    res = pd.DataFrame(index=out.index)
    res["pairs"] = out["n"] * (out["n"] - 1)
    for a, b in itertools.combinations_with_replacement(TYPES, 2):
        res[f"{a}|{b}"] = out[f"S_{a}"] * out[f"S_{b}"] - out[f"_p_{a}_{b}"]
    return res.reset_index()


def _estimate(week_sums: pd.DataFrame, cols: list[str], seed: int) -> dict:
    W = week_sums.groupby("week")[["pairs"] + cols].sum()
    W = W[W["pairs"] > 0]
    out = {}
    if W.empty:
        return {c: {"phi": None, "ci95": None, "n_pairs": 0} for c in cols}
    rng = np.random.default_rng(seed)
    pick = rng.integers(0, len(W), (N_BOOT, len(W)))
    cnt = W["pairs"].to_numpy(float)
    den = cnt[pick].sum(axis=1)
    for c in cols:
        s = W[c].to_numpy(float)
        boot = s[pick].sum(axis=1) / den
        lo, hi = np.percentile(boot, [2.5, 97.5])
        n_pairs = int(cnt.sum() / 2)
        out[c] = {"phi": float(s.sum() / cnt.sum()), "ci95": [float(lo), float(hi)], "n_pairs": n_pairs,
                  "n_weeks": int(len(W)), "sufficient": n_pairs >= MIN_PAIRS}
    return out


def _near_days(df: pd.DataFrame, by_league: bool) -> pd.DataFrame:
    """Sums over pairs of matches 1 to NEAR_DAYS days apart, per block of four weeks of the earlier match. For a pair of types
    both directions are counted (type a in the earlier match and b in the later one, and the other way round)."""
    z = [f"z_{t}" for t in TYPES]
    d = df.assign(_d=pd.to_datetime(df["date"]).dt.normalize(), _one=1.0)
    out = []
    for _, g in (d.groupby("league", sort=False) if by_league else [(None, d)]):
        x = g.groupby("_d")[z + ["_one"]].sum()
        x = x.reindex(pd.date_range(x.index.min(), x.index.max()), fill_value=0.0)
        v = x.to_numpy()
        c = np.vstack([np.zeros((1, v.shape[1])), np.cumsum(v, axis=0)])
        i = np.arange(len(v))
        ahead = c[np.minimum(i + 1 + NEAR_DAYS, len(v))] - c[np.minimum(i + 1, len(v))]        # sums of the next NEAR_DAYS days
        out.append(_block_frame(x.index, v[:, :-1], ahead[:, :-1], 2 * v[:, -1] * ahead[:, -1]))
    return pd.concat(out).groupby("week").sum().reset_index()


def _block_frame(day, first: np.ndarray, second: np.ndarray, pairs) -> pd.DataFrame:
    res = pd.DataFrame({"week": (pd.DatetimeIndex(day) - pd.Timestamp("2000-01-03")).days // 28, "pairs": np.asarray(pairs, dtype=float)})
    for (i, a), (j, b) in itertools.combinations_with_replacement(enumerate(TYPES), 2):
        res[f"{a}|{b}"] = first[:, i] * second[:, j] + first[:, j] * second[:, i]
    return res


def _shared_team(df: pd.DataFrame) -> pd.DataFrame:
    """The same sums for pairs of one league in which a team plays both matches (each pair once)."""
    d = df.reset_index(drop=True)
    day = pd.to_datetime(d["date"]).dt.normalize()
    long = pd.concat([pd.DataFrame({"league": d["league"], "team": d[t], "day": day, "i": d.index}) for t in ("home", "away")]).sort_values(["league", "team", "day"])
    pairs = set()
    g = long.groupby(["league", "team"], sort=False)
    for lag in range(1, NEAR_DAYS + 1):
        later, when = g["i"].shift(-lag), g["day"].shift(-lag)
        gap = (when - long["day"]).dt.days
        ok = (gap >= 1) & (gap <= NEAR_DAYS)
        if not ok.any():
            break
        pairs |= set(zip(long["i"][ok], later[ok].astype(int)))
    ij = np.array(sorted(pairs), dtype=int).reshape(-1, 2)
    z = d[[f"z_{t}" for t in TYPES]].to_numpy()
    return _block_frame(day.iloc[ij[:, 0]], z[ij[:, 0]], z[ij[:, 1]], np.full(len(ij), 2.0)).groupby("week").sum().reset_index()


def _minus(a: pd.DataFrame, b: pd.DataFrame) -> pd.DataFrame:
    a, b = a.set_index("week"), b.set_index("week")
    return (a - b.reindex(a.index, fill_value=0)).reset_index()


def _with_opposites(table: dict) -> dict:
    """Adds pairs that involve an exact opposite (its residual has the other sign) and both orders of every pair."""
    full = {}
    for key, v in table.items():
        a, b = key.split("|")
        full[f"{a}|{b}"] = full[f"{b}|{a}"] = v
    for a in ALL_TYPES:
        for b in ALL_TYPES:
            base = full[f"{OPPOSITE.get(a, a)}|{OPPOSITE.get(b, b)}"]
            if f"{a}|{b}" in full or base["phi"] is None:
                continue
            sign = -1 if (a in OPPOSITE) != (b in OPPOSITE) else 1
            lo, hi = sorted((sign * base["ci95"][0], sign * base["ci95"][1]))
            full[f"{a}|{b}"] = {**base, "phi": sign * base["phi"], "ci95": [lo, hi],
                                "derived_from": ", ".join(f"{x} = -{OPPOSITE[x]}" for x in sorted({a, b} & set(OPPOSITE)))}
    return dict(sorted(full.items()))


def headline(rel: dict) -> str:
    """One sentence from the numbers: how large the measured dependence is, over all relations and selection types."""
    tab = [v for t in rel.values() for v in t.values() if v["phi"] is not None and v["sufficient"]]
    if not tab:
        return "Not enough pairs of matches to measure a dependence."
    n = sum(t["H|H"]["n_pairs"] for t in rel.values())
    small = max(abs(x) for v in tab for x in v["ci95"]) < 0.02
    return (f"Different matches are {'almost unrelated' if small else 'measurably related'}: the largest measured correlation is {max((v['phi'] for v in tab), key=abs):+.4f}, every 95% "
            f"interval lies between {min(v['ci95'][0] for v in tab):+.4f} and {max(v['ci95'][1] for v in tab):+.4f} ({n:,} pairs).")


def run(df: pd.DataFrame, sport: str = "football", log=print) -> dict:
    r = residuals(df)
    cols = [f"{a}|{b}" for a, b in itertools.combinations_with_replacement(TYPES, 2)]
    log(f"  correlation study: {len(r)} matches with closing prices")
    same = _pair_sums(r, ["day", "league"])
    allday = _pair_sums(r, ["day"])
    # cross-league = all same-day pairs minus same-league pairs (summed per week)
    s_w = same.groupby("week")[["pairs"] + cols].sum()
    a_w = allday.groupby("week")[["pairs"] + cols].sum()
    cross = (a_w - s_w.reindex(a_w.index, fill_value=0)).reset_index()
    near, shared = _near_days(r, True), _shared_team(r)
    rel = {"same_league_same_day": _with_opposites(_estimate(same, cols, seed=11)),
           "cross_league_same_day": _with_opposites(_estimate(cross, cols, seed=12)),
           "same_league_near_days": _with_opposites(_estimate(_minus(near, shared), cols, seed=13)),
           "cross_league_near_days": _with_opposites(_estimate(_minus(_near_days(r, False), near), cols, seed=14))}
    info = {"shared_team_near_days": _with_opposites(_estimate(shared, cols, seed=15))}
    zz = r[[f"z_{t}" for t in TYPES]].to_numpy()
    summary = {}
    for name, tab in {**rel, **info}.items():
        vals = [v for v in tab.values() if v["phi"] is not None]
        summary[name] = {"max_abs_phi": max(abs(v["phi"]) for v in vals) if vals else None,
                         "min_ci_low": min(v["ci95"][0] for v in vals) if vals else None,
                         "max_ci_high": max(v["ci95"][1] for v in vals) if vals else None,
                         "pairs_with_ci_excluding_zero": sorted({k for k, v in tab.items()
                                                                if v["ci95"][0] > 0 or v["ci95"][1] < 0})}
    return {"study": "correlation", "headline": headline(rel), "version": VERSION, "sport": sport, "near_days": NEAR_DAYS,
            "probabilities": "de-vigged closing prices (Pinnacle closing, else Bet365 closing), power method",
            "statistic": "mean of standardised residual products over ordered pairs of different matches (phi)",
            "ci_method": "weekly block bootstrap (same day), blocks of four weeks (different days)", "n_boot": N_BOOT,
            "data": {"matches": int(len(r)), "leagues": sorted(r["league"].dropna().unique().tolist()),
                     "from": str(pd.to_datetime(r["date"]).min().date()),
                     "to": str(pd.to_datetime(r["date"]).max().date()),
                     "prob_source_counts": {str(k): int(v) for k, v in r["prob_source"].value_counts().items()},
                     "mean_z_squared": [float(x) for x in (zz ** 2).mean(axis=0)]},
            "types": list(ALL_TYPES), "relations": rel, "information_only": info, "summary": summary,
            "use_in_tickets": ("For legs of different matches the ticket builder uses the LOWER bound of the 95% interval, "
                               "capped at 0 (never raises the joint probability), converted to a Gaussian-copula correlation "
                               "at the legs' probabilities. A pair that is not measured is never combined.")}


def main() -> None:
    from ..pipeline.context import load_datasets
    ap = argparse.ArgumentParser()
    ap.add_argument("--out")
    a = ap.parse_args()
    res = run(load_datasets()["football"])
    if a.out:
        with open(a.out, "w") as f:
            f.write(json.dumps(res, indent=1, default=str))
    print(json.dumps({"data": res["data"], "summary": res["summary"]}, indent=1, default=str))


if __name__ == "__main__":
    main()
