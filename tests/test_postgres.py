"""The same API against Postgres, the way it runs when hosted.

Skipped unless DUKKAN_TEST_PG holds a Postgres DSN (for example from `pgserver`).
Each run uses its own schema names so it never touches another database.
"""
import os
import uuid

import pytest

PG = os.environ.get("DUKKAN_TEST_PG")

pytestmark = pytest.mark.skipif(not PG, reason="set DUKKAN_TEST_PG to a postgres DSN to run")


@pytest.fixture()
def client(monkeypatch):
    os.environ["DUKKAN_NO_AUTOAPP"] = "1"
    monkeypatch.setenv("DATABASE_URL", PG)
    from starlette.testclient import TestClient
    from dukkan import api
    tag = uuid.uuid4().hex[:6]
    monkeypatch.setattr(api, "SCHEMA_TAG", tag, raising=False)
    return TestClient(api.make_app("/tmp/dukkan-pg-test-" + tag)), tag


def test_signup_write_and_read_back_after_restart(monkeypatch):
    from starlette.testclient import TestClient
    from dukkan import api
    tag = uuid.uuid4().hex[:6]
    monkeypatch.setenv("DATABASE_URL", PG)
    monkeypatch.setattr(api, "SCHEMA_TAG", tag, raising=False)
    c = TestClient(api.make_app("/tmp/dukkan-pg-test-" + tag))
    h = {"X-Dukkan": "1"}
    assert c.post("/api/signup", json={"username": "shop" + tag, "password": "pass1234"}, headers=h).status_code == 201
    assert c.post("/api/starter-data", headers=h).status_code == 201
    sku = c.get("/api/products").json()[0]["sku"]
    r = c.post("/api/orders", json={"customer": "Test", "items": [{"sku": sku, "qty": 2}]}, headers=h)
    assert r.status_code == 201 and r.json()["total"] > 0

    again = TestClient(api.make_app("/tmp/dukkan-pg-test-" + tag))
    assert again.post("/api/login", json={"username": "shop" + tag, "password": "pass1234"}, headers=h).status_code == 200
    assert len(again.get("/api/invoices").json()) == 1
    assert again.get("/docs").status_code == 200


def test_backup_and_restore_json_roundtrip(monkeypatch):
    from starlette.testclient import TestClient
    from dukkan import api
    tag = uuid.uuid4().hex[:6]
    monkeypatch.setenv("DATABASE_URL", PG)
    monkeypatch.setattr(api, "SCHEMA_TAG", tag, raising=False)
    c = TestClient(api.make_app("/tmp/dukkan-pg-test-" + tag))
    h = {"X-Dukkan": "1"}
    assert c.post("/api/signup", json={"username": "bak" + tag, "password": "pass1234"}, headers=h).status_code == 201
    assert c.post("/api/starter-data", headers=h).status_code == 201
    sku = c.get("/api/products").json()[0]["sku"]
    c.post("/api/orders", json={"customer": "Test", "items": [{"sku": sku, "qty": 1}]}, headers=h)

    blob = c.get("/api/backup")
    assert blob.status_code == 200 and blob.headers["content-type"].startswith("application/json")
    assert b'"dukkan_backup"' in blob.content

    # wipe the shop, then restore from the exported file
    c.post("/api/restore", content=b"not a backup", headers=h)
    r = c.post("/api/restore", content=blob.content, headers=h)
    assert r.status_code == 201 and r.json()["restored_invoices"] == 1
    assert len(c.get("/api/invoices").json()) == 1
    assert c.post("/api/restore", content=b'{"nope": 1}', headers=h).status_code == 400
