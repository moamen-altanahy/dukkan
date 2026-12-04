"""Sales analytics computed from invoices and the catalog."""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal


def daily_revenue(invoices) -> dict:
    out = defaultdict(lambda: Decimal("0"))
    for inv in invoices:
        out[inv.date.isoformat()] += inv.total
    return dict(sorted(out.items()))


def daily_invoice_count(invoices) -> dict:
    out = defaultdict(int)
    for inv in invoices:
        out[inv.date.isoformat()] += 1
    return dict(sorted(out.items()))


def top_products(invoices, by: str = "revenue", limit: int = 5) -> list:
    agg = defaultdict(lambda: [0, Decimal("0")])  # name -> [qty, revenue]
    for inv in invoices:
        for ln in inv.lines:
            agg[ln.name][0] += ln.qty
            agg[ln.name][1] += ln.total
    rows = [{"name": n, "qty": q, "revenue": r} for n, (q, r) in agg.items()]
    rows.sort(key=lambda x: x["qty"] if by == "qty" else x["revenue"], reverse=True)
    return rows[:limit]


def gross_margin(store) -> list:
    rows = []
    for p in store.products.values():
        margin = (p.price - p.cost) / p.price * 100 if p.price else Decimal("0")
        rows.append({
            "sku": p.sku,
            "name": p.name,
            "price": p.price,
            "cost": p.cost,
            "margin_pct": float(margin.quantize(Decimal("0.1"))),
        })
    rows.sort(key=lambda r: r["margin_pct"], reverse=True)
    return rows


def stock_alerts(store, threshold: int = 10) -> list:
    return [
        {"sku": p.sku, "name": p.name, "stock": p.stock}
        for p in sorted(store.products.values(), key=lambda p: p.stock)
        if p.stock <= threshold
    ]


def summary(store) -> dict:
    pl = store.ledger.income_statement()
    return {
        "invoice_count": len(store.invoices),
        "returns_count": len(getattr(store, "returns", [])),
        "returns_refunded": sum((r["refund"] for r in getattr(store, "returns", [])), Decimal("0")),
        # net of refunds, so it agrees with the ledger
        "revenue_incl_vat": sum((i.total for i in store.invoices), Decimal("0"))
                            - sum((r["refund"] for r in getattr(store, "returns", [])), Decimal("0")),
        "net_income": pl["net_income"],
        "cash": store.ledger.balance("1000"),
        "inventory_value": store.ledger.balance("1100"),
        "vat_owed": store.ledger.balance("2000"),
        "top_products": top_products(store.invoices),
        "stock_alerts": stock_alerts(store),
    }
