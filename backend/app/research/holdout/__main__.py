"""python -m app.research.holdout status | verify | run      (the app runs the same job once a week by itself)"""
from __future__ import annotations

import json
import sys

from ...db import get_db
from . import job, protocol


def main(argv: list[str]) -> int:
    cmd = argv[0] if argv else "status"
    if cmd == "status":
        x = job.view(get_db())
        print(json.dumps({k: x.get(k) for k in ("error", "protocol", "sha256", "locked_on", "first_match_day", "matches_collected", "data_until",
                                                "next_checkpoint", "verdicts")}, indent=1))
    elif cmd == "verify":
        p = protocol.load()
        print(f"{p['name']}: files unchanged, largest difference of the check predictions {protocol.check_behaviour():.1e}")
    elif cmd == "run":
        print(json.dumps(job.run(get_db()), indent=1))
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
