import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import engine


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.settings = {"max_concurrent": 0}
        self.dm = engine.DownloadManager(str(self.root / "state.json"), lambda: self.settings)
        self.tasks = [self.dm.add(f"https://example.com/{i}", str(self.root)) for i in range(4)]

    def start_without_network(self):
        started = []
        with patch.object(threading.Thread, "start", lambda th: started.append(th._args[0])):
            self.dm.resume_all()
        return started

    def test_resume_all_preserves_fifo_and_queues_everything(self):
        self.dm.pause_all()
        self.settings["max_concurrent"] = 2
        self.assertEqual(self.start_without_network(), self.tasks[:2])
        self.assertEqual([t.status for t in self.tasks[2:]], [engine.QUEUED] * 2)

    def test_reorder_persists_and_controls_resume(self):
        self.dm.move(self.tasks[3], 0)
        self.dm.save_state()
        self.dm = engine.DownloadManager(self.dm.state_path, lambda: self.settings)
        self.assertEqual([t.id for t in self.dm.tasks],
                         [self.tasks[i].id for i in (3, 0, 1, 2)])
        self.settings["max_concurrent"] = 1
        self.assertEqual(self.start_without_network()[0].id, self.tasks[3].id)

    def test_legacy_newest_first_state_migrates_to_fifo(self):
        Path(self.dm.state_path).write_text(json.dumps(
            {"tasks": [t.to_dict() for t in reversed(self.tasks)]}))
        restored = engine.DownloadManager(self.dm.state_path, lambda: self.settings)
        self.assertEqual([t.id for t in restored.tasks], [t.id for t in self.tasks])

    def test_completed_sort_by_finish_time_and_new_items_append_to_queue(self):
        for t, stamp in zip(self.tasks[:2], (200, 100)):
            t.filename = t.id
            Path(t.part_path()).write_bytes(b"done")
            with patch.object(engine.time, "time", return_value=stamp):
                self.dm._finalize(t)
        new = self.dm.add("https://example.com/new", str(self.root))
        self.assertEqual(self.dm.ordered_tasks(), [*self.tasks[2:], new, *self.tasks[:2]])
        self.dm.save_state()
        restored = engine.DownloadManager(self.dm.state_path, lambda: self.settings)
        self.assertEqual([t.completed_at for t in restored.ordered_tasks()[-2:]], [200, 100])

    def test_immediate_resume_waits_for_pausing_worker(self):
        t = self.tasks[0]
        t.status = engine.DOWNLOADING
        t._thread = threading.current_thread()
        self.dm.pause_all()
        self.dm.resume_all()
        self.assertTrue(t._pause.is_set())
        self.assertTrue(t._resume_requested)
        self.dm._worker(t)
        self.assertEqual(t.status, engine.QUEUED)
        self.assertFalse(t._pause.is_set())
        self.settings["max_concurrent"] = 1
        self.assertEqual(self.start_without_network(), [])
        t._thread = None
        self.assertEqual(self.start_without_network(), [t])

    def test_reordering_does_not_interrupt_active_download(self):
        self.tasks[0].status = engine.DOWNLOADING
        self.dm.move(self.tasks[3], 0)
        self.assertEqual(self.tasks[0].status, engine.DOWNLOADING)
        self.assertFalse(self.tasks[0]._pause.is_set())


if __name__ == "__main__":
    unittest.main()
