# Runbook — Dukkan

## 1. Check the service

```bash
curl -s https://dukkan-tan.vercel.app/api/health | jq .
curl -s https://dukkan-tan.vercel.app/api/reports/trial-balance | jq '.balanced'
```

`/api/health` and `/health` run the same check and answer the same body: a real query against the database, 200 when it answers
and 503 with the reason when it does not. The trial balance endpoint reports whether debits equal credits, the single best sign that
the books are intact.

## 2. Run it locally

```bash
pip install -r requirements.txt
python -m dukkan.seed          # products, an owner account and a set of invoices
uvicorn dukkan.api:app --reload  # http://127.0.0.1:8000, docs at /docs
```

## 3. Environment

| Variable | Meaning |
| --- | --- |
| `DATABASE_URL` | database connection; unset means the local SQLite file |
| `SECRET_KEY` | session signing secret |
| `RATE_LIMIT` | request budget |
| `APP_VERSION` | reported on `/api/health` |

## 4. Tests, the way CI runs them

```bash
pytest -q                     # unit and API tests with coverage
python tests/e2e.py           # end-to-end over HTTP
node scripts/load-test.mjs    # 200 requests
python status_report.py       # writes status.json
```

## 5. Deploy

Push to `main`; Vercel builds with the Python runtime. `Procfile` and `render.yaml` exist for a plain host, where `DATABASE_URL`
and `SECRET_KEY` have to be set the same way.

## 6. Rollback

Revert the commit and push. The books live in the database; a code rollback does not undo a posting, which is why corrections are
reversing entries rather than edits.

## 7. Backup and restore

```bash
python -m dukkan.backup dukkan-$(date +%F).json   # writes a snapshot of the database (DUKKAN_DB, default dukkan.db)
```

`dukkan/backup.py` also exposes a restore path that refuses a file whose books do not balance or that has no products,
which is the check that makes the restore worth attempting.

A restore drill runs (scripts/restore-drill.py) and its report is committed at `docs/restore-drill.json`: 11 tables and 8 rows matched after restoring a backup into a scratch database.

## 8. When something looks wrong

1. `GET /api/health` — the database check.
2. `GET /api/reports/trial-balance` — `balanced: false` means a posting was wrong; the lines show where.
3. `GET /api/reports/stock` — stock and valuation per product.
4. Take the request id from the response headers and grep the logs.

| Symptom | Likely cause | What to do |
| --- | --- | --- |
| Checkout refused | not enough stock; the transaction refuses and changes nothing | check the product's stock |
| Trial balance not balanced | a bad posting slipped in | find the entry in the journal and post a reversal |
| Return refused | the invoice does not exist or is fully returned | check the invoice's remaining quantity |
| Login fails | wrong password, or the session expired | sign in again; the password route is `POST /api/password` |
