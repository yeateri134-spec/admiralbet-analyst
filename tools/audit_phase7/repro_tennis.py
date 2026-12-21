"""Phase 7C: rerun the production tennis backtest on the local Sackmann archive exactly as train_tennis would
(eval years = first year + 2 onwards). Computes only; nothing is stored or registered."""
import json, sys
sys.path.insert(0, sys.argv[1])
from app.data_collection.sports_data.tennis_sackmann import TennisSackmann
from app.backtesting.tennis import run_tennis_backtest
from app.pipeline.training import to_jsonable
df = TennisSackmann().load()
have = sorted(df["date"].dt.year.unique())
ev = [y for y in have if y >= have[0] + 2]
rep = run_tennis_backtest(df, ev, log=lambda *a: None)
if "error" in rep:
    print("ERROR", rep["error"]); raise SystemExit(1)
r = to_jsonable({k: v for k, v in rep.items() if not k.startswith("_") and k != "bets_sample"})
out = {"eval_years": r["eval_years"], "model_comparison": r["model_comparison"], "use_calibration": r["use_calibration"],
       "calibration": {k: v for k, v in r["calibration"].items() if k != "table"},
       "calibrated_years": {y: v.get("calibrated") for y, v in r["per_year"].items()},
       "betting_overall_n": r["betting"]["overall"].get("n_bets"), "evidence": r["evidence"]}
print(json.dumps(out, indent=1, default=str)[:4000])
