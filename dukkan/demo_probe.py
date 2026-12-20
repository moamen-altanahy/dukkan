"""A real transaction that fails on purpose, for the guided demo.

The visitor presses a button and the answer carries the row count before and after, so they see
that the insert really ran, the statement after it really failed, and the rollback really undid it.
Nothing is left behind: the same connection context commits on success and rolls back when the
block raises, which is the same path the app's own writes take.
"""
from __future__ import annotations

DEMO_USER = "demo-rollback-probe"


def rollback_probe(auth) -> dict:
    """auth is the app's Auth (see auth.py); its database is the shop-independent one."""
    con = auth.connection()
    try:
        before = int(con.execute("SELECT COUNT(*) FROM users").fetchone()[0])
    finally:
        con.close()

    error = None
    con = auth.connection()
    try:
        with con:
            con.execute("INSERT INTO users (username, salt, pw_hash, role, active) VALUES (?, ?, ?, ?, ?)",
                        (DEMO_USER, "demo", "not-a-real-hash", "demo", 0))
            raise RuntimeError("the demo fails on purpose, right after the insert")
    except Exception as exc:  # noqa: BLE001 - the failure is the demonstration
        error = str(exc)
    finally:
        con.close()

    con = auth.connection()
    try:
        after = int(con.execute("SELECT COUNT(*) FROM users").fetchone()[0])
    finally:
        con.close()

    return {
        "table": "users",
        "before": before,
        "after": after,
        "inserted": after != before,
        "error": error,
        "note": "a real transaction: the insert ran, then failed, then rolled back",
    }
