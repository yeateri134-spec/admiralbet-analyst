"""Evaluation of the locked protocol. Reads every date, limit and rule from protocol.json.

`status` counts matches and says when the next checkpoint is. `evaluate` does the work of one checkpoint, once, and stores the
result in an append-only table. No function here gives a performance number before a checkpoint."""
from __future__ import annotations

import json
from datetime import date

import numpy as np
import pandas as pd
from scipy.stats import t as student

from ...backtesting.metrics import block_bootstrap_means
from ...config import APP_VERSION
from ...db import utcnow
from ...probability_engine.calibration import expected_calibration_error, reliability_table
from .. import residual_data as rd
from .. import residual_lab as rl
from ..football_lab import holm
from ..quant import price_rule
from . import models, protocol
from .protocol import HoldoutError

EVIDENCE_KEYS = {"1x2": ("1X2",), "ou25": ("OU:2.5",)}      # keys of the value engine


# ------------------------------------------------------------------------------------------------ statistics
def paired_test(a: np.ndarray, b: np.ndarray, wk: np.ndarray, n_boot: int, seed: int) -> dict:
    """a - b per match, negative: a is better. The p value is the larger of two: few weeks make the bootstrap too optimistic."""
    d = np.asarray(a, dtype=float) - np.asarray(b, dtype=float)
    m = block_bootstrap_means(d, wk, n_boot=n_boot, seed=seed)
    p_boot = float((np.sum(m - m.mean() <= d.mean()) + 1) / (len(m) + 1))
    g = pd.Series(d).groupby(wk).agg(["sum", "count"])
    W, n = len(g), len(d)
    r = g["sum"].to_numpy() - d.mean() * g["count"].to_numpy()
    se = float(np.sqrt(W / max(W - 1, 1) * (r ** 2).sum()) / n)
    p_t = float(student.cdf(d.mean() / se, W - 1)) if se > 0 and W > 1 else 1.0
    lo, hi = np.percentile(m, [2.5, 97.5])
    return {"delta": float(d.mean()), "ci95": [float(lo), float(hi)], "p": max(p_boot, p_t), "p_bootstrap": p_boot, "p_t": p_t, "weeks": W, "n": n}


def scores(P: np.ndarray, y: np.ndarray) -> dict:
    Y = np.eye(P.shape[1])[y]
    return {"log_loss": float(rl.ll_rows(P, y).mean()), "brier": float(((P - Y) ** 2).sum(1).mean()),
            "ece": float(np.mean([expected_calibration_error(P[:, k], Y[:, k]) for k in range(P.shape[1])])),
            "accuracy": float((P.argmax(1) == y).mean()),
            "calibration": [reliability_table(P[:, k], Y[:, k]) for k in range(P.shape[1])]}


def split_deltas(d: np.ndarray, f: pd.DataFrame) -> dict:
    lg, day = f["league"].to_numpy(), f["date"].to_numpy()
    mid = np.sort(day)[len(day) // 2]
    return {"by_league": {k: {"n": int((lg == k).sum()), "delta": float(d[lg == k].mean())} for k in sorted(set(lg))},
            "without_league": {k: float(d[lg != k].mean()) for k in sorted(set(lg)) if (lg != k).any()},
            "halves": [float(d[day < mid].mean()) if (day < mid).any() else 0.0, float(d[day >= mid].mean())]}


def judge(test: dict, own: dict, bench: dict, parts: dict, holm_ok: bool, rule: dict) -> dict:
    """Every criterion on its own, so that a refusal says what is missing."""
    c = {"holm": bool(holm_ok), "ci95_high_below": test["ci95"][1] < rule["ci95_high_below"],
         "brier_delta_below": own["brier"] - bench["brier"] < rule["brier_delta_below"],
         "ece_excess_at_most": own["ece"] - bench["ece"] <= rule["ece_excess_at_most"],
         "both_halves_better": all(x < 0 for x in parts["halves"]),
         "without_any_league_better": all(x < 0 for x in parts["without_league"].values())}
    return {"criteria": c, "status": "MARKET-VALIDATED" if all(c.values()) else "NOT MARKET-VALIDATED"}


# ------------------------------------------------------------------------------------------------ data
def holdout_rows(f: pd.DataFrame, p: dict, until: str) -> pd.DataFrame:
    """Finished matches of the locked leagues between the first match day and the checkpoint. Nothing older, ever."""
    first = pd.Timestamp(p["first_match_day"])
    if first <= pd.Timestamp(p["trained_on"]["period"][1]) or first <= pd.Timestamp(p["locked_on"]):
        raise HoldoutError("the holdout must start after the training data and after the lock")
    m = (f["date"] >= first) & (f["date"] <= pd.Timestamp(until)) & f["league"].isin(p["leagues"]) & f["hg"].notna() & f["ag"].notna()
    r = f[m].reset_index(drop=True)
    twice = r.duplicated(["league", "date", "home", "away"])
    if twice.any():
        raise HoldoutError(f"{int(twice.sum())} matches appear twice in the data")
    return r


def price_rules(f: pd.DataFrame, p: dict, share: float) -> dict:
    out, pv = {}, {}
    for r in p["price_rules"]["rules"]:
        q = price_rule.collect(f, r["threshold"], r["max_odds"] or np.inf)[r["variant"]]
        q = q.assign(clv=q["clv_avg"])                 # closing average: the source has no Pinnacle price any more
        t = rl.bet_table(q)
        out[r["id"]] = {**t, "matches": int(q["match"].nunique()), "by_book": {k: price_rule.brief(g) for k, g in q.groupby("book")},
                        "by_league": {k: price_rule.brief(g) for k, g in q.groupby("league")}}
        pv[r["id"]] = t.get("p_yield_le_0", 1.0)
    ok, s = holm(pv, p["alpha"]["price_rules"] * share), p["price_rules"]["success"]
    for k, t in out.items():
        c = {"min_bets": t["bets"] >= s["min_bets"], "yield_after_holm": bool(ok[k]),
             "yield_ci95_low_above": t.get("yield_ci95", [-1])[0] > s["yield_ci95_low_above"],
             "clv_ci95_low_above": t.get("clv_ci95", [-1])[0] > s["clv_ci95_low_above"]}
        t["criteria"], t["status"] = c, "CONFIRMED" if all(c.values()) else "NOT VALIDATED"
    return out


# ------------------------------------------------------------------------------------------------ one checkpoint
def compute(wide: pd.DataFrame, p: dict, cp: dict, locked: tuple | None = None) -> dict:
    """All numbers of a checkpoint. Pure: reads the locked models and the table, stores nothing."""
    P0, arrays, state, _ = locked or models.load(p["name"])
    need = pd.Timestamp(p["first_match_day"]) - pd.Timedelta(days=P0["dixon_coles"]["lookback_days"])
    begin = wide.groupby("league")["date"].min()
    short = [lg for lg in p["leagues"] if lg not in begin or begin[lg] > need]
    if short:                                          # the static Dixon-Coles model is defined on three years of results
        raise HoldoutError(f"earlier seasons are missing for {', '.join(short)} (needed from {need.date()})")
    f = models.features(wide[wide["date"] <= pd.Timestamp(cp["until"])], state, P0)
    h = holdout_rows(f, p, cp["until"])
    q = models.predict(h, wide, P0, arrays)
    st, res = p["statistics"], {"checkpoint": cp["id"], "until": cp["until"], "matches": len(h), "markets": {}, "data_sha256": rd.dataset_fingerprint(h)}
    pv: dict = {}
    for m in p["markets"]:
        y = np.where(h["hg"] > h["ag"], 0, np.where(h["hg"] == h["ag"], 1, 2)) if m == "1x2" else ((h["hg"] + h["ag"]) < 2.5).astype(int).to_numpy()
        priced = np.isfinite(q[m]["market"][:, 0])
        ok = np.all([np.isfinite(v[:, 0]) for v in q[m].values()], axis=0)
        n, lg = int(ok.sum()), int(h.loc[ok, "league"].nunique())
        missing = 1 - n / max(int(priced.sum()), 1)
        r = {"n": n, "leagues": lg, "priced": int(priced.sum()), "share_without_a_prediction": missing, "models": {}}
        res["markets"][m] = r
        r["complete"] = n >= cp["min_matches"] and lg >= cp["min_leagues"] and missing <= p["success"]["max_unpredicted_share"]
        if not r["complete"]:
            continue
        g, yy, wk = h[ok].reset_index(drop=True), y[ok], rl.weeks(h.loc[ok, "date"])
        base = rl.ll_rows(q[m]["market"][ok], yy)
        for name, Q in q[m].items():
            x = r["models"][name] = scores(Q[ok], yy)
            if name != p["benchmark"]:
                x["vs_market"] = paired_test(rl.ll_rows(Q[ok], yy), base, wk, st["n_boot"], st["seed"])
                x.update(split_deltas(rl.ll_rows(Q[ok], yy) - base, g))
                pv[(name, m)] = x["vs_market"]["p"]
        C = rd.fair(g, "avg", m, closing=True)
        c = np.isfinite(C[:, 0])
        if c.sum() >= 100:                             # shown for comparison; the closing price is not known when a bet is placed
            r["closing_price"] = {"n": int(c.sum()), "log_loss": float(rl.ll_rows(C[c], yy[c]).mean()),
                                  "log_loss_market_same_matches": float(base[c].mean())}
    if not all(r["complete"] for r in res["markets"].values()):
        return {**res, "status": "INCOMPLETE", "reason": "fewer matches, leagues or predictions than the protocol asks for"}
    for fam in ("primary", "secondary"):
        hs = [x for x in p["hypotheses"] if x["family"] == fam]
        a = p["alpha"][fam] * cp["alpha_share"]
        ok = holm({x["id"]: pv[(x["model"], x["market"])] for x in hs}, a)
        for x in hs:
            mm = res["markets"][x["market"]]["models"]
            v = judge(mm[x["model"]]["vs_market"], mm[x["model"]], mm[p["benchmark"]], mm[x["model"]], ok[x["id"]], p["success"])
            mm[x["model"]].update(v, hypothesis=x["id"], family=fam, alpha_of_family=a)
    res["price_rules"] = price_rules(h, p, cp["alpha_share"])
    return {**res, "status": "EVALUATED"}


# ------------------------------------------------------------------------------------------------ storage
def runs(db, name: str = protocol.CURRENT) -> list[dict]:
    return [{**r, "result": json.loads(r.pop("result_json"))} for r in
            (dict(x) for x in db.query("SELECT * FROM holdout_runs WHERE protocol=? ORDER BY id", (name,)))]


def _store(db, p: dict, cp: int | None, status: str, result: dict) -> int:
    from ...core.audit import audit
    sha = protocol.LOCKS[p["name"]]
    with db.tx() as c:
        i = c.execute("INSERT INTO holdout_runs(created_at, protocol, protocol_sha256, checkpoint, status, app_version, result_json) "
                      "VALUES (?,?,?,?,?,?,?)", (utcnow(), p["name"], sha, cp, status, APP_VERSION, json.dumps(result))).lastrowid
    audit(db, "holdout.run", {"id": i, "protocol": p["name"], "sha256": sha, "checkpoint": cp, "status": status})
    return i


def due(db, p: dict, today: date) -> dict | None:
    """The oldest checkpoint whose day has come and that has no result."""
    done = {r["checkpoint"] for r in runs(db, p["name"]) if r["status"] == "EVALUATED"}
    return next((c for c in p["checkpoints"] if c["id"] not in done and str(today) >= c["evaluate_from"]), None)


def status(db, wide: pd.DataFrame | None, today: date, name: str = protocol.CURRENT) -> dict:
    p = protocol.load(name)
    done = runs(db, name)
    ev = [r for r in done if r["status"] == "EVALUATED"]
    nxt = next((c for c in p["checkpoints"] if c["id"] not in {r["checkpoint"] for r in ev}), None)
    out = {"protocol": name, "sha256": protocol.LOCKS[name], "locked_on": p["locked_on"], "first_match_day": p["first_match_day"],
           "hypotheses": len(p["hypotheses"]) + len(p["price_rules"]["rules"]), "leagues": len(p["leagues"]), "next_checkpoint": nxt,
           "evaluated": len(ev), "checkpoints": p["checkpoints"], "matches_collected": None, "data_until": None,
           "verdicts": verdicts(db, name), "note": "Results are shown only at a checkpoint. Looking earlier would spend the test."}
    if wide is not None and len(wide):
        h = holdout_rows(wide, p, str(today))
        out["matches_collected"], out["data_until"] = len(h), str(wide["date"].max().date())
        out["leagues_collected"] = int(h["league"].nunique())
    return out


def evaluate(db, wide: pd.DataFrame, today: date, name: str = protocol.CURRENT) -> dict:
    """Evaluates the due checkpoint. Refuses (and stores the refusal) when the lock is broken or the data are incomplete."""
    p = protocol.load(name)
    seen = db.one("SELECT protocol_sha256 FROM holdout_runs WHERE protocol=? ORDER BY id LIMIT 1", (name,))
    if seen and seen["protocol_sha256"] != protocol.LOCKS[name]:
        raise HoldoutError(f"{name}: this database already has runs of another version of the protocol")
    cp = due(db, p, today)
    if cp is None:
        nxt = status(db, None, today, name)["next_checkpoint"]
        raise HoldoutError("no checkpoint is due" + (f"; the next one is evaluated from {nxt['evaluate_from']}" if nxt else ""))
    try:
        gap = protocol.check_behaviour(name)
        r = compute(wide, p, cp)
        r["golden_difference"] = gap
    except HoldoutError as e:
        r = {"checkpoint": cp["id"], "status": "REFUSED", "reason": str(e)}
    last = [x for x in runs(db, name) if x["checkpoint"] == cp["id"]]
    if r["status"] != "EVALUATED" and last and last[-1]["status"] == r["status"] and last[-1]["result"].get("reason") == r.get("reason"):
        return {**r, "run_id": last[-1]["id"], "stored": False}            # the same refusal every week is stored once
    return {**r, "run_id": _store(db, p, cp["id"], r["status"], r), "stored": True}


# ------------------------------------------------------------------------------------------------ what the rest of the app may use
def verdicts(db, name: str = protocol.CURRENT) -> list[dict]:
    """One line per hypothesis: the newest result, and whether an earlier success has been taken away."""
    p, ev = protocol.load(name), [r for r in runs(db, name) if r["status"] == "EVALUATED"]
    out = []
    for h in p["hypotheses"]:
        seen = [r["result"]["markets"][h["market"]]["models"][h["model"]] for r in ev]
        won = [i for i, x in enumerate(seen) if x["status"] == "MARKET-VALIDATED"]
        lost = bool(won) and any(x["vs_market"]["delta"] >= 0 for x in seen[won[0] + 1:])
        out.append({"id": h["id"], "model": h["model"], "market": h["market"], "version": f"{name}/{h['model']}",
                    "status": "MARKET-VALIDATED" if won and not lost else "NOT MARKET-VALIDATED",
                    "why": ("not evaluated yet" if not seen else "passed, later no longer better than the market" if lost else
                            "all criteria passed" if won else "missing: " + ", ".join(k for k, v in seen[-1]["criteria"].items() if not v)),
                    "vs_market": seen[-1]["vs_market"] if seen else None, "checkpoints": len(seen)})
    return out


def proofs(db, version: str | None) -> dict[str, dict]:
    """Evidence key -> proof, for exactly this model version. Empty for every model that was not locked and tested."""
    if not version or "/" not in version or version.split("/")[0] not in protocol.LOCKS:
        return {}
    name = version.split("/")[0]
    return {k: {"passed": True, "protocol": name, "sha256": protocol.LOCKS[name], "hypothesis": v["id"], "vs_market": v["vs_market"]}
            for v in verdicts(db, name) if v["version"] == version and v["status"] == "MARKET-VALIDATED" for k in EVIDENCE_KEYS[v["market"]]}


def attach(db, version: str | None, evidence: dict | None) -> dict:
    """Backtest evidence of a model plus the holdout proof of that version. A proof written into the model file is ignored."""
    out = {k: {a: b for a, b in v.items() if a != "holdout"} if isinstance(v, dict) else v for k, v in (evidence or {}).items()}
    for k, pr in proofs(db, version).items():
        out[k] = {**out.get(k, {}), "holdout": pr}
    return out
