"""Run a disposable, offline UI preview without touching the real queue."""
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app
import engine

with tempfile.TemporaryDirectory() as directory:
    with patch.object(app, "STATE_PATH", str(Path(directory) / "state.json")), \
            patch.object(app, "load_settings", return_value={**app.DEFAULT_SETTINGS, "max_concurrent": 0}):
        window = app.App()
    window.title("MDM — Offline layout preview")
    for i, name in enumerate(["kreaAnime_v20_int8.safetensors", "krea2Sickanime_v10_fp8.safetensors",
                              "BSS_Equinox_Semi_krea2_Int8.safetensors", "kromaKrea2_opd.safetensors",
                              "DasiawanMinimaxH3.safetensors", "Landscape_LoRA.safetensors"]):
        task = window.dm.add(f"https://example.com/{i}", directory, filename=name)
        task.total = 12 * 1024**3
        task.downloaded = task.total // 3
        if i >= 4:
            task.status = engine.COMPLETED
            task.completed_at = i
            task.downloaded = task.total
    window.sync_rows()
    window.after(300000, window._on_close)
    window.mainloop()
