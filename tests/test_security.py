"""The security axis, proven rather than described: a refusal for another user's rows, and an audit
row that records who did what, to which record, from where, under which request id."""
import os
import tempfile
import unittest

os.environ["DUKKAN_NO_AUTOAPP"] = "1"

from fastapi.testclient import TestClient

from dukkan.api import make_app

H = {"X-Dukkan": "1"}


def shop(data_dir, user):
    client = TestClient(make_app(data_dir))
    client.post("/api/signup", json={"username": user, "password": "correct-horse-1"}, headers=H)
    return client


class SecurityAxis(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def test_one_shop_cannot_read_another_shops_audit(self):
        a = shop(self.dir, "alpha_shop")
        b = shop(self.dir, "beta_shop")
        a.post("/api/products", json={"sku": "A1", "name": "Alpha item", "price": 10, "cost": 7, "stock": 5}, headers=H)
        alpha = a.get("/api/audit", headers={"X-Request-ID": "alpha-req-1234"}).json()
        beta = b.get("/api/audit").json()
        self.assertTrue(any(row["action"] == "product_add" for row in alpha))
        self.assertFalse(any(row["action"] == "product_add" and "A1" in (row.get("detail") or "") for row in beta))

    def test_the_audit_row_records_who_what_where_and_the_request(self):
        a = shop(self.dir, "gamma_shop")
        a.post("/api/products", json={"sku": "G1", "name": "Gamma item", "price": 12, "cost": 9, "stock": 3},
               headers={**H, "X-Request-ID": "trace-abc-123"})
        rows = a.get("/api/audit").json()
        row = next(r for r in rows if r["action"] == "product_add")
        self.assertEqual(row["user"], "gamma_shop")
        self.assertIn("G1", row["detail"])
        self.assertTrue(row["ts"])
        self.assertEqual(row.get("requestId"), "trace-abc-123")
        self.assertTrue(row.get("ip") is not None)

    def test_a_write_from_another_user_is_not_recorded_in_my_audit(self):
        a = shop(self.dir, "delta_shop")
        b = shop(self.dir, "epsilon_shop")
        b.post("/api/products", json={"sku": "E1", "name": "Epsilon item", "price": 9, "cost": 6, "stock": 2}, headers=H)
        mine = [r["detail"] for r in a.get("/api/audit").json()]
        self.assertFalse(any("E1" in (d or "") for d in mine))
