"""SQLite backup / restore with the online backup API (safe while the app is running)."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

KEEP = 14


def backup_dir_for(conn: sqlite3.Connection) -> Path:
    """Backups live next to the database file (<data_dir>/backups)."""
    db_file = conn.execute("PRAGMA database_list").fetchone()[2]
    d = Path(db_file).parent / "backups"
    d.mkdir(parents=True, exist_ok=True)
    return d


def create_backup(conn: sqlite3.Connection, reason: str = "manual") -> dict:
    d = backup_dir_for(conn)
    name = f"analyst-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S-%f')}-{reason}.sqlite3"
    dst_path = d / name
    dst = sqlite3.connect(str(dst_path))
    try:
        conn.backup(dst)
    finally:
        dst.close()
    prune(d)
    return {"name": name, "bytes": dst_path.stat().st_size}


def list_backups(conn: sqlite3.Connection) -> list[dict]:
    return [{"name": p.name, "bytes": p.stat().st_size,
             "created": datetime.fromtimestamp(p.stat().st_mtime, timezone.utc).isoformat(timespec="seconds")}
            for p in sorted(backup_dir_for(conn).glob("analyst-*.sqlite3"), reverse=True)]


def prune(d: Path, keep: int = KEEP) -> None:
    files = sorted(d.glob("analyst-*.sqlite3"), reverse=True)
    for p in files[keep:]:
        p.unlink(missing_ok=True)


def verify(path: Path) -> bool:
    try:
        c = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        ok = c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        c.close()
        return ok
    except sqlite3.Error:
        return False


def restore_backup(conn: sqlite3.Connection, name: str) -> dict:
    if "/" in name or "\\" in name or not name.startswith("analyst-"):
        raise ValueError("invalid backup name")
    src_path = backup_dir_for(conn) / name
    if not src_path.exists():
        raise FileNotFoundError(name)
    if not verify(src_path):
        raise ValueError("backup failed integrity check")
    safety = create_backup(conn, "pre-restore")
    src = sqlite3.connect(str(src_path))
    try:
        src.backup(conn)
    finally:
        src.close()
    return {"restored": name, "safety_backup": safety["name"]}


def auto_backup_if_due(conn: sqlite3.Connection, hours: float = 24) -> dict | None:
    b = list_backups(conn)
    if b:
        last = datetime.fromisoformat(b[0]["created"])
        if (datetime.now(timezone.utc) - last).total_seconds() < hours * 3600:
            return None
    return create_backup(conn, "auto")
