"""API tests: login, per-user shops, every write endpoint and the business rules behind them."""
import os
import sqlite3
import tempfile
import unittest

os.environ["DUKKAN_NO_AUTOAPP"] = "1"

from fastapi.testclient import TestClient

from dukkan.api import make_app

H = {"X-Dukkan": "1"}
PW = "correct-horse-1"


def new_client(data_dir):
    return TestClient(make_app(data_dir))


def signup(c, name="alice", pw=PW):
    r = c.post("/api/signup", json={"username": name, "password": pw}, headers=H)
    assert r.status_code == 201, r.text
    return r


class ApiCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.c = new_client(self.tmp.name)
        signup(self.c)
        # a tiny real shop built through the API only
        self.assertEqual(self.post("/api/capital", {"amount": "1000"}).status_code, 201)
        self.assertEqual(self.post("/api/products", {"sku": "A", "name": "Item A", "price": "100", "cost": "60",
                                                      "stock": 10, "tax_rate": "0.14"}).status_code, 201)
        self.assertEqual(self.post("/api/products", {"sku": "B", "name": "Item B", "price": "50", "cost": "30",
                                                      "stock": 5, "tax_rate": "0"}).status_code, 201)

    def tearDown(self):
        self.tmp.cleanup()

    def post(self, path, body=None, client=None):
        return (client or self.c).post(path, json=body or {}, headers=H)

    def stock(self, sku, client=None):
        r = (client or self.c).get("/api/products").json()
        return next(p["stock"] for p in r if p["sku"] == sku)

    def tb_balanced(self, client=None):
        tb = (client or self.c).get("/api/reports/trial-balance").json()
        return abs(sum(r["debit"] for r in tb) - sum(r["credit"] for r in tb)) < 0.005


class LoginTests(ApiCase):
    def test_login_required(self):
        anon = new_client(self.tmp.name)
        self.assertEqual(anon.get("/api/products").status_code, 401)
        self.assertEqual(anon.post("/api/orders", json={"items": [{"sku": "A", "qty": 1}]}, headers=H).status_code, 401)

    def test_wrong_password_and_correct_login(self):
        other = new_client(self.tmp.name)
        r = other.post("/api/login", json={"username": "alice", "password": "wrong-password"}, headers=H)
        self.assertEqual(r.status_code, 401)
        r = other.post("/api/login", json={"username": "alice", "password": PW}, headers=H)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(other.get("/api/me").json()["username"], "alice")

    def test_lockout_after_repeated_failures(self):
        other = new_client(self.tmp.name)
        for _ in range(5):
            other.post("/api/login", json={"username": "alice", "password": "nope-nope-1"}, headers=H)
        r = other.post("/api/login", json={"username": "alice", "password": PW}, headers=H)
        self.assertEqual(r.status_code, 429)

    def test_signup_validation_and_duplicates(self):
        o = new_client(self.tmp.name)
        self.assertEqual(o.post("/api/signup", json={"username": "ab", "password": PW}, headers=H).status_code, 400)
        self.assertEqual(o.post("/api/signup", json={"username": "bobby", "password": "short"}, headers=H).status_code, 400)
        self.assertEqual(o.post("/api/signup", json={"username": "alice", "password": PW}, headers=H).status_code, 400)

    def test_logout_ends_session(self):
        self.assertEqual(self.post("/api/logout").status_code, 200)
        self.assertEqual(self.c.get("/api/products").status_code, 401)

    def test_post_without_header_is_blocked(self):
        r = self.c.post("/api/orders", json={"items": [{"sku": "A", "qty": 1}]})
        self.assertEqual(r.status_code, 403)

    def test_password_change(self):
        self.assertEqual(self.post("/api/password", {"old_password": "bad-password", "new_password": "another-pass-2"}).status_code, 401)
        self.assertEqual(self.post("/api/password", {"old_password": PW, "new_password": "another-pass-2"}).status_code, 200)
        o = new_client(self.tmp.name)
        self.assertEqual(o.post("/api/login", json={"username": "alice", "password": "another-pass-2"}, headers=H).status_code, 200)


class IsolationTests(ApiCase):
    def test_each_user_has_their_own_shop(self):
        self.post("/api/orders", {"customer": "X", "items": [{"sku": "A", "qty": 2}]})
        bob = new_client(self.tmp.name)
        signup(bob, "bobby")
        self.assertEqual(bob.get("/api/products").json(), [])
        self.assertEqual(bob.get("/api/invoices").json(), [])
        # bob cannot sell or return alice's goods
        r = self.post("/api/orders", {"items": [{"sku": "A", "qty": 1}]}, bob)
        self.assertEqual(r.status_code, 400)
        r = self.post("/api/returns", {"invoice_id": 1, "items": {"A": 1}}, bob)
        self.assertEqual(r.status_code, 400)
        # alice's data is untouched
        self.assertEqual(self.stock("A"), 8)
        self.assertEqual(len(self.c.get("/api/invoices").json()), 1)


class InvoiceTests(ApiCase):
    def test_create_invoice_reduces_stock_and_computes_vat(self):
        r = self.post("/api/orders", {"customer": "Test customer", "items": [{"sku": "A", "qty": 3}, {"sku": "B", "qty": 2}]})
        self.assertEqual(r.status_code, 201)
        inv = r.json()
        self.assertEqual(inv["subtotal"], 400)     # 300 + 100
        self.assertEqual(inv["vat"], 42)           # 14% of 300 only, B is exempt
        self.assertEqual(inv["total"], 442)
        self.assertEqual(self.stock("A"), 7)
        self.assertEqual(self.stock("B"), 3)
        self.assertTrue(self.tb_balanced())

    def test_oversell_fails_and_changes_nothing(self):
        before = self.c.get("/api/reports/trial-balance").json()
        r = self.post("/api/orders", {"items": [{"sku": "A", "qty": 4}, {"sku": "B", "qty": 6}]})
        self.assertEqual(r.status_code, 400)
        self.assertIn("insufficient stock", r.json()["error"])
        self.assertEqual(self.stock("A"), 10)
        self.assertEqual(self.c.get("/api/invoices").json(), [])
        self.assertEqual(self.c.get("/api/reports/trial-balance").json(), before)

    def test_bad_input_rejected(self):
        for body in ({"items": []}, {"items": [{"sku": "A", "qty": 0}]}, {"items": [{"sku": "A", "qty": -1}]},
                     {"items": [{"sku": "NOPE", "qty": 1}]}, {"items": [{"sku": "A", "qty": 1.5}]}, {"customer": "x"}):
            self.assertIn(self.post("/api/orders", body).status_code, (400, 422), body)

    def test_invoices_survive_restart(self):
        self.post("/api/orders", {"items": [{"sku": "A", "qty": 1}]})
        again = new_client(self.tmp.name)
        again.post("/api/login", json={"username": "alice", "password": PW}, headers=H)
        self.assertEqual(len(again.get("/api/invoices").json()), 1)
        self.assertEqual(self.stock("A", again), 9)
        r = again.post("/api/orders", json={"items": [{"sku": "A", "qty": 1}]}, headers=H)
        self.assertEqual(r.json()["id"], 2)  # invoice ids continue

    def test_customer_name_is_stored_as_text_not_sql(self):
        evil = "x'); DROP TABLE invoices;--"
        self.post("/api/orders", {"customer": evil, "items": [{"sku": "A", "qty": 1}]})
        self.assertEqual(self.c.get("/api/invoices").json()[0]["customer"], evil)
        csv = self.c.get("/api/export/invoices.csv").text
        self.assertIn("invoice_id", csv)


class ReturnTests(ApiCase):
    def setUp(self):
        super().setUp()
        self.inv = self.post("/api/orders", {"items": [{"sku": "A", "qty": 3}]}).json()

    def test_return_restores_stock_and_refunds_with_vat(self):
        r = self.post("/api/returns", {"invoice_id": self.inv["id"], "items": {"A": 2}})
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.json()["refund"], 228)  # 200 + 14% vat
        self.assertEqual(self.stock("A"), 9)
        self.assertTrue(self.tb_balanced())

    def test_cannot_return_more_than_sold_in_total(self):
        self.assertEqual(self.post("/api/returns", {"invoice_id": self.inv["id"], "items": {"A": 2}}).status_code, 201)
        r = self.post("/api/returns", {"invoice_id": self.inv["id"], "items": {"A": 2}})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.stock("A"), 9)

    def test_return_of_item_not_on_invoice_or_unknown_invoice(self):
        self.assertEqual(self.post("/api/returns", {"invoice_id": self.inv["id"], "items": {"B": 1}}).status_code, 400)
        self.assertEqual(self.post("/api/returns", {"invoice_id": 999, "items": {"A": 1}}).status_code, 400)
        self.assertEqual(self.post("/api/returns", {"invoice_id": self.inv["id"], "items": {}}).status_code, 400)
        self.assertEqual(self.post("/api/returns", {"invoice_id": self.inv["id"], "items": {"A": 0}}).status_code, 400)


class StockTests(ApiCase):
    def test_restock_adds_stock_and_pays_cash_at_cost(self):
        cash0 = self.c.get("/api/analytics/summary").json()["cash"]
        r = self.post("/api/restock", {"sku": "A", "qty": 5})
        self.assertEqual(r.json()["stock"], 15)
        self.assertEqual(self.c.get("/api/analytics/summary").json()["cash"], cash0 - 300)
        self.assertEqual(self.post("/api/restock", {"sku": "A", "qty": 0}).status_code, 422)
        self.assertEqual(self.post("/api/restock", {"sku": "ZZZ", "qty": 1}).status_code, 400)

    def test_adjust_down_writes_off_at_cost(self):
        inv0 = self.c.get("/api/analytics/summary").json()["inventory_value"]
        r = self.post("/api/stock/adjust", {"sku": "A", "delta": -2, "reason": "broken in store"})
        self.assertEqual(r.status_code, 201)
        self.assertEqual(self.stock("A"), 8)
        s = self.c.get("/api/analytics/summary").json()
        self.assertEqual(s["inventory_value"], inv0 - 120)
        self.assertEqual(s["net_income"], -120)  # write-off is an expense
        self.assertTrue(self.tb_balanced())

    def test_adjust_cannot_go_negative_or_zero_or_without_reason(self):
        self.assertEqual(self.post("/api/stock/adjust", {"sku": "A", "delta": -11, "reason": "x"}).status_code, 400)
        self.assertEqual(self.post("/api/stock/adjust", {"sku": "A", "delta": 0, "reason": "x"}).status_code, 400)
        self.assertEqual(self.post("/api/stock/adjust", {"sku": "A", "delta": -1, "reason": ""}).status_code, 422)
        self.assertEqual(self.stock("A"), 10)

    def test_adjust_up_books_found_stock(self):
        self.post("/api/stock/adjust", {"sku": "B", "delta": 4, "reason": "count correction"})
        self.assertEqual(self.stock("B"), 9)
        self.assertTrue(self.tb_balanced())


class ProductTests(ApiCase):
    def test_add_duplicate_and_invalid_product(self):
        self.assertEqual(self.post("/api/products", {"sku": "A", "name": "dup", "price": "5", "cost": "1"}).status_code, 400)
        self.assertEqual(self.post("/api/products", {"sku": "C", "name": "bad", "price": "0", "cost": "1"}).status_code, 422)
        self.assertEqual(self.post("/api/products", {"sku": "C", "name": "bad", "price": "5", "cost": "1", "tax_rate": "2"}).status_code, 400)

    def test_edit_price_keeps_old_invoices(self):
        inv = self.post("/api/orders", {"items": [{"sku": "A", "qty": 1}]}).json()
        self.assertEqual(self.post("/api/products/update", {"sku": "A", "price": "150"}).status_code, 200)
        self.assertEqual(self.c.get("/api/invoices").json()[0]["total"], inv["total"])
        self.assertEqual(self.post("/api/orders", {"items": [{"sku": "A", "qty": 1}]}).json()["subtotal"], 150)

    def test_cost_change_blocked_while_stock_exists(self):
        self.assertEqual(self.post("/api/products/update", {"sku": "A", "cost": "70"}).status_code, 400)

    def test_expense_and_default_tax(self):
        self.assertEqual(self.post("/api/expenses", {"description": "Rent", "amount": "200"}).status_code, 201)
        self.assertEqual(self.post("/api/expenses", {"description": "Rent", "amount": "-5"}).status_code, 422)
        self.assertEqual(self.post("/api/settings", {"default_tax_rate": "5"}).status_code, 400)
        self.assertEqual(self.post("/api/settings", {"default_tax_rate": "0.05"}).status_code, 200)
        p = self.post("/api/products", {"sku": "N", "name": "New", "price": "10", "cost": "5"}).json()
        self.assertEqual(float(p["tax_rate"]), 0.05)


class SampleAndBackupTests(ApiCase):
    def test_sample_catalog_only_into_empty_shop(self):
        self.assertEqual(self.post("/api/starter-data").status_code, 400)  # alice already has data
        bob = new_client(self.tmp.name)
        signup(bob, "bobby")
        r = self.post("/api/starter-data", client=bob)
        self.assertEqual(r.status_code, 201)
        self.assertEqual(bob.get("/api/invoices").json(), [])  # no invented sales
        self.assertTrue(self.tb_balanced(bob))

    def test_backup_and_restore_roundtrip(self):
        self.post("/api/orders", {"items": [{"sku": "A", "qty": 1}]})
        data = self.c.get("/api/backup").content
        self.assertTrue(data.startswith(b"SQLite format 3"))
        self.post("/api/orders", {"items": [{"sku": "A", "qty": 1}]})
        self.assertEqual(len(self.c.get("/api/invoices").json()), 2)
        r = self.c.post("/api/restore", content=data, headers={**H, "Content-Type": "application/octet-stream"})
        self.assertEqual(r.status_code, 201)
        self.assertEqual(len(self.c.get("/api/invoices").json()), 1)
        bad = self.c.post("/api/restore", content=b"not a database", headers=H)
        self.assertEqual(bad.status_code, 400)

    def test_data_is_stored_in_sqlite_files_per_user(self):
        con = sqlite3.connect(os.path.join(self.tmp.name, "shops", "alice.db"))
        self.assertEqual(con.execute("SELECT COUNT(*) FROM products").fetchone()[0], 2)
        con.close()


class ErrorAndDocsTests(ApiCase):
    def test_validation_errors_are_clean_json(self):
        r = self.post("/api/orders", {"items": [{"sku": "A", "qty": 0}]})
        self.assertEqual(r.status_code, 422)
        body = r.json()
        self.assertEqual(body["error"], "invalid request")
        self.assertEqual(body["details"][0]["field"], "items.0.qty")

    def test_unknown_route_and_wrong_method_are_json(self):
        r = self.c.get("/api/nope")
        self.assertEqual(r.status_code, 404)
        self.assertIn("error", r.json())
        r = self.c.get("/api/orders")
        self.assertEqual(r.status_code, 405)
        self.assertIn("error", r.json())

    def test_malformed_json_is_a_clean_error(self):
        r = self.c.post("/api/orders", content=b"{not json", headers={**H, "Content-Type": "application/json"})
        self.assertEqual(r.status_code, 422)
        self.assertIn("error", r.json())

    def test_docs_page_and_every_route_documented_with_example(self):
        self.assertEqual(self.c.get("/docs").status_code, 200)
        spec = self.c.get("/openapi.json").json()
        self.assertGreaterEqual(len(spec["paths"]), 25)
        for path, ops in spec["paths"].items():
            for method, op in ops.items():
                self.assertTrue(op.get("summary"), (path, method))
                has_example = any("example" in c for r in op["responses"].values()
                                  for c in r.get("content", {}).values()) or path in ("/api/export/invoices.csv", "/api/backup")
                self.assertTrue(has_example, f"{method} {path} has no response example")

    def test_write_rate_limit(self):
        from dukkan import api as api_mod
        old = api_mod.WRITE_LIMIT
        api_mod.WRITE_LIMIT = 5
        try:
            c = new_client(self.tmp.name)
            c.post("/api/login", json={"username": "alice", "password": PW}, headers=H)
            codes = [c.post("/api/restock", json={"sku": "A", "qty": 1}, headers=H).status_code for _ in range(8)]
            self.assertEqual(codes[:5], [201] * 5)
            self.assertEqual(set(codes[5:]), {429})
            r = c.post("/api/restock", json={"sku": "A", "qty": 1}, headers=H)
            self.assertEqual(r.status_code, 429)
            self.assertIn("retry_after_seconds", r.json())
            self.assertIn("Retry-After", r.headers)
            # reads are not limited
            self.assertEqual(c.get("/api/products").status_code, 200)
        finally:
            api_mod.WRITE_LIMIT = old

    def test_signup_rate_limit_per_address(self):
        from dukkan import api as api_mod
        old = api_mod.SIGNUP_LIMIT
        api_mod.SIGNUP_LIMIT = 2
        try:
            c = new_client(self.tmp.name)
            codes = [c.post("/api/signup", json={"username": f"user{i}", "password": PW}, headers=H).status_code for i in range(4)]
            self.assertEqual(codes, [201, 201, 429, 429])
        finally:
            api_mod.SIGNUP_LIMIT = old
