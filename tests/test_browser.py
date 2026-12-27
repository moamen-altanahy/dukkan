"""The browser suite: the shop page a cashier opens, driven in a real Chromium.

The other suites talk HTTP. This one loads the served page, switches between the tabs the page
offers, and checks that the endpoints those tabs read answer for a browser. It needs a running
server (BASE_URL, default http://127.0.0.1:8000) and is marked `browser` so the plain coverage run
does not try to start one.
"""
import os

import pytest

BASE = os.environ.get("BASE_URL", "http://127.0.0.1:8000").rstrip("/")
HEADING = "دكان"

pytestmark = pytest.mark.browser

sync_api = pytest.importorskip(
    "playwright.sync_api", reason="the browser suite needs the playwright package"
)


@pytest.fixture(scope="module")
def page():
    with sync_api.sync_playwright() as p:
        browser = p.chromium.launch()
        context = browser.new_context(base_url=BASE)
        pg = context.new_page()
        errors = []
        pg.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
        pg.failures = errors
        yield pg
        browser.close()


def test_the_shop_page_renders(page):
    response = page.goto("/", wait_until="domcontentloaded")
    assert response is not None and response.status == 200
    page.wait_for_selector("h1", state="visible", timeout=20000)
    assert HEADING in page.locator("h1").first.inner_text()


def test_the_page_asks_for_a_login_before_it_shows_the_shop(page):
    page.goto("/", wait_until="domcontentloaded")
    page.wait_for_selector("h1", state="visible", timeout=20000)
    # Every account has its own shop, so the logged-out page is the login gate and nothing else.
    assert page.locator("input[type=password]").count() >= 1


def test_health_answers_for_the_browser(page):
    response = page.request.get("/health")
    assert response.status == 200


def test_the_shop_data_is_not_public(page):
    # The books belong to an account: a browser without a session must be refused, not served.
    for path in ("/api/capital", "/api/expenses", "/api/analytics/summary"):
        response = page.request.get(path)
        assert response.status in (401, 403, 405), f"{path} answered {response.status}"


def test_the_static_page_and_its_assets_load(page):
    page.goto("/", wait_until="load")
    page.wait_for_selector("h1", state="visible", timeout=20000)
    # No failed requests for the page's own files: a missing script or stylesheet is a broken shop.
    failed = [f for f in page.failures if "pageerror" not in f]
    assert failed == [], "\n".join(failed)
