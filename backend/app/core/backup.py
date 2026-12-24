"""SQLite backup / restore with the online backup API (safe while the app is running).

Every backup gets a manifest next to it (`<name>.json`): SHA-256 and size of the file, the schema version,
the result of SQLite's integrity check on the copy, and the heads of the paper-trading hash chains
(bets and settlements) at backup time.

* create: the copy is integrity-checked and hashed right after it is written; a copy that fails is deleted
  and the backup is reported as failed (never a silent bad backup).
* list / verify: the file is hashed again and compared with the manifest, so a backup that was changed or
  damaged on disk shows as "checksum mismatch". Backups made before manifests existed show as "legacy"
  (integrity check only, no checksum to compare with).
* restore: refused on a checksum mismatch, on a failed integrity check and on a backup from a NEWER schema than
  this app (a downgrade would lose data); a safety copy of the current database is taken first, and after the
  copy the migrations run, so an older backup is brought up to the current schema before the app uses it.
  Two things survive every restore: the results of the test on future matches (a checkpoint is evaluated once, and an
  older backup must not give a second try) and the list of paper bets the backup does not have. As long as such bets are
  missing, the paper record is incomplete and cannot be validated; restoring the safety copy brings them back.

What the paper chain head does and does not prove: it pins the paper ledger as it was at backup time. Someone
who can rewrite the whole database AND its backups AND the manifests can still forge a consistent history; for
an outside anchor, note the head shown in Settings or keep a backup copy elsewhere (KNOWN_LIMITATIONS).
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path

KEEP = 14
MANIFEST_VERSION = 1
# Full checks (hash + integrity) are not free on a large database, so the backup list does not redo them on every
# page load: it shows the last full result for an unchanged file (same size and mtime) or a cheap size check.
_CHECKED: dict[str, tuple[tuple[int, int], dict]] = {}


def backup_dir_for(conn: sqlite3.Connection) -> Path:
    """Backups live next to the database file (<data_dir>/backups)."""
    db_file = conn.execute("PRAGMA database_list").fetchone()[2]
    d = Path(db_file).parent / "backups"
    d.mkdir(parents=True, exist_ok=True)
    return d


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _manifest_path(p: Path) -> Path:
    return p.with_suffix(".json")


def _read_manifest(p: Path) -> dict | None:
    m = _manifest_path(p)
    if not m.exists():
        return None
    try:
        d = json.loads(m.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def _inspect(path: Path) -> dict:
    """Open a database file read-only: integrity, schema version, paper chain heads."""
    out = {"integrity": "error", "schema_version": None, "paper_chain_head": None, "paper_bets": None,
           "settlement_chain_head": None, "paper_settlements": None}
    try:
        # a percent-encoded file:/// URI: user folders with spaces, '#', '?' or non-ASCII letters stay valid
        c = sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro", uri=True)
    except sqlite3.Error as e:
        out["integrity"] = f"cannot open: {e}"
        return out
    try:
        out["integrity"] = c.execute("PRAGMA integrity_check").fetchone()[0]
        try:
            out["schema_version"] = int(c.execute("SELECT MAX(version) FROM schema_version").fetchone()[0] or 0)
        except sqlite3.Error:
            out["schema_version"] = 0
        for table, head_key, n_key in (("paper_bets", "paper_chain_head", "paper_bets"),
                                       ("paper_settlements", "settlement_chain_head", "paper_settlements")):
            try:
                row = c.execute(f"SELECT hash FROM {table} ORDER BY id DESC LIMIT 1").fetchone()
                out[head_key] = row[0] if row else None
                out[n_key] = int(c.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
            except sqlite3.Error:
                pass          # an old schema without the table
    except sqlite3.Error as e:
        out["integrity"] = f"error: {e}"
    finally:
        c.close()
    return out


def verify(path: Path) -> bool:
    """SQLite integrity check only (kept for callers that need a yes/no)."""
    return _inspect(path)["integrity"] == "ok"


def _file_key(path: Path) -> tuple[int, int]:
    st = path.stat()
    return (st.st_size, st.st_mtime_ns)


def check_backup(path: Path) -> dict:
    """Full check of one backup file against its manifest. status: ok | legacy | checksum mismatch | damaged."""
    res = _check_backup(path)
    res["checked_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    _CHECKED[str(path)] = (_file_key(path), res)
    return res


def _check_backup(path: Path) -> dict:
    man = _read_manifest(path)
    info = _inspect(path)
    res = {"integrity": info["integrity"], "schema_version": info["schema_version"],
           "sha256": None, "manifest": man is not None}
    if info["integrity"] != "ok":
        res["status"] = "damaged"
        res["detail"] = f"SQLite integrity check: {info['integrity']}"
        return res
    if man is None:
        res["status"] = "legacy"
        res["detail"] = "made before checksums were recorded: integrity check passed, no checksum to compare"
        return res
    digest = sha256_file(path)
    res["sha256"] = digest
    if digest != man.get("sha256") or path.stat().st_size != man.get("bytes"):
        res["status"] = "checksum mismatch"
        res["detail"] = "the file differs from the checksum recorded when the backup was made"
        return res
    res["status"] = "ok"
    res["detail"] = "checksum and integrity check verified"
    return res


COPY_LIMIT_S = 60.0


def _copy(src_file: str, dst_path: Path) -> None:
    """Copies the database through a connection of its own. SQLite refuses to copy from a connection that is inside a write
    transaction, and the app's connection is shared with the jobs: a busy job kept a backup waiting without an end. A
    second connection reads the last committed state and neither waits for the writers nor stops them (WAL)."""
    deadline = time.monotonic() + COPY_LIMIT_S

    def guard(status: int, remaining: int, total: int) -> None:
        if status != sqlite3.SQLITE_DONE and time.monotonic() > deadline:
            raise TimeoutError(f"the database could not be copied within {COPY_LIMIT_S:.0f} seconds")

    src = sqlite3.connect(src_file, timeout=30)
    dst = sqlite3.connect(str(dst_path), timeout=30)
    try:
        # SQLite would wait for the disk ten times per copy; on a slow or busy disk a small backup stood still for many
        # seconds. An unfinished copy is worthless anyway, so the disk is waited for once, when the file is complete.
        dst.execute("PRAGMA synchronous=OFF")
        src.backup(dst, progress=guard)
        # the copy inherits WAL mode from the live database; a backup must be ONE self-contained file
        # (no -wal/-shm companions that can go missing when it is copied elsewhere)
        dst.execute("PRAGMA journal_mode=DELETE")
    finally:
        dst.close()
        src.close()
    with open(dst_path, "r+b") as f:
        os.fsync(f.fileno())


def _remove(path: Path) -> bool:
    """Best effort: Windows does not delete a file that another request or a virus scanner has open. A new backup that was
    made and checked must not be reported as failed because an old one could not be removed."""
    ok = True
    for p in (path, Path(f"{path}-wal"), Path(f"{path}-shm"), Path(f"{path}-journal")):
        try:
            p.unlink(missing_ok=True)
        except OSError:
            ok = False
    return ok


def create_backup(conn: sqlite3.Connection, reason: str = "manual") -> dict:
    d = backup_dir_for(conn)
    name = f"analyst-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S-%f')}-{reason}.sqlite3"
    dst_path = d / name
    try:
        _copy(conn.execute("PRAGMA database_list").fetchone()[2], dst_path)
        info = _inspect(dst_path)
        if info["integrity"] != "ok":
            raise RuntimeError(f"backup copy failed its integrity check ({info['integrity']}); nothing was kept")
    except BaseException:
        _remove(dst_path)
        raise
    manifest = {
        "manifest_version": MANIFEST_VERSION,
        "name": name,
        "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "reason": reason,
        "bytes": dst_path.stat().st_size,
        "sha256": sha256_file(dst_path),
        **info,
    }
    _manifest_path(dst_path).write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    prune(d)
    return {"name": name, "bytes": manifest["bytes"], "sha256": manifest["sha256"],
            "schema_version": info["schema_version"], "paper_chain_head": info["paper_chain_head"]}


def list_backups(conn: sqlite3.Connection, check: bool = True) -> list[dict]:
    out = []
    for p in sorted(backup_dir_for(conn).glob("analyst-*.sqlite3"), reverse=True):
        man = _read_manifest(p) or {}
        try:
            st = p.stat()
        except FileNotFoundError:       # an old copy that another request just removed
            continue
        row = {"name": p.name, "bytes": st.st_size,
               "created": man.get("created") or
               datetime.fromtimestamp(st.st_mtime, timezone.utc).isoformat(timespec="seconds"),
               "reason": man.get("reason"), "sha256": man.get("sha256"),
               "schema_version": man.get("schema_version"),
               "paper_chain_head": man.get("paper_chain_head"), "paper_bets": man.get("paper_bets")}
        if check:
            cached = _CHECKED.get(str(p))
            if cached and cached[0] == (st.st_size, st.st_mtime_ns):
                c = cached[1]
                row.update(status=c["status"], detail=c["detail"], checked_at=c.get("checked_at"))
                if row["schema_version"] is None:
                    row["schema_version"] = c.get("schema_version")
            elif not man:
                row.update(status="legacy", detail="no checksum recorded (made before manifests); not verified yet",
                           checked_at=None)
            elif man.get("bytes") != row["bytes"]:
                row.update(status="checksum mismatch", detail="file size differs from the size recorded at backup "
                           "time", checked_at=None)
            else:
                row.update(status="unverified", detail="checksum recorded; run Verify to re-hash the file now",
                           checked_at=None)
        out.append(row)
    return out


KEEP_PRE_MIGRATE = 3     # copies made before an app update changed the schema are kept apart from the daily ones


def prune(d: Path, keep: int = KEEP) -> None:
    files = sorted(d.glob("analyst-*.sqlite3"), reverse=True)
    pre = [p for p in files if "-pre-migrate-" in p.name]
    regular = [p for p in files if "-pre-migrate-" not in p.name]
    for p in regular[keep:] + pre[KEEP_PRE_MIGRATE:]:
        if _remove(p):                  # a file in use stays, with its manifest, and is removed after a later backup
            _remove(_manifest_path(p))


def _resolve(conn: sqlite3.Connection, name: str) -> Path:
    if "/" in name or "\\" in name or not name.startswith("analyst-") or not name.endswith(".sqlite3"):
        raise ValueError("invalid backup name")
    p = backup_dir_for(conn) / name
    if not p.exists():
        raise FileNotFoundError(name)
    return p


def verify_backup(conn: sqlite3.Connection, name: str) -> dict:
    return {"name": name, **check_backup(_resolve(conn, name))}


KEEP_ROWS = {"holdout_runs": "1=1", "audit_log": "action IN ('backup.restore', 'backup.gap')"}


def _rows(conn: sqlite3.Connection, sql: str) -> list[dict]:
    try:
        cur = conn.execute(sql)
    except sqlite3.OperationalError:            # a database from before the table existed
        return []
    names = [c[0] for c in cur.description]
    return [dict(zip(names, r)) for r in cur.fetchall()]


def _paper(conn: sqlite3.Connection) -> list[dict]:
    return _rows(conn, "SELECT hash, strategy, status FROM paper_bets ORDER BY id")


def _keep_evidence(conn: sqlite3.Connection, kept: dict[str, list[dict]], paper: list[dict]) -> dict:
    """Writes back what a restore must not erase and records the paper bets that are missing now."""
    n = {}
    for table, where in KEEP_ROWS.items():
        def content(r):
            return tuple((k, v) for k, v in sorted(r.items()) if k != "id")
        have = {content(r) for r in _rows(conn, f"SELECT * FROM {table} WHERE {where}")}
        n[table] = 0
        for r in kept[table]:
            if content(r) not in have:
                r = {k: v for k, v in r.items() if k != "id"}
                n[table] += conn.execute(f"INSERT OR IGNORE INTO {table} ({','.join(r)}) VALUES ({','.join('?' for _ in r)})",
                                         tuple(r.values())).rowcount
    have = {r["hash"] for r in _paper(conn)}
    lost = [r for r in paper if r["hash"] not in have]
    if lost:
        conn.execute("INSERT INTO audit_log(created_at, action, reason, payload_json) VALUES (?,?,?,?)",
                     (datetime.now(timezone.utc).isoformat(timespec="seconds"), "backup.gap", "the restored backup is older than these paper bets",
                      json.dumps({"bets": [[r["hash"], r["strategy"]] for r in lost]})))
    if conn.in_transaction:
        conn.commit()
    return {"holdout_results_kept": n["holdout_runs"], "paper_bets_missing": len(lost),
            "paper_bets_missing_settled": sum(r["status"] != "open" for r in lost)}


def restore_backup(conn: sqlite3.Connection, name: str) -> dict:
    from .migrations import LATEST, migrate

    src_path = _resolve(conn, name)
    chk = check_backup(src_path)
    if chk["status"] in ("damaged", "checksum mismatch"):
        raise ValueError(f"backup not restored: {chk['status']} ({chk['detail']})")
    if (chk["schema_version"] or 0) > LATEST:
        raise ValueError(f"backup not restored: it is from a newer version of the app (schema "
                         f"{chk['schema_version']} > {LATEST}); restoring it here could lose data")
    safety = create_backup(conn, "pre-restore")
    kept, paper = {t: _rows(conn, f"SELECT * FROM {t} WHERE {w} ORDER BY id") for t, w in KEEP_ROWS.items()}, _paper(conn)
    src = sqlite3.connect(str(src_path))
    try:
        src.backup(conn)
    finally:
        src.close()
    applied = migrate(conn)       # an older backup is brought up to the schema this app expects
    evidence = _keep_evidence(conn, kept, paper)
    after = conn.execute("PRAGMA integrity_check").fetchone()[0]
    return {**evidence, "restored": name, "safety_backup": safety["name"], "backup_status": chk["status"],
            "migrations_applied": applied, "integrity_after": after}


def auto_backup_if_due(conn: sqlite3.Connection, hours: float = 24) -> dict | None:
    b = list_backups(conn, check=False)
    if b:
        last = datetime.fromisoformat(b[0]["created"])
        if (datetime.now(timezone.utc) - last).total_seconds() < hours * 3600:
            return None
    return create_backup(conn, "auto")
