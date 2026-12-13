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
    # BotHost mounts persistent storage here. Windows uses the project data folder.
    folder = (
        Path("/app/data")
        if os.name == "posix"
        and Path("/app/data").is_dir()
        and root.is_relative_to("/app")
        else root / "data"
    )
    folder.mkdir(parents=True, exist_ok=True)
    name = "demo.sqlite" if demo else "network.sqlite"
    target = folder / name
    legacy = root / name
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
