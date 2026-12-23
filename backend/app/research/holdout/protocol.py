"""The locked protocol: what is tested, against what, when, and what counts as success.

`body` writes it once (lock.py). Afterwards the file is the only source: evaluate.py reads every number from it, and refuses to
work when the file, a model file or the behaviour of the code no longer matches the lock."""
from __future__ import annotations

import hashlib
import json
from functools import lru_cache

import numpy as np

from . import models

# digest of every protocol that was ever locked. A new protocol is a new line; an existing line is never edited.
LOCKS: dict[str, str] = {"holdout-1": "9eb88fc5c6494b4b1196f39c9bfd531f9397687e66d36bfffde67e16fc3713d7"}
CURRENT = "holdout-1"


class HoldoutError(RuntimeError):
    pass


def digest(body: dict) -> str:
    return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()


def body(name: str, locked_on: str, files: dict, trained_on: dict) -> dict:
    model = {
        "market": "Benchmark. Average bookmaker price before the match (football-data.co.uk, columns Avg), margin removed with the power method.",
        "dixon_coles": "Static Dixon-Coles goal model of one league, fitted again for every week on matches before that Monday "
                       "(xi 0.0019, ridge 2, three years back). Settings fixed, no price used.",
        "elo": "Four Elo ratings and the strength of schedule in a logistic regression with fixed coefficients. No price used.",
        "ensemble": "The existing ensemble of 0.5.0 (`stacking`): dynamic Dixon-Coles, logistic regression, XGBoost, LightGBM, CatBoost and "
                    "a random forest with fixed trees, coefficients and weights. No price used.",
        "market_plus_model": "The market price corrected by all team features (`market+all` of 0.5.0): Elo, goals, form, pseudo-xG, shots, schedule.",
        "market_plus_information": "The market price corrected by the prices of single bookmakers at the same moment (`closing-1`, the only "
                                   "information that improved the market forecast in both phases of the 0.5.0 study). 1X2 only."}
    hyp = [("F1", "primary", "market_plus_information", "1x2"), ("F2", "primary", "market_plus_model", "1x2"),
           ("F3", "primary", "market_plus_model", "ou25"), ("F4", "secondary", "ensemble", "1x2"), ("F5", "secondary", "ensemble", "ou25"),
           ("F6", "secondary", "elo", "1x2"), ("F7", "secondary", "elo", "ou25"), ("F8", "secondary", "dixon_coles", "1x2"),
           ("F9", "secondary", "dixon_coles", "ou25")]
    return {
        "name": name, "locked_on": locked_on, "first_match_day": str((np.datetime64(locked_on) + 1).astype("datetime64[D]")),
        "question": "Does a locked model forecast football results better than the market price available at the same moment?",
        "source": "football-data.co.uk season files (results, statistics and prices of the same 22 leagues)",
        "leagues": ["B1", "D1", "D2", "E0", "E1", "E2", "E3", "EC", "F1", "F2", "G1", "I1", "I2", "N1", "P1", "SC0", "SC1", "SC2", "SC3", "SP1",
                    "SP2", "T1"],
        "markets": {"1x2": "match result", "ou25": "over/under 2.5 goals"}, "benchmark": "market", "models": model,
        "hypotheses": [{"id": i, "family": f, "model": m, "market": k, "claim": "lower log loss than the benchmark on the same matches"}
                       for i, f, m, k in hyp],
        "alpha": {"primary": 0.045, "secondary": 0.005, "price_rules": 0.05},
        "checkpoints": [
            {"id": 1, "until": "2027-06-30", "evaluate_from": "2027-07-10", "alpha_share": 0.1, "min_matches": 3000, "min_leagues": 18},
            {"id": 2, "until": "2028-06-30", "evaluate_from": "2028-07-10", "alpha_share": 0.3, "min_matches": 9500, "min_leagues": 18},
            {"id": 3, "until": "2029-06-30", "evaluate_from": "2029-07-10", "alpha_share": 0.6, "min_matches": 16000, "min_leagues": 18}],
        "statistics": {"unit": "paired difference of the log loss per match, model minus benchmark, on identical matches",
                       "p_value": "one-sided; the larger of a weekly block bootstrap and a t test on weekly clusters",
                       "interval": "95 % weekly block bootstrap", "n_boot": 20000, "seed": 20261223,
                       "multiple_testing": "Holm inside each family, with the alpha of the family times the share of the checkpoint"},
        "success": {"holm": "p below the alpha of the family at this checkpoint after Holm", "ci95_high_below": 0.0, "brier_delta_below": 0.0,
                    "ece_excess_at_most": 0.005, "both_halves_better": True, "without_any_league_better": True, "max_unpredicted_share": 0.1,
                    "status": "all of them: MARKET-VALIDATED for this model version and this market. One missing: NOT MARKET-VALIDATED.",
                    "later": "a later checkpoint with a difference of zero or above takes the status away"},
        "not_success": ["a better result than Dixon-Coles, Elo or an earlier version", "a higher hit rate", "a positive closing line value alone",
                        "a good result in one league, one market or one half", "a result before a checkpoint"],
        "price_rules": {
            "rules": [{"id": "P1", "rule": "H10, variant A, exactly as registered in FOOTBALL_QUANT_AUDIT.md section 9", "variant": "A",
                       "threshold": 0.02, "max_ev": 0.15, "max_odds": None},
                      {"id": "P2", "rule": "the same with odds of at most 5.00 (limit of the app, chosen after the first look at old data)",
                       "variant": "A", "threshold": 0.02, "max_ev": 0.15, "max_odds": 5.0}],
            "success": {"min_bets": 500, "yield_after_holm": True, "yield_ci95_low_above": 0.0, "clv_ci95_low_above": 0.0},
            "not_testable": {"H10 variants B and C": "they need a Pinnacle price before the match. The source marks its Pinnacle prices as unreliable "
                                                     "since 2025-07-23 and has none at all in 2026/27."}},
        "rules": ["Only matches from first_match_day on are scored. Matches between the training data and that day only move the ratings.",
                  "Before a checkpoint only the number of collected matches is shown, no result.",
                  "Every checkpoint is evaluated once. The result is stored and cannot be changed or repeated with other settings.",
                  "No model, feature, threshold, league or date is changed. A change is a new protocol with a new name and new matches.",
                  "Failed and refused evaluations are stored too."],
        "trained_on": trained_on, "files": files}


@lru_cache(maxsize=2)
def load(name: str = CURRENT) -> dict:
    """The protocol, after checking it against the lock and every model file against the protocol."""
    d = models.LOCKED / name
    if not (d / "protocol.json").exists():
        raise HoldoutError(f"no locked protocol {name}")
    x = json.loads((d / "protocol.json").read_text(encoding="utf-8"))
    p = x["protocol"]
    if digest(p) != x["sha256"] or LOCKS.get(name) != x["sha256"]:
        raise HoldoutError(f"{name}: the protocol was changed after the lock")
    for fn, h in p["files"].items():
        if hashlib.sha256((d / fn).read_bytes()).hexdigest() != h:
            raise HoldoutError(f"{name}: {fn} was changed after the lock")
    return p


def check_behaviour(name: str = CURRENT, tol: float = 1e-4) -> float:
    """Computes the predictions of the golden matches again. Largest difference to the lock; an error above tol."""
    P0, arrays, state, gold = models.load(name)
    t = models.table(gold["rows"])
    f = models.features(t, state, P0)
    f = f[f["date"] >= f["date"].max() - np.timedelta64(28, "D")]
    now, gap = models.predict(f, t, P0, arrays), 0.0
    for m, v in gold["expected"].items():
        for n, q in v.items():
            q = np.asarray(q, dtype=float)
            if q.shape != now[m][n].shape or not np.array_equal(np.isfinite(q), np.isfinite(now[m][n])):
                raise HoldoutError(f"{name}: {n} ({m}) no longer gives the predictions of the lock")
            gap = max(gap, float(np.nanmax(np.abs(q - now[m][n]))))
    if gap > tol:
        raise HoldoutError(f"{name}: the code no longer gives the predictions of the lock (difference {gap:.1e})")
    return gap
