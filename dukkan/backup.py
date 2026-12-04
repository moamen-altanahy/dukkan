"""Backup and restore of the SQLite database (stdlib only).

CLI:  python -m dukkan.backup [output-file]
Backups include user accounts (password hashes), so keep them private.
"""
from __future__ import annotations

import os
import shutil
import sqlite3
import sys
import tempfile
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from . import db

KEEP = 20


class RestoreError(Exception):
    pass


def export_json(target) -> bytes:
    """Portable backup: every table as rows. The same file restores on SQLite or Postgres."""
    import json
    payload = {"dukkan_backup": 1, "created": datetime.now().isoformat(timespec="seconds"),
               "tables": db.dump_rows(target)}
    return json.dumps(payload, ensure_ascii=False).encode()


def import_json(data: bytes, target):
    """Validate a JSON backup and write it over the shop. Raises before touching anything."""
    import json
    try:
        payload = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise RestoreError("this is not a Dukkan backup file")
    if not isinstance(payload, dict) or payload.get("dukkan_backup") != 1:
        raise RestoreError("this is not a Dukkan backup file")
    tables = payload.get("tables")
    if not isinstance(tables, dict) or "products" not in tables:
        raise RestoreError("this is not a Dukkan backup file")
    for name in db.TABLES:
        rows = tables.get(name) or []
        if not isinstance(rows, list):
            raise RestoreError(f"damaged backup: {name}")
    db.restore_rows(target, tables)
    return db.load(target)


def snapshot(src: str | Path, dest: str | Path):
    """Consistent copy of a live database using SQLite's backup API."""
    s = sqlite3.connect(str(src))
    d = sqlite3.connect(str(dest))
    try:
        s.backup(d)
    finally:
        d.close()
        s.close()


def backup_dir(db_path: str | Path) -> Path:
    d = Path(db_path).resolve().parent / "backups"
    d.mkdir(exist_ok=True)
    return d


def auto_backup(db_path: str | Path, label: str = "auto") -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out = backup_dir(db_path) / f"dukkan-{stamp}-{label}.db"
    n = 1
    while out.exists():
        out = out.with_name(f"dukkan-{stamp}-{label}-{n}.db"); n += 1
    snapshot(db_path, out)
    for old in sorted(backup_dir(db_path).glob("dukkan-*.db"))[:-KEEP]:
        old.unlink()
    return out


def validate_and_load(data: bytes):
    """Check an uploaded database file and return the Store it contains. Raises RestoreError."""
    if not data.startswith(b"SQLite format 3\x00"):
        raise RestoreError("this is not a Dukkan database file")
    fd, tmp = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        Path(tmp).write_bytes(data)
        con = sqlite3.connect(tmp)
        try:
            ok = con.execute("PRAGMA integrity_check").fetchone()[0]
        except sqlite3.Error as e:
            raise RestoreError(f"damaged database file: {e}")
        finally:
            con.close()
        if ok != "ok":
            raise RestoreError("database failed the integrity check")
        try:
            store = db.load(tmp)
        except (ValueError, sqlite3.Error, ArithmeticError, KeyError) as e:
            raise RestoreError(f"not a valid Dukkan database: {e}")
        tb = store.ledger.trial_balance()
        if sum((r["debit"] for r in tb), Decimal("0")) != sum((r["credit"] for r in tb), Decimal("0")):
            raise RestoreError("the books in this file do not balance")
        if not store.products:
            raise RestoreError("this file has no products")
        return store
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


if __name__ == "__main__":
    path = os.environ.get("DUKKAN_DB", "dukkan.db")
    out = sys.argv[1] if len(sys.argv) > 1 else str(auto_backup(path, "manual"))
    if len(sys.argv) > 1:
        snapshot(path, out)
    print("backup written:", out)
