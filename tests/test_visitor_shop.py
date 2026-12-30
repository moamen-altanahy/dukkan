"""A visitor shop is a real shop of their own: seeded, disposable, and separate from the shared demo."""
import re

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DUKKAN_DATA", str(tmp_path))
    monkeypatch.setenv("DUKKAN_NO_AUTOAPP", "1")
    from dukkan import api

    app = api.make_app()
    return TestClient(app)


def test_a_visitor_gets_a_shop_with_the_catalog_and_a_few_sales(client):
    r = client.get("/demo", follow_redirects=False)
    assert r.status_code == 303
    me = client.get("/api/me").json()
    assert re.fullmatch(r"demo_[0-9a-z]+_[0-9a-f]{6}", me["username"])
    products = client.get("/api/products").json()
    assert len(products) >= 8, "the starter catalog should be there"
    summary = client.get("/api/analytics/summary").json()
    assert summary["invoice_count"] >= 1, "the visitor shop should arrive with sales in it"
    assert summary["revenue_incl_vat"] > 0


def test_a_visitor_can_sell_and_that_stays_inside_their_shop(client):
    client.get("/demo", follow_redirects=False)
    before = client.get("/api/analytics/summary").json()["invoice_count"]
    products = client.get("/api/products").json()
    sku = products[0]["sku"]
    r = client.post("/api/orders", json={"customer": "زائر", "items": [{"sku": sku, "qty": 1}]}, headers={"X-Dukkan": "1"})
    assert r.status_code in (200, 201), r.text
    after = client.get("/api/analytics/summary").json()["invoice_count"]
    assert after == before + 1


def test_leaving_deletes_the_shop_and_the_account(client):
    client.get("/demo", follow_redirects=False)
    name = client.get("/api/me").json()["username"]
    client.get("/demo/leave", follow_redirects=False)
    assert client.get("/api/me").status_code == 401
    from dukkan import api

    users = [u["username"] for u in api.app.state.accounts.list_users()] if hasattr(api.app, "state") else []
    assert name not in users


def test_restarting_hands_the_same_visitor_a_clean_shop(client):
    client.get("/demo", follow_redirects=False)
    name = client.get("/api/me").json()["username"]
    products = client.get("/api/products").json()
    client.post("/api/orders", json={"customer": "زائر", "items": [{"sku": products[0]["sku"], "qty": 1}]}, headers={"X-Dukkan": "1"})
    grown = client.get("/api/analytics/summary").json()["invoice_count"]
    r = client.post("/demo/restart", follow_redirects=False, headers={"X-Dukkan": "1"})
    assert r.status_code == 303
    assert client.get("/api/me").json()["username"] == name
    reset = client.get("/api/analytics/summary").json()["invoice_count"]
    assert reset < grown
