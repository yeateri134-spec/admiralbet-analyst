"""Desktop sidecar entry point (packaged with PyInstaller as `aba-backend`).

Started by the Tauri shell with:
    aba-backend --port <free port> --data-dir <app data dir> [--frontend-dist <dir>]
or, without a window and without a web server, by Windows Task Scheduler through the same shell:
    aba-backend --background-cycle --data-dir <app data dir>
and the per-launch token in the ABA_API_TOKEN environment variable (never on the command line, where other
processes could read it).

Lifetime: the shell keeps our stdin open. When the shell exits or crashes, stdin reaches EOF and this process
shuts itself down, so no orphan backend keeps running.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path


def _bundle_dir() -> Path:
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int)
    ap.add_argument("--background-cycle", action="store_true")
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--frontend-dist", default=None)
    ap.add_argument("--no-stdin-watch", action="store_true")
    a = ap.parse_args(argv)
    if a.port is None and not a.background_cycle:
        ap.error("--port is required")

    data = Path(a.data_dir)
    data.mkdir(parents=True, exist_ok=True)
    os.environ["ABA_DATA_DIR"] = str(data)
    os.environ["ABA_DB_PATH"] = str(data / "analyst.sqlite3")
    dist = Path(a.frontend_dist) if a.frontend_dist else _bundle_dir() / "frontend_dist"
    if dist.exists():
        os.environ["ABA_FRONTEND_DIST"] = str(dist)

    from app.core.process import hard_exit, when_shell_ends
    if a.background_cycle:
        if not a.no_stdin_watch:            # Windows ended the shell (time limit, uninstall): do not stay behind
            when_shell_ends(lambda: hard_exit(4))
        from app.pipeline.cycle import main as background_main
        return background_main()

    import uvicorn

    from app.api.main import app  # imported after env is set: CONFIG reads it at import time

    import faulthandler, app.core.backup as bk
    real = bk.create_backup
    os.makedirs(data / "logs", exist_ok=True)
    dump = open(data / "logs" / "diag.txt", "a", buffering=1, encoding="utf-8")

    def watched(conn, reason="manual"):
        faulthandler.dump_traceback_later(4, repeat=True, file=dump)      # a C thread: works while the GIL is held
        try:
            return real(conn, reason)
        finally:
            faulthandler.cancel_dump_traceback_later()
    bk.create_backup = watched

    config = uvicorn.Config(app, host="127.0.0.1", port=a.port, log_level="warning", access_log=False)
    server = uvicorn.Server(config)

    if not a.no_stdin_watch:
        when_shell_ends(lambda: setattr(server, "should_exit", True))

    print(f"ABA_BACKEND_READY port={a.port}", flush=True)
    server.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
