import os
import subprocess
import sys
import time
from urllib.request import urlopen
from playwright.sync_api import sync_playwright

url = "http://127.0.0.1:18733"
with subprocess.Popen(
    [sys.executable, "-m", "storefront.server"],
    env={**os.environ, "PORT": "18733", "SHOP_LIVE": "0"},
) as proc:
    try:
        for i in range(60):
            if proc.poll() is not None:
                raise RuntimeError("Demo stopped")
            try:
                urlopen(url, timeout=0.5).close()
                break
            except OSError:
                time.sleep(0.2)
        with sync_playwright() as p:
            b = p.chromium.launch(channel="msedge")
            t = b.new_page(viewport={"width": 390, "height": 920})
            t.set_default_timeout(10000)
            t.on("pageerror", lambda e: print(e))
            t.goto(url)
            t.click("#new")
            t.wait_for_selector("#key")
            key = t.locator("#key").inner_text()
            t.click("#saved")
            t.click("#ton")
            t.get_by_text("1 TON", exact=True).wait_for()
            t.click("#send")
            t.get_by_text("2 TON", exact=True).wait_for()
            t.click("#rocket")
            t.get_by_text("3 TON",exact=True).wait_for()
            t.fill("#target", "@demo_solik")
            t.click("#quote")
            t.wait_for_selector("#buy")
            t.screenshot(path="../Solik-web-demo.png", full_page=True)
            t.click("#buy")
            t.wait_for_selector("text=Тест завершён")
            assert t.locator("#balance").inner_text() == "2.84 TON"
            t.click("#exit")
            t.fill("#access", key)
            t.click("#enter")
            t.wait_for_selector("text=Тест завершён")
            assert t.evaluate("document.body.scrollWidth") <= 390
            b.close()
    finally:
        proc.terminate()
