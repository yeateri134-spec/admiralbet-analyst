"""Phase 7C reproducibility: rerun the football walk-forward backtest with the current code on the local raw data
(same 8 leagues, seasons 2122-2627). Computes only; writes nothing to the app database or model registry."""
import json, sys, time
sys.path.insert(0, sys.argv[1])
from app.data_collection.sports_data.football_data_uk import FootballDataUK
from app.backtesting.football import run_football_backtest
from app.pipeline.training import to_jsonable
OUT = sys.argv[2]
LEAGUES = ["E0", "E1", "SP1", "D1", "I1", "F1", "N1", "P1"]
t = time.time()
df = FootballDataUK().load()
df = df[df["league"].isin(LEAGUES) & df["season"].isin(["2122", "2223", "2324", "2425", "2526", "2627"])]
print("rows", len(df), "seasons", sorted(df.season.unique()))
res = run_football_backtest(df, ["2223", "2324", "2425", "2526", "2627"], log=lambda *a: None)
r = to_jsonable(res.report)
keep = {k: r.get(k) for k in ("n_eval_matches", "model_comparison_1x2", "market_baselines_1x2", "chosen_1x2_model",
                              "over_under_2_5", "evidence", "registry_decision")}
keep["betting_overall"] = r["betting"]["overall"]
keep["runtime_s"] = round(time.time() - t, 1)
json.dump({"report": keep, "oos_scores": res.oos_scores}, open(OUT, "w"), default=str)
print(json.dumps(keep, default=str)[:3000])
