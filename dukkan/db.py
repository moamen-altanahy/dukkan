"""SQLite persistence: snapshot and restore the full store state.

State is written transactionally (all-or-nothing) so a crash mid-save can
never leave the books half-written.
"""
from __future__ import annotations

import itertools
import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

from .ledger import Ledger, Account, Entry, Line
from .store import DEFAULT_TAX_RATE, Store, Product, Invoice, InvoiceLine

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (code TEXT PRIMARY KEY, name TEXT, type TEXT);
CREATE TABLE IF NOT EXISTS entries (id INTEGER PRIMARY KEY, date TEXT, description TEXT);
CREATE TABLE IF NOT EXISTS entry_lines (entry_id INTEGER, account TEXT, debit TEXT, credit TEXT);
CREATE TABLE IF NOT EXISTS products (sku TEXT PRIMARY KEY, name TEXT, price TEXT, cost TEXT, stock INTEGER, tax_rate TEXT, name_ar TEXT);
CREATE TABLE IF NOT EXISTS invoices (id INTEGER PRIMARY KEY, date TEXT, customer TEXT,
                                     subtotal TEXT, vat TEXT, total TEXT);
CREATE TABLE IF NOT EXISTS invoice_lines (invoice_id INTEGER, sku TEXT, name TEXT, qty INTEGER,
                                          unit_price TEXT, subtotal TEXT, vat TEXT, total TEXT);
CREATE TABLE IF NOT EXISTS returns (id INTEGER PRIMARY KEY, invoice_id INTEGER, date TEXT,
                                    subtotal TEXT, vat TEXT, refund TEXT);
CREATE TABLE IF NOT EXISTS return_lines (return_id INTEGER, sku TEXT, qty INTEGER);
CREATE INDEX IF NOT EXISTS idx_invoices_date ON invoices(date);
CREATE INDEX IF NOT EXISTS idx_invoice_lines_invoice ON invoice_lines(invoice_id);
CREATE INDEX IF NOT EXISTS idx_entry_lines_entry ON entry_lines(entry_id);
CREATE INDEX IF NOT EXISTS idx_entries_date ON entries(date);
CREATE INDEX IF NOT EXISTS idx_return_lines_return ON return_lines(return_id);
"""



def _connect(target):
    from .sql import Db
    return target.connect() if isinstance(target, Db) else sqlite3.connect(str(target))


def save(store: Store, path):
    con = _connect(path)
    try:
        with con:  # one transaction: full replace
            con.executescript(SCHEMA)
            # the whole shop is replaced on every save; Postgres does it in one round trip
            if getattr(con, "multi_statement", False):
                con.execute("; ".join(f"DELETE FROM {t}" for t in TABLES))
            else:
                for t in TABLES:
                    con.execute(f"DELETE FROM {t}")
            con.executemany(
                "INSERT INTO accounts VALUES (?,?,?)",
                [(a.code, a.name, a.type) for a in store.ledger.accounts.values()],
            )
            con.executemany(
                "INSERT INTO entries VALUES (?,?,?)",
                [(e.id, e.date.isoformat(), e.description) for e in store.ledger.entries],
            )
            con.executemany(
                "INSERT INTO entry_lines VALUES (?,?,?,?)",
                [(e.id, ln.account, str(ln.debit), str(ln.credit))
                 for e in store.ledger.entries for ln in e.lines],
            )
            con.executemany(
                "INSERT INTO products VALUES (?,?,?,?,?,?,?)",
                [(p.sku, p.name, str(p.price), str(p.cost), p.stock,
                  str(p.tax_rate), p.name_ar) for p in store.products.values()],
            )
            con.executemany(
                "INSERT INTO invoices VALUES (?,?,?,?,?,?)",
                [(i.id, i.date.isoformat(), i.customer, str(i.subtotal), str(i.vat), str(i.total))
                 for i in store.invoices],
            )
            con.executemany(
                "INSERT INTO invoice_lines VALUES (?,?,?,?,?,?,?,?)",
                [(i.id, l.sku, l.name, l.qty, str(l.unit_price), str(l.subtotal), str(l.vat), str(l.total))
                 for i in store.invoices for l in i.lines],
            )
            con.executemany(
                "INSERT INTO returns VALUES (?,?,?,?,?,?)",
                [(r["id"], r["invoice_id"], r["date"].isoformat(), str(r["subtotal"]),
                  str(r["vat"]), str(r["refund"])) for r in store.returns],
            )
            con.executemany(
                "INSERT INTO return_lines VALUES (?,?,?)",
                [(r["id"], sku, qty) for r in store.returns for sku, qty in r["lines"].items()],
            )
    finally:
        con.close()


TABLES = ("accounts", "entries", "entry_lines", "products", "invoices",
          "invoice_lines", "returns", "return_lines")


def dump_rows(target) -> dict:
    """Every row of every table, as plain JSON-able lists (works on SQLite and Postgres)."""
    con = _connect(target)
    try:
        con.executescript(SCHEMA)
        return {t: [list(r) for r in con.execute(f"SELECT * FROM {t}").fetchall()] for t in TABLES}
    finally:
        con.close()


def restore_rows(target, tables: dict):
    """Replace the shop with the given rows, in one transaction."""
    con = _connect(target)
    try:
        with con:
            con.executescript(SCHEMA)
            for t in TABLES:
                con.execute(f"DELETE FROM {t}")
            for t in TABLES:
                rows = tables.get(t) or []
                if rows:
                    con.executemany(f"INSERT INTO {t} VALUES ({','.join(['?'] * len(rows[0]))})", rows)
    finally:
        con.close()


COLUMNS = {
    "accounts": "code, name, type",
    "entries": "id, date, description",
    "entry_lines": "entry_id, account, debit, credit",
    "products": "sku, name, price, cost, stock, tax_rate, name_ar",
    "invoices": "id, date, customer, subtotal, vat, total",
    "invoice_lines": "invoice_id, sku, name, qty, unit_price, subtotal, vat, total",
    "returns": "id, invoice_id, date, subtotal, vat, refund",
    "return_lines": "return_id, sku, qty",
}
_JSON_ROWS = "SELECT " + ", ".join(
    "COALESCE((SELECT json_agg(json_build_array(" + COLUMNS[t] + ")) FROM " + t + "), '[]'::json)"
    for t in TABLES)


def load(path) -> Store:
    from .sql import Db
    con = _connect(path)
    try:
        if isinstance(path, Db) and path.dsn:
            # one round trip instead of nine: the whole shop comes back as JSON columns
            row = con.execute(_JSON_ROWS).fetchone()
            rows = {t: [list(r) for r in row[i]] for i, t in enumerate(TABLES)}
        else:
            con.executescript(SCHEMA)  # older database files predate the returns tables
            rows = {t: con.execute(f"SELECT * FROM {t}").fetchall() for t in TABLES}
    finally:
        con.close()
    if not rows["accounts"]:
        raise ValueError(f"no saved store in {path}")

    ledger = Ledger()
    from .store import Store
    ar_names = {code: name for code, name, _t in Store.CHART}
    for code, name, type_ in rows["accounts"]:
        if name in Store.OLD_NAMES and code in ar_names:
            name = ar_names[code]  # shops saved before the Arabic chart of accounts
        ledger.accounts[code] = Account(code, name, type_)
    lines_by_entry: dict[int, list] = {}
    for entry_id, account, debit, credit in rows["entry_lines"]:
        lines_by_entry.setdefault(entry_id, []).append(
            Line(account, Decimal(debit), Decimal(credit)))
    max_entry = 0
    for entry_id, day, description in rows["entries"]:
        ledger.entries.append(Entry(entry_id, date.fromisoformat(day), description,
                                    lines_by_entry.get(entry_id, [])))
        max_entry = max(max_entry, entry_id)
    ledger._ids = itertools.count(max_entry + 1)

    store = Store.__new__(Store)  # bypass __init__: accounts/products come from the file
    store.ledger = ledger
    store.default_tax_rate = DEFAULT_TAX_RATE
    store.products = {
        sku: Product(sku, name, Decimal(price), Decimal(cost), stock,
                     Decimal(tax_rate), name_ar)
        for sku, name, price, cost, stock, tax_rate, name_ar in rows["products"]
    }
    inv_lines: dict[int, list] = {}
    for invoice_id, sku, name, qty, unit_price, subtotal, vat, total in rows["invoice_lines"]:
        inv_lines.setdefault(invoice_id, []).append(InvoiceLine(
            sku, name, qty, Decimal(unit_price), Decimal(subtotal), Decimal(vat), Decimal(total)))
    store.invoices = []
    max_inv = 0
    for inv_id, day, customer, subtotal, vat, total in rows["invoices"]:
        store.invoices.append(Invoice(inv_id, date.fromisoformat(day), customer,
                                      inv_lines.get(inv_id, []),
                                      Decimal(subtotal), Decimal(vat), Decimal(total)))
        max_inv = max(max_inv, inv_id)
    store._inv_ids = itertools.count(max_inv + 1)
    ret_lines: dict[int, dict] = {}
    for rid, sku, qty in rows["return_lines"]:
        ret_lines.setdefault(rid, {})[sku] = qty
    store.returns = [{"id": rid, "invoice_id": inv_id, "date": date.fromisoformat(day),
                      "lines": ret_lines.get(rid, {}), "subtotal": Decimal(sub),
                      "vat": Decimal(vat), "refund": Decimal(refund)}
                     for rid, inv_id, day, sub, vat, refund in rows["returns"]]
    return store


def load_or_seed(path, seed_factory) -> Store:
    """Load the saved store if it has any rows, else seed and save."""
    from .sql import Db
    empty = False
    if isinstance(path, Db):
        con = path.connect()
        try:
            empty = con.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] == 0
        except Exception:
            empty = True
        finally:
            con.close()
    else:
        path = Path(path)
        empty = not (path.exists() and path.stat().st_size > 0)
    if not empty:
        try:
            return load(path)
        except (ValueError, sqlite3.Error):
            pass
    store = seed_factory()
    save(store, path)
    return store
