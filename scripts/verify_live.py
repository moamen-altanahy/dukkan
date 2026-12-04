"""Check the deployed app from the outside: real requests, a real write, a real read-back.

    python scripts/verify_live.py https://host.example [--read-only]

Prints one line per check and exits non-zero on the first failure.
"""
import json
import sys
import uuid

import httpx

BASE = sys.argv[1].rstrip("/")
READ_ONLY = "--read-only" in sys.argv
H = {"X-Dukkan": "1"}
out = []


def check(name, ok, detail=""):
    out.append({"check": name, "ok": bool(ok), "detail": detail})
    print(("PASS " if ok else "FAIL ") + name + ("  " + str(detail) if detail else ""))
    if not ok:
        print(json.dumps(out, indent=2))
        sys.exit(1)


with httpx.Client(base_url=BASE, timeout=30) as c:
    r = c.get("/api/health")
    check("health", r.status_code == 200 and r.json().get("status") == "ok", r.text[:120])

    r = c.get("/docs")
    check("/docs renders", r.status_code == 200 and "swagger" in r.text.lower(), r.status_code)

    r = c.get("/openapi.json")
    paths = r.json().get("paths", {}) if r.status_code == 200 else {}
    check("openapi has routes", len(paths) >= 25, len(paths))

    r = c.get("/api/products")
    check("unauthenticated read is refused", r.status_code == 401, r.status_code)

    r = c.post("/api/signup", json={"username": "x", "password": "short"}, headers=H)
    check("bad signup is refused with clean JSON", r.status_code in (400, 422) and "error" in r.json(), r.text[:160])
    r = c.post("/api/orders", json={"items": [{"sku": "NOPE", "qty": 0}]}, headers=H)
    check("bad payload is refused with clean JSON", r.status_code in (400, 401, 422) and "error" in r.json(), r.text[:160])

    if READ_ONLY:
        print(json.dumps(out, indent=2))
        sys.exit(0)

    user = "live" + uuid.uuid4().hex[:8]
    r = c.post("/api/signup", json={"username": user, "password": "verify-pass-2026"}, headers=H)
    check("signup", r.status_code == 201, r.text[:120])
    r = c.post("/api/starter-data", headers=H)
    check("starter catalog", r.status_code == 201 and r.json().get("products", 0) > 0, r.text[:120])
    sku = c.get("/api/products").json()[0]["sku"]
    r = c.post("/api/orders", json={"customer": "Live check", "items": [{"sku": sku, "qty": 2}]}, headers=H)
    check("create invoice", r.status_code == 201 and r.json().get("total", 0) > 0, r.text[:160])
    inv_id = r.json()["id"]
    r = c.get("/api/invoices")
    check("invoice reads back", any(i["id"] == inv_id for i in r.json()), inv_id)
    r = c.get("/api/reports/trial-balance")
    tb = r.json() if r.status_code == 200 else []
    dr = round(sum(x["debit"] for x in tb), 2)
    cr = round(sum(x["credit"] for x in tb), 2)
    check("trial balance balances", dr == cr and dr > 0, f"{dr} = {cr}")
    r = c.get("/api/reports/pl")
    check("income statement", r.status_code == 200 and r.json().get("revenue", 0) > 0, r.json().get("revenue"))
    print(json.dumps({"account": user, "invoice": inv_id, "checks": len(out)}, indent=2))
