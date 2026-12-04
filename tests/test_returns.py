"""Returns (credit notes), stock valuation, persistence of returns, and the HTTP API."""
import json
import os
import tempfile
import threading
import unittest
import urllib.request
import urllib.error
from datetime import date
from decimal import Decimal

from dukkan import db
from dukkan.seed import build_seeded_store
from dukkan.store import Store, StoreError

D = date(2026, 11, 25)


def small():
    s = Store()
    s.owner_investment(10000, D)
    s.add_product("A", "Rice", 20, 12, 0, tax_rate="0.14")
    s.add_product("B", "Sugar", 10, 6, 0, tax_rate="0")
    s.restock("A", 50, D)
    s.restock("B", 50, D)
    c = s.new_cart(); c.add("A", 5); c.add("B", 4)
    inv = s.checkout(c, "Ali", D)
    return s, inv


class ReturnTests(unittest.TestCase):
    def test_return_restores_stock_and_reverses_books(self):
        s, inv = small()
        before_stock = s.products["A"].stock
        rec = s.return_items(inv.id, {"A": 2}, D)
        self.assertEqual(s.products["A"].stock, before_stock + 2)
        self.assertEqual(rec["subtotal"], Decimal("40.00"))
        self.assertEqual(rec["vat"], Decimal("5.60"))
        self.assertEqual(rec["refund"], Decimal("45.60"))
        tb = s.ledger.trial_balance()
        self.assertEqual(sum(r["debit"] for r in tb), sum(r["credit"] for r in tb))
        # sales 5*20+4*10=140 less 40 returned
        self.assertEqual(s.ledger.balance("4000"), Decimal("100.00"))
        # COGS 5*12+4*6=84 less 2*12
        self.assertEqual(s.ledger.balance("5000"), Decimal("60.00"))

    def test_exempt_item_return_has_no_vat(self):
        s, inv = small()
        rec = s.return_items(inv.id, {"B": 1}, D)
        self.assertEqual(rec["vat"], Decimal("0.00"))
        self.assertEqual(rec["refund"], Decimal("10.00"))

    def test_cannot_over_return_or_return_unsold(self):
        s, inv = small()
        s.return_items(inv.id, {"A": 4}, D)
        with self.assertRaises(StoreError):
            s.return_items(inv.id, {"A": 2}, D)        # only 1 left
        with self.assertRaises(StoreError):
            s.return_items(999, {"A": 1}, D)
        with self.assertRaises(StoreError):
            s.return_items(inv.id, {"Z": 1}, D)
        with self.assertRaises(StoreError):
            s.return_items(inv.id, {"A": 0}, D)
        with self.assertRaises(StoreError):
            s.return_items(inv.id, {}, D)

    def test_failed_return_changes_nothing(self):
        s, inv = small()
        stock = s.products["A"].stock
        n = len(s.ledger.entries)
        with self.assertRaises(StoreError):
            s.return_items(inv.id, {"A": 1, "B": 99}, D)
        self.assertEqual(s.products["A"].stock, stock)
        self.assertEqual(len(s.ledger.entries), n)
        self.assertEqual(s.returns, [])

    def test_stock_valuation(self):
        s, _ = small()
        v = s.stock_valuation()
        self.assertEqual(v["total"], Decimal("45") * 12 + Decimal("46") * 6)

    def test_returns_survive_restart(self):
        s, inv = small()
        s.return_items(inv.id, {"A": 3}, D)
        fd, path = tempfile.mkstemp(suffix=".db"); os.close(fd); os.unlink(path)
        try:
            db.save(s, path)
            t = db.load(path)
            self.assertEqual(t.returns, s.returns)
            self.assertEqual(t.returned_qty(inv.id), {"A": 3})
            with self.assertRaises(StoreError):
                t.return_items(inv.id, {"A": 3}, D)   # only 2 left after restart
        finally:
            if os.path.exists(path): os.unlink(path)
