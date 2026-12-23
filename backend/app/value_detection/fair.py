"""Fair (de-vigged) market probabilities for one event's offer.

One place decides which selections have a fair probability, so the value filter, the paper ledger
(closing line) and the reports all use the same definition:

* a market is de-vigged only when every selection of it is offered (mutually exclusive and exhaustive);
* double chance (DC) is not exhaustive on its own (its selections overlap), so its fair probability is
  derived from the de-vigged 1X2 of the same event and the same moment: P(1X) = P(1) + P(X), etc.;
* a market whose inverse odds add up to less than 1 implies a sure profit: the prices are wrong or belong to different
  moments, so there is no margin to remove and no fair probability;
* anything else has NO fair probability. There is no assumed margin: a selection without a fair
  probability cannot be evaluated against the market and is never recommended.
"""
from __future__ import annotations

from dataclasses import dataclass

from ..domain import COMPLETE_MARKETS, MARKETS
from .devig import fair_probabilities_ex, overround

DC_FROM_1X2 = {"1X": ("1", "X"), "X2": ("X", "2"), "12": ("1", "2")}


@dataclass(frozen=True)
class FairPrice:
    prob: float
    method: str              # de-vig method actually used
    margin: float            # overround of the market the probability was de-vigged from
    source: str              # "market" | "derived from 1X2"


def devig_selection_map(odds_by_sel: dict[str, float], market: str, method: str = "power") -> dict[str, FairPrice] | None:
    """Fair probabilities of one complete market, or None when the market is incomplete or invalid."""
    if market not in COMPLETE_MARKETS or set(odds_by_sel) != set(MARKETS[market]["selections"]):
        return None
    sels = list(MARKETS[market]["selections"])
    odds = [odds_by_sel[s] for s in sels]
    if min(odds) <= 1.0 or sum(1.0 / o for o in odds) < 1.0 - 1e-9:
        return None
    try:
        probs, used = fair_probabilities_ex(odds, method)
    except ValueError:
        return None
    margin = overround(odds)
    return {s: FairPrice(p, used, margin, "market") for s, p in zip(sels, probs)}


def fair_prices(groups: dict[tuple, dict[str, float]], method: str = "power") -> dict[tuple, FairPrice]:
    """groups: (market, line) -> {selection: odds}. Returns (market, selection, line) -> FairPrice for every
    selection that has a defensible fair probability."""
    out: dict[tuple, FairPrice] = {}
    for (market, line), by_sel in groups.items():
        m = devig_selection_map(by_sel, market, method)
        for sel, fp in (m or {}).items():
            out[(market, sel, line)] = fp
    one = {s: out.get(("1X2", s, None)) for s in ("1", "X", "2")}
    if all(one.values()) and ("DC", None) in groups:
        for sel, (a, b) in DC_FROM_1X2.items():
            if sel in groups[("DC", None)]:
                fa, fb = one[a], one[b]
                out[("DC", sel, None)] = FairPrice(fa.prob + fb.prob, fa.method, fa.margin, "derived from 1X2")
    return out
