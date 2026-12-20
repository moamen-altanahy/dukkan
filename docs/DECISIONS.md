# Technical decisions — Dukkan

## D-001 — The books are double-entry, not a running total

**Chosen.** Every invoice and every return posts a balanced entry into `journal_entries` / `journal_lines`; the trial balance, P&L
and stock valuation are derived from those lines.
**Rejected.** A revenue column and a cost column updated on each sale.
**Why.** The shop's question is "did I earn", and a running total cannot be audited or corrected. A ledger can.
**Cost.** Every write has to post, and a mistake is corrected by a reversing entry rather than by editing a number.

## D-002 — Overselling fails the whole checkout

**Chosen.** The stock check and the decrement happen inside the invoice transaction; an order that would oversell fails and changes
nothing.
**Rejected.** Accepting the sale and fixing stock later.
**Why.** A shop that sells what it does not have is the failure the system exists to prevent.
**Cost.** A busy checkout can be refused, which is correct and occasionally annoying.

## D-003 — Returns credit the invoice, in one transaction

**Chosen.** A return puts stock back and credits the invoice in the same transaction, with its own journal entry.
**Rejected.** A return as a negative sale with no link to the invoice.
**Why.** "What came back and what did it cost me" needs the link to the original sale.
**Cost.** A return has to name the invoice, so a return without one cannot be recorded.

## D-004 — Real accounts, not a shared password

**Chosen.** Signup, login, logout and a password change route; sessions server-side.
**Rejected.** One demo login for everyone.
**Why.** The books belong to a shop with staff; the audit trail needs to know who.
**Cost.** A login step before anything can be tried, which the guided demo compensates for.

## D-005 — Numbers on the status page come from the run

**Chosen.** `status_report.py` writes `status.json` from the test, e2e and load outputs.
**Rejected.** Typed numbers.
**Why.** The page must describe the deployed code.
**Cost.** CI needs write permission, and the commit carrying the numbers deploys.

## Limits of the free tier

- A restore drill runs and its report is committed: `scripts/restore-drill.py` restores a backup into a scratch database and compares every table's row count; the last run compared 11 tables and 8 rows and they matched (`docs/restore-drill.json`).
- No staging deployment is live yet: the branch and the Vercel project exist and the deploy is scheduled.
- The shop data is a demo dataset, not a real shop's ledger.
