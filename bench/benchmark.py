"""Measure real request latency against a running Dukkan server.

    python bench/benchmark.py http://127.0.0.1:8000 [--out bench/results.json]

Signs up a throwaway account, loads the starter catalog, then creates invoices through the
public API and times requests at several shop sizes. Every number printed comes from this run.
Set DUKKAN_WRITE_LIMIT high on the server (the default limit is 60 writes/minute per user).
"""
import json
import os
import statistics
import sys
import time
import uuid

import httpx

base = sys.argv[1].rstrip("/")
out = sys.argv[sys.argv.index("--out") + 1] if "--out" in sys.argv else None
H = {"X-Dukkan": "1"}
STEPS = [int(x) for x in os.environ.get("DUKKAN_BENCH_STEPS", "0,200,1000").split(",")]
N = int(os.environ.get("DUKKAN_BENCH_N", "60"))   # requests per measurement


def pct(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(p / 100 * (len(xs) - 1))))]


def timed(fn, n=N):
    ts = []
    for _ in range(n):
        t = time.perf_counter()
        r = fn()
        ts.append((time.perf_counter() - t) * 1000)
        assert r.status_code < 400, (r.status_code, r.text[:200])
    return {"n": n, "p50_ms": round(pct(ts, 50), 1), "p95_ms": round(pct(ts, 95), 1), "max_ms": round(max(ts), 1)}


def main():
    c = httpx.Client(base_url=base, timeout=60)
    name = "bench" + uuid.uuid4().hex[:8]
    r = c.post("/api/signup", json={"username": name, "password": "bench-pass-123"}, headers=H)
    assert r.status_code == 201, r.text
    assert c.post("/api/starter-data", json={}, headers=H).status_code == 201
    # plenty of stock so sales never fail
    assert c.post("/api/restock", json={"sku": "PASTA500", "qty": 100000}, headers=H).status_code == 201
    assert c.post("/api/capital", json={"amount": 100000000}, headers=H).status_code == 201

    def sale():
        return c.post("/api/orders", json={"customer": "bench", "items": [{"sku": "PASTA500", "qty": 1}, {"sku": "OIL1", "qty": 1}][:1]}, headers=H)

    results = []
    made = 0
    for size in STEPS:
        while made < size:
            assert sale().status_code == 201
            made += 1
        row = {"invoices_in_shop": made,
               "create_invoice": timed(sale),
               "list_products": timed(lambda: c.get("/api/products")),
               "income_statement": timed(lambda: c.get("/api/reports/pl")),
               "analytics_summary": timed(lambda: c.get("/api/analytics/summary"))}
        made += N  # the timed sales above created invoices too
        results.append(row)
        print(json.dumps(row))
    res = {"server": base, "python_httpx": httpx.__version__, "steps": results}
    if out:
        json.dump(res, open(out, "w"), indent=2)
    # health check round trip, no auth
    print("health:", timed(lambda: c.get("/api/health")))


main()
