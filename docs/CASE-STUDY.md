# Case study — Dukkan: Small-Store Management System

## The problem

A corner shop keeps its day in a notebook: sales, returns, what is left on the shelf, and what the month made. When the notebook is lost or the cashier miscounts, there is no way to reconstruct the day, and a shared spreadsheet gives every shop the same numbers.

## The solution

A small shop's day: catalogue, invoices, returns, stock movements, profit reports and a backup/restore, each shop isolated with its own database file and its own audit trail.

## What was hard

["Isolation had to be real: each shop is a separate SQLite file and a user can only reach their own, so a bug in one route cannot leak another shop's books.", 'Invoices, returns and stock have to agree after a restore, so the backup is validated before it replaces anything and the previous state is kept.', 'The Arabic interface and the audit log had to work on a serverless host whose filesystem is read-only except /tmp.']

## Result

A shop system where the day's invoices, returns and reports agree, with an audit trail of who did what. The measured test count, coverage and response time are on the live /status page.

---

Numbers in this case study come from the status page of the live deployment (`/status`), which is written by
the CI pipeline from the real test, coverage and load runs.
