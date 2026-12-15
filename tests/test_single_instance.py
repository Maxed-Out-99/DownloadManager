import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock

from single_instance import SingleInstance


@unittest.skipUnless(os.name == "nt", "Windows single-instance support")
class SingleInstanceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.owner = SingleInstance(self.temp.name)
        self.addCleanup(self.owner.close)

    def launch_second(self):
        return subprocess.run(
            [sys.executable, "-c",
             "import sys; from single_instance import SingleInstance; "
             "instance = SingleInstance(sys.argv[1]); "
             "print(instance.is_primary); instance.close()", self.temp.name],
            cwd=Path(__file__).resolve().parents[1],
            capture_output=True, text=True, check=True, timeout=10)

    def test_second_process_signals_owner_before_ui_is_ready(self):
        self.assertTrue(self.owner.is_primary)
        self.assertEqual(self.launch_second().stdout.strip(), "False")
        self.assertTrue(self.owner.activation_requested())
        self.assertFalse(self.owner.activation_requested())
        self.assertEqual(self.launch_second().stdout.strip(), "False")
        self.assertTrue(self.owner.activation_requested())

    def test_close_releases_lock_and_other_folders_are_independent(self):
        other = SingleInstance(os.path.join(self.temp.name, "other"))
        self.addCleanup(other.close)
        self.assertTrue(other.is_primary)
        self.owner.close()
        self.owner.close()
        replacement = SingleInstance(self.temp.name)
        self.addCleanup(replacement.close)
        self.assertTrue(replacement.is_primary)

    def test_crashed_process_does_not_leave_a_stale_lock(self):
        folder = os.path.join(self.temp.name, "crash")
        child = subprocess.Popen(
            [sys.executable, "-u", "-c",
             "import sys, time; from single_instance import SingleInstance; "
             "instance = SingleInstance(sys.argv[1]); "
             "print(instance.is_primary, flush=True); time.sleep(30)", folder],
            cwd=Path(__file__).resolve().parents[1], stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(child.stdout.readline().strip(), "True")
            child.kill()
            child.wait(timeout=10)
            replacement = SingleInstance(folder)
            self.addCleanup(replacement.close)
            self.assertTrue(replacement.is_primary)
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=10)
            child.stdout.close()

    def test_activation_restores_window_on_tk_thread(self):
        self.launch_second()
        window = Mock()
        window.state.return_value = "iconic"
        window.winfo_id.return_value = 123
        self.owner._user = Mock()
        self.owner._user.GetAncestor.return_value = 456
        self.owner.watch(window)
        window.deiconify.assert_called_once_with()
        window.lift.assert_called_once_with()
        self.owner._user.ShowWindow.assert_called_once_with(456, 9)
        self.owner._user.SetForegroundWindow.assert_called_once_with(456)
        window.after.assert_called_once_with(100, self.owner.watch, window)

    def test_activation_preserves_maximized_window(self):
        self.launch_second()
        window = Mock()
        window.state.return_value = "zoomed"
        self.owner._user = Mock()
        self.owner._user.IsIconic.return_value = False
        self.owner.watch(window)
        window.deiconify.assert_not_called()
        self.owner._user.ShowWindow.assert_not_called()
        window.lift.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
