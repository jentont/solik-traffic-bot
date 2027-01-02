import os
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory


OWNER_ID = 5555577034
MANAGER_ID = 8402526148


def manager_id():
    """Owner for dispatcher handlers. Migrate the original manager-only config."""
    owner = os.getenv("TRAFFIC_OWNER", "").strip()
    legacy = os.getenv("TRAFFIC_MANAGER", "").strip()
    if owner:
        return int(owner)
    if legacy and int(legacy) != MANAGER_ID:
        return int(legacy)
    return OWNER_ID


def setup_team(db):
    if manager_id() != OWNER_ID:
        return
    with db:
        db.execute("CREATE TABLE IF NOT EXISTS team_setup(version INTEGER PRIMARY KEY)")
        if db.execute("INSERT OR IGNORE INTO team_setup VALUES(1)").rowcount:
            db.execute("INSERT OR IGNORE INTO staff(uid) VALUES(?)", (MANAGER_ID,))
        db.execute("DELETE FROM staff WHERE uid=?", (OWNER_ID,))


def database_path(demo=False, root=Path(__file__).resolve().parent):
    root = Path(root).resolve()
    hosted = os.name == "posix" and root.is_relative_to("/app")
    default = Path("/app/data") if hosted else root / "data"
    folder = Path(os.getenv("DATA_DIR", "").strip() or default)
    if not folder.is_absolute():
        folder = root / folder
    folder = folder.resolve()
    if (
        hosted
        and not demo
        and (not folder.is_relative_to("/app/data") or not Path("/app/data").is_dir())
    ):
        raise RuntimeError("Проверь постоянное хранилище BotHost и DATA_DIR=/app/data")
    folder.mkdir(parents=True, exist_ok=True)
    name = "demo.sqlite" if demo else "network.sqlite"
    target = folder / name
    legacy = next(
        (
            p
            for p in (default / name, root / "data" / name, root / name)
            if p != target and p.is_file()
        ),
        root / name,
    )
    if target.exists() and not target.stat().st_size:
        raise RuntimeError("Пустой файл базы. Проверьте подключение хранилища.")
    if not target.exists() and (folder / (name + ".initialized")).exists():
        raise RuntimeError("Прежняя база отсутствует. Проверьте том перед запуском.")
    if (
        hosted
        and not demo
        and not target.exists()
        and not legacy.is_file()
        and os.getenv("SOLIK_ALLOW_NEW_DB") != "1"
    ):
        raise RuntimeError(
            "База Солика не найдена. Проверьте том /app/data. Для первого запуска SOLIK_ALLOW_NEW_DB=1."
        )

    if not target.exists() and legacy.is_file():
        # Use SQLite backup so committed WAL changes are copied too.
        with TemporaryDirectory(dir=folder) as tmp:
            snapshot = Path(tmp) / name
            with (
                closing(sqlite3.connect(legacy.as_uri() + "?mode=ro", uri=True)) as src,
                closing(sqlite3.connect(snapshot)) as dst,
            ):
                src.backup(dst)
                if (
                    dst.execute("PRAGMA quick_check").fetchone() != ("ok",)
                    or not dst.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='chats'"
                    ).fetchone()
                ):
                    raise RuntimeError("Проверьте старую базу Солика перед переносом")
            if not target.exists():
                snapshot.rename(target)
    return target
