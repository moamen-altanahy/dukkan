"""The operations surface: health, status page, generated numbers file, error sink."""
import os
import tempfile
import unittest

os.environ["DUKKAN_NO_AUTOAPP"] = "1"

from fastapi.testclient import TestClient

from dukkan.api import make_app


class OpsSurface(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.client = TestClient(make_app(self.dir))

    def test_health_answers_without_a_login(self):
        r = self.client.get("/health")
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["status"], "ok")
        self.assertTrue(body["checks"]["db"]["ok"])

    def test_health_echoes_the_request_id(self):
        r = self.client.get("/health", headers={"x-request-id": "dk-ops-1234"})
        self.assertEqual(r.headers["x-request-id"], "dk-ops-1234")

    def test_status_json_is_served(self):
        r = self.client.get("/status.json")
        self.assertEqual(r.status_code, 200)
        self.assertIn("generated", r.json())

    def test_status_page_renders(self):
        r = self.client.get("/status")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Production status", r.text)

    def test_error_sink_stores_a_report_and_refuses_an_empty_one(self):
        ok = self.client.post("/api/errors", json={"message": "unit test error", "url": "http://x/"})
        self.assertEqual(ok.status_code, 200)
        self.assertTrue(ok.json()["stored"])
        self.assertEqual(self.client.post("/api/errors", json={}).status_code, 400)
        self.assertGreaterEqual(self.client.get("/api/errors/summary").json()["count"], 1)

    def test_the_api_still_answers(self):
        self.assertEqual(self.client.get("/api/health").status_code, 200)
