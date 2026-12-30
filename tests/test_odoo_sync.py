"""dukkan <-> Odoo against a REAL Odoo 18 instance.

Skipped unless ODOO_URL/ODOO_DB/ODOO_LOGIN/ODOO_PASSWORD point at a running Odoo, so a local run
stays quiet and the CI job (official odoo:18 image) is where this proves itself: a sale rung up in
dukkan becomes a confirmed Odoo sale order, the stock actually moves there, and Odoo's on-hand
quantity comes back into the catalog.
"""
import pytest

from dukkan.store import Store
from dukkan.odoo_sync import (
    OdooNotConfigured,
    client_from_env,
    configured,
    on_hand,
    pull_stock,
    push_sale,
)

pytestmark = [
    pytest.mark.odoo,
    pytest.mark.skipif(not configured(), reason="no live Odoo configured (ODOO_* env)"),
]


@pytest.fixture()
def shop():
    store = Store()
    store.add_product("ODTST1", "Odoo test water", "12", "7", stock=20)
    return store


def test_a_sale_becomes_a_confirmed_order_and_moves_stock(shop):
    cart = shop.new_cart()
    cart.add("ODTST1", 3)
    invoice = shop.checkout(cart, "Odoo Push Test Customer")

    client = client_from_env()
    result = push_sale(client, shop, invoice)

    assert result["created"] is True
    assert result["state"] == "sale", "the order must be confirmed in Odoo, not left as a draft"
    # Odoo carries the goods value (3 x 12); the 14% VAT dukkan charged stays in dukkan's own
    # ledger, so the two systems do not double-count the same tax
    assert result["total"] == pytest.approx(36.0, rel=1e-6)
    # after the push, Odoo's on-hand is dukkan's own stock: the opening quantity was seeded
    # from the shop before the sale, and the delivered order took the sold units out
    assert on_hand(client, "ODTST1") == pytest.approx(shop.products["ODTST1"].stock)


def test_pushing_the_same_sale_twice_creates_one_order(shop):
    cart = shop.new_cart()
    cart.add("ODTST1", 1)
    invoice = shop.checkout(cart, "Odoo Idempotent Customer")
    client = client_from_env()

    first = push_sale(client, shop, invoice)
    second = push_sale(client, shop, invoice)

    assert first["created"] is True
    assert second["created"] is False
    assert first["order"] == second["order"]


def test_odoo_on_hand_comes_back_into_the_catalog(shop):
    cart = shop.new_cart()
    cart.add("ODTST1", 5)
    invoice = shop.checkout(cart, "Odoo Pull Test Customer")
    client = client_from_env()
    push_sale(client, shop, invoice)

    mirror = Store()
    mirror.add_product("ODTST1", "Odoo test water", "12", "7", stock=0)
    pull_stock(client, mirror)

    # the pull reads Odoo's own figure into the catalog. An absolute number would depend on how
    # many of the other tests sold first, since they all share one Odoo instance.
    assert mirror.products["ODTST1"].stock == int(round(on_hand(client, "ODTST1")))
    assert mirror.products["ODTST1"].stock > 0


def test_without_credentials_it_refuses_instead_of_pretending(monkeypatch):
    for name in ("ODOO_URL", "ODOO_DB", "ODOO_LOGIN", "ODOO_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(OdooNotConfigured):
        client_from_env()
