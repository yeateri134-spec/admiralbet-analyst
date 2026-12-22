"""Builds the feature table of the quant study once, so its parts can run at the same time.

python -m app.research.quant.build --out ../data/research/quant_features.pkl
Needs (research only, not shipped): data/research/football_history (season files 2012/13-2020/21 of football-data.co.uk),
data/research/transfermarkt (tables of transfermarkt-datasets) and cached static Dixon-Coles rates (football_lab)."""
from __future__ import annotations

import argparse
import time

import pandas as pd

from ...config import CONFIG
from .. import cache
from .. import residual_data as rd
from . import context, ratings, study

RATES = [f"rates_old22_{i}" for i in range(4)] + [f"rates_all22_{i}" for i in range(1, 5)]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    t = time.time()
    d = rd.load_wide(extra_dirs=(CONFIG.data_dir / "research" / "football_history",))
    d, info = context.attach(d)
    print("linked", {k: v["share"] for k, v in info.items()}, f"{time.time() - t:.0f} s")
    d = ratings.prepare(d.sort_values(["date", "league", "home"]).reset_index(drop=True))
    rates = pd.concat([r for r in (cache.load(n) for n in RATES) if r is not None], ignore_index=True)
    d = study.attach_static(d, rates.sort_values("date"))
    d.to_pickle(a.out)
    print(f"{len(d)} matches, static rates for {int(d['dc_lam'].notna().sum())}, {time.time() - t:.0f} s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
