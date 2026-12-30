"""Mirror dukkan's sales and stock into a real Odoo 18 instance.

Direction: dukkan -> Odoo for the sale (partner, product, confirmed sale order, the stock
movement), and Odoo -> dukkan for the on-hand quantity. Idempotent by `client_order_ref`, so
pushing the same invoice twice updates nothing and creates no second order.

Nothing here is mocked: without ODOO_URL/ODOO_DB/ODOO_LOGIN/ODOO_PASSWORD the functions raise,
and the tests that exercise them run against the official odoo:18 image in CI.
"""
from __future__ import annotations

import hashlib
from datetime import date

from .odoo_client import OdooClient, OdooConfig, OdooError


class OdooNotConfigured(RuntimeError):
    pass


def configured() -> bool:
    return OdooConfig.available()


def client_from_env() -> OdooClient:
    if not configured():
        raise OdooNotConfigured("set ODOO_URL, ODOO_DB, ODOO_LOGIN and ODOO_PASSWORD")
    return OdooClient(OdooConfig.from_env())


def _stock_location(client) -> int:
    rows = client.search_read(
        "stock.location", [("usage", "=", "internal"), ("company_id", "!=", False)], ["id"], limit=1
    ) or client.search_read("stock.location", [("usage", "=", "internal")], ["id"], limit=1)
    if not rows:
        raise OdooError("this Odoo has no internal stock location")
    return rows[0]["id"]


def ensure_partner(client, name: str) -> int:
    ref = "dukkan-customer:" + name[:120]
    partner_id, _ = client.upsert_by_ref("res.partner", ref, {"name": name, "customer_rank": 1})
    return partner_id


def ensure_product(client, product, initial_on_hand: int | None = None) -> int:
    """One Odoo product per dukkan SKU, keyed by default_code. Sets opening stock once."""
    existing = client.search("product.product", [("default_code", "=", product.sku)], limit=1)
    values = {
        "name": product.name,
        "default_code": product.sku,
        "type": "consu",
        "is_storable": True,
        "list_price": float(product.price),
        "standard_price": float(product.cost),
    }
    if existing:
        client.write("product.product", existing, values)
        return existing[0]
    product_id = client.create("product.product", values)
    if initial_on_hand:
        _set_on_hand(client, product_id, initial_on_hand)
    return product_id


def _set_on_hand(client, product_id: int, quantity: int) -> None:
    """An inventory adjustment, the same one a person would make in Odoo's UI."""
    location_id = _stock_location(client)
    quant = client.search(
        "stock.quant",
        [("product_id", "=", product_id), ("location_id", "=", location_id)],
        limit=1,
    )
    if quant:
        client.write("stock.quant", quant, {"inventory_quantity": quantity})
    else:
        quant = [client.create("stock.quant", {
            "product_id": product_id, "location_id": location_id, "inventory_quantity": quantity,
        })]
    client.execute("stock.quant", "action_apply_inventory", [quant])


def on_hand(client, sku: str) -> float:
    product = client.search_read("product.product", [("default_code", "=", sku)], ["id"], limit=1)
    if not product:
        return 0.0
    quants = client.search_read("stock.quant", [("product_id", "=", product[0]["id"]),
                                                ("location_id.usage", "=", "internal")], ["quantity"])
    return float(sum(q["quantity"] for q in quants))


def order_ref(invoice) -> str:
    """A reference that identifies the invoice by its content, not by a per-shop counter.

    dukkan numbers invoices from 1 in every shop, so "dukkan:{id}" collided across shops and
    a second shop's first sale was silently treated as already pushed.
    """
    raw = "|".join([
        invoice.date.isoformat(),
        invoice.customer,
        str(invoice.total),
        ";".join(f"{l.sku}x{l.qty}@{l.unit_price}" for l in invoice.lines),
    ])
    return "dukkan:" + hashlib.sha1(raw.encode()).hexdigest()[:16]


def push_sale(client, store, invoice) -> dict:
    """Push one dukkan invoice into Odoo: partner, products, confirmed order, stock moved."""
    ref = order_ref(invoice)
    existing = client.search_read("sale.order", [("client_order_ref", "=", ref)],
                                  ["name", "state"], limit=1)
    if existing:
        return {"order": existing[0]["name"], "created": False, "state": existing[0]["state"]}

    partner_id = ensure_partner(client, invoice.customer)
    order_lines = []
    for line in invoice.lines:
        product = store.products[line.sku]
        # opening stock in Odoo = what dukkan held before this sale, so the delivered order
        # leaves Odoo's on-hand equal to dukkan's current stock
        product_id = ensure_product(client, product, initial_on_hand=product.stock + line.qty)
        order_lines.append((0, 0, {
            "product_id": product_id,
            "product_uom_qty": line.qty,
            "price_unit": float(line.unit_price),
            "tax_id": [(5, 0, 0)],   # Odoo 18 names it tax_id; dukkan already computed the VAT
            "name": line.name,
        }))

    order_id = client.create("sale.order", {
        "partner_id": partner_id,
        "date_order": f"{invoice.date.isoformat()} 12:00:00",
        "client_order_ref": ref,
        "order_line": order_lines,
    })
    client.execute("sale.order", "action_confirm", [[order_id]])

    order = client.read("sale.order", [order_id], ["name", "state", "amount_total"])[0]
    pickings = client.search("stock.picking", [("origin", "=", order["name"]), ("state", "!=", "done")])
    if pickings:
        # reserve what is on hand, then record the picked quantities: Odoo refuses to validate a
        # transfer whose moves carry no quantity, which is what happens on a fresh product
        client.execute("stock.picking", "action_assign", [pickings])
        moves = client.search("stock.move", [("picking_id", "in", pickings)])
        for move in client.read("stock.move", moves, ["product_uom_qty"]):
            client.write("stock.move", [move["id"]], {"quantity": move["product_uom_qty"]})
        client.execute("stock.picking", "button_validate", [pickings])
    return {"order": order["name"], "created": True, "state": order["state"],
            "total": order["amount_total"], "delivered": bool(pickings)}


def pull_stock(client, store) -> dict:
    """Read Odoo's on-hand quantity back into dukkan's catalog."""
    changed = {}
    for sku, product in store.products.items():
        qty = int(round(on_hand(client, sku)))
        if qty != product.stock:
            product.stock = qty
            changed[sku] = qty
    return changed


def push_sales(client, store, since: date | None = None) -> dict:
    report = {"pushed": 0, "skipped": 0, "orders": [], "errors": []}
    for invoice in store.invoices:
        if since and invoice.date < since:
            continue
        try:
            result = push_sale(client, store, invoice)
        except (OdooError, KeyError) as exc:
            report["errors"].append(f"invoice {invoice.id}: {exc}")
            continue
        report["orders"].append(result["order"])
        report["pushed" if result["created"] else "skipped"] += 1
    return report
