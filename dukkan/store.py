"""Catalog, inventory, cart, checkout and invoicing.

Checkout is atomic: stock is validated before anything is deducted, then the
sale and its cost of goods sold post to the ledger as balanced entries.
Egyptian VAT at 14% is computed per line and posted to a VAT payable account.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
import itertools

from .ledger import Ledger, Line

# Illustrative tax assumption for starter data only. This is NOT verified
# Egyptian tax compliance: real rates vary by item and some items are exempt.
# Each product carries its own rate so exempt/zero-rated items are supported.
DEFAULT_TAX_RATE = Decimal("0.14")
VAT_RATE = DEFAULT_TAX_RATE  # backwards-compatible alias
CURRENCY = "EGP"


class StoreError(Exception):
    pass


def parse_rate(x) -> Decimal:
    try:
        r = Decimal(str(x))
    except Exception:
        raise StoreError("bad tax rate")
    if not r.is_finite() or r < 0 or r > 1:
        raise StoreError("tax rate must be between 0 and 1 (for example 0.14)")
    return r


def money(x) -> Decimal:
    return Decimal(x).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


@dataclass
class Product:
    sku: str
    name: str
    price: Decimal   # selling price, tax exclusive
    cost: Decimal    # purchase cost
    stock: int = 0
    tax_rate: Decimal = DEFAULT_TAX_RATE  # per-item rate; Decimal("0") = exempt
    name_ar: str = ""


@dataclass
class InvoiceLine:
    sku: str
    name: str
    qty: int
    unit_price: Decimal
    subtotal: Decimal
    vat: Decimal
    total: Decimal


@dataclass
class Invoice:
    id: int
    date: date
    customer: str
    lines: list
    subtotal: Decimal
    vat: Decimal
    total: Decimal

    def to_dict(self):
        return {
            "id": self.id,
            "date": self.date.isoformat(),
            "customer": self.customer,
            "lines": [vars(l) for l in self.lines],
            "subtotal": self.subtotal,
            "vat": self.vat,
            "total": self.total,
        }


class Cart:
    def __init__(self, store: "Store"):
        self.store = store
        self.items: dict[str, int] = {}

    def add(self, sku: str, qty: int = 1):
        if sku not in self.store.products:
            raise StoreError(f"unknown product {sku}")
        if not isinstance(qty, int) or isinstance(qty, bool) or qty < 1 or qty > 10000:
            raise StoreError("quantity must be a whole number from 1 to 10000")
        self.items[sku] = self.items.get(sku, 0) + qty

    def remove(self, sku: str):
        self.items.pop(sku, None)

    def total_items(self) -> int:
        return sum(self.items.values())


class Store:
    CHART = [
        ("1000", "النقدية بالصندوق", "asset"),
        ("1100", "المخزون", "asset"),
        ("2000", "ضريبة القيمة المضافة المستحقة", "liability"),
        ("3000", "رأس مال المالك", "equity"),
        ("4000", "إيرادات المبيعات", "revenue"),
        ("5000", "تكلفة البضاعة المباعة", "expense"),
        ("6000", "مصروفات التشغيل", "expense"),
    ]
    OLD_NAMES = {"Cash on hand", "Inventory", "VAT payable", "Owner's capital",
                 "Sales revenue", "Cost of goods sold", "Operating expenses"}

    def __init__(self, ledger: Ledger | None = None):
        self.ledger = ledger or Ledger()
        for code, name, t in self.CHART:
            existing = self.ledger.accounts.get(code)
            if existing is None:
                self.ledger.add_account(code, name, t)
            elif existing.name in self.OLD_NAMES:
                existing.name = name
        self.products: dict[str, Product] = {}
        self.invoices: list[Invoice] = []
        self.returns: list[dict] = []   # credit notes: {id, invoice_id, date, lines, refund}
        self._inv_ids = itertools.count(1)
        self.default_tax_rate = DEFAULT_TAX_RATE  # configurable; used for new products only

    # -- catalog / inventory -------------------------------------------------
    def add_product(self, sku: str, name: str, price, cost, stock: int = 0,
                    tax_rate=None, name_ar: str = "") -> Product:
        if sku in self.products:
            raise StoreError(f"duplicate product {sku}")
        price = money(price)
        cost = money(cost)
        if price <= 0 or cost < 0:
            raise StoreError("bad price/cost")
        rate = self.default_tax_rate if tax_rate is None else parse_rate(tax_rate)
        if rate < 0 or rate > 1:
            raise StoreError("bad tax rate")
        if not sku or len(sku) > 32 or not name or len(name) > 80 or len(name_ar) > 80:
            raise StoreError("bad sku or name")
        p = Product(sku, name, price, cost, int(stock), rate, name_ar)
        self.products[sku] = p
        return p

    def update_product(self, sku: str, *, name=None, name_ar=None, price=None, cost=None, tax_rate=None) -> Product:
        """Edit a product. Past invoices keep the price and tax they were sold at.
        Cost can only change while stock is 0, so the inventory account keeps matching stock at cost."""
        p = self._product(sku)
        if name is not None:
            if not name or len(name) > 80:
                raise StoreError("bad name")
            p.name = name
        if name_ar is not None:
            if len(name_ar) > 80:
                raise StoreError("bad name")
            p.name_ar = name_ar
        if price is not None:
            price = money(price)
            if price <= 0:
                raise StoreError("price must be positive")
            p.price = price
        if cost is not None:
            cost = money(cost)
            if cost < 0:
                raise StoreError("cost cannot be negative")
            if cost != p.cost and p.stock > 0:
                raise StoreError("cost can only be changed when stock is 0")
            p.cost = cost
        if tax_rate is not None:
            p.tax_rate = parse_rate(tax_rate)
        return p

    def restock(self, sku: str, qty: int, when: date | None = None):
        p = self._product(sku)
        if not isinstance(qty, int) or isinstance(qty, bool) or qty < 1 or qty > 100000:
            raise StoreError("restock quantity must be a positive whole number")
        p.stock += qty
        amount = money(p.cost * qty)
        self.ledger.post(
            f"Purchase {qty} x {p.name}",
            [Line("1100", debit=amount), Line("1000", credit=amount)],
            when,
        )

    def adjust_stock(self, sku: str, delta: int, reason: str, when: date | None = None):
        """Correct stock after a count. delta < 0 writes off lost/damaged goods (expense at cost),
        delta > 0 books found stock (reduces operating expenses at cost). A reason is required."""
        p = self._product(sku)
        if not isinstance(delta, int) or isinstance(delta, bool) or delta == 0 or abs(delta) > 100000:
            raise StoreError("adjustment must be a non-zero whole number")
        if not reason or len(reason) > 100:
            raise StoreError("a reason is required (max 100 characters)")
        if p.stock + delta < 0:
            raise StoreError(f"cannot remove {-delta} of {p.name}: only {p.stock} in stock")
        amount = money(p.cost * abs(delta))
        p.stock += delta
        if amount:
            if delta < 0:
                lines = [Line("6000", debit=amount), Line("1100", credit=amount)]
            else:
                lines = [Line("1100", debit=amount), Line("6000", credit=amount)]
            self.ledger.post(f"Stock adjustment {delta:+d} x {p.name}: {reason}", lines, when)

    def owner_investment(self, amount, when: date | None = None):
        amount = money(amount)
        self.ledger.post(
            "Owner capital contribution",
            [Line("1000", debit=amount), Line("3000", credit=amount)],
            when,
        )

    def pay_expense(self, description: str, amount, when: date | None = None):
        amount = money(amount)
        if amount <= 0 or amount > Decimal("10000000"):
            raise StoreError("expense amount must be positive")
        if not description or len(description) > 100:
            raise StoreError("expense description required (max 100 characters)")
        self.ledger.post(
            description,
            [Line("6000", debit=amount), Line("1000", credit=amount)],
            when,
        )

    # -- sales ---------------------------------------------------------------
    def new_cart(self) -> Cart:
        return Cart(self)

    def checkout(self, cart: Cart, customer: str = "Walk-in", when: date | None = None) -> Invoice:
        if not cart.items:
            raise StoreError("cannot check out an empty cart")
        for sku, qty in cart.items.items():
            p = self._product(sku)
            if p.stock < qty:
                raise StoreError(f"insufficient stock for {p.name}: have {p.stock}, need {qty}")

        inv_date = when or date.today()
        lines = []
        subtotal = Decimal("0")
        vat_total = Decimal("0")
        cogs = Decimal("0")
        for sku, qty in sorted(cart.items.items()):
            p = self.products[sku]
            line_sub = money(p.price * qty)
            line_vat = money(line_sub * p.tax_rate)
            lines.append(InvoiceLine(sku, p.name, qty, p.price, line_sub, line_vat, line_sub + line_vat))
            subtotal += line_sub
            vat_total += line_vat
            cogs += p.cost * qty
            p.stock -= qty

        cogs = money(cogs)
        total = subtotal + vat_total
        inv = Invoice(next(self._inv_ids), inv_date, customer, lines, subtotal, vat_total, total)
        self.invoices.append(inv)
        sale_lines = [Line("1000", debit=total), Line("4000", credit=subtotal)]
        if vat_total:
            sale_lines.append(Line("2000", credit=vat_total))
        self.ledger.post(f"Sale invoice #{inv.id} ({customer})", sale_lines, inv_date)
        self.ledger.post(
            f"COGS invoice #{inv.id}",
            [Line("5000", debit=cogs), Line("1100", credit=cogs)],
            inv_date,
        )
        cart.items.clear()
        return inv

    # -- returns (credit notes) ----------------------------------------------
    def returned_qty(self, invoice_id: int) -> dict:
        out: dict[str, int] = {}
        for r in self.returns:
            if r["invoice_id"] == invoice_id:
                for sku, qty in r["lines"].items():
                    out[sku] = out.get(sku, 0) + qty
        return out

    def return_items(self, invoice_id: int, items: dict, when: date | None = None) -> dict:
        """Customer returns goods from an invoice. items: {sku: qty}.

        Validates against what was sold minus what was already returned, puts the
        goods back in stock and posts a balanced reversal: sales revenue and VAT
        payable are reduced, cash is refunded, inventory is restored at cost and
        cost of goods sold is reversed.
        """
        inv = next((i for i in self.invoices if i.id == invoice_id), None)
        if inv is None:
            raise StoreError(f"unknown invoice {invoice_id}")
        if not items:
            raise StoreError("nothing to return")
        done = self.returned_qty(invoice_id)
        sold = {l.sku: l for l in inv.lines}
        sub = vat = cost = Decimal("0")
        for sku, qty in items.items():
            if not isinstance(qty, int) or isinstance(qty, bool) or qty < 1:
                raise StoreError("return quantity must be a positive integer")
            if sku not in sold:
                raise StoreError(f"{sku} was not on invoice {invoice_id}")
            if qty > sold[sku].qty - done.get(sku, 0):
                raise StoreError(
                    f"cannot return {qty} of {sku}: sold {sold[sku].qty}, already returned {done.get(sku, 0)}")
        for sku, qty in items.items():
            ln = sold[sku]
            part_sub = money(ln.unit_price * qty)
            # VAT is reversed at the rate actually charged on the invoice line
            part_vat = money(ln.vat * Decimal(qty) / Decimal(ln.qty))
            sub += part_sub
            vat += part_vat
            cost += self._product(sku).cost * qty
        cost = money(cost)
        refund = sub + vat
        when = when or date.today()
        rid = len(self.returns) + 1
        lines = [Line("4000", debit=sub), Line("1000", credit=refund)]
        if vat:
            lines.append(Line("2000", debit=vat))
        self.ledger.post(f"Return #{rid} against invoice #{invoice_id}", lines, when)
        if cost:
            self.ledger.post(f"COGS reversal return #{rid}",
                             [Line("1100", debit=cost), Line("5000", credit=cost)], when)
        for sku, qty in items.items():
            self.products[sku].stock += qty
        rec = {"id": rid, "invoice_id": invoice_id, "date": when,
               "lines": dict(items), "subtotal": sub, "vat": vat, "refund": refund}
        self.returns.append(rec)
        return rec

    def stock_valuation(self) -> dict:
        rows = [{"sku": p.sku, "name": p.name, "stock": p.stock, "cost": p.cost,
                 "value": money(p.cost * p.stock)} for p in sorted(self.products.values(), key=lambda p: p.sku)]
        return {"rows": rows, "total": sum((r["value"] for r in rows), Decimal("0"))}

    # -- helpers -------------------------------------------------------------
    def _product(self, sku: str) -> Product:
        if sku not in self.products:
            raise StoreError(f"unknown product {sku}")
        return self.products[sku]

    def catalog(self) -> list:
        return [{**vars(p)} for p in sorted(self.products.values(), key=lambda p: p.sku)]
