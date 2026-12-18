# Technical decisions — Dukkan: Small-Store Management System

Each decision below is the one the running deployment actually takes, with the reason and the cost.

## 1. Status numbers are generated files

`status.json` is written by CI from the runner's own output and committed back with `[skip ci]`. A number
typed into the page would be a claim; this is a measurement. The committed copy says `"generated": false`
until a real run replaces it, so an unmeasured deployment is visible as one.

## 2. One operations surface for every project

`/health`, `/status`, `/status.json`, `/api/errors` and `/api/errors/summary` are the same shape in every
project of the set, so a monitor, a load test and a reviewer only have to learn them once.

## 3. The access log is JSON lines on stdout

One object per request with the request id, method, path, status and duration. Any collector reads it
without a parser, and the request id matches the one the user sees in an error message.

## 4. Error tracking is internal

The browser posts uncaught errors to `POST /api/errors`; the row keeps the message, stack, url, user agent
and request id. The summary endpoint reports the count and the last few. No third-party account is needed
and none is assumed, so the tracking works on any host.

## 5. Rate limits are configuration

The limit and window come from the environment (`RATE_LIMIT`, `WRITE_LIMIT_PER_HOUR`), so the CI run can
raise them and the login and write routes keep their own tighter budgets.

## 6. Each shop is its own database file

## Limits of the free tier

- Vercel's filesystem is read-only, so the shop files live under /tmp on the serverless function and do not survive a cold start; the Postgres path is used when DATABASE_URL is set.
- Backups are a JSON export taken from inside the app, not a managed database snapshot.

## What is deliberately not here

- No background worker, queue or cron that the hosting plan does not provide.
- No claim of a global rate limit where the host runs several stateless instances.
- No customer data, no real personal data and no shared credentials in the seed.
