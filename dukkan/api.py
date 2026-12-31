"""Dukkan HTTP API (FastAPI). Every registered user has their own shop: a separate
SQLite file with its own products, invoices, returns and books. A user can only
reach their own shop.

Run:  DUKKAN_DATA=./data uvicorn dukkan.api:app --port 8000
"""
from __future__ import annotations

import os
import re
import json
import tempfile
import threading
import uuid
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import time
import secrets
from collections import defaultdict, deque

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from fastapi.responses import HTMLResponse, FileResponse, JSONResponse, PlainTextResponse, RedirectResponse
from pydantic import BaseModel, Field

from . import analytics, auth as auth_mod, backup, db
from .demo_probe import rollback_probe
from .auth import Auth, AuthError
from .sql import Db
from .seed import load_starter_catalog
from .store import Store, StoreError, parse_rate, DEFAULT_TAX_RATE

STATIC = Path(__file__).parent / "static"
COOKIE = "dukkan_session"
MAX_USERS = int(os.environ.get("DUKKAN_MAX_USERS", "500"))
# The account the portfolio publishes. Kept in one place so the guard and the seed agree.
DEMO_USERNAME = os.environ.get("DUKKAN_DEMO_USER", "guest")
DEMO_PASSWORD = os.environ.get("DUKKAN_DEMO_PASSWORD", "Guest-2026-Dukkan")
MAX_RESTORE = 20_000_000
MAX_INVOICE_PAGE = 200
LOCK = threading.RLock()


class Shop:
    def __init__(self, target):
        self.path = target
        if isinstance(target, Db):
            try:
                self.store = db.load(target)
            except Exception:
                self.store = Store()
                db.save(self.store, target)
        elif Path(target).exists() and Path(target).stat().st_size > 0:
            try:
                self.store = db.load(target)
            except Exception:
                self.store = Store()
                db.save(self.store, target)
        else:
            self.store = Store()
            db.save(self.store, target)
        self.meta = Auth(target)  # settings + audit log tables for this shop (users table unused)
        try:
            self.store.default_tax_rate = parse_rate(self.meta.get_setting("default_tax_rate", str(DEFAULT_TAX_RATE)))
        except StoreError:
            self.store.default_tax_rate = DEFAULT_TAX_RATE

    def save(self):
        db.save(self.store, self.path)


SCHEMA_TAG = os.environ.get("DUKKAN_SCHEMA_TAG", "")


def _tag() -> str:
    return ("_" + SCHEMA_TAG) if SCHEMA_TAG else ""


def _writable_dir(candidate: Path) -> Path:
    """A shop is a file, so the app needs somewhere it can write. A deployment bundle is read-only,
    and a missing writable directory used to fail at import and turn every route into a 500 before a
    single request was handled. Fall back to the system temp directory and say so in the log."""
    try:
        candidate.mkdir(parents=True, exist_ok=True)
        probe = candidate / ".write-probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return candidate
    except OSError:
        fallback = Path(tempfile.gettempdir()) / "dukkan-data"
        fallback.mkdir(parents=True, exist_ok=True)
        print(json.dumps({"ts": datetime.utcnow().isoformat() + "Z", "level": "warn", "msg": "data_dir_not_writable",
                          "configured": str(candidate), "using": str(fallback)}), flush=True)
        return fallback


class App:
    """Holds the accounts database and the loaded shops. Re-created by tests.

    With DATABASE_URL set (postgres://...) every shop lives in its own Postgres schema on one
    database. Without it, each shop is a SQLite file under data/shops/ (local development).
    """

    def __init__(self, data_dir: str | Path, database_url: str | None = None):
        self.url = database_url if database_url and database_url.startswith(("postgres://", "postgresql://")) else None
        self.dir = _writable_dir(Path(data_dir))
        if self.url:
            self.accounts = Auth(Db(dsn=self.url, schema="accounts" + _tag()))
        else:
            (self.dir / "shops").mkdir(parents=True, exist_ok=True)
            self.accounts = Auth(self.dir / "accounts.db")
        self.shops: dict[str, Shop] = {}

    def shop(self, username: str) -> Shop:
        if not re.fullmatch(r"[a-z0-9_.]{3,32}", username):
            raise HTTPException(400, "bad username")
        if self.url:
            # On the hosted database every request reads the shop fresh: several app instances
            # can serve the same shop, so a cached copy in one instance would go stale.
            return Shop(Db(dsn=self.url, schema="shop_" + username + _tag()))
        if username not in self.shops:
            self.shops[username] = Shop(self.dir / "shops" / f"{username}.db")
        return self.shops[username]


class RateLimiter:
    """Sliding-window limiter kept in memory. One process, so one shared counter."""

    def __init__(self):
        self.hits: dict[str, deque] = defaultdict(deque)
        self.lock = threading.Lock()

    def allow(self, key: str, limit: int, window: float) -> float:
        """Return 0 if the request is allowed, else the seconds to wait."""
        now = time.monotonic()
        with self.lock:
            q = self.hits[key]
            while q and q[0] <= now - window:
                q.popleft()
            if len(q) >= limit:
                return max(1.0, q[0] + window - now)
            q.append(now)
            return 0.0


WRITE_LIMIT = int(os.environ.get("DUKKAN_WRITE_LIMIT", "60"))      # writes per minute per user
SIGNUP_LIMIT = int(os.environ.get("DUKKAN_SIGNUP_LIMIT", "10"))    # signups per hour per client address
LOGIN_LIMIT = int(os.environ.get("DUKKAN_LOGIN_LIMIT", "30"))      # login attempts per 5 minutes per client address


def ex(status: int, example, description: str = "Example response") -> dict:
    """OpenAPI response example for the /docs page."""
    return {status: {"description": description, "content": {"application/json": {"example": example}}}}


ERR400 = ex(400, {"error": "insufficient stock for Rice 5kg: have 3, need 5"}, "Business rule refused the request. Nothing was changed.")
ERR401 = ex(401, {"error": "login required"}, "No valid session cookie.")
ERR422 = ex(422, {"error": "invalid request", "details": [{"field": "items.0.qty", "message": "Input should be greater than or equal to 1"}]},
            "The request body failed validation.")
ERR429 = ex(429, {"error": "too many write requests, slow down", "retry_after_seconds": 12}, "Rate limit reached.")
INVOICE = {"id": 7, "date": "2026-12-04", "customer": "Walk-in",
           "lines": [{"sku": "RICE5", "name": "Rice 5kg", "qty": 2, "unit_price": 165.0, "subtotal": 330.0, "vat": 46.2, "total": 376.2}],
           "subtotal": 330.0, "vat": 46.2, "total": 376.2}
PRODUCT = {"sku": "RICE5", "name": "Rice 5kg", "price": 165.0, "cost": 120.0, "stock": 40, "tax_rate": 0.14, "name_ar": "\u0623\u0631\u0632 5 \u0643\u062c\u0645"}


def merge(*parts) -> dict:
    out: dict = {}
    for p in parts:
        out.update(p)
    return out


# ---- request models (validation) ------------------------------------------
Sku = Field(min_length=1, max_length=32)

class Creds(BaseModel):
    model_config = {"json_schema_extra": {"examples": [{"username": "my_shop", "password": "at-least-8-chars"}]}}
    username: str = Field(max_length=64)
    password: str = Field(max_length=200)

class Line(BaseModel):
    sku: str = Sku
    qty: int = Field(ge=1, le=10000)

class Order(BaseModel):
    model_config = {"json_schema_extra": {"examples": [{"customer": "Walk-in", "items": [{"sku": "RICE5", "qty": 2}, {"sku": "OIL1", "qty": 1}]}]}}
    customer: str = Field(default="", max_length=80)
    items: list[Line] = Field(min_length=1, max_length=100)

class Return(BaseModel):
    model_config = {"json_schema_extra": {"examples": [{"invoice_id": 7, "items": {"RICE5": 1}}]}}
    invoice_id: int = Field(ge=1, le=10**9)
    items: dict[str, int]

class Restock(BaseModel):
    model_config = {"json_schema_extra": {"examples": [{"sku": "RICE5", "qty": 20}]}}
    sku: str = Sku
    qty: int = Field(ge=1, le=100000)

class Adjust(BaseModel):
    model_config = {"json_schema_extra": {"examples": [{"sku": "MILK1", "delta": -2, "reason": "expired"}]}}
    sku: str = Sku
    delta: int = Field(ge=-100000, le=100000)
    reason: str = Field(min_length=1, max_length=100)

class NewProduct(BaseModel):
    model_config = {"json_schema_extra": {"examples": [{"sku": "HONEY", "name": "Honey 500g", "name_ar": "\u0639\u0633\u0644 500 \u062c\u0645", "price": 120, "cost": 90, "stock": 12, "tax_rate": 0.14}]}}
    sku: str = Sku
    name: str = Field(min_length=1, max_length=80)
    name_ar: str = Field(default="", max_length=80)
    price: Decimal = Field(gt=0, le=Decimal("100000000"))
    cost: Decimal = Field(ge=0, le=Decimal("100000000"))
    stock: int = Field(default=0, ge=0, le=100000)
    tax_rate: Decimal | None = None

class EditProduct(BaseModel):
    model_config = {"json_schema_extra": {"examples": [{"sku": "RICE5", "price": 170}]}}
    sku: str = Sku
    name: str | None = Field(default=None, max_length=80)
    name_ar: str | None = Field(default=None, max_length=80)
    price: Decimal | None = Field(default=None, le=Decimal("100000000"))
    cost: Decimal | None = Field(default=None, le=Decimal("100000000"))
    tax_rate: Decimal | None = None

class Expense(BaseModel):
    model_config = {"json_schema_extra": {"examples": [{"description": "Electricity bill", "amount": 750}]}}
    description: str = Field(min_length=1, max_length=100)
    amount: Decimal = Field(gt=0, le=Decimal("10000000"))

class Capital(BaseModel):
    model_config = {"json_schema_extra": {"examples": [{"amount": 50000}]}}
    amount: Decimal = Field(gt=0, le=Decimal("100000000"))

class Settings(BaseModel):
    model_config = {"json_schema_extra": {"examples": [{"default_tax_rate": 0.14}]}}
    default_tax_rate: Decimal

class PwChange(BaseModel):
    model_config = {"json_schema_extra": {"examples": [{"old_password": "old-password-1", "new_password": "new-password-2"}]}}
    old_password: str = Field(max_length=200)
    new_password: str = Field(max_length=200)



def make_app(data_dir: str | Path | None = None, db_check=None) -> FastAPI:
    """The app. db_check overrides the storage probe, so a test can build the state a failing
    dependency produces instead of hoping for one."""
    state = App(data_dir or os.environ.get("DUKKAN_DATA", "data"), os.environ.get("DATABASE_URL"))
    app = FastAPI(title="Dukkan API", version="5.0",
                  description="Small-store management: invoices, stock, returns and a double-entry ledger. Every account has its own shop. Sign in with POST /api/signup or /api/login (session cookie). Every POST needs the header X-Dukkan: 1. Write endpoints are rate limited (429 with Retry-After). Errors are always JSON: {\"error\": \"...\"}.", docs_url="/docs", redoc_url=None, openapi_url="/openapi.json")
    app.state.dukkan = state

    @app.exception_handler(StoreError)
    async def _store_err(request, exc):
        return JSONResponse({"error": str(exc)}, 400)

    @app.exception_handler(AuthError)
    async def _auth_err(request, exc):
        m = str(exc)
        code = 429 if "too many" in m else 401 if "wrong username" in m else 400
        return JSONResponse({"error": m}, code)

    @app.exception_handler(backup.RestoreError)
    async def _restore_err(request, exc):
        return JSONResponse({"error": str(exc)}, 400)

    @app.exception_handler(Exception)
    async def _unhandled(request, exc):
        rid = getattr(request.state, "request_id", "")
        return JSONResponse({"error": "internal error", "request_id": rid}, 500,
                            headers={"X-Request-ID": rid, "X-Content-Type-Options": "nosniff"})

    @app.exception_handler(StarletteHTTPException)
    async def _http_err(request, exc):
        return JSONResponse({"error": exc.detail if isinstance(exc.detail, str) else "request failed"}, exc.status_code)

    @app.exception_handler(RequestValidationError)
    async def _validation_err(request, exc):
        details = [{"field": ".".join(str(x) for x in e["loc"] if x != "body"), "message": e["msg"]} for e in exc.errors()]
        return JSONResponse({"error": "invalid request", "details": details}, 422)

    @app.exception_handler(Exception)
    async def _any_err(request, exc):
        return JSONResponse({"error": "internal error"}, 500)

    limiter = RateLimiter()
    state.limiter = limiter

    def client_ip(request: Request) -> str:
        fwd = request.headers.get("x-forwarded-for")
        return (fwd.split(",")[0].strip() if fwd else (request.client.host if request.client else "?"))

    def rid_headers(rid: str) -> dict:
        """The headers every response carries, including the id that ties a report to a request."""
        return {
            "X-Request-ID": rid,
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY",
            "Referrer-Policy": "no-referrer",
            "Permissions-Policy": "geolocation=(), camera=(), microphone=()",
            "Strict-Transport-Security": "max-age=31536000; includeSubDomains",
            "Cache-Control": "no-store",
        }

    @app.middleware("http")
    async def _headers(request: Request, call_next):
        rid = request.headers.get("x-request-id") or ""
        if not re.fullmatch(r"[A-Za-z0-9._-]{6,64}", rid):
            rid = uuid.uuid4().hex
        request.state.request_id = rid
        # The audit trail reads these when it writes a row, so every call site gets them for free.
        auth_mod.CURRENT_IP.set(client_ip(request))
        auth_mod.CURRENT_REQUEST_ID.set(rid)
        # The error sink is written to by the browser on its own, so it is exempt from the
        # same-origin header guard and its write budget (it is a small JSON append, not a write
        # to the books, and it is what tells us the page broke).
        if request.method == "POST" and not request.url.path.startswith("/api/errors"):
            if request.headers.get("X-Dukkan") != "1":
                return JSONResponse({"error": "missing X-Dukkan header", "request_id": rid}, 403,
                                    headers=rid_headers(rid))  # blocks cross-site form posts
            path = request.url.path
            if path == "/api/signup":
                key, limit, window = "signup:" + client_ip(request), SIGNUP_LIMIT, 3600
            elif path == "/api/login":
                key, limit, window = "login:" + client_ip(request), LOGIN_LIMIT, 300
            else:
                key, limit, window = "write:" + (request.cookies.get(COOKIE) or client_ip(request)), WRITE_LIMIT, 60
            wait = limiter.allow(key, limit, window)
            if wait:
                what = "write requests" if key.startswith("write") else "attempts"
                headers = rid_headers(rid)
                headers["Retry-After"] = str(int(wait) + 1)
                return JSONResponse({"error": f"too many {what}, slow down",
                                     "retry_after_seconds": int(wait) + 1,
                                     "request_id": rid}, 429, headers=headers)
        resp = await call_next(request)
        for key, value in rid_headers(rid).items():
            resp.headers[key] = value
        return resp

    def user(request: Request) -> dict:
        s = state.accounts.session(request.cookies.get(COOKIE))
        if s is None:
            raise HTTPException(401, "login required")
        return s

    def cookie(resp: Response, request: Request, token: str, max_age: int):
        https = request.headers.get("x-forwarded-proto", request.url.scheme) == "https"
        resp.set_cookie(COOKIE, token, max_age=max_age, httponly=True, samesite="strict", secure=https, path="/")

    def shop_of(u: dict = Depends(user), request: Request = None) -> tuple[Shop, str]:
        # The published demo account is a window, not a workshop. His portfolio may print its
        # credentials, so anyone can sign in as it: a visitor who can post invoices is not seeing a
        # demo, they are changing it for the next person. Reads stay open; writes refuse, readable.
        if request is not None and request.method in ("POST", "PUT", "PATCH", "DELETE"):
            if str(u["username"]).lower() == DEMO_USERNAME:
                raise HTTPException(403, "the demo account is read-only: sign up for your own shop "
                                         "to add products, sales or stock")
        return state.shop(u["username"]), u["username"]

    # ---- pages / health -------------------------------------------------------
    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(STATIC / "index.html", media_type="text/html; charset=utf-8")

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon():
        # Browsers ask for this on every visit; without the route the page logged a 404 each time.
        return FileResponse(STATIC / "favicon.ico", media_type="image/x-icon")

    @app.get("/api/health", tags=["Accounts"],
              summary="Health check, the same dependency check as /health",
              responses={**ex(200, {"status": "ok", "app": "Dukkan", "version": 5, "commit": "6dde36e",
                                    "uptimeSeconds": 12, "checks": {"db": {"ok": True, "ms": 4.1}}}),
                         503: {"description": "a check failed; the body names which and why",
                               "content": {"application/json": {"example": {
                                   "status": "degraded", "app": "Dukkan", "version": 5,
                                   "checks": {"db": {"ok": False, "error": "database did not answer on 2 attempts: connection refused", "ms": 10002.0}}}}}}})
    def health():
        """The documented health path, reporting the real state.

        This used to answer {"status": "ok", "version": 5} without asking anything, so a monitor
        pointed here - as the runbook told people to point one - could not see a database outage
        that /health was reporting. It now returns the same measured body as /health, with the
        API version kept for the callers that read it."""
        body, code = app.state.health_report()
        return JSONResponse({**body, "version": 5}, status_code=code)

    # ---- accounts -------------------------------------------------------------
    # ---- a visitor's own shop ------------------------------------------------
    # The demo account is shared, so one visitor's selling sits in the next visitor's way. A
    # visitor shop is a real account with its own shop and its own starter catalog, created for
    # one visit: the creation time is encoded in the username so expiry needs no extra table,
    # and Exit deletes the account and its shop.
    DEMO_PREFIX = "demo_"
    DEMO_TTL_HOURS = 2
    DEMO_MAX_INVOICES = 12
    _B36 = "0123456789abcdefghijklmnopqrstuvwxyz"

    def _b36(n: int) -> str:
        out = ""
        while n:
            n, r = divmod(n, 36)
            out = _B36[r] + out
        return out or "0"

    def _demo_started(username: str) -> float:
        """The creation time carried in the name: demo_<epoch in base36>_<random>."""
        try:
            return int(username.split("_")[1], 36)
        except (IndexError, ValueError):
            return 0.0

    def _is_visitor(username: str | None) -> bool:
        return bool(username) and username.startswith(DEMO_PREFIX)

    def _visitor_user(request: Request):
        try:
            return user(request)
        except HTTPException:
            return None

    def _drop_shop(username: str) -> None:
        with LOCK:
            state.shops.pop(username, None)
        if not state.url:
            path = state.dir / "shops" / f"{username}.db"
            try:
                path.unlink()
            except FileNotFoundError:
                pass

    def _visitor_sweep() -> int:
        removed = 0
        cutoff = time.time() - DEMO_TTL_HOURS * 3600
        try:
            names = [u["username"] for u in state.accounts.list_users() if _is_visitor(u["username"])]
        except Exception:
            return 0
        for name in names:
            if _demo_started(name) and _demo_started(name) < cutoff:
                try:
                    state.accounts.delete_user(name)
                    _drop_shop(name)
                    removed += 1
                except Exception:
                    continue
        return removed

    def _seed_visitor_shop(shop) -> None:
        """The starter catalog plus a few sales, so every screen has something real to show."""
        load_starter_catalog(shop.store)
        catalog = shop.store.catalog()
        for n, (qty, customer) in enumerate(((2, "عميل نقدي"), (1, "عميل نقدي"), (3, "عميل جملة"))):
            try:
                sku = catalog[n % len(catalog)]["sku"]
                cart = shop.store.new_cart()
                cart.add(sku, qty)
                shop.store.checkout(cart, customer=customer)
            except Exception:
                break
        shop.save()

    @app.get("/demo", include_in_schema=False)
    def visitor_start(request: Request, response: Response):
        """One click from the portfolio: a shop of the visitor's own, with the catalog and a few sales."""
        _visitor_sweep()
        username = DEMO_PREFIX + _b36(int(time.time())) + "_" + uuid.uuid4().hex[:6]
        password = secrets.token_urlsafe(18)
        with LOCK:
            state.accounts.create_user(username, password, "owner")
            shop = state.shop(username)
            _seed_visitor_shop(shop)
            token, role = state.accounts.login(username, password)
        # The cookie has to go on the response that is actually returned, not the injected one.
        redirect = RedirectResponse("/", status_code=303)
        cookie(redirect, request, token, DEMO_TTL_HOURS * 3600)
        return redirect

    @app.post("/demo/restart", include_in_schema=False)
    def visitor_restart(request: Request):
        u = _visitor_user(request)
        if not u or not _is_visitor(u["username"]):
            raise HTTPException(403, "not a visitor shop")
        name = u["username"]
        with LOCK:
            shop = state.shop(name)
            # Rebuild in place rather than deleting the file: the shop object other requests hold
            # stays valid, and this is the same reset the shared demo shop already uses.
            shop.store = Store()
            _seed_visitor_shop(shop)
            shop.meta.log(name, "reset", "visitor shop rebuilt from the starter catalog")
        return RedirectResponse("/", status_code=303)

    @app.get("/demo/leave", include_in_schema=False)
    def visitor_leave(request: Request, response: Response):
        u = _visitor_user(request)
        if u and _is_visitor(u["username"]):
            try:
                state.accounts.delete_user(u["username"])
            finally:
                _drop_shop(u["username"])
        redirect = RedirectResponse("/", status_code=303)
        cookie(redirect, request, "", 0)
        return redirect

    @app.post("/demo/reset", tags=["Demo"], summary="Rebuild the demo shop from its starter catalog",
              responses=ex(200, {"reset": True, "account": "guest", "products": 11,
                                 "note": "the demo shop was rebuilt from its starter catalog"}))
    def demo_reset():
        """Rebuild the demo shop from its starter catalog. Only that shop is touched."""
        try:
            shop = state.shop(DEMO_USERNAME)
        except Exception:
            raise HTTPException(404, "no demo shop on this instance")
        with LOCK:
            shop.store = Store()
            load_starter_catalog(shop.store)
            shop.save()
            shop.meta.log(DEMO_USERNAME, "reset", "demo shop rebuilt from the starter catalog")
        catalog = shop.store.catalog()
        return {"reset": True, "account": DEMO_USERNAME, "products": len(catalog),
                "note": "the demo shop was rebuilt from its starter catalog"}

    @app.post("/api/signup", status_code=201, tags=["Accounts"], summary="Create an account and its own empty shop", responses=ex(201, {"username": "my_shop", "role": "owner"}, "Account created and signed in (session cookie set)."))
    def signup(c: Creds, request: Request, response: Response):
        with LOCK:
            if state.accounts.user_count() >= MAX_USERS:
                raise HTTPException(403, "registration is closed on this instance")
            state.accounts.create_user(c.username, c.password, "owner")
            name = c.username.strip().lower()
            state.shop(name)  # creates the empty shop file
            state.shop(name).meta.log(name, "signup")
            token, role = state.accounts.login(name, c.password)
        cookie(response, request, token, 28800)
        return {"username": name, "role": role}

    @app.post("/api/login", tags=["Accounts"], summary="Sign in", responses=ex(200, {"username": "my_shop", "role": "owner"}, "Signed in (session cookie set)."))
    def login(c: Creds, request: Request, response: Response):
        token, role = state.accounts.login(c.username, c.password)
        name = c.username.strip().lower()
        # Signing in must not depend on the shop's own storage being healthy. An account whose
        # shop was written by an older build can fail to load; that is worth a warning, not a 500
        # on the sign-in of a user whose password was just accepted.
        try:
            with LOCK:
                state.shop(name).meta.log(name, "login")
        except Exception as exc:  # noqa: BLE001
            print(json.dumps({"ts": datetime.utcnow().isoformat() + "Z", "level": "warn",
                              "msg": "login_audit_failed", "user": name, "error": str(exc)[:200]}), flush=True)
        cookie(response, request, token, 28800)
        return {"username": name, "role": role}

    @app.post("/api/logout", tags=["Accounts"], summary="Sign out", responses=ex(200, {"ok": True}))
    def logout(request: Request, response: Response):
        state.accounts.logout(request.cookies.get(COOKIE))
        cookie(response, request, "", 0)
        return {"ok": True}

    @app.get("/api/me", tags=["Accounts"], summary="Current user", responses=ex(200, {"username": "my_shop", "role": "owner"}))
    def me(u: dict = Depends(user)):
        return u

    @app.post("/api/password", tags=["Accounts"], summary="Change password", responses=ex(200, {"ok": True}))
    def password(p: PwChange, u: dict = Depends(user)):
        if not state.accounts.login_check(u["username"], p.old_password):
            raise AuthError("wrong username or password")
        state.accounts.set_password(u["username"], p.new_password)
        with LOCK:
            state.shop(u["username"]).meta.log(u["username"], "password_change")
        return {"ok": True}

    # ---- reads ------------------------------------------------------------------
    @app.get("/demo/catalog", tags=["Demo"], summary="Read-only slice of the starter catalogue, no account needed", responses=ex(200, {"read_only": True, "count": 3, "products": [PRODUCT]}))
    def demo_catalog(limit: int = 8):
        """A public, read-only slice for anyone evaluating the project.

        It reads the starter catalogue into a throwaway in-memory store: no account, no session,
        no write to anyone's books, and nothing that could leak one shop's data to another."""
        n = max(1, min(int(limit), 24))
        scratch = Store()
        load_starter_catalog(scratch)
        rows = scratch.catalog()[:n]
        return {"read_only": True, "source": "starter catalogue", "count": len(rows), "products": rows}

    @app.get("/api/products", tags=["Catalog"], summary="List products with current stock", responses=ex(200, [PRODUCT]))
    def products(sh=Depends(shop_of)):
        with LOCK:
            return sh[0].store.catalog()

    @app.get("/api/invoices", tags=["Sales"], summary="Last 25 invoices, newest first", responses=ex(200, [INVOICE]))
    def invoices(limit: int = 25, sh=Depends(shop_of)):
        n = max(1, min(int(limit), MAX_INVOICE_PAGE))
        with LOCK:
            return [i.to_dict() for i in sh[0].store.invoices[-n:]][::-1]

    @app.get("/api/returns", tags=["Sales"], summary="All returns (credit notes)", responses=ex(200, [{"id": 1, "invoice_id": 7, "date": "2026-12-04", "lines": {"RICE5": 1}, "subtotal": 165.0, "vat": 23.1, "refund": 188.1}]))
    def returns(sh=Depends(shop_of)):
        with LOCK:
            return sh[0].store.returns

    @app.get("/api/reports/pl", tags=["Reports"], summary="Income statement from the ledger", responses=ex(200, {"lines": [{"code": "4000", "name": "Sales revenue", "type": "revenue", "amount": 330.0}], "revenue": 330.0, "expenses": 240.0, "net_income": 90.0}))
    def pl(sh=Depends(shop_of)):
        with LOCK:
            return sh[0].store.ledger.income_statement()

    @app.get("/api/reports/trial-balance", tags=["Reports"], summary="Trial balance (debits must equal credits)", responses=ex(200, [{"code": "1000", "name": "Cash on hand", "debit": 50376.2, "credit": 0.0}]))
    def tb(sh=Depends(shop_of)):
        with LOCK:
            return sh[0].store.ledger.trial_balance()

    @app.get("/api/reports/stock", tags=["Reports"], summary="Stock valuation at cost", responses=ex(200, {"rows": [{"sku": "RICE5", "name": "Rice 5kg", "stock": 38, "cost": 120.0, "value": 4560.0}], "total": 4560.0}))
    def stock(sh=Depends(shop_of)):
        with LOCK:
            return sh[0].store.stock_valuation()

    @app.get("/api/analytics/summary", tags=["Reports"], summary="Sales summary, top products, low-stock alerts", responses=ex(200, {"invoice_count": 1, "returns_count": 0, "revenue_incl_vat": 376.2, "net_income": 90.0, "cash": 50376.2, "inventory_value": 4560.0, "vat_owed": 46.2, "top_products": [{"name": "Rice 5kg", "qty": 2, "revenue": 376.2}], "stock_alerts": []}))
    def summary(section: str = "", sh=Depends(shop_of)):
        with LOCK:
            data = analytics.summary(sh[0].store)
        if section:
            if section not in data:
                raise HTTPException(400, "unknown section; available: " + ", ".join(sorted(data)))
            return {section: data[section]}
        return data

    @app.get("/api/settings", tags=["Settings"], summary="Read the default tax rate", responses=ex(200, {"default_tax_rate": 0.14}))
    def get_settings(sh=Depends(shop_of)):
        with LOCK:
            return {"default_tax_rate": sh[0].store.default_tax_rate}

    @app.get("/api/audit", tags=["Settings"], summary="Last 50 actions in this shop", responses=ex(200, [{"ts": "2026-12-04T10:15:00", "user": "my_shop", "action": "sale", "detail": "invoice 7 total 376.20"}]))
    def audit(sh=Depends(shop_of)):
        with LOCK:
            return sh[0].meta.recent_audit()

    @app.get("/api/export/invoices.csv", tags=["Reports"], summary="Export all invoices as CSV")
    def export(sh=Depends(shop_of)):
        def cell(s: str) -> str:
            if s[:1] in ("=", "+", "-", "@", "\t", "\r"):
                s = "'" + s  # stop spreadsheet formula injection
            return '"' + s.replace('"', '""') + '"'
        with LOCK:
            rows = ["invoice_id,date,customer,subtotal,vat,total"]
            for i in sh[0].store.invoices:
                rows.append(f"{i.id},{i.date.isoformat()},{cell(i.customer)},{i.subtotal},{i.vat},{i.total}")
        return PlainTextResponse("\n".join(rows) + "\n", media_type="text/csv; charset=utf-8")

    @app.get("/api/backup", tags=["Settings"], summary="Download this shop as a backup file (SQLite locally, JSON on the hosted database)")
    def backup_dl(sh=Depends(shop_of)):
        shop, name = sh
        if isinstance(shop.path, Db):
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            return PlainTextResponse(backup.export_json(shop.path), media_type="application/json",
                                     headers={"Content-Disposition": f'attachment; filename="dukkan-{name}-{stamp}.json"'})
        with LOCK:
            fd, tmp = tempfile.mkstemp(suffix=".db"); os.close(fd)
            try:
                backup.snapshot(shop.path, tmp)
                data = Path(tmp).read_bytes()
            finally:
                os.unlink(tmp)
            shop.meta.log(name, "backup_download", f"{len(data)} bytes")
        return Response(data, media_type="application/octet-stream",
                        headers={"Content-Disposition": f'attachment; filename="dukkan-{name}-{date.today().isoformat()}.db"'})

    # ---- writes (every one saves to SQLite inside the lock) -----------------------
    @app.post("/api/orders", status_code=201, tags=["Sales"], summary="Create an invoice (checks stock, posts to the ledger)", responses=merge(ex(201, INVOICE, "Invoice created."), ERR400, ERR422, ERR429))
    def create_invoice(o: Order, sh=Depends(shop_of)):
        shop, name = sh
        with LOCK:
            cart = shop.store.new_cart()
            for it in o.items:
                cart.add(it.sku.strip(), it.qty)
            inv = shop.store.checkout(cart, customer=o.customer.strip() or "Walk-in")
            shop.save()
            shop.meta.log(name, "sale", f"invoice {inv.id} total {inv.total}")
            return inv.to_dict()

    @app.post("/api/returns", status_code=201, tags=["Sales"], summary="Record a return against an invoice", responses=merge(ex(201, {"id": 1, "invoice_id": 7, "date": "2026-12-04", "lines": {"RICE5": 1}, "subtotal": 165.0, "vat": 23.1, "refund": 188.1}, "Return recorded, stock restored."), ex(400, {"error": "cannot return 2 of RICE5: sold 2, already returned 1"}, "Return refused. Nothing was changed."), ERR422, ERR429))
    def record_return(r: Return, sh=Depends(shop_of)):
        shop, name = sh
        for q in r.items.values():
            if q < 1 or q > 10000:
                raise StoreError("return quantity must be a whole number from 1 to 10000")
        with LOCK:
            rec = shop.store.return_items(r.invoice_id, dict(r.items))
            shop.save()
            shop.meta.log(name, "return", f"return {rec['id']} refund {rec['refund']}")
            return rec

    @app.post("/api/products", status_code=201, tags=["Catalog"], summary="Add a product", responses=merge(ex(201, PRODUCT, "Product added."), ex(400, {"error": "duplicate product RICE5"}), ERR422, ERR429))
    def add_product(p: NewProduct, sh=Depends(shop_of)):
        shop, name = sh
        with LOCK:
            prod = shop.store.add_product(p.sku.strip(), p.name.strip(), p.price, p.cost, 0,
                                          p.tax_rate, p.name_ar.strip())
            if p.stock:
                shop.store.restock(prod.sku, p.stock)
            shop.save()
            shop.meta.log(name, "product_add", prod.sku)
            return {**vars(prod)}

    @app.post("/api/products/update", tags=["Catalog"], summary="Edit price, names or tax of a product (old invoices keep their prices)", responses=merge(ex(200, PRODUCT), ex(400, {"error": "cost can only be changed when stock is 0"}), ERR422, ERR429))
    def edit_product(p: EditProduct, sh=Depends(shop_of)):
        shop, name = sh
        kw = {k: getattr(p, k) for k in ("name", "name_ar", "price", "cost", "tax_rate") if getattr(p, k) is not None}
        with LOCK:
            prod = shop.store.update_product(p.sku, **kw)
            shop.save()
            shop.meta.log(name, "product_update", f"{p.sku} {sorted(kw)}")
            return {**vars(prod)}

    @app.post("/api/restock", status_code=201, tags=["Stock"], summary="Buy stock from a supplier (adds stock, pays cash at cost)", responses=merge(ex(201, {"sku": "RICE5", "stock": 60}), ex(400, {"error": "unknown product NOPE"}), ERR422, ERR429))
    def restock(r: Restock, sh=Depends(shop_of)):
        shop, name = sh
        with LOCK:
            shop.store.restock(r.sku, r.qty)
            shop.save()
            shop.meta.log(name, "restock", f"{r.sku} +{r.qty}")
            return {"sku": r.sku, "stock": shop.store.products[r.sku].stock}

    @app.post("/api/stock/adjust", status_code=201, tags=["Stock"], summary="Correct stock after a count (write-off or found stock, reason required)", responses=merge(ex(201, {"sku": "MILK1", "stock": 48}), ex(400, {"error": "cannot remove 99 of Milk 1L: only 50 in stock"}), ERR422, ERR429))
    def adjust(a: Adjust, sh=Depends(shop_of)):
        shop, name = sh
        with LOCK:
            shop.store.adjust_stock(a.sku, a.delta, a.reason.strip())
            shop.save()
            shop.meta.log(name, "stock_adjust", f"{a.sku} {a.delta:+d} ({a.reason.strip()})")
            return {"sku": a.sku, "stock": shop.store.products[a.sku].stock}

    @app.post("/api/expenses", status_code=201, tags=["Stock"], summary="Record an operating expense", responses=merge(ex(201, {"ok": True}), ERR422, ERR429))
    def expense(e: Expense, sh=Depends(shop_of)):
        shop, name = sh
        with LOCK:
            shop.store.pay_expense(e.description.strip(), e.amount)
            shop.save()
            shop.meta.log(name, "expense", f"{e.description.strip()} {e.amount}")
            return {"ok": True}

    @app.post("/api/capital", status_code=201, tags=["Settings"], summary="Record an owner cash contribution", responses=merge(ex(201, {"ok": True, "cash": 50000.0}), ERR422, ERR429))
    def capital(c: Capital, sh=Depends(shop_of)):
        shop, name = sh
        with LOCK:
            shop.store.owner_investment(c.amount)
            shop.save()
            shop.meta.log(name, "capital", str(c.amount))
            return {"ok": True, "cash": shop.store.ledger.balance("1000")}

    @app.post("/api/settings", tags=["Settings"], summary="Set the default tax rate for new products", responses=merge(ex(200, {"default_tax_rate": 0.14}), ex(400, {"error": "tax rate must be between 0 and 1 (for example 0.14)"}), ERR429))
    def set_settings(s: Settings, sh=Depends(shop_of)):
        shop, name = sh
        rate = parse_rate(s.default_tax_rate)
        with LOCK:
            shop.meta.set_setting("default_tax_rate", str(rate))
            shop.store.default_tax_rate = rate
            shop.meta.log(name, "settings", f"default_tax_rate {rate} (illustrative; new products only)")
            return {"default_tax_rate": rate}

    @app.post("/api/starter-data", status_code=201, tags=["Settings"], summary="Load a starter catalog into an empty shop (no invoices)", responses=merge(ex(201, {"products": 10}), ex(400, {"error": "the starter catalog can only be loaded into an empty shop"}), ERR429))
    def starter(sh=Depends(shop_of)):
        shop, name = sh
        with LOCK:
            if shop.store.products or shop.store.invoices or shop.store.ledger.entries:
                raise StoreError("the starter catalog can only be loaded into an empty shop")
            load_starter_catalog(shop.store)
            shop.save()
            shop.meta.log(name, "starter_catalog", "starter catalog loaded")
            return {"products": len(shop.store.products)}

    @app.post("/api/restore", status_code=201, tags=["Settings"], summary="Replace this shop with an uploaded backup file", responses=merge(ex(201, {"restored_invoices": 12, "products": 10, "previous_state_saved_as": "dukkan-20261204-101500-pre-restore.db"}), ex(400, {"error": "this is not a Dukkan database file"})))
    async def restore(request: Request, u: dict = Depends(user)):
        data = await request.body()
        if len(data) > MAX_RESTORE:
            raise HTTPException(413, "request too large")
        with LOCK:
            shop = state.shop(u["username"])
            if isinstance(shop.path, Db):
                try:
                    new_store = backup.import_json(data, shop.path)  # raises before anything changes
                except backup.RestoreError as e:
                    raise HTTPException(400, str(e))
                shop.store = new_store
                shop.meta.log(u["username"], "restore", f"{len(new_store.invoices)} invoices (json)")
                return {"restored_invoices": len(new_store.invoices), "products": len(new_store.products),
                        "previous_state_saved_as": None}
            new_store = backup.validate_and_load(data)  # raises before anything changes
            pre = backup.auto_backup(shop.path, "pre-restore")
            new_store.default_tax_rate = shop.store.default_tax_rate
            db.save(new_store, shop.path)
            shop.store = new_store
            shop.meta.log(u["username"], "restore", f"{len(new_store.invoices)} invoices; previous state saved as {pre.name}")
            return {"restored_invoices": len(new_store.invoices), "products": len(new_store.products),
                    "previous_state_saved_as": pre.name}

    # Operations surface (ops/kit_fastapi.py): /health, /status, /status.json and the error sink.
    from ops import kit_fastapi as kit  # noqa: E402

    def _storage_ready():
        """Ask the database, not the filesystem.

        This used to write a probe file into the app's data directory and call that a db check.
        It reported ok in 0.3 ms through a deployment that could not sign a user in, because a
        writable temp file says nothing about the database. When a database is configured the
        check is a real query and its round-trip time; with none it is the file probe, labelled."""
        if state.url:
            # One retry, and the attempts are named in the failure. A pooled connection to a
            # database that scales to zero can miss on the first try after the compute wakes,
            # which is a real blip, not a healthy service: the check still fails when both
            # attempts fail, and the body says it took two.
            last = None
            for attempt in (1, 2):
                try:
                    con = state.accounts._con()
                    try:
                        con.execute("SELECT 1").fetchone()
                    finally:
                        con.close()
                    return
                except Exception as exc:  # noqa: BLE001 - the second attempt decides
                    last = exc
                    if attempt == 1:
                        time.sleep(0.4)
            raise RuntimeError(f"database did not answer on 2 attempts: {str(last)[:160]}")
        target = Path(state.dir)
        try:
            target.mkdir(parents=True, exist_ok=True)
            probe = target / ".health-probe"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
            return
        except OSError:
            pass
        scratch = Path(tempfile.mkdtemp(prefix="dukkan-health-"))
        probe = scratch / "probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        scratch.rmdir()

    kit.install(app, app_name="Dukkan", db_check=db_check or _storage_ready,
                demo_txn=lambda: rollback_probe(state.accounts))
    return app


app = make_app() if os.environ.get("DUKKAN_NO_AUTOAPP") != "1" else None

if app is not None:
    @app.get("/dashboard", response_class=HTMLResponse, include_in_schema=False)
    def dashboard():
        """The dashboard built from the star export: one self-contained file, no CDN."""
        return (Path(__file__).resolve().parent.parent / "dashboard" / "dashboard.html").read_text(encoding="utf-8")
