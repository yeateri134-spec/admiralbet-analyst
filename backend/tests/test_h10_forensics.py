"""H10 forensic analysis. The rule stays as registered; the measurements are checked on SIMULATED prices where the cause is known."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from app.research import residual_data as rd
from app.research.quant import h10_forensics as X
from app.research.quant import price_rule as H


def market(kind: str, n: int = 4000, seed: int = 1) -> pd.DataFrame:
    """SIMULATED matches with five bookmakers. In 8 % of the matches Bet365 gives 9 % more on one outcome.
    late: its closing price falls back to the market. informed: the market comes to its price. above: the maximum of the file lacks it."""
    r = np.random.default_rng(seed)
    p = r.dirichlet([9, 5, 6], n)
    odd, k, i = r.random(n) < 0.08, r.integers(0, 3, n), np.arange(n)
    q = p.copy()
    if kind == "informed":                                  # the outcome is really less likely than the market thinks
        q[i[odd], k[odd]] /= 1.12
        q /= q.sum(1, keepdims=True)
    y = (r.random((n, 1)) > q.cumsum(1)).sum(1).clip(max=2)
    d = pd.DataFrame({"date": pd.Timestamp("2020-08-01") + pd.to_timedelta(i // 10, unit="D"), "season": "2021", "league": np.where(i % 2, "E0", "D1"),
                      "y": y, "hg": np.where(y == 0, 2, 1), "ag": np.where(y == 2, 2, 1)})
    for b in [*rd.BOOKS, "pinnacle", "avg", "max"]:
        for t, base in (("o", p), ("c", q)):
            z = base * np.exp(r.normal(0, 0.004, (n, 3)))
            o = 1 / (z / z.sum(1, keepdims=True) * (1.0 if b == "max" else 1.04))
            if b == "b365" and (t == "o" or kind == "informed"):
                o[i[odd], k[odd]] = 1 / (p[i[odd], k[odd]] * 1.04) * 1.09
            if b not in ("b365", "bwin", "betvictor", "williamhill", "interwetten", "pinnacle", "avg", "max"):
                o = np.full((n, 3), np.nan)
            for j, s in enumerate(H.SEL):
                d[f"{t}_{b}_{s}"] = o[:, j]
    if kind != "above":
        d.loc[odd, [f"o_max_{s}" for s in H.SEL]] *= 1.2
    return d


def test_the_registered_rule_is_unchanged():
    assert (H.PRIMARY, H.THRESHOLDS, H.MAX_EV, H.MIN_OTHERS, H.APP_MAX_ODDS) == (0.02, (0.0, 0.02, 0.05), 0.15, 3, 5.0)
    assert H.PHASES["confirmation"][0] == "1920" and set(H.VARIANTS) == {"A", "B", "C"}


def test_a_late_price_and_an_informed_price_are_told_apart():
    late, informed = (market(k) for k in ("late", "informed"))
    a = X.staleness(late, H.collect(late, H.PRIMARY)["A"])
    b = X.staleness(informed, H.collect(informed, H.PRIMARY)["A"])
    assert a["bets"] > 200 and a["share_closed"] > 0.85 and a["book_moved"]["ci95"][0] > 0.05 and abs(a["market_moved"]["mean"]) < 0.01
    assert abs(a["usual_book_moved"]) < 0.02 and a["book_cut_its_price"] > 0.95
    assert b["book_moved"]["mean"] < 0.01 and b["market_moved"]["mean"] < -0.04          # here the market moved, away from the bet


def test_prices_above_the_maximum_of_the_file_are_found():
    d, ok = market("above"), market("late")
    a = X.alignment(d, H.collect(d, H.PRIMARY)["A"])["confirmation"]
    assert a["bets_above_max"] > 0.9 and a["all_prices_above_max"] < 0.2 and a["share_of_clv_from_above"] > 0.9
    assert X.alignment(ok, H.collect(ok, H.PRIMARY)["A"])["confirmation"]["bets_above_max"] < 0.02


def test_replayed_matches_give_the_closing_value_or_nothing(monkeypatch):
    monkeypatch.setattr(X, "N_SIM", 300)
    monkeypatch.setattr(H, "PHASES", {"discovery": ["2021"], "confirmation": ["2021"]})
    d = market("late")
    r = X.closing_as_truth(d, H.collect(d, H.PRIMARY))
    for v in H.VARIANTS:
        assert abs(r[v]["if_the_closing_price_is_right"]["discovery_mean"] - r[v]["clv"]["discovery"]) < 0.015
        assert abs(r[v]["if_there_is_no_value"]["discovery_mean"]) < 0.015
    assert r["best_of_three_without_value"]["mean"] >= max(r[v]["if_there_is_no_value"]["discovery_mean"] for v in H.VARIANTS)


def test_groups_differ_only_when_they_do():
    r, n = np.random.default_rng(4), 3000
    q = pd.DataFrame({"odds": 2.0, "won": r.random(n) < 0.5, "p": 0.51, "clv": 0.02, "wk": (np.arange(n) // 50).astype(str), "match": np.arange(n)})
    key = r.integers(0, 6, n)
    assert X.groups(q, key)["p_groups_differ"] > 0.02
    q["won"] = r.random(n) < np.where(key == 2, 0.75, 0.45)
    g = X.groups(q, key)
    assert g["p_groups_differ"] < 0.01 and min(g["without"], key=g["without"].get) == "2"


def test_a_few_big_wins_are_visible():
    n = 400
    q = pd.DataFrame({"odds": 1.9, "won": np.arange(n) % 2 == 0, "season": "2021", "p": 0.5, "clv": 0.0, "wk": "w", "match": np.arange(n)})
    q.loc[[1, 3, 5, 7, 9], ["odds", "won"]] = [30.0, True]
    f = X.few_events(q)
    assert f["profit_units"] > 100 and f["yield_without_best_5"] < -0.03 and f["over_7"]["bets"] == 5


def test_the_analysis_never_gives_the_rule_a_better_status(monkeypatch):
    monkeypatch.setattr(X, "N_SIM", 50)
    monkeypatch.setattr(X, "N_BOOT", 200)
    r = X.analyse(market("late"), only={"none"})
    assert r["status"] == "NOT VALIDATED" and r["rule"] == "unchanged"
