"""Phase 7C: market benchmarks on exactly the rows the model can rate (independent code, no app imports)."""
import sys, os, runpy
import numpy as np, pandas as pd
RAW = sys.argv[1]
mk = runpy.run_path(os.path.join(os.path.dirname(__file__), "indep_football_market_lib.py"))
LEAGUES = ["E0", "E1", "SP1", "D1", "I1", "F1", "N1", "P1"]; ALL = ["2122", "2223", "2324", "2425", "2526", "2627"]
EVAL = ALL[2:]
keep = []
for lg in LEAGUES:
    parts = [pd.read_csv(os.path.join(RAW, f"{lg}_{s}.csv"), encoding="latin-1").dropna(subset=["FTHG", "FTAG"])
             .assign(season=s, league=lg) for s in ALL]
    d = pd.concat(parts, ignore_index=True)
    d["date"] = pd.to_datetime(d["Date"], dayfirst=True)
    d = d.sort_values("date", kind="stable")
    dates = {}
    for r in d.itertuples():
        for t in (r.HomeTeam, r.AwayTeam):
            dates.setdefault(t, []).append(r.date)
    t0 = d[d.season.isin(ALL[1:])].date.min()
    d["win"] = t0 + pd.to_timedelta(((d.date - t0).dt.days // 7) * 7, unit="D")
    rated = lambda t, w: any(w - pd.Timedelta(days=3 * 365) <= x < w for x in dates[t])
    ev = d[d.season.isin(EVAL)]
    keep.append(ev[[rated(h, w) and rated(a, w) for h, a, w in zip(ev.HomeTeam, ev.AwayTeam, ev.win)]])
e = pd.concat(keep, ignore_index=True)
y = np.select([e.FTHG > e.FTAG, e.FTHG == e.FTAG], [0, 1], 2)
B = mk["book"](e, ["B365H", "B365D", "B365A"], mk["power"])
Pin = mk["book"](e, ["PSCH", "PSCD", "PSCA"], mk["power"]); BkC = mk["book"](e, ["B365CH", "B365CD", "B365CA"], mk["power"])
C = np.where(np.isnan(Pin[:, :1]), BkC, Pin)
ok = ~np.isnan(B[:, 0]) & ~np.isnan(C[:, 0])
lb, lc = mk["ll"](B[ok], y[ok]), mk["ll"](C[ok], y[ok])
brier = lambda P, y: ((P - np.eye(3)[y]) ** 2).sum(1).mean()
print("n rated:", len(e), "with both prices:", ok.sum(), "pinnacle rows:", int((~np.isnan(Pin[:, 0]) & ok).sum()),
      "bet365-closing rows:", int((np.isnan(Pin[:, 0]) & ok).sum()))
print(f"Bet365 prematch power: log loss {lb.mean():.5f}  brier {brier(B[ok], y[ok]):.5f}")
print(f"Closing line power:    log loss {lc.mean():.5f}  brier {brier(C[ok], y[ok]):.5f}")
