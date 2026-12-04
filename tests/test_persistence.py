"""Persistence tests: save/load round-trip, simulated restart, per-item tax rates."""
import os
import tempfile
import unittest
from datetime import date
from decimal import Decimal

from dukkan import db
from dukkan.seed import build_seeded_store
from dukkan.store import Store, money

D1 = date(2026, 11, 25)


class PersistenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.tmp.close()
        self.path = self.tmp.name
        os.unlink(self.path)  # let db.create it fresh

    def tearDown(self):
        if os.path.exists(self.path):
            os.unlink(self.path)

    def test_round_trip_preserves_books_and_stock(self):
        store = build_seeded_store(D1)
        db.save(store, self.path)
        loaded = db.load(self.path)

        tb_before = store.ledger.trial_balance()
        tb_after = loaded.ledger.trial_balance()
        self.assertEqual(tb_before, tb_after)
        self.assertEqual(len(loaded.invoices), len(store.invoices))
        self.assertEqual(len(loaded.products), len(store.products))
        for sku, p in store.products.items():
            self.assertEqual(loaded.products[sku].stock, p.stock)
            self.assertEqual(loaded.products[sku].tax_rate, p.tax_rate)
        self.assertEqual(loaded.ledger.income_statement(),
                         store.ledger.income_statement())

    def test_restart_continues_without_corruption(self):
        store = build_seeded_store(D1)
        db.save(store, self.path)

        loaded = db.load(self.path)  # "restart"
        invoices_before = len(loaded.invoices)
        entries_before = len(loaded.ledger.entries)
        cart = loaded.new_cart()
        cart.add("RICE5", 1)
        inv = loaded.checkout(cart, "After restart", when=D1)
        self.assertEqual(inv.id, invoices_before + 1)  # id sequence continues
        self.assertEqual(len(loaded.invoices), invoices_before + 1)
        self.assertGreater(len(loaded.ledger.entries), entries_before)

        db.save(loaded, self.path)
        reloaded = db.load(self.path)  # second restart sees the new sale
        self.assertEqual(len(reloaded.invoices), invoices_before + 1)
        self.assertEqual(reloaded.ledger.trial_balance(), loaded.ledger.trial_balance())

    def test_load_or_seed_seeds_empty_and_loads_existing(self):
        seeded = db.load_or_seed(self.path, lambda: build_seeded_store(D1))
        n = len(seeded.invoices)
        again = db.load_or_seed(self.path, lambda: build_seeded_store(D1))
        self.assertEqual(len(again.invoices), n)  # loaded, not re-seeded


class TaxRateTests(unittest.TestCase):
    def test_zero_rated_item_has_no_tax(self):
        store = Store()
        store.add_product("A", "Exempt item", "100", "60", stock=5, tax_rate="0")
        store.add_product("B", "Taxed item", "100", "60", stock=5, tax_rate="0.14")
        cart = store.new_cart()
        cart.add("A", 1)
        cart.add("B", 1)
        inv = store.checkout(cart, "Tax test", when=D1)
        line_a = next(l for l in inv.lines if l.sku == "A")
        line_b = next(l for l in inv.lines if l.sku == "B")
        self.assertEqual(line_a.vat, Decimal("0.00"))
        self.assertEqual(line_b.vat, Decimal("14.00"))
        self.assertEqual(inv.vat, Decimal("14.00"))

    def test_seeded_store_includes_exempt_item(self):
        store = build_seeded_store(D1)
        self.assertEqual(store.products["SUGAR1"].tax_rate, Decimal("0"))
        # Tax liability equals the sum of invoice line VAT (mixed rates).
        vat_ledger = store.ledger.balance("2000")
        vat_lines = sum((l.vat for i in store.invoices for l in i.lines), Decimal("0"))
        self.assertEqual(vat_ledger, vat_lines)


if __name__ == "__main__":
    unittest.main()
