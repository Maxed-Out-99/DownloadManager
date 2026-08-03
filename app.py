"""Model Download Manager — clean GUI for big, resumable downloads
(HuggingFace / Civitai / anything HTTP). Run with: pythonw app.py
"""

import json
import os
import subprocess
import sys
import tkinter as tk
from tkinter import filedialog, messagebox

import customtkinter as ctk

import engine
from engine import DownloadManager, human_bytes, human_eta

APP_DIR = os.path.dirname(os.path.abspath(__file__))
STATE_PATH = os.path.join(APP_DIR, "state.json")
SETTINGS_PATH = os.path.join(APP_DIR, "settings.json")

DEFAULT_SETTINGS = {
    "hf_token": "",
    "civitai_key": "",
    "default_dir": os.path.join(os.path.expanduser("~"), "Downloads"),
    "presets": [],
    "max_concurrent": 2,
}

STATUS_STYLE = {
    engine.QUEUED:       ("Queued",        "#9a9a9a"),
    engine.STARTING:     ("Starting…",     "#4da3ff"),
    engine.DOWNLOADING:  ("Downloading",   "#4da3ff"),
    engine.RECONNECTING: ("Reconnecting…", "#f0a030"),
    engine.PAUSED:       ("Paused",        "#9a9a9a"),
    engine.COMPLETED:    ("Completed",     "#3ddc84"),
    engine.ERROR:        ("Error",         "#ff6060"),
    engine.CANCELED:     ("Canceled",      "#9a9a9a"),
}


def load_settings():
    try:
        with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
            s = json.load(f)
    except (OSError, ValueError):
        s = {}
    merged = dict(DEFAULT_SETTINGS)
    merged.update(s)
    return merged


def save_settings(s):
    try:
        with open(SETTINGS_PATH, "w", encoding="utf-8") as f:
            json.dump(s, f, indent=1)
    except OSError:
        pass


def open_in_explorer(task):
    final = task.final_path()
    if final and os.path.exists(final):
        subprocess.Popen(["explorer", "/select,", final])
    else:
        subprocess.Popen(["explorer", task.dest_dir])


class DownloadRow(ctk.CTkFrame):
    def __init__(self, master, app, task):
        super().__init__(master, corner_radius=10, fg_color=("#eaeaea", "#242424"))
        self.app = app
        self.task = task
        self._last = None

        self.grid_columnconfigure(0, weight=1)

        self.name_lbl = ctk.CTkLabel(self, text="", anchor="w",
                                     font=ctk.CTkFont(size=13, weight="bold"))
        self.name_lbl.grid(row=0, column=0, sticky="ew", padx=(14, 8), pady=(10, 0))

        self.btn_frame = ctk.CTkFrame(self, fg_color="transparent")
        self.btn_frame.grid(row=0, column=1, rowspan=2, padx=(0, 10), pady=6, sticky="e")

        self.bar = ctk.CTkProgressBar(self, height=8, corner_radius=4)
        self.bar.grid(row=1, column=0, sticky="ew", padx=(14, 8), pady=(6, 0))
        self.bar.set(0)

        self.info_lbl = ctk.CTkLabel(self, text="", anchor="w",
                                     font=ctk.CTkFont(size=11),
                                     text_color=("#555555", "#a5a5a5"))
        self.info_lbl.grid(row=2, column=0, sticky="ew", padx=(14, 8), pady=(2, 10))

        self._buttons = []
        self.refresh(force=True)

    def _mk_btn(self, text, cmd, width=72, danger=False):
        kw = {}
        if danger:
            kw = dict(fg_color="transparent", border_width=1,
                      border_color=("#c0c0c0", "#555555"),
                      text_color=("#333333", "#dddddd"),
                      hover_color=("#dddddd", "#3a3a3a"))
        b = ctk.CTkButton(self.btn_frame, text=text, command=cmd, width=width,
                          height=28, corner_radius=6, **kw)
        b.pack(side="left", padx=3)
        self._buttons.append(b)
        return b

    def _rebuild_buttons(self, status):
        for b in self._buttons:
            b.destroy()
        self._buttons = []
        t, app = self.task, self.app
        if status in engine.ACTIVE_STATUSES:
            self._mk_btn("Pause", lambda: app.dm.pause(t))
            self._mk_btn("Cancel", lambda: app.confirm_cancel(t), danger=True)
        elif status in (engine.PAUSED, engine.QUEUED):
            self._mk_btn("Resume", lambda: app.dm.resume(t))
            self._mk_btn("Cancel", lambda: app.confirm_cancel(t), danger=True)
        elif status == engine.COMPLETED:
            self._mk_btn("Open folder", lambda: open_in_explorer(t), width=92)
            self._mk_btn("Remove", lambda: app.dm.remove(t), danger=True)
        else:  # error / canceled
            self._mk_btn("Retry", lambda: app.dm.resume(t))
            self._mk_btn("Remove", lambda: app.remove_task(t), danger=True)

    def refresh(self, force=False):
        t = self.task
        status = t.status
        name = t.filename or t.url
        pct = (t.downloaded / t.total) if t.total else 0.0

        label, color = STATUS_STYLE.get(status, (status, "#9a9a9a"))
        if status == engine.DOWNLOADING:
            info = (f"{label}  •  {human_bytes(t.downloaded)} / {human_bytes(t.total)}"
                    f"  •  {human_bytes(t.speed)}/s  •  ETA {human_eta(t.eta)}")
        elif status == engine.RECONNECTING:
            info = (f"{label}  •  {human_bytes(t.downloaded)} / {human_bytes(t.total)}"
                    f"  •  connection lost, resuming automatically")
        elif status == engine.COMPLETED:
            info = f"{label}  •  {human_bytes(t.downloaded)}  •  {t.dest_dir}"
            pct = 1.0
        elif status == engine.ERROR:
            info = f"{label}  •  {t.error_msg}"
        elif status in (engine.PAUSED, engine.QUEUED):
            if t.total:
                info = f"{label}  •  {human_bytes(t.downloaded)} / {human_bytes(t.total)} ({pct * 100:.0f}%)"
            else:
                info = f"{label}  •  {human_bytes(t.downloaded)}"
        else:
            info = label

        snapshot = (status, name, round(pct, 4), info)
        if not force and snapshot == self._last:
            return
        changed_status = force or self._last is None or self._last[0] != status
        self._last = snapshot

        self.name_lbl.configure(text=name)
        self.bar.set(pct)
        self.info_lbl.configure(text=info, text_color=color)
        if status == engine.RECONNECTING:
            self.bar.configure(progress_color="#f0a030")
        elif status == engine.COMPLETED:
            self.bar.configure(progress_color="#3ddc84")
        elif status == engine.ERROR:
            self.bar.configure(progress_color="#ff6060")
        else:
            self.bar.configure(progress_color=("#3a7ebf", "#1f6aa5"))
        if changed_status:
            self._rebuild_buttons(status)


class AddDialog(ctk.CTkToplevel):
    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.title("Add download")
        self.geometry("640x300")
        self.resizable(False, False)
        self.transient(app)
        self.grab_set()
        self.grid_columnconfigure(0, weight=1)

        pad = dict(padx=20, sticky="ew")

        ctk.CTkLabel(self, text="Download link",
                     font=ctk.CTkFont(size=12, weight="bold")).grid(row=0, column=0, pady=(18, 4), **pad)
        self.url_entry = ctk.CTkEntry(self, placeholder_text="https://huggingface.co/…  or  https://civitai.com/api/download/…")
        self.url_entry.grid(row=1, column=0, **pad)

        # prefill from clipboard if it looks like a link
        try:
            clip = self.clipboard_get().strip()
            if clip.lower().startswith(("http://", "https://")) and "\n" not in clip:
                self.url_entry.insert(0, clip)
        except tk.TclError:
            pass

        ctk.CTkLabel(self, text="Save to folder",
                     font=ctk.CTkFont(size=12, weight="bold")).grid(row=2, column=0, pady=(16, 4), **pad)
        row = ctk.CTkFrame(self, fg_color="transparent")
        row.grid(row=3, column=0, **pad)
        row.grid_columnconfigure(0, weight=1)
        self.folder_var = tk.StringVar(value=app.settings["default_dir"])
        folders = self._folder_choices()
        self.folder_menu = ctk.CTkComboBox(row, values=folders, variable=self.folder_var)
        self.folder_menu.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        ctk.CTkButton(row, text="Browse…", width=90, command=self._browse).grid(row=0, column=1)

        btns = ctk.CTkFrame(self, fg_color="transparent")
        btns.grid(row=4, column=0, pady=(26, 18))
        ctk.CTkButton(btns, text="Start download", width=150, command=self._ok).pack(side="left", padx=6)
        ctk.CTkButton(btns, text="Cancel", width=90, fg_color="transparent", border_width=1,
                      border_color=("#c0c0c0", "#555555"), text_color=("#333333", "#dddddd"),
                      hover_color=("#dddddd", "#3a3a3a"), command=self.destroy).pack(side="left", padx=6)

        self.url_entry.focus_set()
        self.bind("<Return>", lambda e: self._ok())

    def _folder_choices(self):
        s = self.app.settings
        seen, out = set(), []
        for p in [s["default_dir"]] + s.get("presets", []):
            if p and p not in seen:
                seen.add(p)
                out.append(p)
        return out

    def _browse(self):
        d = filedialog.askdirectory(parent=self, initialdir=self.folder_var.get() or None)
        if d:
            self.folder_var.set(os.path.normpath(d))

    def _ok(self):
        url = self.url_entry.get().strip()
        folder = self.folder_var.get().strip()
        if not url.lower().startswith(("http://", "https://")):
            messagebox.showwarning("Add download", "Please paste a valid http(s) link.", parent=self)
            return
        if not folder:
            messagebox.showwarning("Add download", "Please choose a folder.", parent=self)
            return
        try:
            os.makedirs(folder, exist_ok=True)
        except OSError as e:
            messagebox.showerror("Add download", f"Can't use that folder:\n{e}", parent=self)
            return
        # remember folder for next time
        s = self.app.settings
        s["default_dir"] = folder
        if folder not in s["presets"]:
            s["presets"].append(folder)
        save_settings(s)
        self.app.dm.add(url, folder)
        self.app.sync_rows()
        self.destroy()


class SettingsDialog(ctk.CTkToplevel):
    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.title("Settings")
        self.geometry("640x480")
        self.resizable(False, False)
        self.transient(app)
        self.grab_set()
        self.grid_columnconfigure(0, weight=1)
        s = app.settings
        pad = dict(padx=20, sticky="ew")

        ctk.CTkLabel(self, text="HuggingFace token   (needed only for gated models — get one at huggingface.co/settings/tokens)",
                     font=ctk.CTkFont(size=12, weight="bold"), anchor="w").grid(row=0, column=0, pady=(18, 4), **pad)
        self.hf_entry = ctk.CTkEntry(self, show="•")
        self.hf_entry.insert(0, s.get("hf_token", ""))
        self.hf_entry.grid(row=1, column=0, **pad)

        ctk.CTkLabel(self, text="Civitai API key   (needed for many downloads — get one at civitai.com/user/account)",
                     font=ctk.CTkFont(size=12, weight="bold"), anchor="w").grid(row=2, column=0, pady=(16, 4), **pad)
        self.cv_entry = ctk.CTkEntry(self, show="•")
        self.cv_entry.insert(0, s.get("civitai_key", ""))
        self.cv_entry.grid(row=3, column=0, **pad)

        ctk.CTkLabel(self, text="Simultaneous downloads",
                     font=ctk.CTkFont(size=12, weight="bold"), anchor="w").grid(row=4, column=0, pady=(16, 4), **pad)
        self.conc_var = tk.StringVar(value=str(s.get("max_concurrent", 2)))
        ctk.CTkSegmentedButton(self, values=["1", "2", "3", "4"],
                               variable=self.conc_var).grid(row=5, column=0, padx=20, sticky="w")

        ctk.CTkLabel(self, text="Folder shortcuts   (shown in the folder dropdown — add your ComfyUI model folders)",
                     font=ctk.CTkFont(size=12, weight="bold"), anchor="w").grid(row=6, column=0, pady=(16, 4), **pad)
        self.preset_box = tk.Listbox(self, height=6, borderwidth=0, highlightthickness=0,
                                     bg="#1d1d1d", fg="#dddddd", selectbackground="#1f6aa5",
                                     font=("Segoe UI", 9))
        self.preset_box.grid(row=7, column=0, **pad)
        for p in s.get("presets", []):
            self.preset_box.insert("end", p)
        prow = ctk.CTkFrame(self, fg_color="transparent")
        prow.grid(row=8, column=0, pady=(6, 0), padx=20, sticky="w")
        ctk.CTkButton(prow, text="Add folder…", width=110, command=self._add_preset).pack(side="left", padx=(0, 6))
        ctk.CTkButton(prow, text="Remove selected", width=130, fg_color="transparent", border_width=1,
                      border_color=("#c0c0c0", "#555555"), text_color=("#333333", "#dddddd"),
                      hover_color=("#dddddd", "#3a3a3a"), command=self._remove_preset).pack(side="left")

        ctk.CTkButton(self, text="Save", width=140, command=self._save).grid(row=9, column=0, pady=(22, 18))

    def _add_preset(self):
        d = filedialog.askdirectory(parent=self)
        if d:
            self.preset_box.insert("end", os.path.normpath(d))

    def _remove_preset(self):
        for i in reversed(self.preset_box.curselection()):
            self.preset_box.delete(i)

    def _save(self):
        s = self.app.settings
        s["hf_token"] = self.hf_entry.get().strip()
        s["civitai_key"] = self.cv_entry.get().strip()
        s["max_concurrent"] = int(self.conc_var.get())
        s["presets"] = list(self.preset_box.get(0, "end"))
        save_settings(s)
        self.app.dm.pump()
        self.destroy()


class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        ctk.set_appearance_mode("dark")
        self.title("Model Download Manager")
        self.geometry("860x560")
        self.minsize(680, 400)

        self.settings = load_settings()
        self.dm = DownloadManager(STATE_PATH, lambda: self.settings)
        self.rows = {}  # task.id -> DownloadRow

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        # ---- header ----
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=16, pady=(14, 8))
        header.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(header, text="Model Download Manager",
                     font=ctk.CTkFont(size=17, weight="bold")).grid(row=0, column=0, sticky="w")
        ctk.CTkButton(header, text="+  Add download", width=140, height=34,
                      font=ctk.CTkFont(size=13, weight="bold"),
                      command=lambda: AddDialog(self)).grid(row=0, column=2, padx=(8, 0))
        ctk.CTkButton(header, text="⚙  Settings", width=100, height=34,
                      fg_color="transparent", border_width=1,
                      border_color=("#c0c0c0", "#555555"), text_color=("#333333", "#dddddd"),
                      hover_color=("#dddddd", "#3a3a3a"),
                      command=lambda: SettingsDialog(self)).grid(row=0, column=3, padx=(8, 0))

        # ---- download list ----
        self.list_frame = ctk.CTkScrollableFrame(self, fg_color="transparent")
        self.list_frame.grid(row=1, column=0, sticky="nsew", padx=10, pady=(0, 4))
        self.list_frame.grid_columnconfigure(0, weight=1)

        self.empty_lbl = ctk.CTkLabel(
            self.list_frame,
            text="\nNo downloads yet.\n\nClick  “+ Add download”  and paste a HuggingFace or Civitai link.\nDownloads survive pauses, connection drops, and app restarts.\n",
            font=ctk.CTkFont(size=13), text_color=("#777777", "#888888"))

        # ---- footer ----
        footer = ctk.CTkFrame(self, fg_color="transparent")
        footer.grid(row=2, column=0, sticky="ew", padx=16, pady=(0, 10))
        footer.grid_columnconfigure(0, weight=1)
        self.status_lbl = ctk.CTkLabel(footer, text="", anchor="w",
                                       font=ctk.CTkFont(size=11),
                                       text_color=("#666666", "#8a8a8a"))
        self.status_lbl.grid(row=0, column=0, sticky="w")
        ctk.CTkButton(footer, text="Pause all", width=84, height=26, fg_color="transparent",
                      border_width=1, border_color=("#c0c0c0", "#555555"),
                      text_color=("#333333", "#dddddd"), hover_color=("#dddddd", "#3a3a3a"),
                      command=self.dm.pause_all).grid(row=0, column=1, padx=4)
        ctk.CTkButton(footer, text="Resume all", width=90, height=26, fg_color="transparent",
                      border_width=1, border_color=("#c0c0c0", "#555555"),
                      text_color=("#333333", "#dddddd"), hover_color=("#dddddd", "#3a3a3a"),
                      command=self.dm.resume_all).grid(row=0, column=2)

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.sync_rows()
        self._tick()

    # ---------- helpers used by rows/dialogs ----------
    def confirm_cancel(self, task):
        if task.downloaded > 100 * 1024 * 1024:  # >100 MB: worth a confirmation
            if not messagebox.askyesno(
                    "Cancel download",
                    f"Cancel “{task.filename or task.url}”?\n\n"
                    f"{human_bytes(task.downloaded)} of downloaded data will be deleted.",
                    parent=self):
                return
        self.dm.cancel(task)

    def remove_task(self, task):
        self.dm.remove(task)
        self.sync_rows()

    def sync_rows(self):
        with self.dm.lock:
            tasks = list(self.dm.tasks)
        ids = {t.id for t in tasks}
        for tid in list(self.rows):
            if tid not in ids:
                self.rows.pop(tid).destroy()
        for i, t in enumerate(tasks):
            row = self.rows.get(t.id)
            if row is None:
                row = DownloadRow(self.list_frame, self, t)
                self.rows[t.id] = row
            row.grid(row=i, column=0, sticky="ew", pady=4, padx=4)
        if tasks:
            self.empty_lbl.grid_forget()
        else:
            self.empty_lbl.grid(row=0, column=0, pady=60)

    def _tick(self):
        with self.dm.lock:
            tasks = list(self.dm.tasks)
        if {t.id for t in tasks} != set(self.rows):
            self.sync_rows()
        for t in tasks:
            row = self.rows.get(t.id)
            if row:
                row.refresh()
        active = [t for t in tasks if t.status in engine.ACTIVE_STATUSES]
        if active:
            total_speed = sum(t.speed for t in active)
            self.status_lbl.configure(
                text=f"{len(active)} active  •  {human_bytes(total_speed)}/s total")
        else:
            done = sum(1 for t in tasks if t.status == engine.COMPLETED)
            self.status_lbl.configure(text=f"{len(tasks)} downloads  •  {done} completed" if tasks else "")
        self.dm.save_state()
        self.after(300, self._tick)

    def _on_close(self):
        self.dm.shutdown()
        self.destroy()


if __name__ == "__main__":
    App().mainloop()
