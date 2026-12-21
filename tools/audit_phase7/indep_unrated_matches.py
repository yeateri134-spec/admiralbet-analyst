"""Which eval matches have a team with no earlier match in the same league's loaded data (seasons 2122+)?"""
import sys, os
import pandas as pd
RAW = sys.argv[1]
LEAGUES = ["E0", "E1", "SP1", "D1", "I1", "F1", "N1", "P1"]
ALL = ["2122", "2223", "2324", "2425", "2526", "2627"]
EVAL = ALL[2:]
n_new = 0; by = {}
for lg in LEAGUES:
    parts = []
    for s in ALL:
        df = pd.read_csv(os.path.join(RAW, f"{lg}_{s}.csv"), encoding="latin-1").dropna(subset=["FTHG", "FTAG"])
        parts.append(df[["Date", "HomeTeam", "AwayTeam"]].assign(season=s))
    d = pd.concat(parts, ignore_index=True)
    d["date"] = pd.to_datetime(d["Date"], dayfirst=True)
    d = d.sort_values("date", kind="stable")
    dates = {}
    for r in d.itertuples():
        for t in (r.HomeTeam, r.AwayTeam):
            dates.setdefault(t, []).append(r.date)
    def rated(t, w):   # the model's fit at w uses matches in [w - 3*365 days, w)
        return any(w - pd.Timedelta(days=3 * 365) <= x < w for x in dates[t])
    # walk-forward: refit at weekly window starts from the first test-season date (test seasons start at 2223)
    t0 = d[d.season.isin(ALL[1:])].date.min()
    win = t0 + pd.to_timedelta(((d.date - t0).dt.days // 7) * 7, unit="D")
    d = d.assign(win=win)
    ev = d[d.season.isin(EVAL)]
    # no match of the team before the window's fit date -> the fitted model cannot rate it
    m = ev[[not (rated(h, w) and rated(a, w)) for h, a, w in zip(ev.HomeTeam, ev.AwayTeam, ev.win)]]
    by[lg] = len(m); n_new += len(m)
print("eval matches with a team the 3-year walk-forward fit cannot rate:", n_new, by)
