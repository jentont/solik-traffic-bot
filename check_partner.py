from pathlib import Path
from playwright.sync_api import sync_playwright

with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge")
    t = b.new_page(viewport={"width": 400, "height": 840}, color_scheme="dark")
    t.goto(Path("partner.html").resolve().as_uri())
    t.screenshot(path="cabinet.png")
    for name in [
        "Ваше расписание",
        "В кабинет",
        "Статистика переходов",
        "В меню",
        "Личный кабинет",
        "Владелец",
        "Панель владельца",
        "Партнёры",
        "Добавить партнёра",
        "В штаб",
        "Ротация",
        "Утвердить расписание",
    ]:
        t.get_by_text(name, exact=True).first.click(timeout=1700)
    b.close()
