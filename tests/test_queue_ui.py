"""Local Tk integration check using isolated state and no network workers."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import app
import engine


class QueueUITests(unittest.TestCase):
    def test_layout_drag_and_completion(self):
        with tempfile.TemporaryDirectory() as directory:
            settings = {**app.DEFAULT_SETTINGS, "max_concurrent": 0}
            with patch.object(app, "STATE_PATH", str(Path(directory) / "state.json")), \
                    patch.object(app, "load_settings", return_value=settings):
                window = app.App()
            try:
                tasks = [window.dm.add(f"https://example.com/{i}", directory, filename=f"model-{i}.safetensors")
                         for i in range(3)]
                window.sync_rows()
                window.update()
                for pane in (window.list_frame, window.finished_frame):
                    pane._create_grid()  # also stays hidden after layout rebuilds
                    self.assertEqual(pane._scrollbar.winfo_manager(), "")
                row = window.rows[tasks[2].id]
                first = window.rows[tasks[0].id]
                center = lambda widget: widget.winfo_rooty() + widget.winfo_height() / 2
                self.assertLess(abs(center(first.bar) - center(first.btn_frame)), 2)
                self.assertLess(abs(center(first.bar) - center(first.handle)), 2)
                target_y = first.winfo_rooty()
                window.begin_drag(row, SimpleNamespace(y_root=row.winfo_rooty() + 30))
                event = SimpleNamespace(y_root=target_y)
                window.drag_motion(event)
                self.assertLess(window._ghost.attributes("-alpha"), 1)
                self.assertEqual(row.cget("border_width"), 0)
                self.assertEqual(len(window._drag_slots), 3)
                siblings = window.list_frame.winfo_children()  # bottom-to-top stacking order
                for other in window._drag_order:
                    if other is not row:
                        self.assertTrue(other.winfo_ismapped())
                        self.assertGreater(siblings.index(other),
                                           max(siblings.index(slot) for slot in window._drag_slots))
                self.assertEqual(window._drop_index, 0)
                window._animate_drag()
                window.end_drag(event)
                self.assertEqual(window.dm.ordered_tasks(), [tasks[2], tasks[0], tasks[1]])
                tasks[2].status = engine.COMPLETED
                tasks[2].completed_at = 100
                window._tick()
                window.update()
                self.assertEqual(window.divider.winfo_manager(), "grid")
                self.assertEqual(window.divider.grid_info()["row"], 2)
                self.assertEqual(row.grid_info()["row"], 3)
                self.assertEqual(row.handle.winfo_manager(), "")
                self.assertEqual(first.handle.winfo_manager(), "grid")
                with patch.object(window, "state", return_value="zoomed"):
                    window._update_panes()
                window.update()
                self.assertTrue(window._split)
                self.assertIs(window.rows[tasks[2].id].master, window.finished_frame)
                self.assertEqual(window.divider.winfo_manager(), "")
                self.assertEqual(window.pane_divider.winfo_manager(), "grid")
                with patch.object(window, "state", return_value="normal"):
                    window._update_panes()
                self.assertIs(window.rows[tasks[2].id].master, window.list_frame)
                row = window.rows[tasks[1].id]
                window.update()
                before = window.dm.ordered_tasks()
                window.begin_drag(row, SimpleNamespace(y_root=row.winfo_rooty() + 30))
                window._finish_drag(commit=False)
                self.assertEqual(window.dm.ordered_tasks(), before)
                for i in range(12):
                    window.dm.add(f"https://example.com/extra-{i}", directory,
                                  filename=f"extra-{i}.safetensors")
                window.sync_rows()
                window.update()
                canvas = window.list_frame._parent_canvas
                canvas.yview_moveto(0)
                initial = canvas.yview()[0]
                window.list_frame._mouse_wheel_all(SimpleNamespace(
                    widget=window.rows[tasks[0].id].name_lbl, delta=-120, num=5))
                self.assertGreater(canvas.yview()[0], initial)
                self.assertEqual(window.list_frame._scrollbar.winfo_manager(), "")
            finally:
                # Cancel Tk callbacks before disposing the isolated test window.
                for callback in window.tk.call("after", "info"):
                    window.after_cancel(callback)
                window.destroy()


if __name__ == "__main__":
    unittest.main()
