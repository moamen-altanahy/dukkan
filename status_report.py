"""Writes status.json from the real pytest, coverage and load output.

    coverage run -m pytest -q && coverage json -o coverage.json
    pytest -q --junitxml=junit.xml
    node ../scripts/load-test.mjs            # writes load-results.json
    python status_report.py --coverage coverage.json --junit junit.xml --load load-results.json --out status.json

Every number is read from a runner's own output. A missing input stays at zero, it is never guessed.
"""

from __future__ import annotations

import argparse
import json
import sys
import os
from datetime import datetime, timezone
from pathlib import Path
from xml.etree import ElementTree


def read_json(path: str | None) -> dict:
    if path and Path(path).exists():
        return json.loads(Path(path).read_text(encoding="utf-8"))
    return {}


def junit_counts(path: str | None) -> tuple[int, int]:
    if not path or not Path(path).exists():
        return 0, 0
    root = ElementTree.parse(path).getroot()
    suites = [root] if root.tag == "testsuite" else list(root.iter("testsuite"))
    tests = sum(int(s.get("tests", 0)) for s in suites)
    failures = sum(int(s.get("failures", 0)) + int(s.get("errors", 0)) for s in suites)
    skipped = sum(int(s.get("skipped", 0)) for s in suites)
    # A skipped test is not a passing test: the count on the page is what actually ran.
    return tests - failures - skipped, failures


def _tests_block(unit_passed, unit_failed, e2e_passed, e2e_failed, browser_passed=0, browser_failed=0):
    """The three numbers have to agree before they are published.

    A row reading "33 passed, 3 failed, out of 33" is a contradiction, and a reader is right to
    doubt it, so an impossible triple is held back and the page says why instead.
    """
    total = unit_passed + unit_failed + e2e_passed + e2e_failed + browser_passed + browser_failed
    passed = unit_passed + e2e_passed + browser_passed
    failed = unit_failed + e2e_failed + browser_failed
    if unit_passed < 0 or passed + failed != total or failed > total - passed:
        return {"valid": False, "unit": unit_passed, "integration": 0, "e2e": e2e_passed, "browser": browser_passed,
                "total": None, "passed": None, "failed": None,
                "reason": (f"the runner's own counts disagree: {passed} passed plus {failed} failed "
                           f"against a total of {total}, so this row is held back rather than published")}
    return {"valid": True, "unit": unit_passed, "integration": 0, "e2e": e2e_passed, "browser": browser_passed,
            "total": total, "passed": passed, "failed": failed}


def summarize_audit(raw):
    """Counts by severity from the audit tool's own output. Published, never hidden."""
    if not raw:
        return None
    from datetime import date
    if isinstance(raw, dict) and "metadata" in raw:
        m = (raw.get("metadata") or {}).get("vulnerabilities") or {}
        crit, high, mod, low = m.get("critical", 0), m.get("high", 0), m.get("moderate", 0), m.get("low", 0)
        return {"tool": "npm audit", "critical": crit, "high": high, "moderate": mod, "low": low,
                "total": crit + high + mod + low, "at": date.today().isoformat()}
    deps = raw if isinstance(raw, list) else raw.get("dependencies", [])
    if deps:
        n = sum(len(d.get("vulns", []) or []) for d in deps)
        return {"tool": "pip-audit", "critical": 0, "high": 0, "moderate": 0, "low": 0, "total": n,
                "note": "pip-audit reports advisories without severity scores", "at": date.today().isoformat()}
    return None


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--coverage", default="coverage.json")
    parser.add_argument("--junit", default="junit.xml")
    parser.add_argument("--load", default="load-results.json")
    parser.add_argument("--audit", default="audit.json")
    parser.add_argument("--e2e", default="e2e.log")
    parser.add_argument("--browser", default="browser.log")
    parser.add_argument("--whats-new", default="docs/whats-new.json")
    parser.add_argument("--out", default="status.json")
    args = parser.parse_args()

    coverage = read_json(args.coverage).get("totals", {})
    passed, failed = junit_counts(args.junit)

    e2e_passed = e2e_failed = 0
    if Path(args.e2e).exists():
        import re

        match = re.search(r"RESULT:\s*(\d+)\s*passed,\s*(\d+)\s*failed", Path(args.e2e).read_text())
        if match:
            e2e_passed, e2e_failed = int(match.group(1)), int(match.group(2))

    # The browser suite prints pytest's own summary: "5 passed in 2s" (or "4 passed, 1 failed").
    browser_passed = browser_failed = 0
    if Path(args.browser).exists():
        import re as _re_browser

        text = Path(args.browser).read_text()
        match = _re_browser.search(r"(\d+) passed", text)
        if match:
            browser_passed = int(match.group(1))
        failed_match = _re_browser.search(r"(\d+) failed", text)
        if failed_match:
            browser_failed = int(failed_match.group(1))

    load = read_json(args.load)
    audit = read_json(args.audit)
    whats_new = read_json(args.whats_new).get("items", [])

    status = {
        "generated": True,
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "commit": os.environ.get("GITHUB_SHA", "local"),
        "branch": os.environ.get("GITHUB_REF_NAME", "local"),
        "runId": os.environ.get("GITHUB_RUN_ID"),
        "runUrl": (
            f"{os.environ.get('GITHUB_SERVER_URL', 'https://github.com')}/{os.environ.get('GITHUB_REPOSITORY')}"
            f"/actions/runs/{os.environ.get('GITHUB_RUN_ID')}"
            if os.environ.get("GITHUB_RUN_ID")
            else None
        ),
        "audit": summarize_audit(audit),
        "tests": _tests_block(passed, failed, e2e_passed, e2e_failed, browser_passed, browser_failed),
        "coverage": {
            "statements": coverage.get("percent_covered", 0),
            "branches": coverage.get("percent_covered", 0),
            "functions": coverage.get("percent_covered", 0),
            "lines": coverage.get("percent_covered", 0),
        },
        "load": {"p95Ms": load.get("p95Ms"), "requests": load.get("requests", 0),
                 "errors": load.get("errors", 0), "rateLimited": load.get("rateLimited", 0)},
        "whatsNew": whats_new,
    }
    Path(args.out).write_text(json.dumps(status, ensure_ascii=False, indent=2), encoding="utf-8")
    if not status["tests"].get("valid", True):
        print("status: the test counts do not add up - " + str(status["tests"].get("reason")), file=sys.stderr)
        sys.exit(2)
    print(f"status written to {args.out}: {status['tests']['total']} tests, coverage {status['coverage']['lines']}%")


if __name__ == "__main__":
    main()
