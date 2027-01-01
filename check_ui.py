from playwright.sync_api import sync_playwright
from pathlib import Path

with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge")
    for theme, width in [("dark", 390), ("light", 320)]:
        t = b.new_page(viewport={"width": width, "height": 830}, color_scheme=theme)
        t.goto(Path("preview.html").resolve().as_uri())
        for name in [
            "Помощь",
            "Инфо",
            "В меню",
            "Профиль",
            "Напоминать о раздачах",
            "Отключить напоминания",
            "В меню",
            "Купить звёзды",
            "Другому",
            "Далее",
            "100",
            "Сменить получателя",
            "Себе",
            "50",
            "Отмена",
            "Купить звёзды",
            "Другому",
            "Далее",
            "250",
            "Пополнить тестовый баланс",
            "Рубли",
            "Вернуться к заказу",
            "Тестовая покупка",
            "Тестовый баланс",
            "Владелец",
            "Панель владельца",
            "Игры и чаты",
            "Заявки",
        ]:
            t.wait_for_function(
                "Array.from(document.images).every(i=>i.naturalWidth>0)", timeout=2000
            )
            assert t.evaluate("document.body.scrollWidth") == width
            if name == "Напоминать о раздачах":
                t.screenshot(path="buttons.png" if theme == "dark" else "light.png")
            if name == "В меню" and "Правила" in t.locator("#copy").inner_text():
                assert "/paysupport" in t.locator("#copy").inner_text()
            if name == "Далее":
                t.locator("input").fill("@test_friend")
            if name == "Сменить получателя":
                assert "@test_friend" in t.locator("#copy").inner_text()
            if name == "Тестовый баланс":
                assert "Остаток · 250" in t.locator("#copy").inner_text()
                assert "@test_friend" in t.locator("#copy").inner_text()
            if name == "Отмена":
                assert "@solik_demo" in t.locator("#copy").inner_text()
            t.get_by_text(name, exact=True).first.click(timeout=1800)
    b.close()
