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
        click("Аренда NFT")
        check_width()
        click("Юзернеймы")
        check_width()
        click("Далее ›")
        click("Срок аренды")
        click("7 дней")
        click("Поиск")
        t.locator("input").fill("@sol")
        click("Найти")
        assert t.get_by_text("@solstice", exact=True).count() == 1
        click("В меню")
        click("БЕСПЛАТНО НФТ")
        click("NFT")
        click("Выбрать здесь")
        check_width()
        click("Сообщить, когда освободится")
        click("Отключить уведомления")
        click("Юзернеймы · 3 свободно · 3 000 S")
        click("@frost_demo · 3 000 S")
        check_width()
        assert t.get_by_text("Арендовать · 3 000 S / 24 ч", exact=True).count() == 1
        click("К списку")
        click("Все коллекции")
        click("Lol Pop · 2/2")
        click("Lol Pop #759 · 3 000 S")
        check_width()
        click("В меню")
        click("БЕСПЛАТНО НФТ")
        click("NFT")
        click("Выбрать здесь")
        click("Купить навсегда")
        click("Поиск по названию")
        t.locator("input").fill("lol pop")
        click("Найти")
        click("Lol Pop #759 · 45 000 S")
        assert not t.get_by_text("Арендовать").count()
        print(w, "ok")
    b.close()
