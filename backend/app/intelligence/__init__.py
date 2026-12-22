"""Football intelligence: public tip sources, player reports, schedule and the signal overview of a match.

Nothing in this package produces a recommendation. It stores what was said, by whom and when, measures it against results
and closing prices, and shows it next to the model and the market. The model probabilities never use it."""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=1)
def catalogue() -> dict:
    """What is known about every examined data source: price, coverage, limits, licence and whether the app uses it."""
    return json.loads((Path(__file__).with_name("catalogue.json")).read_text(encoding="utf-8"))
