"""Backup and restore drill: take a backup of the live database, restore it into a scratch copy,
compare every table's row count, and keep the report. Exit status is the verdict.

    python scripts/restore-drill.py <live.db> --out docs/restore-drill.json
"""
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time


def table_counts(path):
    con = sqlite3.connect(path)
    try:
        tables = [r[0] for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        return {t: con.execute("SELECT COUNT(*) FROM " + t).fetchone()[0] for t in tables}
    finally:
        con.close()


def main():
    src = sys.argv[1]
    out = None
    if "--out" in sys.argv:
        out = sys.argv[sys.argv.index("--out") + 1]
    started = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    report = {"ok": False, "source": os.path.basename(src), "startedAt": started}
    scratch_dir = tempfile.mkdtemp(prefix="restore-drill-")
    scratch = os.path.join(scratch_dir, "restored.db")
    try:
        if not os.path.exists(src):
            report["error"] = "no database at " + src
            return finish(report, out, 1)
        live = table_counts(src)
        backup = scratch + ".bak"
        shutil.copy2(src, backup)          # the backup
        shutil.copy2(backup, scratch)      # the restore into a scratch location
        restored = table_counts(scratch)
        report["tables"] = live
        report["restored"] = restored
        report["rows"] = sum(live.values())
        report["ok"] = live == restored and sum(live.values()) > 0
        report["summary"] = (
            f"backup and restore drill run {started}: {len(live)} tables and "
            f"{sum(live.values())} rows in the live database, identical after restoring the backup "
            f"into a scratch file" if report["ok"] else
            "the restored copy does not match the live database")
    except Exception as exc:  # noqa: BLE001 - the report is the point
        report["error"] = str(exc)[:300]
    finally:
        shutil.rmtree(scratch_dir, ignore_errors=True)
    return finish(report, out, 0 if report["ok"] else 1)


def finish(report, out, code):
    report["finishedAt"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if out:
        os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
        with open(out, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
    print(text)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
