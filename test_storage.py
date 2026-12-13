from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from network import Network
from storage import database_path, manager_id, setup_team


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
        with patch.dict("os.environ", TRAFFIC_OWNER="", TRAFFIC_MANAGER=""):
            self.assertEqual(manager_id(), 5555577034)
        with patch.dict("os.environ", TRAFFIC_OWNER="", TRAFFIC_MANAGER="123"):
            self.assertEqual(manager_id(), 123)

    @patch.dict("os.environ", TRAFFIC_OWNER="", TRAFFIC_MANAGER="8402526148")
    def test_owner_migration(self):
        import headquarters as hq

        db = Network(":memory:").db
        self.addCleanup(db.close)
        setup_team(db)
        self.assertEqual(manager_id(), 5555577034)
        self.assertTrue(hq.allowed(db, 5555577034, manager_id(), "connections"))
        self.assertFalse(hq.allowed(db, 8402526148, manager_id(), "connections"))
        self.assertTrue(hq.allowed(db, 8402526148, manager_id(), "week"))
        hq.apply(db, 5555577034, manager_id(), "remove", 8402526148)
        setup_team(db)
        self.assertFalse(hq.allowed(db, 8402526148, manager_id(), "week"))
