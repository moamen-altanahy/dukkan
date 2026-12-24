# API — Dukkan

Dukkan is a small-shop system: products and stock, invoices, returns, and a double-entry ledger
behind them. Every endpoint below is served by the same FastAPI app, and every response is JSON.
The machine-readable version of this page is at `/openapi.json`, and a try-it page is at `/docs`;
this file is the human half: what each route is for, what it takes, what it answers and how it
fails.

Base URL: `https://dukkan-tan.vercel.app`

## Signing in

Two things travel with a request:

| What | Where | Why |
| --- | --- | --- |
| Session cookie `dukkan_session` | set by `POST /api/signup` or `POST /api/login` | which shop you are working on |
| Header `X-Dukkan: 1` | every POST | proves the request came from the app, not from another site's form |

The header is a CSRF guard, not a secret. Without it a write is refused with `403`. Reads are open
to the session; writes also need it.

```bash
# create a shop (it starts empty) and keep the cookie
curl -s -c jar -H 'X-Dukkan: 1' -H 'content-type: application/json' \
  -d '{"username":"my_shop","password":"a long passphrase"}' \
  https://dukkan-tan.vercel.app/api/signup

# sell two bags of rice
curl -s -b jar -H 'X-Dukkan: 1' -H 'content-type: application/json' \
  -d '{"items":[{"sku":"RICE5","qty":2}],"customer":"Walk-in"}' \
  https://dukkan-tan.vercel.app/api/orders
```

## How it fails

Nothing answers with an HTML error page. The shapes are fixed:

| Code | Body | When |
| --- | --- | --- |
| `400` | `{"error": "cannot remove 99 of Milk 1L: only 50 in stock"}` | a rule refused the write; nothing changed |
| `401` | `{"error": "login required"}` | no session, or the session expired |
| `403` | `{"error": "..."}` | missing `X-Dukkan` header, or the read-only demo account tried to write |
| `404` | `{"error": "..."}` | no such record or route |
| `409` | `{"error": "..."}` | the record changed under you |
| `422` | `{"detail": [...]}` | the body did not match the shape below |
| `429` | `{"error": "..."}` with `Retry-After` | too many writes from one address in a minute |
| `503` | `{"status": "degraded", ...}` | a dependency check failed; `/health` and `/api/health` say which |

Every response carries `X-Request-ID`; a `400` or `503` repeats it, so a message a person sees can
be matched to the log line for that exact request.

## Limits

- Writes are rate limited per address; the answer says how long to wait in `Retry-After`.
- Lists are bounded: invoices return the newest 25, the audit log the newest 50. There is no page
  parameter, so a caller that needs more exports CSV (`/api/export/invoices.csv`) or takes a backup.
- Money is handled as a decimal end to end and serialised as a JSON number, so a total never drifts by a cent.
- The demo account (`guest`) can read everything and write nothing.

## Accounts

### `GET /api/health`

Health check, the same dependency check as /health.

- `200` — Example response:
  ```json
  {"status": "ok", "app": "Dukkan", "version": 5, "commit": "6dde36e", "uptimeSeconds": 12, "checks": {"db": {"ok": true, "ms": 4.1}}}
  ```
- `503` — a check failed; the body names which and why:
  ```json
  {"status": "degraded", "app": "Dukkan", "version": 5, "checks": {"db": {"ok": false, "error": "database did not answer on 2 attempts: connection refused", "ms": 10002.0}}}
  ```

### `POST /api/login`

Sign in.

Body:

- `username` string
- `password` string

- `200` — Signed in (session cookie set).:
  ```json
  {"username": "my_shop", "role": "owner"}
  ```

### `POST /api/logout`

Sign out.

- `200` — Example response:
  ```json
  {"ok": true}
  ```

### `GET /api/me`

Current user.

- `200` — Example response:
  ```json
  {"username": "my_shop", "role": "owner"}
  ```

### `POST /api/password`

Change password.

Body:

- `old_password` string
- `new_password` string

- `200` — Example response:
  ```json
  {"ok": true}
  ```

### `POST /api/signup`

Create an account and its own empty shop.

Body:

- `username` string
- `password` string

- `201` — Account created and signed in (session cookie set).:
  ```json
  {"username": "my_shop", "role": "owner"}
  ```


## Sales

### `GET /api/invoices`

Last 25 invoices, newest first.

Parameters:

- `limit` (query, integer)

- `200` — Example response:
  ```json
  [{"id": 7, "date": "2026-12-04", "customer": "Walk-in", "lines": [{"sku": "RICE5", "name": "Rice 5kg", "qty": 2, "unit_price": 165.0, "subtotal": 330.0, "vat": 46.2, "total": 376.2}], "subtotal": 330.0, "vat": 46.2, "total": 376.2}]
  ```

### `POST /api/orders`

Create an invoice (checks stock, posts to the ledger).

Body:

- `customer` string (optional)
- `items` array of Line

- `201` — Invoice created.:
  ```json
  {"id": 7, "date": "2026-12-04", "customer": "Walk-in", "lines": [{"sku": "RICE5", "name": "Rice 5kg", "qty": 2, "unit_price": 165.0, "subtotal": 330.0, "vat": 46.2, "total": 376.2}], "subtotal": 330.0, "vat": 46.2, "total": 376.2}
  ```
- `400` — Business rule refused the request. Nothing was changed.:
  ```json
  {"error": "insufficient stock for Rice 5kg: have 3, need 5"}
  ```
- `422` — The request body failed validation.:
  ```json
  {"error": "invalid request", "details": [{"field": "items.0.qty", "message": "Input should be greater than or equal to 1"}]}
  ```
- `429` — Rate limit reached.:
  ```json
  {"error": "too many write requests, slow down", "retry_after_seconds": 12}
  ```

### `GET /api/returns`

All returns (credit notes).

- `200` — Example response:
  ```json
  [{"id": 1, "invoice_id": 7, "date": "2026-12-04", "lines": {"RICE5": 1}, "subtotal": 165.0, "vat": 23.1, "refund": 188.1}]
  ```

### `POST /api/returns`

Record a return against an invoice.

Body:

- `invoice_id` integer
- `items` object

- `201` — Return recorded, stock restored.:
  ```json
  {"id": 1, "invoice_id": 7, "date": "2026-12-04", "lines": {"RICE5": 1}, "subtotal": 165.0, "vat": 23.1, "refund": 188.1}
  ```
- `400` — Return refused. Nothing was changed.:
  ```json
  {"error": "cannot return 2 of RICE5: sold 2, already returned 1"}
  ```
- `422` — The request body failed validation.:
  ```json
  {"error": "invalid request", "details": [{"field": "items.0.qty", "message": "Input should be greater than or equal to 1"}]}
  ```
- `429` — Rate limit reached.:
  ```json
  {"error": "too many write requests, slow down", "retry_after_seconds": 12}
  ```


## Catalog

### `GET /api/products`

List products with current stock.

- `200` — Example response:
  ```json
  [{"sku": "RICE5", "name": "Rice 5kg", "price": 165.0, "cost": 120.0, "stock": 40, "tax_rate": 0.14, "name_ar": "أرز 5 كجم"}]
  ```

### `POST /api/products`

Add a product.

Body:

- `sku` string
- `name` string
- `name_ar` string (optional)
- `price` any
- `cost` any
- `stock` integer (optional)
- `tax_rate` any (optional)

- `201` — Product added.:
  ```json
  {"sku": "RICE5", "name": "Rice 5kg", "price": 165.0, "cost": 120.0, "stock": 40, "tax_rate": 0.14, "name_ar": "أرز 5 كجم"}
  ```
- `400` — Example response:
  ```json
  {"error": "duplicate product RICE5"}
  ```
- `422` — The request body failed validation.:
  ```json
  {"error": "invalid request", "details": [{"field": "items.0.qty", "message": "Input should be greater than or equal to 1"}]}
  ```
- `429` — Rate limit reached.:
  ```json
  {"error": "too many write requests, slow down", "retry_after_seconds": 12}
  ```

### `POST /api/products/update`

Edit price, names or tax of a product (old invoices keep their prices).

Body:

- `sku` string
- `name` any (optional)
- `name_ar` any (optional)
- `price` any (optional)
- `cost` any (optional)
- `tax_rate` any (optional)

- `200` — Example response:
  ```json
  {"sku": "RICE5", "name": "Rice 5kg", "price": 165.0, "cost": 120.0, "stock": 40, "tax_rate": 0.14, "name_ar": "أرز 5 كجم"}
  ```
- `400` — Example response:
  ```json
  {"error": "cost can only be changed when stock is 0"}
  ```
- `422` — The request body failed validation.:
  ```json
  {"error": "invalid request", "details": [{"field": "items.0.qty", "message": "Input should be greater than or equal to 1"}]}
  ```
- `429` — Rate limit reached.:
  ```json
  {"error": "too many write requests, slow down", "retry_after_seconds": 12}
  ```


## Stock

### `POST /api/expenses`

Record an operating expense.

Body:

- `description` string
- `amount` any

- `201` — Example response:
  ```json
  {"ok": true}
  ```
- `422` — The request body failed validation.:
  ```json
  {"error": "invalid request", "details": [{"field": "items.0.qty", "message": "Input should be greater than or equal to 1"}]}
  ```
- `429` — Rate limit reached.:
  ```json
  {"error": "too many write requests, slow down", "retry_after_seconds": 12}
  ```

### `POST /api/restock`

Buy stock from a supplier (adds stock, pays cash at cost).

Body:

- `sku` string
- `qty` integer

- `201` — Example response:
  ```json
  {"sku": "RICE5", "stock": 60}
  ```
- `400` — Example response:
  ```json
  {"error": "unknown product NOPE"}
  ```
- `422` — The request body failed validation.:
  ```json
  {"error": "invalid request", "details": [{"field": "items.0.qty", "message": "Input should be greater than or equal to 1"}]}
  ```
- `429` — Rate limit reached.:
  ```json
  {"error": "too many write requests, slow down", "retry_after_seconds": 12}
  ```

### `POST /api/stock/adjust`

Correct stock after a count (write-off or found stock, reason required).

Body:

- `sku` string
- `delta` integer
- `reason` string

- `201` — Example response:
  ```json
  {"sku": "MILK1", "stock": 48}
  ```
- `400` — Example response:
  ```json
  {"error": "cannot remove 99 of Milk 1L: only 50 in stock"}
  ```
- `422` — The request body failed validation.:
  ```json
  {"error": "invalid request", "details": [{"field": "items.0.qty", "message": "Input should be greater than or equal to 1"}]}
  ```
- `429` — Rate limit reached.:
  ```json
  {"error": "too many write requests, slow down", "retry_after_seconds": 12}
  ```


## Reports

### `GET /api/analytics/summary`

Sales summary, top products, low-stock alerts.

Parameters:

- `section` (query, string)

- `200` — Example response:
  ```json
  {"invoice_count": 1, "returns_count": 0, "revenue_incl_vat": 376.2, "net_income": 90.0, "cash": 50376.2, "inventory_value": 4560.0, "vat_owed": 46.2, "top_products": [{"name": "Rice 5kg", "qty": 2, "revenue": 376.2}], "stock_alerts": []}
  ```

### `GET /api/export/invoices.csv`

Export all invoices as CSV.


### `GET /api/reports/pl`

Income statement from the ledger.

- `200` — Example response:
  ```json
  {"lines": [{"code": "4000", "name": "Sales revenue", "type": "revenue", "amount": 330.0}], "revenue": 330.0, "expenses": 240.0, "net_income": 90.0}
  ```

### `GET /api/reports/stock`

Stock valuation at cost.

- `200` — Example response:
  ```json
  {"rows": [{"sku": "RICE5", "name": "Rice 5kg", "stock": 38, "cost": 120.0, "value": 4560.0}], "total": 4560.0}
  ```

### `GET /api/reports/trial-balance`

Trial balance (debits must equal credits).

- `200` — Example response:
  ```json
  [{"code": "1000", "name": "Cash on hand", "debit": 50376.2, "credit": 0.0}]
  ```


## Settings

### `GET /api/audit`

Last 50 actions in this shop.

- `200` — Example response:
  ```json
  [{"ts": "2026-12-04T10:15:00", "user": "my_shop", "action": "sale", "detail": "invoice 7 total 376.20"}]
  ```

### `GET /api/backup`

Download this shop as a backup file (SQLite locally, JSON on the hosted database).


### `POST /api/capital`

Record an owner cash contribution.

Body:

- `amount` any

- `201` — Example response:
  ```json
  {"ok": true, "cash": 50000.0}
  ```
- `422` — The request body failed validation.:
  ```json
  {"error": "invalid request", "details": [{"field": "items.0.qty", "message": "Input should be greater than or equal to 1"}]}
  ```
- `429` — Rate limit reached.:
  ```json
  {"error": "too many write requests, slow down", "retry_after_seconds": 12}
  ```

### `POST /api/restore`

Replace this shop with an uploaded backup file.

- `201` — Example response:
  ```json
  {"restored_invoices": 12, "products": 10, "previous_state_saved_as": "dukkan-20261204-101500-pre-restore.db"}
  ```
- `400` — Example response:
  ```json
  {"error": "this is not a Dukkan database file"}
  ```

### `GET /api/settings`

Read the default tax rate.

- `200` — Example response:
  ```json
  {"default_tax_rate": 0.14}
  ```

### `POST /api/settings`

Set the default tax rate for new products.

Body:

- `default_tax_rate` any

- `200` — Example response:
  ```json
  {"default_tax_rate": 0.14}
  ```
- `400` — Example response:
  ```json
  {"error": "tax rate must be between 0 and 1 (for example 0.14)"}
  ```
- `429` — Rate limit reached.:
  ```json
  {"error": "too many write requests, slow down", "retry_after_seconds": 12}
  ```

### `POST /api/starter-data`

Load a starter catalog into an empty shop (no invoices).

- `201` — Example response:
  ```json
  {"products": 10}
  ```
- `400` — Example response:
  ```json
  {"error": "the starter catalog can only be loaded into an empty shop"}
  ```
- `429` — Rate limit reached.:
  ```json
  {"error": "too many write requests, slow down", "retry_after_seconds": 12}
  ```


## Demo

### `GET /demo/catalog`

Read-only slice of the starter catalogue, no account needed.

Parameters:

- `limit` (query, integer)

- `200` — Example response:
  ```json
  {"read_only": true, "count": 3, "products": [{"sku": "RICE5", "name": "Rice 5kg", "price": 165.0, "cost": 120.0, "stock": 40, "tax_rate": 0.14, "name_ar": "أرز 5 كجم"}]}
  ```

### `POST /demo/reset`

Rebuild the demo shop from its starter catalog.

- `200` — Example response:
  ```json
  {"reset": true, "account": "guest", "products": 11, "note": "the demo shop was rebuilt from its starter catalog"}
  ```

