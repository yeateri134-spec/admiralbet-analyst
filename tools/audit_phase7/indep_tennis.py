"""Phase 7C: independent re-implementation (no app imports) of the tennis evaluation from the documented spec:
tour-level main draws (Davis/BJK Cup excluded), FiveThirtyEight-style K = 200/(n+5)^0.4, overall + surface Elo blended
50/50, ratings updated after each day, walkovers not rated, retirements at half K, best-of-5 conversion via set
probability. Evaluation: 2019+, walkovers excluded, both players >= 20 prior rated matches. Benchmark: logistic
regression on the log-ranking difference fitted on earlier years only."""
import sys, glob, os
from collections import defaultdict
import numpy as np, pandas as pd
from scipy.optimize import brentq
from sklearn.linear_model import LogisticRegression

D = sys.argv[1]
LEVELS = {"G", "M", "A", "F", "O", "P", "PM", "I", "W"}
RD = {"R128": 0, "R64": 1, "R32": 2, "R16": 3, "QF": 4, "SF": 5, "F": 6, "RR": 2, "BR": 6, "ER": 1}
fr = []
for f in sorted(glob.glob(os.path.join(D, "*_matches_*.csv"))):
    t = os.path.basename(f).split("_")[0]
    x = pd.read_csv(f, low_memory=False)
    x = x[x["tourney_level"].astype(str).isin(LEVELS)]
    bo = x["best_of"].fillna(3).astype(int)
    st = pd.to_datetime(x["tourney_date"].astype(str), format="%Y%m%d", errors="coerce")
    date = st + pd.to_timedelta(x["round"].map(RD).fillna(3) * np.where(bo == 5, 2, 1), unit="D")
    sc = x["score"].astype(str).str.upper()
    kind = np.where(sc.str.contains("W/O") | sc.str.contains("WALKOVER"), "wo",
                    np.where(sc.str.contains("RET"), "ret", np.where(sc.str.contains("DEF"), "def", "ok")))
    fr.append(pd.DataFrame({"date": date, "w": x["winner_name"].astype(str).str.strip(),
                            "l": x["loser_name"].astype(str).str.strip(), "surface": x["surface"], "bo": bo,
                            "wr": pd.to_numeric(x["winner_rank"], errors="coerce"),
                            "lr": pd.to_numeric(x["loser_rank"], errors="coerce"), "kind": kind,
                            "mn": x["match_num"]}).dropna(subset=["date", "surface"]))
df = pd.concat(fr, ignore_index=True).sort_values(["date", "mn"], kind="stable").reset_index(drop=True)
print("tour-level matches:", len(df), df.date.min().date(), "->", df.date.max().date())

E = lambda a, b: 1 / (1 + 10 ** (-(a - b) / 400))
K = lambda n: 200 / (n + 5) ** 0.4
ov = defaultdict(lambda: 1500.0); su = defaultdict(lambda: 1500.0); n = defaultdict(int); ns = defaultdict(int)
P = np.empty(len(df)); NW = np.empty(len(df), int); NL = np.empty(len(df), int)
def bo5(p):
    p = min(max(p, 1e-4), 1 - 1e-4); s = brentq(lambda s: s * s * (3 - 2 * s) - p, 1e-6, 1 - 1e-6)
    return s ** 3 * (10 - 15 * s + 6 * s * s)
for _, day in df.groupby("date", sort=True):
    for i, r in zip(day.index, day.itertuples()):
        ra = 0.5 * ov[r.w] + 0.5 * su[(r.w, r.surface)]; rb = 0.5 * ov[r.l] + 0.5 * su[(r.l, r.surface)]
        p = E(ra, rb); P[i] = bo5(p) if r.bo == 5 else p; NW[i], NL[i] = n[r.w], n[r.l]
    for r in day.itertuples():
        if r.kind == "wo":
            continue
        m = 0.5 if r.kind in ("ret", "def") else 1.0
        e = E(ov[r.w], ov[r.l]); kw, kl = K(n[r.w]) * m, K(n[r.l]) * m
        ov[r.w] += kw * (1 - e); ov[r.l] -= kl * (1 - e)
        e = E(su[(r.w, r.surface)], su[(r.l, r.surface)])
        kw, kl = K(ns[(r.w, r.surface)]) * m, K(ns[(r.l, r.surface)]) * m
        su[(r.w, r.surface)] += kw * (1 - e); su[(r.l, r.surface)] -= kl * (1 - e)
        n[r.w] += 1; n[r.l] += 1; ns[(r.w, r.surface)] += 1; ns[(r.l, r.surface)] += 1
df["p"], df["nw"], df["nl"], df["year"] = P, NW, NL, df.date.dt.year
ok = (df.kind != "wo") & (df.nw >= 20) & (df.nl >= 20)
ev = df[ok & (df.year >= 2019)]
ll = -np.log(np.clip(ev.p, 1e-12, 1))
print(f"eval rows 2019+: {len(ev)}  surface Elo K=200 log loss {ll.mean():.4f}  accuracy {(ev.p > 0.5).mean():.3f}")
# ranking benchmark, fitted on earlier years only (expanding window), random orientation
pool = df[ok]
x = (np.log(pool.lr.fillna(2000)) - np.log(pool.wr.fillna(2000))).to_numpy()
sign = np.random.default_rng(1).choice([-1, 1], len(pool)); X, yb = (x * sign)[:, None], (sign > 0).astype(int)
yrs = pool.year.to_numpy(); pr = np.full(len(pool), np.nan)
for Y in sorted(set(yrs[yrs >= 2019])):
    tr, te = yrs < Y, yrs == Y
    pr[te] = LogisticRegression(max_iter=300).fit(X[tr], yb[tr]).predict_proba(x[te][:, None])[:, 1]
m = yrs >= 2019
llr = -np.log(np.clip(pr[m], 1e-12, 1))
print(f"ranking logistic benchmark: log loss {llr.mean():.4f}  accuracy {(pr[m] > 0.5).mean():.3f}")
d = (ll.to_numpy() - llr)
wk = ev.date.dt.to_period("W").astype(str).to_numpy(); u = np.unique(wk); ix = {w: np.where(wk == w)[0] for w in u}
rng = np.random.default_rng(3)
bs = [d[np.concatenate([ix[w] for w in rng.choice(u, len(u))])].mean() for _ in range(1000)]
print(f"Elo - ranking: {d.mean():+.4f}  95% CI [{np.percentile(bs, 2.5):+.4f}, {np.percentile(bs, 97.5):+.4f}]")
def ece(p, y, bins=10):
    b = np.minimum((p * bins).astype(int), bins - 1); tot = 0.0
    for k in range(bins):
        m = b == k
        if m.any():
            tot += m.sum() / len(p) * abs(p[m].mean() - y[m].mean())
    return tot
for y0 in (2012, 2019):
    e = df[ok & (df.year >= y0)]
    pp = np.concatenate([e.p.to_numpy(), 1 - e.p.to_numpy()]); yy = np.concatenate([np.ones(len(e)), np.zeros(len(e))])
    print(f"ECE raw surface Elo K=200, {y0}+: {ece(pp, yy):.4f}  n(both sides)={len(pp)}")
