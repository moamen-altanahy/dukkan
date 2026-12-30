"""Shared Odoo external-API client for the three portfolio integrations.

One client, three consumers:
  - hisabati-pro  : Odoo -> hisabati (posted invoices and their journal items)
  - dukkan        : dukkan -> Odoo (partner, product, sale order, stock) and stock back
  - erp analytics : Odoo -> the dashboard's figures

Talks to a real Odoo 18 Community instance over JSON-RPC. Nothing here is a mock:
the tests in tests/ run against a live instance (locally, or the odoo:18 image in CI)
and skip only when no instance is configured.
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass


class OdooError(RuntimeError):
    """An error returned by Odoo itself (as opposed to a transport failure)."""

    def __init__(self, message, *, model=None, method=None, data=None):
        super().__init__(message)
        self.model = model
        self.method = method
        self.data = data or {}


@dataclass
class OdooConfig:
    url: str
    db: str
    login: str
    password: str  # a password, or an API key (Odoo 18 accepts both here)
    timeout: float = 30.0
    retries: int = 3

    @classmethod
    def from_env(cls, prefix: str = "ODOO_") -> "OdooConfig":
        def need(name):
            value = os.environ.get(prefix + name, "").strip()
            if not value:
                raise RuntimeError(f"{prefix}{name} is not set")
            return value

        return cls(
            url=need("URL").rstrip("/"),
            db=need("DB"),
            login=need("LOGIN"),
            password=need("PASSWORD"),
            timeout=float(os.environ.get(prefix + "TIMEOUT", "30")),
        )

    @classmethod
    def available(cls, prefix: str = "ODOO_") -> bool:
        return all(os.environ.get(prefix + n) for n in ("URL", "DB", "LOGIN", "PASSWORD"))


class OdooClient:
    def __init__(self, config: OdooConfig):
        self.config = config
        self._uid = None

    # ---------------------------------------------------------------- transport
    def _rpc(self, service: str, method: str, args: list, kwargs: dict | None = None):
        payload = {
            "jsonrpc": "2.0",
            "method": "call",
            "params": {"service": service, "method": method, "args": args},
        }
        if kwargs:
            payload["params"]["kwargs"] = kwargs
        body = json.dumps(payload).encode()
        last = None
        for attempt in range(self.config.retries):
            request = urllib.request.Request(
                self.config.url + "/jsonrpc",
                data=body,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            try:
                with urllib.request.urlopen(request, timeout=self.config.timeout) as response:
                    data = json.loads(response.read().decode() or "{}")
                break
            except urllib.error.HTTPError as exc:  # 429/5xx are worth a retry
                last = exc
                if exc.code < 500 and exc.code != 429:
                    raise
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                last = exc
            time.sleep(min(2 ** attempt * 0.5, 5))
        else:
            raise OdooError(f"Odoo did not answer {service}.{method}: {last}")
        if "error" in data:
            error = data["error"]
            detail = error.get("data", {}).get("message") or error.get("message")
            raise OdooError(
                str(detail).strip(),
                model=kwargs.get("model") if kwargs else None,
                method=method,
                data=error.get("data", {}),
            )
        return data.get("result")

    # ---------------------------------------------------------------- auth
    @property
    def uid(self) -> int:
        if self._uid is None:
            args = [self.config.db, self.config.login, self.config.password]
            try:
                # Odoo 18 wants a fourth argument (the caller's user-agent environment)
                uid = self._rpc("common", "authenticate", args + [{}])
            except OdooError as exc:
                if "user_agent_env" in str(exc) or "positional argument" in str(exc):
                    uid = self._rpc("common", "authenticate", args)  # Odoo 16 and earlier
                else:
                    raise
            if not uid:
                raise OdooError("Odoo refused the credentials")
            self._uid = uid
        return self._uid

    def version(self) -> dict:
        return self._rpc("common", "version", [])

    # ---------------------------------------------------------------- records
    def execute(self, model: str, method: str, args: list, kwargs: dict | None = None):
        return self._rpc(
            "object", "execute_kw",
            [self.config.db, self.uid, self.config.password, model, method, args, kwargs or {}],
        )

    def search_read(self, model, domain, fields=None, limit=None, order=None):
        kwargs = {"fields": fields or []}
        if limit:
            kwargs["limit"] = limit
        if order:
            kwargs["order"] = order
        return self.execute(model, "search_read", [domain], kwargs)

    def search(self, model, domain, limit=None, order=None):
        kwargs = {}
        if limit:
            kwargs["limit"] = limit
        if order:
            kwargs["order"] = order
        return self.execute(model, "search", [domain], kwargs)

    def read(self, model, ids, fields=None):
        return self.execute(model, "read", [ids], {"fields": fields or []})

    def create(self, model, values):
        return self.execute(model, "create", [values])

    def write(self, model, ids, values):
        return self.execute(model, "write", [ids, values])

    def unlink(self, model, ids):
        return self.execute(model, "unlink", [ids])

    def fields_get(self, model, attributes=None):
        return self.execute(model, "fields_get", [], {"attributes": attributes or ["type", "string"]})

    def post(self, model, ids, method="action_post"):
        """Call a workflow method on records, e.g. action_post on an invoice."""
        return self.execute(model, method, [ids])

    # ---------------------------------------------------------------- idempotency
    def upsert_by_ref(self, model, ref, values, *, ref_field="ref"):
        """Create or update one record keyed by an external reference.

        Every sync in the three projects goes through this, so re-running a sync
        never duplicates a partner, product, invoice or order.
        """
        ids = self.search(model, [(ref_field, "=", ref)], limit=1)
        if ids:
            self.write(model, ids, values)
            return ids[0], False
        return self.create(model, dict(values, **{ref_field: ref})), True
