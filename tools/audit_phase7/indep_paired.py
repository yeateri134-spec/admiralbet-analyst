"""Paired model-vs-market difference on the same matches: model per-match log loss from the reproduced backtest
(nested 1X2), market per-match log loss from my own de-vig of the raw CSVs. Own weekly block bootstrap."""
import sys, os, json, runpy
import numpy as np, pandas as pd
RAW, SC = sys.argv[1], sys.argv[2]
mk = runpy.run_path(os.path.join(os.path.dirname(__file__), "indep_football_market_lib.py"))
oos = json.load(open(SC))["oos_scores"]
rows = []
for lg in ["E0", "E1", "SP1", "D1", "I1", "F1", "N1", "P1"]:
    for s in ["2324", "2425", "2526", "2627"]:
        d = pd.read_csv(os.path.join(RAW, f"{lg}_{s}.csv"), encoding="latin-1").dropna(subset=["FTHG", "FTAG"])
        rows.append(d.assign(league=lg))
e = pd.concat(rows, ignore_index=True)
e["date"] = pd.to_datetime(e["Date"], dayfirst=True)
e["key"] = [f"{d.date()}|{l}|{h}|{a}" for d, l, h, a in zip(e.date, e.league, e.HomeTeam, e.AwayTeam)]
e = e[e.key.isin(oos)].reset_index(drop=True)
print("matched rows:", len(e), "of", len(oos))
y = np.select([e.FTHG > e.FTAG, e.FTHG == e.FTAG], [0, 1], 2)
B = mk["book"](e, ["B365H", "B365D", "B365A"], mk["power"])
Pin = mk["book"](e, ["PSCH", "PSCD", "PSCA"], mk["power"]); BkC = mk["book"](e, ["B365CH", "B365CD", "B365CA"], mk["power"])
C = np.where(np.isnan(Pin[:, :1]), BkC, Pin)
lm = np.array([oos[k]["ll"] for k in e.key])
wk = e.date.dt.to_period("W").astype(str).to_numpy(); u = np.unique(wk); ix = {w: np.where(wk == w)[0] for w in u}
rng = np.random.default_rng(11)
print(f"model nested log loss (from per-match scores): {lm.mean():.5f}")
for name, P in (("Bet365 prematch", B), ("closing line", C)):
    d = lm - mk["ll"](P, y)
    bs = [d[np.concatenate([ix[w] for w in rng.choice(u, len(u))])].mean() for _ in range(2000)]
    print(f"model - {name}: {d.mean():+.5f}  95% CI [{np.percentile(bs, 2.5):+.5f}, {np.percentile(bs, 97.5):+.5f}]"
          f"  model better on {np.mean(d < 0):.1%} of matches")
