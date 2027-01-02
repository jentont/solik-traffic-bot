"""Offline mobile checks for the free catalogue."""

from pathlib import Path
from playwright.sync_api import sync_playwright

gift = dict(
    id=1,
    title="Ice Cream #123",
    slug="IceCream-123",
    model="Blue",
    cost=2000,
    state=None,
)
name = dict(id=2, title="@example", slug="@example", model="", cost=3000, state=None)
orders = []


def serve(route):
    req = route.request
    if "/free/?" in req.url:
        return route.fulfill(path=Path("miniapp/free.html"), content_type="text/html")
    if "telegram-web-app.js" in req.url:
        return route.fulfill(
            body="window.Telegram={WebApp:{ready(){},expand(){},initData:'test'}}",
            content_type="application/javascript",
        )
    if req.url.endswith("/catalog"):
        return route.fulfill(
            json=dict(
                balance=5000, items=[gift, name], mine=[dict(gift, state="active")]
            )
        )
    if req.url.endswith("/book"):
        orders.append(req.post_data_json)
        return route.fulfill(json=dict(result="OK"))
    route.abort()


with sync_playwright() as p:
    browser = p.chromium.launch(channel="msedge")
    for width in (320, 390):
        page = browser.new_page(viewport=dict(width=width, height=720))
        page.set_default_timeout(3000)
        page.route("**/*", serve)
        page.goto("https://solik.test/free/?kind=list")
        page.locator("main button").click()
        page.click("#cancel")
        page.fill("#search", "missing")
        assert not page.locator("main button").count()
        page.fill("#search", "blue")
        assert page.locator("main button").count() == 1
        page.get_by_text("Юзернеймы", exact=True).click()
        page.locator("main button").click()
        page.click("#accept")
        page.get_by_text("OK", exact=True).wait_for()
        assert orders[-1] == dict(id=2, expected=3000, term=300, auth="test", bot=None)
        page.get_by_text("Мои NFT", exact=True).click()
        assert page.locator("main button").is_disabled()
        assert page.evaluate("document.documentElement.scrollWidth") <= width
        page.close()
    browser.close()
    print("OK free catalogue")
