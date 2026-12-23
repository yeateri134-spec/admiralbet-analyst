"""Why H10 failed its confirmation. Descriptive only: the rule, its thresholds and its published result are not changed, and nothing
found here can validate it (the same matches have been seen already).

python -m app.research.quant.h10_forensics --features ../data/research/quant_features.pkl --out ../data/research/h10_forensics.json"""
from __future__ import annotations

import argparse
import json

import numpy as np
import pandas as pd

from ...backtesting.metrics import block_bootstrap_means
from ...value_detection.devig import devig_multiplicative, devig_shin
from .. import residual_data as rd
from .. import residual_lab as rl
from . import price_rule as H
from .study import PIN_UNRELIABLE

BANDS, LABELS = [1, 1.8, 2.5, 4, 7, 1000], ["under 1.8", "1.8-2.5", "2.5-4", "4-7", "over 7"]
N_BOOT, N_SIM, SEED = 4000, 4000, 20261223
SIDE = ("home", "draw", "away")


# ------------------------------------------------------------------------------------------------ helpers
def ci(x: np.ndarray, wk: np.ndarray, seed: int = SEED) -> dict:
    ok = np.isfinite(x)
    x, wk = np.asarray(x, float)[ok], np.asarray(wk)[ok]
    if len(x) < 20:
        return {"n": int(len(x)), "mean": float(x.mean()) if len(x) else None}
    m = block_bootstrap_means(x, wk, n_boot=N_BOOT, seed=seed)
    return {"n": int(len(x)), "mean": float(x.mean()), "ci95": [float(v) for v in np.percentile(m, [2.5, 97.5])]}


def pnl(q: pd.DataFrame) -> np.ndarray:
    return np.where(q["won"], q["odds"] - 1.0, -1.0)


def line(q: pd.DataFrame) -> dict:
    """Yield, CLV and the value the rule claimed, on the same bets."""
    if not len(q):
        return {"bets": 0}
    y = ci(pnl(q), q["wk"])
    c = ci(q["clv"].to_numpy(), q["wk"])
    return {"bets": len(q), "matches": int(q["match"].nunique()), "yield": y["mean"], "yield_ci95": y.get("ci95"), "clv": c["mean"],
            "clv_ci95": c.get("ci95"), "claimed_ev": float((q["odds"] * q["p"] - 1).mean()), "won": float(q["won"].mean()),
            "expected_won": float(q["p"].mean())}


def phases(q: pd.DataFrame) -> dict[str, pd.DataFrame]:
    return {ph: q[q["season"].isin(ss)] for ph, ss in H.PHASES.items()}


def at(d: pd.DataFrame, col: str, q: pd.DataFrame) -> np.ndarray:
    """Value of e.g. 'o_{book}_{s}' for every bet, by its match, bookmaker and selection."""
    out = np.full(len(q), np.nan)
    m, k, b = q["match"].to_numpy(), q["sel"].to_numpy(), q["book"].to_numpy()
    for book in np.unique(b) if "{book}" in col else [None]:
        r = np.flatnonzero(b == book) if book is not None else np.arange(len(q))
        names = [col.format(book=book, s=s) for s in H.SEL]
        out[r] = d[names].to_numpy(dtype=float)[m[r], k[r]]
    return out


# ------------------------------------------------------------------------------------------------ 1-2: stale and unaligned prices
def staleness(d: pd.DataFrame, q: pd.DataFrame) -> dict:
    """Who moved until kick-off, the bookmaker or the market? Closing prices of single bookmakers exist since 2019/20.
    gap = log(price * fair probability of the reference). A price that is only late falls to the market; the market does not come to it."""
    q = q[q["season"].isin(H.PHASES["confirmation"])]
    close = at(d, "c_{book}_{s}", q)
    ref = np.full(len(q), np.nan)
    F0, F1 = ({b: rd.fair(d, b, closing=c) for b in [*rd.BOOKS, "pinnacle"]} for c in (False, True))
    m, k, b = q["match"].to_numpy(), q["sel"].to_numpy(), q["book"].to_numpy()
    now = np.full(len(q), np.nan)
    for book in np.unique(b):
        r = np.flatnonzero(b == book)
        now[r], ref[r] = H.references(F0, book)["A"][m[r], k[r]], H.references(F1, book)["A"][m[r], k[r]]
    ok = np.isfinite(close) & np.isfinite(ref) & np.isfinite(now)
    q, close, ref, now = q[ok], close[ok], ref[ok], now[ok]
    book_moved, market_moved = np.log(q["odds"].to_numpy() / close), np.log(ref / now)
    g0, g1 = np.log(q["odds"].to_numpy() * now), np.log(close * ref)
    # what the same bookmaker usually gives on the same kind of price: its margin, measured on all matches of the phase
    base0, base1, usual, cut = (np.empty(len(q)) for _ in range(4))
    conf = d["season"].isin(H.PHASES["confirmation"]).to_numpy()
    band = pd.cut(q["odds"], BANDS, labels=False).to_numpy()
    for book in np.unique(q["book"]):
        for base, F, pre in ((base0, F0, "o"), (base1, F1, "c")):
            O = d.loc[conf, [f"{pre}_{book}_{s}" for s in H.SEL]].to_numpy(dtype=float)
            R = H.references(F, book)["A"][conf]
            g, bb = np.log(O * R).ravel(), pd.cut(O.ravel(), BANDS, labels=False)
            for i in range(len(LABELS)):
                r = (q["book"].to_numpy() == book) & (band == i)
                if r.any():
                    base[r] = np.nanmedian(g[bb == i])
        O, C = (d.loc[conf, [f"{pre}_{book}_{s}" for s in H.SEL]].to_numpy(dtype=float).ravel() for pre in ("o", "c"))
        both, bb = np.isfinite(O) & np.isfinite(C), pd.cut(O, BANDS, labels=False)
        for i in range(len(LABELS)):
            r = (q["book"].to_numpy() == book) & (band == i)
            if r.any():
                usual[r], cut[r] = np.log(O / C)[both & (bb == i)].mean(), (C < O)[both & (bb == i)].mean()
    x0, x1 = g0 - base0, g1 - base1
    late = pnl(q.assign(odds=close))
    return {"bets": int(len(q)), "gap_at_bet": float(x0.mean()), "gap_at_close": float(x1.mean()), "share_closed": float(1 - x1.mean() / x0.mean()),
            "book_moved": ci(book_moved, q["wk"]), "market_moved": ci(market_moved, q["wk"]),
            "book_cut_its_price": float((close < q["odds"].to_numpy()).mean()), "usual_book_moved": float(usual.mean()), "usual_cut": float(cut.mean()), "yield_at_own_close": ci(late, q["wk"]),
            "yield_at_bet": ci(pnl(q), q["wk"]), "odds_at_bet": float(q["odds"].mean()), "odds_at_close": float(close.mean())}


def alignment(d: pd.DataFrame, q: pd.DataFrame) -> dict:
    """The file also has the highest price of the market. A single price above it was not taken at the same time (or is an error)."""
    top, out = at(d, "o_max_{s}", q), {}
    above = q["odds"].to_numpy() > top * 1.0001
    for ph, ss in H.PHASES.items():
        r = q["season"].isin(ss).to_numpy()
        dd = d[d["season"].isin(ss)]
        n = a = 0
        for b in rd.BOOKS:
            O, M = dd[[f"o_{b}_{s}" for s in H.SEL]].to_numpy(dtype=float), dd[[f"o_max_{s}" for s in H.SEL]].to_numpy(dtype=float)
            v = np.isfinite(O) & np.isfinite(M)
            n, a = n + int(v.sum()), a + int((O[v] > M[v] * 1.0001).sum())
        out[ph] = {"all_prices_above_max": a / n if n else None, "bets_above_max": float(above[r].mean()), "above": line(q[r & above]), "not_above": line(q[r & ~above]),
                   "share_of_clv_from_above": float(np.nansum(q["clv"][r & above]) / np.nansum(q["clv"][r]))}
    day = pd.to_datetime(q["date"]).dt.dayofweek.map({4: "Friday", 5: "Saturday", 6: "Sunday", 0: "Monday"}).fillna("Tuesday-Thursday")
    out["weekday"] = {ph: {k: line(g) for k, g in x.groupby(day.loc[x.index])} for ph, x in phases(q).items()}
    return out


def book_total(d: pd.DataFrame, q: pd.DataFrame) -> dict:
    """Sum of 1/price of the offering bookmaker on the matches of the bets, next to its usual sum. A much lower sum on one selection
    alone looks like a typing error or a price from another time."""
    out = {}
    for ph, x in phases(q).items():
        ss, tot, usual, only = H.PHASES[ph], [], [], []
        for b, g in x.groupby("book"):
            O = d[[f"o_{b}_{s}" for s in H.SEL]].to_numpy(dtype=float)
            T = (1 / O).sum(1)
            u = np.nanmedian(T[d["season"].isin(ss).to_numpy()])
            t = T[g["match"].to_numpy()]
            tot.append(t)
            usual.append(np.full(len(g), u))
            only.append(t < u - 0.02)
        out[ph] = {"sum_on_bets": float(np.concatenate(tot).mean()), "usual_sum": float(np.concatenate(usual).mean()),
                   "below_100": float((np.concatenate(tot) < 1).mean()), "two_points_below_usual": float(np.concatenate(only).mean())}
    return out


# ------------------------------------------------------------------------------------------------ 3-5: concentration
def groups(q: pd.DataFrame, key, seed: int = SEED, n_perm: int = 2000) -> dict:
    """Result per group, the result without each group, and whether the groups differ more than chance (labels shuffled between bets)."""
    k = pd.Series(np.asarray(key), index=q.index)
    x = pnl(q)
    per = {str(g): line(q[k == g]) for g in sorted(k.dropna().unique(), key=str)}
    without = {g: float(x[(k.astype(str) != g).to_numpy()].mean()) for g in per if (k.astype(str) != g).any()}

    lab = pd.factorize(k)[0]
    size = np.bincount(lab)

    def spread(z):
        return float((size * (np.bincount(z, x) / size - x.mean()) ** 2).sum())
    rng, obs = np.random.default_rng(seed), spread(lab)
    p = (1 + sum(spread(rng.permutation(lab)) >= obs for _ in range(n_perm))) / (n_perm + 1)
    top = max(per, key=lambda g: per[g]["bets"])
    return {"groups": per, "largest": top, "largest_share": per[top]["bets"] / len(q), "without": without, "p_groups_differ": float(p),
            "yield": float(x.mean())}


def few_events(q: pd.DataFrame) -> dict:
    x = np.sort(pnl(q))[::-1]
    out = {"bets": len(x), "winners": int((x > 0).sum()), "profit_units": float(x.sum())}
    for n in (5, 10, 25, 50):
        out[f"yield_without_best_{n}"] = float(x[n:].mean()) if len(x) > n else None
    long = q["odds"] > 7
    out["over_7"] = {"bets": int(long.sum()), "profit_units": float(pnl(q[long]).sum())}
    s = pd.Series(pnl(q), index=q["season"].to_numpy()).groupby(level=0)
    out["season_yield"], out["seasons_in_profit"] = {k: float(v) for k, v in s.mean().items()}, f"{int((s.sum() > 0).sum())} of {s.ngroups}"
    return out


def odds_bands(d: pd.DataFrame, bets: dict[str, pd.DataFrame]) -> dict:
    out = {"bets": {v: {ph: {str(b): line(g) for b, g in x.groupby(pd.cut(x["odds"], BANDS, labels=LABELS), observed=True)} for ph, x in phases(q).items()}
                    for v, q in bets.items()}}
    # every selection of every match (no rule): does the fair price promise too much on long odds, and is it the margin method?
    O = d[["o_avg_1", "o_avg_x", "o_avg_2"]].to_numpy(dtype=float)
    r = np.isfinite(O).all(1) & d["hg"].notna().to_numpy()
    r[r] &= O[r].max(1) > 7
    O, y, wk = O[r], d["y"].to_numpy()[r].astype(int), rl.weeks(d["date"])[r]
    P = {"power": rd.devig(O), "shin": np.array([devig_shin(list(o)) for o in O]), "multiplicative": np.array([devig_multiplicative(list(o)) for o in O])}
    i, k = np.nonzero(O > 7)
    won = (y[i] == k).astype(float)
    out["all_selections_over_7"] = {"n": len(i), "won": float(won.mean()), **{m: {"expected": float(p[i, k].mean()), "won_minus_expected": ci(won - p[i, k], wk[i])}
                                                                             for m, p in P.items()}}
    return out


# ------------------------------------------------------------------------------------------------ 6-8: luck, optimism, selection
def closing_as_truth(d: pd.DataFrame, bets: dict[str, pd.DataFrame], rng_seed: int = SEED) -> dict:
    """The matches are played again N_SIM times with the probabilities of the closing Pinnacle price (bets of one match share the result).
    First as they are, then with 1/odds for every bet, so that no bet has any value. What did discovery and confirmation look like if one of them were true?"""
    pin = rd.fair(d, "pinnacle", closing=True)
    rng, sims = np.random.default_rng(rng_seed), {}
    keep = {v: q[np.isfinite(q["clv"].to_numpy())] for v, q in bets.items()}
    for v in keep:
        for ph in H.PHASES:
            sims[(v, ph)] = np.empty((2, N_SIM))
    idx = np.flatnonzero(np.isfinite(pin).all(1))
    pos = np.full(len(d), -1)
    pos[idx] = np.arange(len(idx))
    c1, c2 = pin[idx, 0], pin[idx, :2].sum(1)
    mid = (c1 + c2) / 2
    parts = {(v, ph): (pos[x["match"].to_numpy()], x["sel"].to_numpy(), x["odds"].to_numpy())
             for v, q in keep.items() for ph, x in phases(q).items()}
    for s in range(N_SIM):
        u = rng.random(len(idx))
        k = (u > c1).astype(int) + (u > c2)
        for key, (m, sel, odds) in parts.items():
            sims[key][0, s] = ((k[m] == sel) * odds).mean() - 1
            w = u[m]                                    # the same place on the line home - draw - away, but exactly 1/odds wide
            hit = np.where(sel == 0, w < 1 / odds, np.where(sel == 2, w > 1 - 1 / odds, np.abs(w - mid[m]) < 0.5 / odds))
            sims[key][1, s] = (hit * odds).mean() - 1
    out = {}
    for v, q in keep.items():
        x = phases(q)
        seen = {ph: float(pnl(x[ph]).mean()) for ph in H.PHASES}
        diff = seen["discovery"] - seen["confirmation"]
        out[v] = {"seen": seen, "clv": {ph: float(x[ph]["clv"].mean()) for ph in H.PHASES}}
        for i, name in enumerate(("if_the_closing_price_is_right", "if_there_is_no_value")):
            D, C = sims[(v, "discovery")][i], sims[(v, "confirmation")][i]
            out[v][name] = {"discovery_mean": float(D.mean()), "discovery_90": [float(a) for a in np.percentile(D, [5, 95])],
                            "p_discovery_at_least_seen": float((D >= seen["discovery"]).mean()), "confirmation_mean": float(C.mean()),
                            "confirmation_90": [float(a) for a in np.percentile(C, [5, 95])], "p_confirmation_at_most_seen": float((C <= seen["confirmation"]).mean()),
                            "p_drop_at_least_seen": float((D - C >= diff).mean())}
    best = np.max([sims[(v, "discovery")][1] for v in keep], axis=0)
    out["best_of_three_without_value"] = {"mean": float(best.mean()), "p95": float(np.percentile(best, 95)),
                                          "p_at_least_seen": float((best >= max(out[v]["seen"]["discovery"] for v in keep)).mean())}
    return out


def closing_calibration(d: pd.DataFrame, bets: dict[str, pd.DataFrame]) -> dict:
    """Did these selections win as often as the closing Pinnacle price says? If less, the closing price is too high on them and the CLV
    promises more than money."""
    pin, out = rd.fair(d, "pinnacle", closing=True), {}
    for v, q in bets.items():
        p = pin[q["match"].to_numpy(), q["sel"].to_numpy()]
        e = q["won"].to_numpy(dtype=float) - p
        r = pnl(q) - q["clv"].to_numpy()
        out[v] = {ph: {"won_minus_closing": ci(e[q["season"].isin(ss).to_numpy()], q["wk"][q["season"].isin(ss)]),
                       "yield_minus_clv": ci(r[q["season"].isin(ss).to_numpy()], q["wk"][q["season"].isin(ss)])} for ph, ss in H.PHASES.items()}
        out[v]["both"] = {"won_minus_closing": ci(e, q["wk"]), "yield_minus_clv": ci(r, q["wk"])}
    return out


def selection(d: pd.DataFrame, bets: dict[str, pd.DataFrame]) -> dict:
    """What the choice itself does: how much of the claimed value is left at the close, the excluded values over 15 %, the bookmakers that
    exist in both phases, and Pinnacle after the warning of the source."""
    out: dict = {"claimed_value_left_at_close": {v: {ph: float(x["clv"].mean() / (x["odds"] * x["p"] - 1).mean()) for ph, x in phases(q).items()} for v, q in bets.items()}}
    F = {b: rd.fair(d, b) for b in [*rd.BOOKS, "pinnacle"]}
    pin, y, wk, seas, rows = rd.fair(d, "pinnacle", closing=True), d["y"].to_numpy(dtype=int), rl.weeks(d["date"]), d["season"].to_numpy(), []
    top = d[[f"o_max_{s}" for s in H.SEL]].to_numpy(dtype=float)
    for b in rd.BOOKS:
        O, R = d[[f"o_{b}_{s}" for s in H.SEL]].to_numpy(dtype=float), H.references(F, b)["A"]
        i, k = np.nonzero(np.nan_to_num(O * R - 1, nan=-1) > H.MAX_EV)
        rows.append(pd.DataFrame({"odds": O[i, k], "won": y[i] == k, "p": R[i, k], "clv": O[i, k] * pin[i, k] - 1, "wk": wk[i], "season": seas[i], "match": i,
                                  "above": O[i, k] > top[i, k] * 1.0001}))
    big = pd.concat(rows)
    out["excluded_over_15"] = {**line(big), "above_max": float(big["above"].mean())}
    both = [b for b in rd.BOOKS if all(d.loc[d["season"].isin(ss), f"o_{b}_1"].notna().mean() > 0.4 for ss in H.PHASES.values())]
    out["bookmakers_in_both_phases"] = {"books": both, **{v: {ph: line(x) for ph, x in phases(q[q["book"].isin(both)]).items()} for v, q in bets.items()}}
    late = {v: q[q["season"].isin(H.PHASES["confirmation"])] for v, q in bets.items()}
    out["pinnacle_warning"] = {"date": str(pd.Timestamp(PIN_UNRELIABLE).date()), **{v: {"before": line(q[q["date"] < PIN_UNRELIABLE]), "since": line(q[q["date"] >= PIN_UNRELIABLE])}
                                                                                 for v, q in late.items()}}
    out["bets_per_1000_prices"] = {v: {ph: 1000 * len(x) / sum(int(d.loc[d["season"].isin(H.PHASES[ph]), f"o_{b}_1"].notna().sum()) for b in rd.BOOKS)
                                       for ph, x in phases(q).items()} for v, q in bets.items()}
    return out


def goals_market(d: pd.DataFrame) -> dict:
    """The same rule on over/under 2.5 where the files allow it: Bet365 against Pinnacle, 2019/20 to 2024/25. H10 itself is 1X2 only."""
    x = d[d["season"].isin(H.PHASES["confirmation"]) & (d["date"] < PIN_UNRELIABLE)].reset_index(drop=True)
    O, R, C = x[["o_b365_o", "o_b365_u"]].to_numpy(dtype=float), rd.fair(x, "pinnacle", "ou25"), rd.fair(x, "pinnacle", "ou25", closing=True)
    i, k = H.picks(O, R, H.PRIMARY)
    won = (x["hg"] + x["ag"]).to_numpy()[i] > 2.5
    return line(pd.DataFrame({"odds": O[i, k], "won": won == (k == 0), "p": R[i, k], "clv": O[i, k] * C[i, k] - 1, "wk": rl.weeks(x["date"])[i], "match": i}))


def analyse(d: pd.DataFrame, only: set[str] | None = None) -> dict:
    d = d[d["hg"].notna()].reset_index(drop=True)
    bets = H.collect(d, H.PRIMARY)
    want = lambda k: only is None or k in only
    out: dict = {"hypothesis": "H10", "rule": "unchanged", "dataset_sha256": rd.dataset_fingerprint(d), "status": "NOT VALIDATED",
                 "published": {v: {ph: line(x) for ph, x in phases(q).items()} for v, q in bets.items()}}
    if want("stale"):
        out["stale"] = {v: staleness(d, q) for v, q in bets.items()}
        out["alignment"] = {v: alignment(d, q) for v, q in bets.items()}
        out["book_total"] = {v: book_total(d, q) for v, q in bets.items()}
        out["closing_calibration"] = closing_calibration(d, bets)
    if want("groups"):
        for name, key in (("bookmakers", "book"), ("leagues", "league"), ("side", "sel")):
            out[name] = {v: {ph: groups(x, x[key] if key != "sel" else x["sel"].map(dict(enumerate(SIDE)))) for ph, x in phases(q).items()} for v, q in bets.items()}
        out["goals_market"] = goals_market(d)
    if want("odds"):
        out["odds"] = odds_bands(d, bets)
        out["few_events"] = {v: {ph: few_events(x) for ph, x in phases(q).items()} for v, q in bets.items()}
        out["selection"] = selection(d, bets)
    if want("luck"):
        out["luck"] = closing_as_truth(d, bets)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--features", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--only", nargs="*", choices=["stale", "groups", "odds", "luck"])
    a = ap.parse_args(argv)
    r = analyse(pd.read_pickle(a.features), set(a.only) if a.only else None)
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(r, f, indent=1)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
