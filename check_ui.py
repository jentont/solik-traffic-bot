from playwright.sync_api import sync_playwright
from pathlib import Path

with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge")
    for theme, width in [("dark", 390), ("light", 320)]:
        t = b.new_page(viewport={"width": width, "height": 830}, color_scheme=theme)
        t.goto(Path("preview.html").resolve().as_uri())
        for name in [
            "Напоминать о раздачах",
            "Отключить напоминания",
            "Купить звёзды",
            "50 звёзд",
            "Отмена",
            "Владелец",
            "Панель владельца",
            "Заявки",
        ]:
            t.wait_for_function(
                "Array.from(document.images).every(i=>i.naturalWidth>0)", timeout=2000
            )
            assert t.evaluate("document.body.scrollWidth") == width
            if name == "Напоминать о раздачах":
                t.screenshot(path="buttons.png" if theme == "dark" else "light.png")
            t.get_by_text(name, exact=True).first.click(timeout=1800)
    b.close()
