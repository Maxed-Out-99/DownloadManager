import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import requests
import engine


class MetadataTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.dm = engine.DownloadManager(str(self.root / "state.json"),
                                         lambda: {"max_concurrent": 0, "civitai_key": "test-key"})
        self.task = self.dm.add("https://civitai.red/api/download/models/123", str(self.root))

    def lookup(self, headers, url="https://cdn.example.com/model.safetensors", error=None):
        response = MagicMock(headers=headers, url=url)
        response.raise_for_status.side_effect = error
        with patch.object(engine.requests, "Session") as factory:
            session = factory.return_value.__enter__.return_value
            session.get.return_value.__enter__.return_value = response
            self.dm._resolve_filename(self.task)
            self.assertTrue(session.get.call_args.kwargs["stream"])
            self.assertIn("token=test-key", session.get.call_args.args[0])
            response.iter_content.assert_not_called()
        return response

    def test_paused_lookup_saves_name_without_changing_paths_or_downloading(self):
        self.dm.pause_all()
        original = self.task.part_path()
        self.lookup({"Content-Disposition": "attachment; filename*=UTF-8''My%20Model.safetensors"})
        self.assertEqual(self.task.display_filename, "My Model.safetensors")
        self.assertEqual(self.task.status, engine.PAUSED)
        self.assertEqual(self.task.part_path(), original)
        self.assertEqual(self.task.downloaded, 0)
        self.assertFalse(Path(original).exists())
        self.dm.save_state()
        restored = engine.DownloadManager(self.dm.state_path, lambda: {})
        self.assertEqual(restored.tasks[0].display_filename, "My Model.safetensors")

    def test_redirect_filename_fallback(self):
        self.lookup({})
        self.assertEqual(self.task.display_filename, "model.safetensors")

    def test_failures_preserve_queue_and_back_off(self):
        self.lookup({}, error=requests.HTTPError("Forbidden"))
        self.assertIsNone(self.task.display_filename)
        self.assertTrue(self.task.metadata_failed)
        self.assertEqual(self.task.status, engine.QUEUED)
        with patch.object(engine.threading.Thread, "start") as start:
            self.dm.resolve_filenames()
            start.assert_not_called()

    def test_html_response_is_not_a_filename(self):
        self.lookup({"Content-Type": "text/html"}, "https://example.com/login.html")
        self.assertIsNone(self.task.display_filename)

    def test_lookup_concurrency_is_bounded_and_deduplicated(self):
        for i in range(10):
            self.dm.add(f"https://example.com/{i}", str(self.root))
        with patch.object(engine.threading.Thread, "start") as start:
            self.dm.resolve_filenames()
            self.dm.resolve_filenames()
            self.assertEqual(start.call_count, 2)


if __name__ == "__main__":
    unittest.main()
