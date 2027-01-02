"""Fragment display instructions and verification of existing rentals."""

import leased
from icons import premium_button, rich


def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS fragment_checks(
        job INTEGER PRIMARY KEY, due INTEGER, deadline INTEGER)""")
    db.execute("""CREATE TABLE IF NOT EXISTS sol_fragment(
    uid INTEGER PRIMARY KEY, prompt INTEGER, item INTEGER, deadline INTEGER, job INTEGER)""")


UNLINKED = (
    "Привязка Fragment к NFT\n\n"
    "Сервис аренды не подтвердил подключение твоего аккаунта. "
    "Подарок не выдан, S не списаны. Открытие Fragment само по себе не подключает аккаунт к боту."
)


def actions():
    return [
        [premium_button(text="Как отобразить подарок?", callback_data="club:guide")],
        [premium_button(text="Открыть Fragment", url="https://fragment.com/")],
    ]


def guide():
    return (
        f"{rich('nft', '💎')} <b>Отображение подарка</b>\n\n"
        "1. Открой Fragment и войди в свой аккаунт.\n"
        "2. В разделе My Assets → Gifts найди подарок и сверь его номер.\n"
        "3. Если доступна кнопка Display on Telegram, выбери свой профиль.\n\n"
        "Если подарка нет, проверь статус в «Мои NFT» или обратись в /help. "
        "Ссылки авторизации остаются у тебя."
    )


async def verify(db, bot, uid, job):
    import club

    row = db.execute(
        """SELECT p.slug FROM sol_jobs j JOIN sol_pool p ON p.id=j.item
    WHERE j.uid=? AND j.id=? AND j.state='pending'""",
        (uid, job),
    ).fetchone()
    if not row:
        raise ValueError("Нет ожидающей аренды.")
    if row[0].startswith("@"):
        chat = await bot.get_chat(uid)
        names = [chat.username or "", *(chat.active_usernames or [])]
        if row[0][1:].lower() not in {n.lower() for n in names}:
            raise ValueError("Имя пока не видно на твоём профиле.")
    else:
        offset = ""
        for _ in range(10):
            page = await bot.get_user_gifts(user_id=uid, offset=offset, limit=100)
            if any(
                (getattr(g.gift, "name", "") or "").lower() == row[0].lower()
                for g in page.gifts
            ):
                break
            if not page.next_offset or offset == page.next_offset:
                raise ValueError(
                    "Подарок пока не виден. Проверь Display on Telegram или напиши в поддержку."
                )
            offset = page.next_offset
        else:
            raise ValueError("Нужна проверка подарка через поддержку.")
    if db.execute("SELECT 1 FROM sol_jobs j JOIN sol_leases l ON l.item=j.item WHERE j.id=?", (job,)).fetchone():
        await leased.sync(db)
    club.finish(db, job, "issued")
    until = db.execute("SELECT until FROM sol_jobs WHERE id=?", (job,)).fetchone()[0]
    return f"{club.title(row[0])} · аренда подтверждена до {club.stamp(until)} МСК."


async def check_pending(db, bot, owner):
    import club
    from aiogram.exceptions import TelegramAPIError

    with db:
        db.execute(
            "DELETE FROM fragment_checks WHERE job IN (SELECT id FROM sol_jobs WHERE state!='pending')"
        )
        row = db.execute("""SELECT job,uid,deadline<=unixepoch() FROM fragment_checks
            JOIN sol_jobs ON id=job WHERE due<=unixepoch() AND state='pending' ORDER BY due LIMIT 1""").fetchone()
        if not row:
            return
        job, uid, last = row
        db.execute("UPDATE fragment_checks SET due=unixepoch()+20 WHERE job=?", (job,))
    try:
        result = await verify(db, bot, uid, job)
    except (ValueError, TelegramAPIError, TimeoutError):
        if (
            last
            and owner
            and db.execute(
                "SELECT 1 FROM sol_jobs WHERE id=? AND state='pending'", (job,)
            ).fetchone()
        ):
            await club.notify(
                bot,
                owner,
                f"№{job} · Fragment. За 5 минут показ не подтверждён. Проверь вручную через /nftadmin. До проверки лот занят.",
            )
            with db:
                db.execute(
                    "UPDATE fragment_checks SET due=unixepoch()+120, deadline=unixepoch()+3600 WHERE job=?",
                    (job,),
                )
        return
    await club.notify(bot, uid, result)
