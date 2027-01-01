from playwright.sync_api import sync_playwright
from pathlib import Path

with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge")
    t = b.new_page(viewport={"width": 400, "height": 865}, color_scheme="dark")
    t.goto(Path("preview.html").resolve().as_uri() + "#owner")
    for name in [
        "Статистика",
        "В штаб",
        "Рассылка",
        "В штаб",
        "Подключения",
        "@send",
        "К подключениям",
        "Tonkeeper",
        "Секретная фраза",
        "В штаб",
        "Заявки",
        "Закрыть №1",
        "Подтвердить",
        "В штаб",
        "Призовой фонд",
        "В штаб",
        "Календарь",
        "Добавить событие",
        "Ввести данные",
        "В штаб",
        "Аудитория за неделю",
        "В меню",
        "Спонсоры",
    ]:
        t.wait_for_function(
            "Array.from(document.images).every(i=>i.naturalWidth>0)", timeout=1800
        )
        if name == "Заявки":
            t.screenshot(path="owner.png", full_page=True)
        t.get_by_text(name, exact=True).first.click(timeout=1900)
    b.close()
