# Dukkan · دكان

A small-store management system for an Egyptian grocery shop: sales, stock, returns and
double-entry books in one place, with a web UI, a documented API and real user accounts.

The name is the everyday Egyptian word for a small shop. The problem it solves is the one
every neighbourhood shop has: the till, the stock and the books are three different
notebooks, and at the end of the month nobody can say what the shop actually earned.

**Live app:** <https://dukkan-tan.vercel.app> · **API docs:** <https://dukkan-tan.vercel.app/docs>

![Login](docs/screenshots/01-login.png)

## What it does

| Area | What you get |
| --- | --- |
| Sales | Cart, checkout, tax-inclusive invoice. An order that would oversell fails and changes nothing. |
| Returns | Return against an invoice, limited to what was actually sold and not already returned. Stock goes back, the ledger is reversed. |
| Stock | Products with cost, price and tax; supplier restock; count corrections (write-off / found stock) that post to the books. |
| Books | Real double-entry ledger. Every sale, purchase, expense and owner deposit posts a balanced journal entry. Trial balance and income statement are derived from it. |
| Reports | Income statement, trial balance, stock valuation at cost, sales summary, top products, low-stock alerts, CSV export of invoices. |
| Accounts | Email-free signup with username and password. Every account gets its own shop: its own books, products, invoices. |
| Audit | Every write is logged with user, action and detail; last 50 shown in the app. |

![Shop](docs/screenshots/02-shop-empty-catalog.png)

## Odoo integration

A sale rung up in the shop is pushed to a running Odoo 18 instance as a confirmed sale order
(customer, product by SKU, order lines), the delivery moves Odoo's stock, and Odoo's on-hand
quantity is read back into the catalog. Pushing the same sale twice creates one order.

Recorded run: [`docs/odoo-sync (3).mp4`](<docs/odoo-sync (3).mp4>) - a real run against a local Odoo 18 with
the Egyptian chart, test data only. The `odoo` workflow proves the same code in CI against the
official `odoo:18.0` image.

## Architecture

```
                    ┌──────────────────────────────┐
   browser  ───────►│  FastAPI app (dukkan/api.py) │
   (Arabic RTL UI,  │  session cookie auth         │
    /docs, OpenAPI) │  validation · rate limits    │
                    └───────┬──────────────┬───────┘
                            │              │
              ┌─────────────▼───┐   ┌──────▼─────────────────┐
              │  Shop (per user)│   │  Accounts (auth, audit)│
              │  Store: catalog │   │  users, sessions, log  │
              │  cart, invoices │   └──────┬─────────────────┘
              │  returns, stock │          │
              │  Ledger (double │          │
              │  entry, VAT)    │          │
              └─────────┬───────┘          │
                        │                  │
              ┌─────────▼──────────────────▼─────────┐
              │  Persistence (dukkan/sql.py, db.py)  │
              │  DATABASE_URL set → Postgres,        │
              │  one schema per shop                 │
              │  unset → SQLite file per shop (dev)  │
              └──────────────────────────────────────┘
```

The business logic (`dukkan/store.py`, `dukkan/ledger.py`) knows nothing about HTTP or
about which database is underneath. The API layer only validates input, picks the right
shop and serialises. That is why the same tests pass on SQLite and on Postgres.

## Data model

Each shop is an isolated set of tables (a Postgres schema, or one SQLite file in development):

| Table | Holds |
| --- | --- |
| `accounts` | Chart of accounts: code, name, type (asset / liability / equity / revenue / expense). |
| `journal` | Journal entries and their lines: account code, debit, credit. Debits must equal credits per entry. |
| `products` | SKU, names (Arabic + English), cost, price, `tax_rate` per product, stock quantity. |
| `invoices` | Invoice header: number, date, customer, subtotal, VAT, total. |
| `invoice_lines` | SKU, quantity, unit price at the time of sale (old invoices keep their prices when a product changes). |
| `returns` | Credit notes: which invoice, which lines, how much was refunded. |
| `settings` | Default tax rate for new products. |

`accounts`, `users`, `sessions` and `audit_log` live in a separate accounts schema/database
file: one login can only ever reach its own shop.

Money is stored as `REAL` and rounded to 2 decimals on write; VAT is calculated per line and
summed, which is what the shop's receipts do.

## API

Full, always-current documentation with request bodies, parameters and example responses:
**`/docs`** (Swagger UI) and **`/openapi.json`**.

Conventions:

- Every write endpoint requires the header `X-Dukkan: 1` (a cheap guard against accidental
  form posts from other origins) and a session cookie from `/api/signup` or `/api/login`.
- Errors are always JSON: `{"error": "..."}`. Validation failures return `422` with
  `{"error": "invalid request", "details": [...]}`.
- Write endpoints are rate limited per session (default 60 per minute); signup and login are
  limited per IP. Exceeding a limit returns `429` with a `Retry-After` header. Limits are
  configurable with `DUKKAN_WRITE_LIMIT`, `DUKKAN_SIGNUP_LIMIT`, `DUKKAN_LOGIN_LIMIT`.

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/api/health` | Health: the same database check as `/health`, plus the API version |
| POST | `/api/signup` · `/api/login` · `/api/logout` | Account session |
| GET | `/api/me` | Current user |
| POST | `/api/password` | Change password |
| GET | `/api/products` | Catalog with current stock |
| POST | `/api/products` · `/api/products/update` | Add / edit a product |
| POST | `/api/orders` | Create an invoice (checks stock, posts to the ledger) |
| GET | `/api/invoices` | Last 25 invoices |
| GET | `/api/returns` · POST `/api/returns` | List / record a return |
| POST | `/api/restock` | Buy stock from a supplier |
| POST | `/api/stock/adjust` | Correct stock after a count |
| POST | `/api/expenses` · `/api/capital` | Operating expense / owner deposit |
| GET | `/api/reports/pl` · `/api/reports/trial-balance` · `/api/reports/stock` | Financial reports |
| GET | `/api/analytics/summary` | Sales summary, top products, low stock |
| GET | `/api/export/invoices.csv` | CSV export |
| GET | `/api/backup` · POST `/api/restore` | Download / restore a shop |
| GET | `/api/settings` · POST `/api/settings` | Default tax rate |
| GET | `/api/audit` | Last 50 actions |
| POST | `/api/starter-data` | Load a starter catalog into an empty shop |

![Invoice](docs/screenshots/03-invoice-created.png)
![Reports](docs/screenshots/05-reports.png)

## Running it

```bash
pip install -r requirements.txt
uvicorn dukkan.api:app --reload          # http://127.0.0.1:8000
```

Without `DATABASE_URL` the app keeps each shop in `data/shops/<username>.db` (SQLite) and
accounts in `data/accounts.db`. That is the local development mode; it needs no database server.

Hosted, it uses Postgres instead: set `DATABASE_URL=postgresql://...` and every shop gets its
own schema (`shop_<username>`) on that one database, created on first signup. Nothing else
changes.

The live deployment runs as one Vercel Python function: `api/index.py` imports the app and
`vercel.json` sends every path to it, so the API, `/docs` and the Arabic UI are all the same
function. The database is a Neon Postgres project. Deploy with:

```bash
vercel deploy --prod        # DATABASE_URL set as a production environment variable
```

A serverless filesystem is read-only and does not survive between requests, which is exactly
why the hosted app keeps everything in Postgres and SQLite is only the local mode.

Environment variables:

| Variable | Default | Meaning |
| --- | --- | --- |
| `DATABASE_URL` | unset (SQLite) | Postgres connection string |
| `DUKKAN_DATA` | `data` | Where SQLite files live when no database URL is set |
| `DUKKAN_WRITE_LIMIT` | `60` | Writes per minute per session |
| `DUKKAN_SIGNUP_LIMIT` | `10` | Signups per hour per IP |
| `DUKKAN_LOGIN_LIMIT` | `30` | Logins per 5 minutes per IP |
| `DUKKAN_NO_AUTOAPP` | unset | `1` stops the module from building the app at import (used by tests) |

## Tests

```bash
python -m pytest -q tests              # 60 tests (the 2 Postgres tests are skipped)
DUKKAN_TEST_PG=postgresql://... python -m pytest -q tests/test_postgres.py
```

62 tests: API endpoints (auth, products, invoices, returns, stock, reports, rate limits,
validation errors), business rules (cannot oversell, cannot over-return, stock never negative,
every journal entry balances, trial balance balances, old invoices keep old prices) and
persistence (state survives a reload). The two Postgres tests are skipped unless `DUKKAN_TEST_PG` holds a connection string. They
sign up, sell, build a fresh app process and read the invoice back, then export a backup,
wipe the shop and restore it from that file.

## Performance

Measured with `bench/benchmark.py`, milliseconds, p50 / p95.

**Against the live deployment** (12 requests per endpoint after warm-up, from my machine over the
internet; function in Washington DC, database in Ohio):

| Invoices in the shop | Create invoice | List products | Income statement | Analytics |
| --- | --- | --- | --- | --- |
| 0 | 485 / 496 | 182 / 190 | 176 / 192 | 177 / 197 |
| 20 | 484 / 492 | 180 / 185 | 175 / 191 | 181 / 221 |

Health check: 102 ms p50, 146 ms p95. That includes the network round trip to the host.

**On this machine, one uvicorn worker on SQLite** (60 requests per endpoint, shop of
0 / 200 / 1000 invoices), which is what the code itself costs without the network:

| Invoices in the shop | Create invoice | List products | Income statement | Analytics |
| --- | --- | --- | --- | --- |
| 0 | 5.1 / 7.0 | 2.1 / 2.3 | 2.3 / 2.8 | 2.4 / 2.8 |
| 200 | 6.7 / 7.5 | 2.0 / 2.2 | 2.6 / 2.8 | 3.0 / 3.2 |
| 1000 | 16.7 / 18.5 | 1.8 / 2.1 | 5.3 / 5.6 | 7.5 / 7.8 |

Reads stay flat because reports are computed from the ledger in memory. **Writes grow with the
size of the shop** (5 ms → 17 ms locally) because a save writes the whole shop snapshot. Hosted,
that becomes about half a second per write. It is fine for a shop with a few thousand invoices
and it is the first thing I would change: append journal lines and invoice rows incrementally
instead of rewriting everything.

## Notes and limits

- **The catalog that ships with the app is starter data** (`POST /api/starter-data`): real
  Egyptian grocery items with plausible prices, so the shop is not empty. It is not a real
  shop's inventory, and the starter button never creates invoices.
- **Tax is illustrative.** The 14% default is an assumption, not verified Egyptian tax
  law. Every product carries its own `tax_rate`, so exempt items (sugar in the starter data) work.
- Session cookies are `HttpOnly`; passwords are stored as salted PBKDF2 hashes. There is no
  password reset by email, because accounts deliberately have no email address.
- Writes are serialised by an in-process lock. That is correct for one process, and the hosted
  app runs one function per instance, so two instances writing the same shop at the same moment
  are not serialised. A Postgres advisory lock per shop is the fix, and it is on the list below.
- The free host sleeps after a period of inactivity, so the first request after a pause takes a
  few seconds while the function starts.

## What I would do next

1. **Incremental persistence** instead of whole-shop saves (the write numbers above), plus a
   Postgres advisory lock per shop so several instances can write safely.
2. **Barcode scanning** on the sell screen, which is how these shops actually work.
3. **Supplier ledger**: purchases on account, not only cash restocks.
4. **Daily Z-report** printed or sent as an image to the owner's phone.
5. **Postgres row-level security** instead of schema-per-shop once there are hundreds of shops.

## Layout

```
dukkan/api.py        FastAPI app: routes, validation, rate limits, error handlers
dukkan/store.py      Catalog, cart, checkout, returns, stock rules
dukkan/ledger.py     Double-entry ledger, trial balance, income statement
dukkan/analytics.py  Sales summary, top products, low-stock alerts
dukkan/auth.py       Users, sessions, audit log
dukkan/db.py         Snapshot save/load of a shop
dukkan/sql.py        SQLite/Postgres seam (placeholder translation, schema per shop)
dukkan/seed.py       Starting catalog
dukkan/backup.py     Backup and restore
dukkan/static/       Arabic RTL single-page UI
tests/               API, business rules, persistence, Postgres
bench/               Timed benchmark used for the numbers above
screens/record.py       Records the walkthrough video and screenshots in a real browser
```

## Deployment

Pushes to `main` build and deploy to production on Vercel automatically.

## Production status

This deployment reports its own numbers. `GET /status` is a page inside the app that shows the test
count, coverage, the last CI run, a live health probe and the measured p95 response time; the same
numbers are available as JSON at `GET /status.json`. They are written by the CI pipeline from the
test, coverage and load runs and committed back, never typed by hand.

- `GET /health` — dependency check, 200 when everything answers, 503 when one does not; no login.
- `GET /status` — the status page; `GET /status.json` — the raw numbers.
- `POST /api/errors` — browser error reports; `GET /api/errors/summary` — the count and the last few.
- `GET /api/metrics` — requests served, 5xx count and p50/p95/p99 latency for this process since it started (per instance, not fleet-wide).
- `docs/ARCHITECTURE.md`, `docs/DECISIONS.md`, `docs/RUNBOOK.md`, `docs/CASE-STUDY.md`.
- `docs/API.md`: every endpoint with its body, its answers and how it fails; the machine-readable
  version is `/openapi.json` and the try-it page is `/docs`.
