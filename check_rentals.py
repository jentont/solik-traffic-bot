from pathlib import Path
from playwright.sync_api import sync_playwright

with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge")
    for w, theme in [(390, "dark"), (320, "light")]:
        t = b.new_page(viewport={"width": w, "height": 920}, color_scheme=theme)
        t.on("pageerror", lambda e: print(str(e)[:200]))
        t.goto(Path("preview.html").resolve().as_uri())
        t.set_default_timeout(2200)

        def check_width():
            t.wait_for_function(
                "Array.from(document.images).every(i=>i.naturalWidth>0)"
            )
            assert t.evaluate("document.body.scrollWidth") == w

        def click(label):
            t.get_by_text(label, exact=True).first.click()

        check_width()
        click("Профиль")
        click("Мои призы")
        check_width()
        assert "+2 000 S" in t.locator("#copy").inner_text()
        click("Арендовать за S")
        check_width()
        click("В меню")
        assert not t.get_by_text("Создать своего бота", exact=True).count()
        for label in ("Аренда NFT","Купить звёзды","Premium","Раздачи"):
            assert not t.get_by_text(label,exact=True).count()
        click("БЕСПЛАТНО НФТ")
        assert not t.get_by_text("NFT USERNAME",exact=True).count()
        click("Lol Pop · 2/2")
        click("Lol Pop #759 · 3 000 S")
        check_width()
        click("В меню")
        click("БЕСПЛАТНО НФТ")
        click("Поиск по названию")
        t.locator("input").fill("lol pop")
        click("Найти")
        click("Lol Pop #759 · 3 000 S")
        assert t.get_by_text("Арендовать").count()
        print(w, "ok")
    b.close()
