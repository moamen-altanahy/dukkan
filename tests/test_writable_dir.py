"""A deployment bundle is read-only; the app must still start and answer, not 500 before routing."""
import os
import stat
import tempfile
import uuid
import unittest

os.environ["DUKKAN_NO_AUTOAPP"] = "1"

from fastapi.testclient import TestClient

from dukkan.api import make_app


class WritableDataDir(unittest.TestCase):
    def test_a_read_only_data_dir_falls_back_instead_of_failing_at_import(self):
        base = tempfile.mkdtemp()
        locked = os.path.join(base, "data")
        os.makedirs(locked)
        os.chmod(locked, stat.S_IRUSR | stat.S_IXUSR)  # no write permission
        try:
            client = TestClient(make_app(locked))
            health = client.get("/health")
            self.assertEqual(health.status_code, 200, health.text)
            self.assertEqual(health.json()["status"], "ok")
            signup = client.post("/api/signup", json={"username": "locked_" + uuid.uuid4().hex[:8], "password": "correct-horse-1"},
                                 headers={"X-Dukkan": "1"})
            self.assertEqual(signup.status_code, 201, signup.text)
        finally:
            os.chmod(locked, stat.S_IRWXU)
