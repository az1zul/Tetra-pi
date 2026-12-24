import os
import tempfile
import time
import unittest
from pathlib import Path

from tetra_pi.log_retention import list_archived_logs, purge_archived_logs


class LogRetentionTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.old = time.time() - 8 * 86400
        for name in (
            "receiver.log.1",
            "receiver.log.2.gz",
            "telive.log.2026-12-01",
            "audio.log.1",
            "dashboard.log.1",
            "important.txt",
        ):
            path = self.root / name
            path.write_text("old log")
            os.utime(path, (self.old, self.old))
        (self.root / "receiver.log").write_text("active")
        (self.root / "telive.log").write_text("active")
        recent = self.root / "receiver.log.3"
        recent.write_text("recent")
        os.utime(recent, (time.time(), time.time()))
        outside = self.root.parent / "external-secret.log"
        outside.write_text("outside")
        link = self.root / "audio.log.2"
        link.symlink_to(outside)
        self.outside = outside

    def tearDown(self):
        self.temp_dir.cleanup()
        try:
            self.outside.unlink()
        except FileNotFoundError:
            pass

    def test_selector_only_returns_old_allowlisted_archives(self):
        result = list_archived_logs(3, data_dir=self.root)
        names = {item.name for item in result}
        self.assertEqual(
            names,
            {
                "receiver.log.1",
                "receiver.log.2.gz",
                "telive.log.2026-12-01",
                "audio.log.1",
                "dashboard.log.1",
            },
        )

    def test_purge_never_removes_active_or_recent_logs(self):
        result = purge_archived_logs(3, data_dir=self.root)
        self.assertEqual(result["deleted_count"], 5)
        self.assertTrue((self.root / "receiver.log").exists())
        self.assertTrue((self.root / "telive.log").exists())
        self.assertTrue((self.root / "receiver.log.3").exists())
        self.assertTrue((self.root / "important.txt").exists())
        self.assertTrue(self.outside.exists())
        self.assertTrue((self.root / "audio.log.2").is_symlink())

    def test_invalid_days_are_rejected(self):
        with self.assertRaises(ValueError):
            list_archived_logs(5, data_dir=self.root)


if __name__ == "__main__":
    unittest.main()
