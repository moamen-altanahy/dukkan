"""Request plumbing and the shape of what the API hands back: headers, request ids,
bounded lists and the starter catalog."""
import os
import tempfile
import unittest

os.environ["DUKKAN_NO_AUTOAPP"] = "1"

from test_api import H, ApiCase, new_client, signup


class HeaderTests(ApiCase):
    def test_every_response_carries_the_security_headers_and_a_request_id(self):
        r = self.c.get("/api/health")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers.get("x-content-type-options"), "nosniff")
        self.assertEqual(r.headers.get("x-frame-options"), "DENY")
        self.assertEqual(r.headers.get("referrer-policy"), "no-referrer")
        self.assertIn("geolocation=()", r.headers.get("permissions-policy", ""))
        self.assertIn("max-age=", r.headers.get("strict-transport-security", ""))
        self.assertRegex(r.headers.get("x-request-id", ""), r"^[0-9a-f]{32}$")

    def test_an_incoming_request_id_is_echoed_back(self):
        r = self.c.get("/api/health", headers={"x-request-id": "abc-123-XYZ"})
        self.assertEqual(r.headers.get("x-request-id"), "abc-123-XYZ")

    def test_a_malformed_request_id_is_replaced_not_trusted(self):
        r = self.c.get("/api/health", headers={"x-request-id": "x"})
        self.assertNotEqual(r.headers.get("x-request-id"), "x")
        self.assertRegex(r.headers.get("x-request-id", ""), r"^[0-9a-f]{32}$")

    def test_a_refused_write_answers_with_the_same_request_id(self):
        r = self.c.post("/api/orders", json={"items": [{"sku": "A", "qty": 1}]})  # no X-Dukkan header
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()["request_id"], r.headers.get("x-request-id"))


class ListBoundTests(ApiCase):
    def test_invoice_list_honours_the_limit_and_caps_it(self):
        for _ in range(3):
            self.assertEqual(self.post("/api/orders", {"items": [{"sku": "A", "qty": 1}]}).status_code, 201)
        self.assertEqual(len(self.c.get("/api/invoices").json()), 3)
        self.assertEqual(len(self.c.get("/api/invoices?limit=1").json()), 1)
        self.assertEqual(len(self.c.get("/api/invoices?limit=999").json()), 3)  # capped, not refused
        self.assertEqual(len(self.c.get("/api/invoices?limit=0").json()), 1)  # a floor of one row

    def test_analytics_can_be_asked_for_one_section(self):
        self.assertEqual(self.post("/api/orders", {"items": [{"sku": "A", "qty": 1}]}).status_code, 201)
        full = self.c.get("/api/analytics/summary").json()
        self.assertIn("invoice_count", full)
        one = self.c.get("/api/analytics/summary?section=invoice_count").json()
        self.assertEqual(list(one.keys()), ["invoice_count"])
        self.assertEqual(one["invoice_count"], full["invoice_count"])

    def test_an_unknown_section_is_a_400_that_lists_the_sections(self):
        r = self.c.get("/api/analytics/summary?section=nope")
        self.assertEqual(r.status_code, 400)
        self.assertIn("unknown section", r.json()["error"])
        self.assertIn("invoice_count", r.json()["error"])


class StarterCatalogTests(ApiCase):
    def test_the_starter_catalog_adds_products_and_no_sales(self):
        bob = new_client(self.tmp.name)
        signup(bob, "bobby")
        r = self.post("/api/starter-data", client=bob)
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.json()["products"], 10)
        self.assertEqual(bob.get("/api/invoices").json(), [])  # no invented sales
        self.assertTrue(self.tb_balanced(bob))
        self.assertTrue(all(p["stock"] > 0 for p in bob.get("/api/products").json()))
