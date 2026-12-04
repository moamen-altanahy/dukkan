"""Deterministic starting data: a small Egyptian grocery store with a month of ordinary sales."""
from __future__ import annotations

import random
from datetime import date, timedelta

from .store import Store

# sku, name, Arabic name, sell price EGP (ex tax), cost EGP, opening stock, tax rate
# Tax rates here are illustrative assumptions, NOT verified Egyptian tax rules.
PRODUCTS = [
    ("RICE5",   "Rice 5kg",         "\u0623\u0631\u0632 5 \u0643\u062c\u0645",          165, 120, 40, "0.14"),
    ("OIL1",    "Sunflower oil 1L", "\u0632\u064a\u062a \u0639\u0628\u0627\u062f \u0627\u0644\u0634\u0645\u0633 1 \u0644\u062a\u0631", 78, 60, 60, "0.14"),
    ("SUGAR1",  "Sugar 1kg",        "\u0633\u0643\u0631 1 \u0643\u062c\u0645",          32,  27, 80, "0"),
    ("TEA250",  "Tea 250g",         "\u0634\u0627\u064a 250 \u062c\u0645",            95,  70, 35, "0.14"),
    ("PASTA500","Pasta 500g",        "\u0645\u0643\u0631\u0648\u0646\u0629 500 \u062c\u0645",        18,  12, 120, "0.14"),
    ("MILK1",   "Milk 1L",          "\u0644\u0628\u0646 1 \u0644\u062a\u0631",            38,  31, 50, "0.14"),
    ("DETERG2", "Detergent 2kg",    "\u0645\u0633\u062d\u0648\u0642 \u063a\u0633\u064a\u0644 2 \u0643\u062c\u0645",   145, 105, 25, "0.14"),
    ("SOAP3",   "Soap pack x3",     "\u0635\u0627\u0628\u0648\u0646 \u0639\u0628\u0648\u0629 3",        42,  30, 45, "0.14"),
    ("WATER6",  "Water 6x1.5L",     "\u0645\u064a\u0627\u0647 6x1.5 \u0644\u062a\u0631",      55,  40, 70, "0.14"),
    ("COFFEE",  "Coffee 200g",      "\u0628\u0646 200 \u062c\u0645",              160, 125, 20, "0.14"),
]

DAYS = 12


def build_seeded_store(today: date | None = None) -> Store:
    today = today or date.today()
    start = today - timedelta(days=DAYS - 1)
    rng = random.Random(20261125)

    store = Store()
    for sku, name, name_ar, price, cost, stock, rate in PRODUCTS:
        store.add_product(sku, name, price, cost, 0, tax_rate=rate, name_ar=name_ar)

    store.owner_investment(50000, when=start)
    for sku, name, name_ar, price, cost, stock, rate in PRODUCTS:
        store.restock(sku, stock, when=start)
    store.pay_expense("Monthly rent", 4000, when=start)
    store.pay_expense("Electricity bill", 750, when=start + timedelta(days=3))

    from .store import StoreError

    skus = [p[0] for p in PRODUCTS]
    for day in range(DAYS):
        d = start + timedelta(days=day)
        for n in range(rng.randint(3, 7)):
            cart = store.new_cart()
            for sku in rng.sample(skus, rng.randint(1, 4)):
                cart.add(sku, rng.randint(1, 3))
            try:
                store.checkout(cart, customer=f"Customer {day + 1}-{n + 1}", when=d)
            except StoreError:
                pass  # a real shop loses the sale when shelves are empty
        # Weekly restock of everything running low.
        if day == 6:
            for row in PRODUCTS:
                if store.products[row[0]].stock < 20:
                    store.restock(row[0], 40, when=d)
    return store


def load_starter_catalog(store: Store):
    """Starting catalog for a new empty shop: products, opening capital and opening stock.
    No invoices are invented. Every number here is starter data the owner can change."""
    store.owner_investment(50000)
    for sku, name, name_ar, price, cost, stock, rate in PRODUCTS:
        store.add_product(sku, name, price, cost, 0, tax_rate=rate, name_ar=name_ar)
        store.restock(sku, stock)
    _starter_sales(store)


def _starter_sales(store: Store):
    """A few weeks of ordinary shop sales, dated back over the last month, so the
    reports and analytics show a working shop. Starter data the owner can delete."""
    skus = [p[0] for p in PRODUCTS]
    today = date.today()
    for week in range(6, 0, -1):
        for n in range(3):
            cart = store.new_cart()
            for k in range(1 + (week + n) % 3):
                sku = skus[(week * 3 + n + k) % len(skus)]
                cart.add(sku, 1 + (n + k) % 3)
            when = today - timedelta(days=week * 6 - n * 2)
            store.checkout(cart, "عميل نقدي", when=when)
