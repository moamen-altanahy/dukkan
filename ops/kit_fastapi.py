"""Production-standard pieces for a FastAPI app: health, status page, JSON logs and an error sink.

Copy this file (and status.html next to it) into the app, then call install() from the app module:

    from ops import kit_fastapi as kit
    kit.install(app, app_name="Noor Sales", db_check=lambda: db().query("SELECT 1"))

What it adds, and nothing else:

  GET  /health              dependency check; 200 when everything answers, 503 when one does not
  GET  /status.json         the file CI writes from the real test, coverage and load runs
  GET  /status              the page that renders that file plus a live health probe
  POST /api/errors          browser error reports (message, stack, url, user agent, request id)
  GET  /api/errors/summary  how many errors arrived and the last few

It does not touch the app's own security headers, rate limits or error handlers: those stay where
they are. The access log is one JSON object per line on stdout with the request id, so any log
collector can read it.
"""

from __future__ import annotations

import json
import os
from collections import deque
import re
import secrets
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from starlette.requests import Request
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, Response

def _iso_now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


STARTED_AT = time.time()
_DEFAULT_STATUS = Path(__file__).resolve().parent.parent / "status.json"
# The portfolio report pages read these public endpoints from the browser.
_ALLOW_ORIGIN = "https://moamen-altanahy.github.io"
_DEFAULT_PAGE = Path(__file__).resolve().parent / "status.html"
_DEFAULT_ERRORS = Path(os.environ.get("ERROR_SINK_FILE", "/tmp/client-errors.jsonl"))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def log(level: str, msg: str, **fields) -> None:
    """One JSON object per line, so a collector can parse the access log without a regex."""
    line = json.dumps({"ts": _now(), "level": level, "msg": msg, **fields}, ensure_ascii=False, default=str)
    print(line, flush=True)


_SAFE_ID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")


def _request_id(request) -> str:
    """The app's own id when it already chose one, otherwise the client's if it is safe, otherwise a new one."""
    existing = getattr(request.state, "request_id", None)
    if existing:
        return existing
    incoming = request.headers.get("x-request-id", "")
    rid = incoming if _SAFE_ID.match(incoming or "") else secrets.token_hex(8)
    request.state.request_id = rid
    return rid


def _commit_id() -> str:
    """The commit this build is running: what the host set, else a COMMIT file written at deploy time."""
    for key in ("VERCEL_GIT_COMMIT_SHA", "GIT_COMMIT"):
        value = os.environ.get(key)
        if value:
            return value[:12]
    for candidate in (Path(__file__).resolve().parent.parent / "COMMIT", Path("COMMIT")):
        try:
            return candidate.read_text(encoding="utf-8").strip()[:12]
        except Exception:  # noqa: BLE001 - no file is a normal answer
            continue
    return "dev"



def _labelled(body: str, source: str) -> str:
    """Whichever copy answers, the body says so: a silent fallback lets a stale page pass for a
    fresh one, and nobody reading it can tell."""
    try:
        parsed = json.loads(body)
        if isinstance(parsed, dict):
            parsed["source"] = source
            return json.dumps(parsed, ensure_ascii=False)
    except Exception:  # noqa: BLE001 - an unparseable body is returned untouched
        pass
    return body


def _fresh_status_body(status_path: Path) -> str:
    """Read the numbers from the branch at request time, as the page does, and fall back to the
    baked copy. An endpoint that answers a stale file while the page answers fresh numbers is a
    difference nobody can explain."""
    baked = (status_path.read_text(encoding="utf-8") if status_path.exists()
             else json.dumps({"generated": False, "note": "written by CI"}))
    url = None
    try:
        cfg = json.loads((status_path.parent / "status-sections.json").read_text(encoding="utf-8"))
        url = cfg.get("numbersUrl")
    except Exception:  # noqa: BLE001 - no config means the baked copy is all there is
        url = None
    if not url:
        return _labelled(baked, "baked")
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "status-endpoint"})
        with urllib.request.urlopen(request, timeout=6.0) as answer:
            parsed = json.loads(answer.read().decode("utf-8"))
        body = parsed.get("ci") if isinstance(parsed.get("ci"), dict) and parsed["ci"].get("tests") else parsed
        if not isinstance(body, dict) or not body.get("tests"):
            return _labelled(baked, "baked")
        body["source"] = "branch"
        return json.dumps(body, ensure_ascii=False)
    except Exception:  # noqa: BLE001 - the baked copy is the fallback and says so
        return _labelled(baked, "baked")


def install(app, *, app_name: str = "app", db_check=None, cache_check=None,
            status_file: str | Path | None = None, status_page: str | Path | None = None,
            errors_file: str | Path | None = None, version: str | None = None,
            demo_txn=None) -> None:
    status_path = Path(status_file) if status_file else _DEFAULT_STATUS
    page_path = Path(status_page) if status_page else _DEFAULT_PAGE
    errors_path = Path(errors_file) if errors_file else _DEFAULT_ERRORS
    app_version = version or os.environ.get("APP_VERSION", "1.2.0")

    # Latency and error counters in a bounded ring: cheap to keep, cheap to read. Per process
    # since it started, so the answer says so rather than implying a fleet-wide figure.
    metrics = {"startedAt": _iso_now(), "latencies": deque(maxlen=1000), "errors": 0, "requests": 0}

    def _pct(values, p):
        if not values:
            return None
        ordered = sorted(values)
        return ordered[min(len(ordered) - 1, int((p / 100) * len(ordered)))]

    @app.middleware("http")
    async def _access_log(request, call_next):
        rid = _request_id(request)
        started = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception as exc:  # noqa: BLE001 - the log line matters even when the app fails
            log("error", "request_failed", requestId=rid, method=request.method,
                path=request.url.path, error=str(exc)[:300])
            raise
        ms = (time.perf_counter() - started) * 1000
        metrics["requests"] += 1
        if response.status_code >= 500:
            metrics["errors"] += 1
        metrics["latencies"].append(round(ms, 1))
        # A downstream middleware may have chosen its own id; the answer carries whichever one won.
        final_id = getattr(request.state, "request_id", None) or rid
        response.headers.setdefault("X-Request-ID", final_id)
        response.headers.setdefault("X-Response-Time-ms", f"{ms:.1f}")
        log("info", "request", requestId=rid, method=request.method, path=request.url.path,
            status=response.status_code, ms=round(ms, 1))
        return response

    def _check(fn):
        t = time.perf_counter()
        try:
            fn()
            return {"ok": True, "ms": round((time.perf_counter() - t) * 1000, 1)}
        except Exception as exc:  # noqa: BLE001 - reporting the failure is the point
            return {"ok": False, "error": str(exc)[:200], "ms": round((time.perf_counter() - t) * 1000, 1)}

    @app.get("/api/metrics", include_in_schema=False)
    def api_metrics():
        # Same shape on every project: what this process served, and how slow it was.
        return JSONResponse({
            "process": {"startedAt": metrics["startedAt"],
                        "uptimeSeconds": round(time.time() - STARTED_AT)},
            "requests": metrics["requests"],
            "errors5xx": metrics["errors"],
            "latencyMs": {"p50": _pct(metrics["latencies"], 50), "p95": _pct(metrics["latencies"], 95),
                          "p99": _pct(metrics["latencies"], 99), "sample": len(metrics["latencies"])},
            "note": "per process since it started, not a fleet-wide figure: a serverless host runs "
                    "several instances and recycles them",
        }, headers={"Cache-Control": "no-store"})

    def health_report():
        """The dependency check, as a body and a status code.

        It lives here rather than inside the route so every path that offers a health answer -
        /health, and an app's own /api/health - reports the same measured state. Two health
        paths that can disagree are worse than one: the quiet one becomes the one people read."""
        checks = {}
        for name, fn in (("db", db_check), ("cache", cache_check)):
            if fn is not None:
                checks[name] = _check(fn)
            else:
                # Silence is not health. A missing check says it is missing, so nobody reads an
                # ok on this endpoint as proof of something that was never asked.
                checks[name] = {"ok": True, "checked": False, "ms": 0.0,
                                "detail": "not checked: nothing configured to check"}
        ok = all(c["ok"] for c in checks.values() if c.get("checked", True))
        body = {
            "status": "ok" if ok else "degraded",
            "app": app_name,
            "version": app_version,
            "commit": _commit_id(),
            "uptimeSeconds": round(time.time() - STARTED_AT),
            "checks": checks,
        }
        return body, (200 if ok else 503)

    @app.get("/health", include_in_schema=False)
    def health():
        body, code = health_report()
        return JSONResponse(body, status_code=code)

    app.state.health_report = health_report

    # ---- guided demo: the same limiter and the same permission guard, on read-only routes ----
    _demo_budget = int(os.environ.get("DEMO_LIMIT_BUDGET", "5"))
    _demo_window = float(os.environ.get("DEMO_LIMIT_WINDOW", "60"))
    _demo_hits: dict = {}

    def _demo_gate(client: str):
        now = time.time()
        hits = [t for t in _demo_hits.get(client, []) if now - t < _demo_window]
        if len(hits) >= _demo_budget:
            _demo_hits[client] = hits
            return {"ok": False, "retryAfter": int(_demo_window - (now - hits[0])) + 1}
        hits.append(now)
        _demo_hits[client] = hits
        return {"ok": True, "remaining": _demo_budget - len(hits)}

    @app.post("/demo/rollback", include_in_schema=False)
    def demo_rollback():
        # A real transaction that fails on purpose. The answer carries the row count before and
        # after, so a visitor can see the row did not land instead of being told it did not.
        if demo_txn is None:
            return JSONResponse({"error": "this project has no rollback probe wired yet",
                                 "note": "the page only offers this button where the probe exists"},
                                status_code=501)
        try:
            return demo_txn()
        except Exception as exc:  # noqa: BLE001 - the failure is the demonstration
            return JSONResponse({"error": str(exc)[:300]}, status_code=500)

    @app.get("/demo/video", include_in_schema=False)
    def demo_video_route():
        # A recording is served from the project itself, and its absence is a 404 with a reason -
        # never an HTML page at 200, which looks like it worked.
        here = Path(__file__).resolve()
        candidate = next((c for c in (here.parent.parent / "docs" / "walkthrough-video.mp4",
                                      here.parent.parent.parent / "docs" / "walkthrough-video.mp4",
                                      Path.cwd() / "docs" / "walkthrough-video.mp4") if c.exists()), None)
        if candidate is None:
            return JSONResponse({"error": "no recording for this project yet",
                                 "expected": "docs/walkthrough-video.mp4"}, status_code=404)
        return FileResponse(str(candidate), media_type="video/mp4", filename="walkthrough-video.mp4")

    @app.get("/demo/limited", include_in_schema=False)
    def demo_limited(request: Request):
        client = request.client.host if request.client else "unknown"
        gate = _demo_gate(client)
        if not gate["ok"]:
            return JSONResponse(
                {"error": "rate limited", "budget": f"{_demo_budget} per minute",
                 "retryAfter": gate["retryAfter"],
                 "note": "the same limiter a real client hits, on a read-only route"},
                status_code=429, headers={"Retry-After": str(gate["retryAfter"])})
        return {"ok": True, "remaining": gate["remaining"], "budget": f"{_demo_budget} per minute"}

    @app.get("/demo/forbidden", include_in_schema=False)
    def demo_forbidden(request: Request):
        role = request.headers.get("x-demo-role", "none")
        if role != "admin":
            return JSONResponse(
                {"error": "this route requires the admin role", "required": "admin", "given": role,
                 "note": "the demo visitor holds no role, so the guard refuses before any work is done"},
                status_code=403)
        return {"ok": True, "role": role}

    @app.get("/status.json", include_in_schema=False)
    def status_json():
        return Response(_fresh_status_body(status_path), media_type="application/json",
                        headers={"Cache-Control": "no-cache",
                                 "Access-Control-Allow-Origin": _ALLOW_ORIGIN})

    @app.get("/status-sections.json", include_in_schema=False)
    def status_sections():
        path = status_path.parent / "status-sections.json"
        if not path.exists():
            return JSONResponse({})
        return Response(path.read_text(encoding="utf-8"), media_type="application/json",
                        headers={"Cache-Control": "no-cache",
                                 "Access-Control-Allow-Origin": _ALLOW_ORIGIN})

    @app.get("/status", include_in_schema=False, response_class=HTMLResponse)
    def status_page_route():
        # The page carries its own inline script and styles, so it needs a policy that allows them.
        # Any app-level policy that runs later still applies its own defaults on top.
        page_csp = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                    "connect-src 'self'; img-src 'self' data:; base-uri 'none'; frame-ancestors 'none'")
        if page_path.exists():
            return HTMLResponse(page_path.read_text(encoding="utf-8"),
                                headers={"Cache-Control": "no-cache", "Content-Security-Policy": page_csp})
        return HTMLResponse("<h1>Status</h1><p><a href='status.json'>status.json</a></p>")

    @app.post("/api/errors", include_in_schema=False)
    async def report_error(request: Request):
        try:
            body = await request.json()
        except Exception:
            body = {}
        message = str((body or {}).get("message", ""))[:4000]
        if not message:
            return JSONResponse({"stored": False}, status_code=400)
        row = {
            "ts": _now(),
            "message": message,
            "stack": str(body.get("stack", ""))[:4000],
            "url": str(body.get("url", ""))[:500],
            "userAgent": request.headers.get("user-agent", "")[:500],
            "requestId": _request_id(request),
        }
        try:
            errors_path.parent.mkdir(parents=True, exist_ok=True)
            with errors_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        except OSError as exc:
            log("warn", "error_sink_unwritable", error=str(exc)[:200])
            return JSONResponse({"stored": False}, status_code=503)
        log("warn", "client_error", message=message, url=row["url"], requestId=row["requestId"])
        return JSONResponse({"stored": True})

    @app.get("/api/errors/summary", include_in_schema=False)
    def error_summary():
        rows = []
        if errors_path.exists():
            for line in errors_path.read_text(encoding="utf-8").splitlines()[-200:]:
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue
        return JSONResponse({"count": len(rows), "recent": rows[-5:]})
