# Case study — Dukkan: Small-Store Management System

## The problem

A corner shop keeps its day in a notebook: sales, returns, what is left on the shelf, and what the month made. When the notebook is lost or the cashier miscounts, there is no way to reconstruct the day, and a shared spreadsheet gives every shop the same numbers.

## The solution

A small shop's day: catalogue, invoices, returns, stock movements, profit reports and a backup/restore, each shop isolated with its own database file and its own audit trail.

## What was hard

["Isolation had to be real: each shop is a separate SQLite file and a user can only reach their own, so a bug in one route cannot leak another shop's books.", 'Invoices, returns and stock have to agree after a restore, so the backup is validated before it replaces anything and the previous state is kept.', 'The Arabic interface and the audit log had to work on a serverless host whose filesystem is read-only except /tmp.']

## Result

Measured on the deployment itself, from the run the status page links to:

- **82 tests passing** (74 unit/integration, 8 end-to-end), 0 failing.
- **84.7% line coverage**, 84.7% branch coverage, measured by the runner with the exclusions written in the config.
- **27.2 ms p95** over 200 requests at concurrency 10, 0 failed and 0 rate-limited.
- Run 50283943260 on commit 8d66e5db34, 2026-12-18T11:17:04.335160+00:00.

These numbers are written by CI into `status.json` and rendered at `/status`; none of them is typed by hand.

---

Numbers in this case study come from the status page of the live deployment (`/status`), which is written by
the CI pipeline from the real test, coverage and load runs.
