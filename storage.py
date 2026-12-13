import os
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory


def manager_id():
    return int(os.getenv("TRAFFIC_MANAGER", "").strip() or "8402526148")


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
