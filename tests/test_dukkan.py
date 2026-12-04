"""Unit tests for Dukkan: ledger rules, checkout flow, reports, analytics."""
import unittest
from datetime import date
from decimal import Decimal

from dukkan.ledger import Ledger, LedgerError, Line
from dukkan.store import Store, StoreError, VAT_RATE, money
from dukkan.seed import build_seeded_store, PRODUCTS, DAYS
from dukkan import analytics

D1 = date(2026, 11, 20)


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.ledger = Ledger()
        self.ledger.add_account("1000", "Cash", "asset")
        self.ledger.add_account("4000", "Sales", "revenue")

    def test_unbalanced_entry_rejected(self):
        with self.assertRaises(LedgerError):
            self.ledger.post("bad", [Line("1000", debit=Decimal("100")),
                                     Line("4000", credit=Decimal("90"))])

    def test_one_sided_and_zero_lines_rejected(self):
        with self.assertRaises(LedgerError):
            self.ledger.post("bad", [Line("1000", debit=Decimal("5"), credit=Decimal("5")),
                                     Line("4000", credit=Decimal("0"))])
        with self.assertRaises(LedgerError):
            self.ledger.post("bad", [Line("1000", debit=Decimal("0")),
                                     Line("4000", credit=Decimal("0"))])

    def test_unknown_account_rejected(self):
        with self.assertRaises(LedgerError):
            self.ledger.post("bad", [Line("9999", debit=Decimal("1")),
                                     Line("1000", credit=Decimal("1"))])

    def test_balance_normal_direction(self):
        self.ledger.post("sale", [Line("1000", debit=Decimal("100")),
                                  Line("4000", credit=Decimal("100"))], D1)
        self.assertEqual(self.ledger.balance("1000"), Decimal("100"))  # asset
        self.assertEqual(self.ledger.balance("4000"), Decimal("100"))  # revenue


class CheckoutTests(unittest.TestCase):
    def setUp(self):
        self.store = Store()
        self.store.add_product("A", "Widget", "100", "60", stock=5)
        self.store.add_product("B", "Gadget", "50", "20", stock=2)
        self.store.owner_investment(10000, when=D1)

    def test_invoice_totals_include_vat(self):
        cart = self.store.new_cart()
        cart.add("A", 2)
        cart.add("B", 1)
        inv = self.store.checkout(cart, "Test", when=D1)
        self.assertEqual(inv.subtotal, Decimal("250.00"))
        self.assertEqual(inv.vat, money(Decimal("250.00") * VAT_RATE))
        self.assertEqual(inv.total, inv.subtotal + inv.vat)
        self.assertEqual(sum(l.total for l in inv.lines), inv.total)

    def test_stock_decremented_and_cash_posted(self):
        cart = self.store.new_cart()
        cart.add("A", 2)
        inv = self.store.checkout(cart, "Test", when=D1)
        self.assertEqual(self.store.products["A"].stock, 3)
        cash = self.store.ledger.balance("1000")
        self.assertEqual(cash, Decimal("10000.00") + inv.total)

    def test_insufficient_stock_is_atomic(self):
        cart = self.store.new_cart()
        cart.add("B", 3)  # only 2 in stock
        with self.assertRaises(StoreError):
            self.store.checkout(cart, "Test", when=D1)
        self.assertEqual(self.store.products["B"].stock, 2)
        self.assertEqual(len(self.store.invoices), 0)
        self.assertEqual(len(self.store.ledger.entries), 1)  # only the investment

    def test_empty_cart_rejected(self):
        with self.assertRaises(StoreError):
            self.store.checkout(self.store.new_cart(), "Test")

    def test_sale_journal_entries_balance(self):
        cart = self.store.new_cart()
        cart.add("A", 1)
        cart.add("B", 2)
        inv = self.store.checkout(cart, "Test", when=D1)
        entries = self.store.ledger.entries[-2:]
        self.assertIn("Sale invoice", entries[0].description)
        self.assertIn("COGS", entries[1].description)
        cogs = money(Decimal("60") + 2 * Decimal("20"))
        self.assertEqual(self.store.ledger.balance("5000"), cogs)
        self.assertEqual(self.store.ledger.balance("2000"), inv.vat)


class SeededStoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.store = build_seeded_store(date(2026, 11, 25))

    def test_trial_balance_balances(self):
        tb = self.store.ledger.trial_balance()
        dr = sum(r["debit"] for r in tb)
        cr = sum(r["credit"] for r in tb)
        self.assertEqual(dr, cr)

    def test_income_statement_consistency(self):
        pl = self.store.ledger.income_statement()
        self.assertEqual(pl["net_income"], pl["revenue"] - pl["expenses"])
        self.assertGreater(pl["net_income"], 0)

    def test_vat_liability_matches_invoices(self):
        vat_ledger = self.store.ledger.balance("2000")
        vat_invoices = sum((i.vat for i in self.store.invoices), Decimal("0"))
        self.assertEqual(vat_ledger, vat_invoices)

    def test_sales_revenue_matches_invoices(self):
        sales = self.store.ledger.balance("4000")
        subtotals = sum((i.subtotal for i in self.store.invoices), Decimal("0"))
        self.assertEqual(sales, subtotals)

    def test_inventory_account_matches_stock_cost(self):
        inv_value = self.store.ledger.balance("1100")
        stock_value = sum((money(p.cost * p.stock) for p in self.store.products.values()), Decimal("0"))
        self.assertEqual(inv_value, stock_value)

    def test_seed_generates_expected_history(self):
        self.assertEqual(len(self.store.products), len(PRODUCTS))
        self.assertGreaterEqual(len(self.store.invoices), DAYS * 3)
        days = analytics.daily_revenue(self.store.invoices)
        self.assertEqual(len(days), DAYS)

    def test_analytics_shapes(self):
        top = analytics.top_products(self.store.invoices)
        self.assertEqual(len(top), 5)
        self.assertGreaterEqual(top[0]["revenue"], top[-1]["revenue"])
        margins = analytics.gross_margin(self.store)
        self.assertTrue(all(0 < m["margin_pct"] < 100 for m in margins))
        summary = analytics.summary(self.store)
        self.assertEqual(summary["invoice_count"], len(self.store.invoices))


if __name__ == "__main__":
    unittest.main()
