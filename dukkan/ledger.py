"""Double-entry bookkeeping core.

Every transaction posts as a balanced journal entry (debits == credits).
Accounts are typed (asset/liability/equity/revenue/expense), which drives
trial-balance presentation and the income statement.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
import itertools

ACCOUNT_TYPES = ("asset", "liability", "equity", "revenue", "expense")
DEBIT_NORMAL = {"asset", "expense"}


class LedgerError(Exception):
    pass


@dataclass
class Account:
    code: str
    name: str
    type: str


@dataclass
class Line:
    account: str
    debit: Decimal = Decimal("0")
    credit: Decimal = Decimal("0")


@dataclass
class Entry:
    id: int
    date: date
    description: str
    lines: list


class Ledger:
    def __init__(self):
        self.accounts: dict[str, Account] = {}
        self.entries: list[Entry] = []
        self._ids = itertools.count(1)

    def add_account(self, code: str, name: str, type_: str):
        if type_ not in ACCOUNT_TYPES:
            raise LedgerError(f"unknown account type {type_!r}")
        if code in self.accounts:
            raise LedgerError(f"duplicate account {code}")
        self.accounts[code] = Account(code, name, type_)

    def post(self, description: str, lines: list, when: date | None = None) -> Entry:
        if len(lines) < 2:
            raise LedgerError("an entry needs at least two lines")
        total_dr = Decimal("0")
        total_cr = Decimal("0")
        norm = []
        for ln in lines:
            if ln.account not in self.accounts:
                raise LedgerError(f"unknown account {ln.account}")
            d = Decimal(ln.debit)
            c = Decimal(ln.credit)
            if d < 0 or c < 0:
                raise LedgerError("negative amounts are not allowed")
            if d and c:
                raise LedgerError("a line cannot carry both debit and credit")
            if not d and not c:
                raise LedgerError("zero line")
            total_dr += d
            total_cr += c
            norm.append(Line(ln.account, d, c))
        if total_dr != total_cr:
            raise LedgerError(f"unbalanced entry: debits {total_dr} != credits {total_cr}")
        entry = Entry(next(self._ids), when or date.today(), description, norm)
        self.entries.append(entry)
        return entry

    def net(self, code: str) -> Decimal:
        """Signed net movement, debits positive."""
        bal = Decimal("0")
        for e in self.entries:
            for ln in e.lines:
                if ln.account == code:
                    bal += ln.debit - ln.credit
        return bal

    def balance(self, code: str) -> Decimal:
        """Balance expressed in the account's normal direction (positive = normal)."""
        net = self.net(code)
        if self.accounts[code].type in DEBIT_NORMAL:
            return net
        return -net

    def trial_balance(self) -> list:
        rows = []
        for code, acc in sorted(self.accounts.items()):
            net = self.net(code)
            if net == 0:
                continue
            rows.append({
                "code": code,
                "name": acc.name,
                "debit": net if net > 0 else Decimal("0"),
                "credit": -net if net < 0 else Decimal("0"),
            })
        return rows

    def income_statement(self) -> dict:
        revenue = Decimal("0")
        expenses = Decimal("0")
        lines = []
        for code, acc in sorted(self.accounts.items()):
            bal = self.balance(code)
            if not bal:
                continue
            if acc.type == "revenue":
                revenue += bal
                lines.append({"code": code, "name": acc.name, "type": "revenue", "amount": bal})
            elif acc.type == "expense":
                expenses += bal
                lines.append({"code": code, "name": acc.name, "type": "expense", "amount": bal})
        return {
            "revenue": revenue,
            "expenses": expenses,
            "net_income": revenue - expenses,
            "lines": lines,
        }
