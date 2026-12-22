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

    def test_api_health_reports_the_same_check_as_health(self):
        """One measured state on both paths.

        The documented path used to answer ok without asking anything, so a monitor watching it
        could not see an outage /health was already reporting."""
        full = self.client.get("/health").json()
        api = self.client.get("/api/health")
        self.assertEqual(api.status_code, 200)
        body = api.json()
        self.assertEqual(body["status"], full["status"])
        # the same check, measured separately: compare what it found, not how long it took
        for name, check in full["checks"].items():
            self.assertIn(name, body["checks"])
            self.assertEqual(body["checks"][name]["ok"], check["ok"], name)
        self.assertEqual(body["commit"], full["commit"])
        self.assertEqual(body["version"], 5)  # the API version the callers read, kept

    def test_both_health_paths_go_503_when_the_check_fails(self):
        """A check that fails must be visible on both paths, with the reason in the body."""
        def broken():
            raise RuntimeError("database did not answer on 2 attempts: connection refused")

        client = TestClient(make_app(tempfile.mkdtemp(), db_check=broken))
        for path in ("/health", "/api/health"):
            r = client.get(path)
            self.assertEqual(r.status_code, 503, path)
            body = r.json()
            self.assertEqual(body["status"], "degraded")
            self.assertFalse(body["checks"]["db"]["ok"])
            self.assertIn("connection refused", body["checks"]["db"]["error"])
    def test_api_metrics_reports_latency_percentiles(self):
        self.client.get("/health")
        r = self.client.get("/api/metrics")
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertGreaterEqual(body["requests"], 1)
        self.assertIsInstance(body["errors5xx"], int)
        self.assertIsNotNone(body["latencyMs"]["p50"])
        self.assertGreaterEqual(body["latencyMs"]["p95"], body["latencyMs"]["p50"])
        self.assertIn("per process", body["note"])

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
