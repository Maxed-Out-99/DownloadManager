import tempfile
import time
import unittest
from pathlib import Path

from engine import DownloadManager, QUEUED, SCHEDULED, STARTING


class SchedulingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.state = str(self.root / "state.json")
        self.manager = DownloadManager(self.state, lambda: {"max_concurrent": 0})

    def test_future_schedule_survives_restart_and_releases_when_due(self):
        task = self.manager.add("https://example.com/model", str(self.root),
                                scheduled_at=time.time() + 3600)
        self.assertEqual(task.status, SCHEDULED)
        self.manager.save_state()

        restored = DownloadManager(self.state, lambda: {"max_concurrent": 0})
        task = restored.tasks[0]
        self.assertEqual(task.status, SCHEDULED)
        task.scheduled_at = time.time() - 1
        restored.pump()
        self.assertEqual(task.status, QUEUED)
        self.assertIsNone(task.scheduled_at)

    def test_start_now_and_pause_all(self):
        task = self.manager.add("https://example.com/model", str(self.root),
                                scheduled_at=time.time() + 3600)
        self.manager.pause_all()
        self.manager.resume_all()
        self.assertEqual(task.status, SCHEDULED)
        self.manager.start_now(task)
        self.assertEqual(task.status, QUEUED)
        self.assertIsNone(task.scheduled_at)

    def test_due_schedule_starts_when_slot_is_available(self):
        manager = DownloadManager(self.state, lambda: {"max_concurrent": 1})
        manager._worker = lambda task: None
        task = manager.add("https://example.com/model", str(self.root),
                           scheduled_at=time.time() + 3600)
        self.assertEqual(task.status, SCHEDULED)
        task.scheduled_at = time.time() - 1
        manager.pump()
        self.assertEqual(task.status, STARTING)


if __name__ == "__main__":
    unittest.main()
