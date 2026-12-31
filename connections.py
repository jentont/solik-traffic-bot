"""Owner-only connection settings."""

import market_vault

import asyncio
import base64
import binascii
import os
import re
import aiohttp

PAGES = {"marketcfg", "connections", "sendcfg", "toncfg", "seedhelp"}
SLOTS = {"main": "SEND_TOKEN", "backup": "SEND_TOKEN_BACKUP"}


def valid_address(address):
    if not re.fullmatch(r"[a-zA-Z0-9_-]{48}", address):
        return False
    data = base64.urlsafe_b64decode(address)
    return (
        data[0] in (0x11, 0x51)
        and data[1] == 0
        and any(data[2:34])
        and binascii.crc_hqx(data[:34], 0) == int.from_bytes(data[34:], "big")
    )


def settings(db):
    return db.execute("SELECT slot,address FROM connections WHERE id=1").fetchone()


def set_address(db, uid, owner, address):
    if uid != owner or (address and not valid_address(address)):
        raise ValueError(
            "Нужен публичный адрес основной сети EQ… или UQ… из Tonkeeper."
        )
    with db:
        db.execute("UPDATE connections SET address=? WHERE id=1", (address,))


async def probe(token):
    try:
        async with aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=5)
        ) as client:
            async with client.get(
                "https://pay.crypt.bot/api/getMe",
                headers={"Crypto-Pay-API-Token": token},
                allow_redirects=False,
            ) as response:
                if response.status != 200:
                    return False
                payload = await response.json()
                return (
                    isinstance(payload, dict)
                    and payload.get("ok") is True
                    and isinstance(payload.get("result"), dict)
                )
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
        return False


def send_token(db,slot):
    row=db.execute("SELECT salt,value FROM send_keys WHERE slot=?",(slot,)).fetchone()
    if not row:
        return os.getenv(SLOTS[slot],"").strip()
    try:
        return market_vault.cipher(row[0],("solik/send/"+slot).encode()).decrypt(row[1]).decode("ascii")
    except (market_vault.InvalidToken,ValueError,TypeError):
        raise ValueError("Ключ не читается. Введи его заново.") from None


async def save_key(db,uid,owner,slot,value):
    if uid!=owner or slot not in SLOTS or not re.fullmatch(r"[!-~]{12,2048}",value):
        raise ValueError("Проверь доступ и формат.")
    salt=os.urandom(16)
    sealed=market_vault.cipher(salt,("solik/send/"+slot).encode()).encrypt(value.encode())
    if not await probe(value):
        raise ValueError("Проверка Crypto Pay не пройдена.")
    with db:
        db.execute("INSERT OR REPLACE INTO send_keys VALUES(?,?,?)",(slot,salt,sealed))


async def select_slot(db, uid, owner, slot):
    if uid != owner or slot not in (*SLOTS, "off"):
        raise ValueError("Нет доступа")
    if slot != "off":
        token = send_token(db,slot)
        if not token:
            raise ValueError("Сначала добавь ключ кнопкой ниже.")
        if not await probe(token):
            raise ValueError(
                "Не удалось проверить токен через Crypto Pay. Выбор сохранён без изменений."
            )
    with db:
        db.execute("UPDATE connections SET slot=? WHERE id=1", (slot,))


def screen(section, db, key):
    slot, address = settings(db)
    selected = {"main": "основной", "backup": "резервный", "off": "отключён"}[slot]
    saved={r[0] for r in db.execute("SELECT slot FROM send_keys")}
    if slot in SLOTS and slot not in saved and not os.getenv(SLOTS[slot], "").strip():
        selected += " (токен отсутствует)"
    short = address[:6] + "…" + address[-6:] if address else "адрес не задан"
    back = [key("К подключениям", "connections")]
    if section == "marketcfg":
        count = db.execute(
            "SELECT COUNT(*) FROM sol_leases WHERE available=1 AND expires>unixepoch()"
        ).fetchone()[0]
        return (
            f"<b>Marketapp</b> · {market_vault.status(db)}\n\nДоступные аренды · {count}\n"
            "Здесь хранится только зашифрованный API-токен аренды. Значение нельзя посмотреть в панели.\n\n"
            "Список лотов — /nftsync\nПрофиль возврата — /nftreturn",
            [
                [
                    key("Добавить или заменить ключ", "marketkey").model_copy(
                        update={"style": "danger"}
                    )
                ],
                [key("Обновить аренды", "marketsync")],
                [key("Открыть доступные за S","marketopen")],
                back,
            ],
        )
    if section == "connections":
        return (
            f"<b>Подключения</b>\n\n@send · {selected}\nTonkeeper · {short}\n\nПроверка настроек без списаний. Автовыдача настраивается на сервере.",
            [
                [
                    key("Ключ Marketapp", "marketcfg").model_copy(
                        update={"style": "danger"}
                    )
                ],
                [key("@send", "sendcfg"), key("Tonkeeper", "toncfg")],
                [key("Секретная фраза", "seedhelp")],
            ],
        )
    if section=="sendcfg":
        def status(k):
            return "зашифрован" if k in saved else "из окружения" if os.getenv(SLOTS[k]) else "нет ключа"
        return (
            f"<b>@send · Crypto Pay</b>\n\nВыбран · {selected}\nОсновной · {status('main')}\nРезервный · {status('backup')}\n\nДобавь ключ, затем выбери его. Проверка через getMe без списаний.",
            [
                [key("Ключ · основной","sendkey:main")],
                [key("Ключ · резервный","sendkey:backup")],
                [key("Основной", "connect:main"), key("Резервный", "connect:backup")],
                [key("Отключить @send", "connect:off")],
                back,
            ],
        )
    if section == "toncfg":
        return (
            f"<b>Tonkeeper · основной кошелёк</b>\n\n<code>{address or short}</code>\n\nДля привязки или замены отправь /tonaddress и публичный адрес EQ… или UQ… через пробел.\n\nОтвязать · <code>/tonaddress off</code>\n\nПроверяется формат адреса. Бот не получает права подписи.",
            [[key("Секретная фраза", "seedhelp")], back],
        )
    return (
        "<b>Секретная фраза</b>\n\nХрани слова восстановления вне чата и BotHost. Используй их только для восстановления кошелька в Tonkeeper. Для настройки здесь нужен лишь публичный адрес.\n\nЕсли фразу уже видел посторонний, создай новый кошелёк и перенеси средства.",
        [[key("Tonkeeper", "toncfg")], back],
    )
