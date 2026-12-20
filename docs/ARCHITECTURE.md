# Architecture — Dukkan (دكان)

**What it is.** A management system for an Egyptian grocery shop: sales, stock, returns and double-entry books in one place, with
a web UI, a documented API and real user accounts. The shop's till, stock notebook and books become one set of rows, so "what did
the shop earn" is a query rather than an argument.

**Live.** https://dukkan-tan.vercel.app · **API docs.** https://dukkan-tan.vercel.app/docs ·
**Code.** https://github.com/moamen-altanahy/dukkan

## Components

| Layer | Technology | Why |
| --- | --- | --- |
| App | Python routes in `dukkan/api.py` | small surface, and the accounting rules stay in plain Python |
| Books | `dukkan/ledger.py`, `dukkan/analytics.py` | double-entry posting, trial balance, P&L and stock valuation as functions over rows |
| Data | `dukkan/db.py`, `dukkan/sql.py` | one data layer with the SQL in one place, so schema and queries are reviewable together |
| Auth | `dukkan/auth.py` | real accounts, sessions and a password change route |
| Backup | `dukkan/backup.py` | an export an owner can take and keep |
| Hosting | Vercel Python runtime; `Procfile` and `render.yaml` for a plain host | the same app runs either way |

## Shop rules

```
checkout        a tax-inclusive invoice; an order that would oversell fails and changes nothing
stock           decremented inside the same transaction as the invoice
returns         put stock back and credit the invoice, both written in one transaction
books           every invoice and return posts a balanced journal entry; the trial balance is derived
reports         P&L, trial balance, stock valuation and an analytics summary, all from the postings
```

## Data model

| Table | Carries |
| --- | --- |
| `users`, `sessions` | accounts and their sessions |
| `products` | name, price, cost, stock, reorder level |
| `invoices`, `invoice_items` | the sale, its lines and its total |
| `returns`, `return_items` | what came back and what it credited |
| `journal_entries`, `journal_lines` | the double-entry book behind every posting |
| `audit_log` | who wrote what, with the request id |
| `error_events` | browser and server errors |

Invariants: stock never goes negative (the check and the decrement are in the invoice transaction); every journal entry balances;
a return credits exactly what the invoice charged; the trial balance is computed, never stored.

## Routes

- `GET /` the app, `GET /api/health`, `POST /api/signup`, `POST /api/login`, `POST /api/logout`, `GET /api/me`,
  `POST /api/password`
- `GET /api/products`, `GET /api/invoices`, `GET /api/returns`
- `GET /api/reports/pl`, `GET /api/reports/trial-balance`, `GET /api/reports/stock`, `GET /api/analytics/summary`

## Where the numbers on the status page come from

CI runs the suite with coverage, starts the app, runs the end-to-end checks over HTTP and the load test (200 requests), then
`status_report.py` writes `status.json`, which `/status` renders. The committed run records 86 tests passed, 0 failed, coverage of
85.59% statements and a p95 of 23.5 ms over 200 requests with 0 errors.

## Known limits

- A restore drill runs and its report is committed: `scripts/restore-drill.py` restores a backup into a scratch database and compares every table's row count; the last run compared 11 tables and 8 rows and they matched (`docs/restore-drill.json`).
- The shop is a demo grocery; the products and prices are its own list, not a real shop's ledger.
- No staging deployment is live yet: the branch and the Vercel project exist and the deploy is scheduled.
