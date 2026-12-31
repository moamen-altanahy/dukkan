#!/usr/bin/env python3
"""Export this app's own database to data/star/*.csv, one CSV per table, plus a README.

Nothing here invents a row. A table that is empty is written with its header and no rows, and the
README says so, because a dashboard built on it has to say the same thing.

    python3 scripts/export_star.py --db data/app.db --dims parties,users

Every CSV keeps the column names the database uses, so a figure on the dashboard can be traced back
to a column with one search. The README records the row count per table and the keys that join
them, which is what Power BI needs to build the relationships.
"""
import argparse
import csv
import json
import os
import sqlite3
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "data", "star")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True, help="the database file to read")
    ap.add_argument("--dims", default="", help="comma-separated tables to write as dim_<name>")
    ap.add_argument("--skip", default="", help="comma-separated tables to leave out (auth, sessions, sqlite_*)")
    args = ap.parse_args()
    dims = {d.strip() for d in args.dims.split(",") if d.strip()}
    skip = {s.strip() for s in args.skip.split(",") if s.strip()}
    db = args.db if os.path.isabs(args.db) else os.path.join(ROOT, args.db)
    if not os.path.exists(db):
        sys.exit("no database at %s" % db)
    con = sqlite3.connect(db)
    con.row_factory = sqlite3.Row
    os.makedirs(OUT, exist_ok=True)
    tables = [r[0] for r in con.execute("select name from sqlite_master where type='table' order by name")]
    manifest, notes = {}, []
    for t in tables:
        if t.startswith("sqlite_") or t in skip:
            continue
        rows = con.execute('select * from "%s"' % t).fetchall()
        name = ("dim_" + t) if t in dims else t
        cols = [d[0] for d in con.execute('select * from "%s" limit 0' % t).description]
        with open(os.path.join(OUT, name + ".csv"), "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(cols)
            for r in rows:
                w.writerow(["" if r[c] is None else r[c] for c in cols])
        manifest[name] = {"source_table": t, "rows": len(rows), "columns": cols}
        notes.append("| `%s` | %s | %d | %s |" % (name, t, len(rows), ", ".join(cols)))
    with open(os.path.join(OUT, "manifest.json"), "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=2, ensure_ascii=False)
    with open(os.path.join(OUT, "README.md"), "w", encoding="utf-8") as fh:
        fh.write("# Star export\n\n")
        fh.write("Written by `scripts/export_star.py` out of the app's own database (`%s`). "
                 "No row is typed by hand; an empty table is written with its header and says 0 rows.\n\n" % os.path.relpath(db, ROOT))
        fh.write("| file | table | rows | columns |\n| --- | --- | --- | --- |\n")
        fh.write("\n".join(notes) + "\n\n")
        fh.write("Fact tables keep the grain of their source table: one row per %s. "
                 "Dimension tables are the tables marked `dim_`; join them on the id column they share "
                 "with the fact table (`party_id`, `invoice_id`, `code`, ...).\n" % "record")
    print("wrote %d files to data/star" % (len(manifest) + 2))
    for k, v in manifest.items():
        print("  %-18s %6d rows" % (k, v["rows"]))


if __name__ == "__main__":
    main()
