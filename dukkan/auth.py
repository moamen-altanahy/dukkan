"""Local users, roles, sessions and the audit log (stdlib only).

Users, settings and the audit log live in their own tables in the same SQLite
file as the books. db.save() never touches them, so saving or restoring the
books cannot delete accounts.

Roles: owner (everything) and cashier (sell and look up products/invoices).
This is a single-shop, localhost design. It is not a hardened multi-tenant
login system: no HTTPS, no password reset by email, no two-factor.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import contextvars
import sqlite3
import threading
import time
from datetime import datetime

ROLES = ("owner", "cashier")
SESSION_TTL = 8 * 3600
MAX_FAILS = 5
LOCK_SECONDS = 300
PBKDF2_ROUNDS = 200_000
MIN_PASSWORD = 8

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (username TEXT PRIMARY KEY, salt TEXT, pw_hash TEXT,
                                  role TEXT, active INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS audit (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, username TEXT,
                                  action TEXT, detail TEXT, ip TEXT, request_id TEXT);
CREATE TABLE IF NOT EXISTS sessions (token TEXT PRIMARY KEY, username TEXT, role TEXT,
                                    expires_at REAL);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(username);
CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit(ts);
CREATE INDEX IF NOT EXISTS idx_audit_user ON audit(username);
"""


# Who and where, for the audit row: set once per request by the API and read by log().
CURRENT_IP: contextvars.ContextVar[str] = contextvars.ContextVar("audit_ip", default="")
CURRENT_REQUEST_ID: contextvars.ContextVar[str] = contextvars.ContextVar("audit_request_id", default="")


class AuthError(Exception):
    pass


def _migrate_audit(con, is_postgres=False):
    """A shop created before this change has an audit table without ip and request_id.

    The two databases need different questions, and asking the wrong one is not a small mistake:
    PRAGMA on Postgres raises, which aborts the transaction, and this runs at import time - the
    deployed app answered FUNCTION_INVOCATION_FAILED on every route until the question was right.
    """
    if is_postgres:
        rows = con.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'audit'"
        ).fetchall()
        cols = {r[0] for r in rows}
    else:
        cols = {r[1] for r in con.execute("PRAGMA table_info(audit)")}
    if not cols:
        return  # no audit table yet; the schema creates it with both columns
    for name in ("ip", "request_id"):
        if name not in cols:
            con.execute(f"ALTER TABLE audit ADD COLUMN {name} TEXT")


def _hash(password: str, salt: bytes) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ROUNDS).hex()


_INIT_DONE: set = set()


class Auth:
    def __init__(self, path):
        from .sql import Db
        self.db = path if isinstance(path, Db) else None
        self.path = str(path)
        self.sessions: dict[str, tuple[str, str, float]] = {}
        self.fails: dict[str, tuple[int, float]] = {}
        self.lock = threading.Lock()
        key = str(self.path)
        if key in _INIT_DONE:  # the tables are created once per database, not once per request
            return
        con = self._con()
        try:
            with con:
                con.executescript(SCHEMA)
            _INIT_DONE.add(key)
        finally:
            con.close()

    def connection(self):
        """A connection to this database, for callers that need their own transaction."""
        return self._con()

    def _con(self):
        con = self.db.connect() if self.db else sqlite3.connect(self.path)
        try:
            _migrate_audit(con, is_postgres=bool(self.db and self.db.dsn))
        except sqlite3.Error:
            # A read-only or brand-new file has nothing to migrate; the schema above covers new ones.
            pass
        return con

    # -- users ---------------------------------------------------------------
    def user_count(self) -> int:
        con = self._con()
        try:
            return con.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        finally:
            con.close()

    def create_user(self, username: str, password: str, role: str):
        username = (username or "").strip().lower()
        if not (3 <= len(username) <= 32) or not username.replace("_", "").replace(".", "").isalnum():
            raise AuthError("username must be 3-32 letters/digits (underscore or dot allowed)")
        if role not in ROLES:
            raise AuthError("role must be owner or cashier")
        self._check_password(password)
        salt = secrets.token_bytes(16)
        con = self._con()
        try:
            with con:
                con.execute("INSERT INTO users VALUES (?,?,?,?,1)",
                            (username, salt.hex(), _hash(password, salt), role))
        except sqlite3.IntegrityError:
            raise AuthError("username already exists")
        except Exception as e:  # Postgres raises its own unique-violation type
            if "duplicate key" in str(e) or "unique" in str(e).lower():
                raise AuthError("username already exists")
            raise
        finally:
            con.close()

    @staticmethod
    def _check_password(password: str):
        if not isinstance(password, str) or len(password) < MIN_PASSWORD:
            raise AuthError(f"password must be at least {MIN_PASSWORD} characters")
        if len(password) > 200:
            raise AuthError("password too long")

    def set_password(self, username: str, password: str):
        self._check_password(password)
        salt = secrets.token_bytes(16)
        con = self._con()
        try:
            with con:
                cur = con.execute("UPDATE users SET salt=?, pw_hash=? WHERE username=?",
                                  (salt.hex(), _hash(password, salt), username))
                if cur.rowcount != 1:
                    raise AuthError("unknown user")
        finally:
            con.close()
        self.drop_sessions(username)

    def set_active(self, username: str, active: bool):
        con = self._con()
        try:
            with con:
                if not active:
                    owners = con.execute(
                        "SELECT COUNT(*) FROM users WHERE role='owner' AND active=1 AND username<>?",
                        (username,)).fetchone()[0]
                    role = con.execute("SELECT role FROM users WHERE username=?", (username,)).fetchone()
                    if role and role[0] == "owner" and owners == 0:
                        raise AuthError("cannot disable the last active owner")
                cur = con.execute("UPDATE users SET active=? WHERE username=?", (1 if active else 0, username))
                if cur.rowcount != 1:
                    raise AuthError("unknown user")
        finally:
            con.close()
        if not active:
            self.drop_sessions(username)

    def delete_user(self, username: str) -> None:
        """Remove an account and its sessions. Used by the visitor shops, which are disposable."""
        username = (username or "").strip().lower()
        con = self._con()
        try:
            with con:
                con.execute("DELETE FROM sessions WHERE username=?", (username,))
                con.execute("DELETE FROM users WHERE username=?", (username,))
        finally:
            con.close()

    def list_users(self) -> list:
        con = self._con()
        try:
            return [{"username": u, "role": r, "active": bool(a)}
                    for u, r, a in con.execute("SELECT username, role, active FROM users ORDER BY username")]
        finally:
            con.close()

    # -- login / sessions ----------------------------------------------------
    def login(self, username: str, password: str) -> tuple[str, str]:
        username = (username or "").strip().lower()
        with self.lock:
            n, until = self.fails.get(username, (0, 0.0))
            if n >= MAX_FAILS and time.time() < until:
                raise AuthError("too many failed attempts, try again in a few minutes")
        con = self._con()
        try:
            row = con.execute("SELECT salt, pw_hash, role, active FROM users WHERE username=?",
                              (username,)).fetchone()
        finally:
            con.close()
        ok = False
        if row and row[3]:
            ok = hmac.compare_digest(_hash(password or "", bytes.fromhex(row[0])), row[1])
        else:
            _hash(password or "", b"0" * 16)  # similar timing for unknown users
        with self.lock:
            if not ok:
                n, _ = self.fails.get(username, (0, 0.0))
                self.fails[username] = (n + 1, time.time() + LOCK_SECONDS)
                raise AuthError("wrong username or password")
            self.fails.pop(username, None)
            token = secrets.token_urlsafe(32)
            self._save_session(token, username, row[2], time.time() + SESSION_TTL)
        return token, row[2]

    def login_check(self, username: str, password: str) -> bool:
        con = self._con()
        try:
            row = con.execute("SELECT salt, pw_hash FROM users WHERE username=? AND active=1", (username,)).fetchone()
        finally:
            con.close()
        return bool(row) and hmac.compare_digest(_hash(password or "", bytes.fromhex(row[0])), row[1])

    def _save_session(self, token: str, username: str, role: str, expires_at: float):
        con = self._con()
        try:
            with con:
                con.execute("DELETE FROM sessions WHERE expires_at<?", (time.time(),))
                con.execute("INSERT INTO sessions VALUES (?,?,?,?)", (token, username, role, expires_at))
        finally:
            con.close()

    def session(self, token: str | None):
        """A session lives in the database, not in this process.

        A serverless host runs several instances and recycles them; a session kept in memory
        works only on the instance that minted it, so the next request answers "login required"
        to a user who just signed in. The row is the session."""
        if not token:
            return None
        con = self._con()
        try:
            row = con.execute("SELECT username, role, expires_at FROM sessions WHERE token=?",
                              (token,)).fetchone()
            if not row:
                return None
            if row[2] < time.time():
                with con:
                    con.execute("DELETE FROM sessions WHERE token=?", (token,))
                return None
            return {"username": row[0], "role": row[1]}
        finally:
            con.close()

    def logout(self, token: str | None):
        if not token:
            return
        con = self._con()
        try:
            with con:
                con.execute("DELETE FROM sessions WHERE token=?", (token,))
        finally:
            con.close()

    def drop_sessions(self, username: str):
        con = self._con()
        try:
            with con:
                con.execute("DELETE FROM sessions WHERE username=?", (username,))
        finally:
            con.close()

    # -- settings / audit ----------------------------------------------------
    def get_setting(self, key: str, default: str | None = None):
        con = self._con()
        try:
            row = con.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
            return row[0] if row else default
        finally:
            con.close()

    def set_setting(self, key: str, value: str):
        con = self._con()
        try:
            with con:
                con.execute("INSERT INTO settings VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                            (key, value))
        finally:
            con.close()

    def log(self, username: str, action: str, detail: str = "", ip: str | None = None, request_id: str | None = None):
        """One row per change: who, what, which record, when, from where, and the request that did it."""
        con = self._con()
        try:
            with con:
                con.execute(
                    "INSERT INTO audit (ts, username, action, detail, ip, request_id) VALUES (?,?,?,?,?,?)",
                    (datetime.now().isoformat(timespec="seconds"), username, action, detail[:300],
                     ((CURRENT_IP.get() if ip is None else ip) or "")[:64],
                     ((CURRENT_REQUEST_ID.get() if request_id is None else request_id) or "")[:64]))
        finally:
            con.close()

    def recent_audit(self, limit: int = 50) -> list:
        con = self._con()
        try:
            return [{"ts": t, "user": u, "action": a, "detail": d, "ip": ip, "requestId": rid}
                    for t, u, a, d, ip, rid in con.execute(
                        "SELECT ts, username, action, detail, ip, request_id FROM audit ORDER BY id DESC LIMIT ?",
                        (limit,))]
        finally:
            con.close()
