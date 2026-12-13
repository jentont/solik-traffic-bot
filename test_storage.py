from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from network import Network
from storage import database_path, manager_id


class Storage(TestCase):
    def test_redeploy(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            old = Network(root / "network.sqlite")
            old.db.execute("PRAGMA journal_mode=WAL")
            old.connect(-1, "old")
            path = database_path(root=root)
            old.db.close()
            self.assertEqual(path, root / "data" / "network.sqlite")
            self.assertNotEqual(database_path(True, root), path)
            current = Network(path)
            current.connect(-2, "new")
            current.db.close()
            reopened = Network(database_path(root=root))
            try:
                self.assertEqual(
                    reopened.db.execute("SELECT count(*) FROM chats").fetchone()[0], 2
                )
            finally:
                reopened.db.close()

    def test_manager(self):
        with patch.dict("os.environ", TRAFFIC_MANAGER=""):
            self.assertEqual(manager_id(), 8402526148)
        with patch.dict("os.environ", TRAFFIC_MANAGER="123"):
            self.assertEqual(manager_id(), 123)
