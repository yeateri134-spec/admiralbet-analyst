"""Command line interface.

  python -m app.cli download football|tennis
  python -m app.cli train football|tennis [--no-download]
  python -m app.cli import-odds odds.csv
  python -m app.cli analyze [--hours 72]
  python -m app.cli settle
  python -m app.cli serve [--port 8000]
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path


def main(argv=None) -> int:
    from .data_collection.http import SourceBlocked, SourceError
    try:
        return _main(argv)
    except SourceBlocked as e:
        print(f"SOURCE BLOCKED: {e}\nThe source refused automated access from this network; the tool does not try to "
              "get around it. Download the files manually in a browser and put them in data/raw/<sport>/ "
              "(see documentation/DATA_SOURCES.md), then run with --no-download.", file=sys.stderr)
        return 2
    except SourceError as e:
        print(f"SOURCE ERROR: {e}", file=sys.stderr)
        return 2


def _main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="admiralbet-analyst")
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("download"); d.add_argument("sport", choices=["football", "tennis"])
    t = sub.add_parser("train"); t.add_argument("sport", choices=["football", "tennis"])
    t.add_argument("--no-download", action="store_true")
    i = sub.add_parser("import-odds"); i.add_argument("file")
    a = sub.add_parser("analyze"); a.add_argument("--hours", type=int, default=72)
    sub.add_parser("settle")
    sub.add_parser("research", help="run and store the de-vig and correlation studies on local football data")
    s = sub.add_parser("serve"); s.add_argument("--port", type=int, default=8000); s.add_argument("--host", default="127.0.0.1")
    args = ap.parse_args(argv)

    from .db import get_db
    db = get_db()
    st = db.get_settings()
    if args.cmd == "download":
        if args.sport == "football":
            from .data_collection.sports_data.football_data_uk import FootballDataUK, seasons_for
            FootballDataUK().download(list(st["sources.football_leagues"]),
                                      seasons_for(int(st["sources.football_seasons_back"]) + 1))
        else:
            from .data_collection.sports_data.tennis_data_uk import TennisDataUK
            y = date.today().year
            TennisDataUK().download(list(range(y - int(st["sources.tennis_years_back"]) - 1, y + 1)))
    elif args.cmd == "train":
        from .pipeline.training import train_football, train_tennis
        fn = train_football if args.sport == "football" else train_tennis
        print(json.dumps(fn(db, download=not args.no_download), indent=2, default=str))
    elif args.cmd == "import-odds":
        from .data_collection.admiralbet import importer
        text = Path(args.file).read_text(encoding="utf-8")
        plan = importer.commit(db, text, "json" if args.file.endswith(".json") else "csv")
        print(f"import #{plan['import_id']}: {plan['odds_accepted']} odds accepted, {plan['odds_rejected']} rejected")
        for i in plan["errors"] + plan["warnings"]:
            print(f"  {i['level']}: {i.get('event') or ''} {i.get('market') or ''} row {i.get('row')}: {i['message']}")
        print(plan["stored"])
    elif args.cmd == "analyze":
        from .pipeline.daily import run_daily_analysis
        r = run_daily_analysis(db, args.hours)
        print(json.dumps({k: v for k, v in r.items() if k not in ("odds_moves",)}, indent=2, default=str))
    elif args.cmd == "research":
        from .pipeline.training import run_research
        print(json.dumps(run_research(db), indent=2, default=str))
    elif args.cmd == "settle":
        from .pipeline.tasks import settlement_fn
        print(json.dumps(settlement_fn(print), indent=2, default=str))
    elif args.cmd == "serve":
        import uvicorn
        uvicorn.run("app.api.main:app", host=args.host, port=args.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
