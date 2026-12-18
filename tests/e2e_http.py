"""End-to-end checks against a running deployment, over HTTP only.

    python tests/e2e_http.py http://127.0.0.1:8000
"""
import json
import sys
import urllib.error
import urllib.request

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000").rstrip("/")
SAMPLES = ["/api/health"]

passed = 0
failed = 0
results = []


def request(path, method="GET", body=None, headers=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    req.add_header("Accept", "application/json")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            raw = r.read().decode("utf-8", "replace")
            return r.status, dict(r.headers), raw
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        return e.code, dict(e.headers), raw


def check(name, fn):
    global passed, failed
    try:
        fn()
        passed += 1
        results.append("ok   " + name)
    except AssertionError as e:
        failed += 1
        results.append("FAIL %s: %s" % (name, e))
    except Exception as e:  # noqa: BLE001 - a broken check is a failed check
        failed += 1
        results.append("FAIL %s: %s: %s" % (name, type(e).__name__, e))


def body_json(raw):
    try:
        return json.loads(raw)
    except ValueError:
        return None


def health_ok():
    status, _headers, raw = request("/health")
    assert status == 200, "status %s" % status
    doc = body_json(raw)
    assert doc is not None, "not json"
    assert doc.get("status") == "ok" or doc.get("ok") is True, "body %s" % raw[:120]


def status_json_ok():
    status, _headers, raw = request("/status.json")
    assert status == 200, "status %s" % status
    assert body_json(raw) is not None, "not json"


def status_page_ok():
    status, _headers, raw = request("/status")
    assert status == 200, "status %s" % status
    assert "Production status" in raw, "page title missing"


def headers_ok():
    _status, headers, _raw = request("/health")
    lowered = {k.lower(): v for k, v in headers.items()}
    assert lowered.get("x-content-type-options") == "nosniff", "missing nosniff"
    assert lowered.get("x-frame-options") or lowered.get("content-security-policy"), "missing frame protection"


def request_id_ok():
    _status, headers, _raw = request("/health", headers={"X-Request-ID": "e2e-trace-1234"})
    lowered = {k.lower(): v for k, v in headers.items()}
    assert lowered.get("x-request-id") == "e2e-trace-1234", "got %s" % lowered.get("x-request-id")


def unknown_404():
    status, _headers, _raw = request("/this-path-does-not-exist-" + "123456")
    assert status == 404, "status %s" % status


def error_sink():
    status, _headers, _raw = request("/api/errors", "POST", {"message": "e2e synthetic error", "stack": "at e2e", "url": BASE + "/"})
    assert status == 200, "report status %s" % status
    status, _headers, _raw = request("/api/errors", "POST", {})
    assert status == 400, "empty report status %s" % status
    status, _headers, raw = request("/api/errors/summary")
    assert status == 200, "summary status %s" % status
    doc = body_json(raw) or {}
    assert doc.get("count", 0) >= 1, "summary missing the report"


def sample(path):
    def run():
        status, _headers, raw = request(path)
        assert status == 200, "status %s" % status
        assert body_json(raw) is not None, "not json"
    return run


check("health answers 200 without a login", health_ok)
check("status.json is served and is valid JSON", status_json_ok)
check("the status page renders", status_page_ok)
check("security headers are set", headers_ok)
check("a request id comes back on every answer", request_id_ok)
check("an unknown path answers 404", unknown_404)
check("the error sink accepts a report and refuses an empty one", error_sink)
for path in SAMPLES:
    check("GET %s answers 200 with JSON" % path, sample(path))

print("\n".join(results))
print("\nRESULT: %d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
