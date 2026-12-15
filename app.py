"""Model Download Manager — clean GUI for big, resumable downloads
(HuggingFace / Civitai / anything HTTP). Run with: pythonw app.py
"""

import json
import os
import subprocess
import sys
import tkinter as tk
from datetime import datetime, timedelta
from tkinter import filedialog, messagebox

import customtkinter as ctk

import engine
from engine import DownloadManager, human_bytes, human_eta
from single_instance import SingleInstance
from taskbar_progress import TaskbarProgress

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
    engine.SCHEDULED:    ("Scheduled",     "#b8a4ee"),
    engine.STARTING:     ("Starting…",     "#4da3ff"),
    engine.DOWNLOADING:  ("Downloading",   "#4da3ff"),
    engine.RECONNECTING: ("Reconnecting…", "#f0a030"),
    engine.PAUSED:       ("Paused",        "#9a9a9a"),
    engine.COMPLETED:    ("Completed",     "#3ddc84"),
    engine.ERROR:        ("Error",         "#ff6060"),
    engine.CANCELED:     ("Canceled",      "#9a9a9a"),
}


def format_start_time(timestamp):
    start = datetime.fromtimestamp(timestamp)
    today = datetime.now().date()
    day = ("today" if start.date() == today else
           "tomorrow" if start.date() == today + timedelta(days=1) else
           f"{start:%b} {start.day}")
    return f"{day} at {start.strftime('%I:%M %p').lstrip('0')}"


def parse_start_time(date_text, time_text, meridiem):
    start = datetime.strptime(
        f"{date_text.strip()} {time_text.strip()} {meridiem}", "%Y-%m-%d %I:%M %p")
    timestamp = start.timestamp()
    # A daylight-saving jump can make a local wall time nonexistent.
    if datetime.fromtimestamp(timestamp) != start:
        raise ValueError("That local time does not exist. Please choose another time.")
    if timestamp <= datetime.now().timestamp():
        raise ValueError("Choose a time in the future.")
    return timestamp


class ScheduleFields(ctk.CTkFrame):
    def __init__(self, master, initial=None):
        super().__init__(master, fg_color="transparent")
        start = datetime.fromtimestamp(initial) if initial else datetime.now().replace(
            minute=0, second=0, microsecond=0) + timedelta(hours=1)
        self.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(self, text="Start on", anchor="w",
                     font=ctk.CTkFont(size=12, weight="bold")).grid(
                         row=0, column=0, columnspan=3, sticky="w", pady=(0, 4))
        fields = ctk.CTkFrame(self, fg_color="transparent")
        fields.grid(row=1, column=0, sticky="w")
        self.date_entry = ctk.CTkEntry(fields, width=138, placeholder_text="YYYY-MM-DD")
        self.date_entry.insert(0, start.strftime("%Y-%m-%d"))
        self.date_entry.pack(side="left", padx=(0, 8))
        self.time_entry = ctk.CTkEntry(fields, width=76, placeholder_text="7:30")
        self.time_entry.insert(0, start.strftime("%I:%M").lstrip("0"))
        self.time_entry.pack(side="left", padx=(0, 8))
        self.meridiem = ctk.CTkOptionMenu(fields, values=["AM", "PM"], width=70)
        self.meridiem.set(start.strftime("%p"))
        self.meridiem.pack(side="left")

    def get_timestamp(self):
        try:
            return parse_start_time(self.date_entry.get(), self.time_entry.get(),
                                    self.meridiem.get())
        except ValueError as exc:
            raise ValueError(str(exc) if "Choose" in str(exc) or "does not exist" in str(exc)
                             else "Enter a valid date and time (YYYY-MM-DD, 7:30 PM).") from exc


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


class WheelScrollableFrame(ctk.CTkScrollableFrame):
    """Keep wheel scrolling without reserving space for a visible scrollbar."""

    def _create_grid(self):
        super()._create_grid()
        self._scrollbar.grid_remove()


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
        self.name_lbl.configure(width=1)
        self.name_lbl.grid_propagate(False)

        self.btn_frame = ctk.CTkFrame(self, fg_color="transparent")
        self.btn_frame.grid(row=1, column=1, padx=(0, 10), sticky="e")

        self.bar = ctk.CTkProgressBar(self, height=8, corner_radius=4)
        self.bar.grid(row=1, column=0, sticky="ew", padx=(14, 8))
        self.bar.set(0)

        self.info_lbl = ctk.CTkLabel(self, text="", anchor="w",
                                     font=ctk.CTkFont(size=11),
                                     text_color=("#555555", "#a5a5a5"))
        self.info_lbl.grid(row=2, column=0, sticky="ew", padx=(14, 8), pady=(2, 10))
        self.info_lbl.configure(width=1)
        self.info_lbl.grid_propagate(False)

        self._buttons = []
        self.handle = ctk.CTkLabel(self, text="⠿", width=24,
                                   font=ctk.CTkFont(size=23), cursor="hand2",
                                   text_color=("#777777", "#999999"))
        self.handle.bind("<ButtonPress-1>", lambda e: app.begin_drag(self, e))
        self.handle.bind("<B1-Motion>", app.drag_motion)
        self.handle.bind("<ButtonRelease-1>", app.end_drag)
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
        elif status == engine.SCHEDULED:
            self._mk_btn("Start now", lambda: app.dm.start_now(t), width=84)
            self._mk_btn("Change time", lambda: ScheduleDialog(app, t), width=96, danger=True)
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
        name = t.filename or t.display_filename or (
            "Filename unavailable — retrying…" if t.metadata_failed else "Looking up filename…")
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
        elif status == engine.SCHEDULED:
            info = f"Starts {format_start_time(t.scheduled_at)}  •  Keep the app open and PC awake"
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
            if status == engine.COMPLETED:
                self.handle.grid_remove()
            else:
                self.handle.grid(row=1, column=2, padx=(0, 10))


class AddDialog(ctk.CTkToplevel):
    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.title("Add download")
        self.geometry("640x314")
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

        self.schedule_var = tk.BooleanVar(value=False)
        ctk.CTkCheckBox(self, text="Start later", variable=self.schedule_var,
                        command=self._toggle_schedule, checkbox_width=18, checkbox_height=18,
                        font=ctk.CTkFont(size=12)).grid(row=4, column=0, padx=20,
                                                       pady=(16, 0), sticky="w")
        self.schedule_fields = ScheduleFields(self)
        self.schedule_fields.grid(row=5, column=0, padx=20, pady=(10, 0), sticky="ew")
        self.schedule_note = ctk.CTkLabel(
            self, text="The app needs to stay open and your PC awake to start on time.",
            font=ctk.CTkFont(size=11), text_color=("#666666", "#999999"), anchor="w")
        self.schedule_note.grid(row=6, column=0, padx=20, pady=(3, 0), sticky="ew")

        btns = ctk.CTkFrame(self, fg_color="transparent")
        btns.grid(row=7, column=0, pady=(20, 18))
        self.submit_btn = ctk.CTkButton(btns, text="Start download", width=150, command=self._ok)
        self.submit_btn.pack(side="left", padx=6)
        ctk.CTkButton(btns, text="Cancel", width=90, fg_color="transparent", border_width=1,
                      border_color=("#c0c0c0", "#555555"), text_color=("#333333", "#dddddd"),
                      hover_color=("#dddddd", "#3a3a3a"), command=self.destroy).pack(side="left", padx=6)

        self.url_entry.focus_set()
        self.bind("<Return>", lambda e: self._ok())
        self._toggle_schedule()

    def _toggle_schedule(self):
        if self.schedule_var.get():
            self.geometry("640x414")
            self.schedule_fields.grid()
            self.schedule_note.grid()
            self.submit_btn.configure(text="Schedule download")
        else:
            self.geometry("640x314")
            self.schedule_fields.grid_remove()
            self.schedule_note.grid_remove()
            self.submit_btn.configure(text="Start download")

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
        scheduled_at = None
        if self.schedule_var.get():
            try:
                scheduled_at = self.schedule_fields.get_timestamp()
            except ValueError as exc:
                messagebox.showwarning("Start later", str(exc), parent=self)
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
        self.app.dm.add(url, folder, scheduled_at=scheduled_at)
        self.app.sync_rows()
        self.destroy()


class ScheduleDialog(ctk.CTkToplevel):
    def __init__(self, app, task):
        super().__init__(app)
        self.app = app
        self.task = task
        self.title("Change start time")
        self.geometry("390x205")
        self.resizable(False, False)
        self.transient(app)
        self.grab_set()
        self.fields = ScheduleFields(self, task.scheduled_at)
        self.fields.pack(fill="x", padx=20, pady=(20, 0))
        ctk.CTkLabel(self, text="The app needs to stay open and your PC awake.",
                     font=ctk.CTkFont(size=11), text_color=("#666666", "#999999")).pack(
                         anchor="w", padx=20, pady=(8, 0))
        buttons = ctk.CTkFrame(self, fg_color="transparent")
        buttons.pack(pady=(20, 0))
        ctk.CTkButton(buttons, text="Save time", width=120, command=self._save).pack(
            side="left", padx=5)
        ctk.CTkButton(buttons, text="Cancel", width=90, fg_color="transparent",
                      border_width=1, border_color=("#c0c0c0", "#555555"),
                      text_color=("#333333", "#dddddd"), command=self.destroy).pack(
                          side="left", padx=5)
        self.bind("<Return>", lambda e: self._save())

    def _save(self):
        try:
            scheduled_at = self.fields.get_timestamp()
        except ValueError as exc:
            messagebox.showwarning("Change start time", str(exc), parent=self)
            return
        self.app.dm.reschedule(self.task, scheduled_at)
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
        if sys.platform == "win32":
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("MDM.DownloadManager")
        super().__init__()
        self._taskbar_progress = TaskbarProgress(self)
        icon = os.path.join(APP_DIR, "assets", "mdm.ico")
        if os.path.exists(icon):
            self.after(250, lambda: self.iconbitmap(icon))
        ctk.set_appearance_mode("dark")
        self.title("Model Download Manager")
        self.geometry("860x560")
        self.minsize(680, 400)

        self.settings = load_settings()
        self.dm = DownloadManager(STATE_PATH, lambda: self.settings)
        self.rows = {}  # task.id -> DownloadRow
        self._layout = None
        self._drag_row = None
        self._drag_after = None
        self._split = False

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
        self.content = ctk.CTkFrame(self, fg_color="transparent")
        self.content.grid(row=1, column=0, sticky="nsew", padx=10, pady=(0, 4))
        self.content.grid_rowconfigure(0, weight=1)
        self.content.grid_columnconfigure(0, weight=1, uniform="panes")
        self.list_frame = WheelScrollableFrame(self.content, fg_color="transparent")
        self.list_frame.grid(row=0, column=0, sticky="nsew")
        self.list_frame.grid_columnconfigure(0, weight=1)
        self.finished_frame = WheelScrollableFrame(self.content, fg_color="transparent")
        self.finished_frame.grid_columnconfigure(0, weight=1)
        self.pane_divider = ctk.CTkFrame(self.content, width=1, corner_radius=0,
                                         fg_color=("#cccccc", "#444444"))
        self.divider = ctk.CTkFrame(self.list_frame, height=1, corner_radius=0,
                                    fg_color=("#cccccc", "#444444"))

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
        self.bind("<B1-Motion>", self.drag_motion, add="+")
        self.bind("<ButtonRelease-1>", self.end_drag, add="+")
        self.bind("<Escape>", lambda e: self._finish_drag(commit=False), add="+")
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
        if self._drag_row is not None:
            self._finish_drag(commit=False, sync=False)
        tasks = self.dm.ordered_tasks()
        self._layout = tuple((t.id, t.status == engine.COMPLETED) for t in tasks)
        ids = {t.id for t in tasks}
        for tid in list(self.rows):
            if tid not in ids:
                self.rows.pop(tid).destroy()
        self.divider.grid_forget()
        pending_count = sum(t.status != engine.COMPLETED for t in tasks)
        separated = not self._split and 0 < pending_count < len(tasks)
        for i, t in enumerate(tasks):
            parent = self.finished_frame if self._split and t.status == engine.COMPLETED else self.list_frame
            row = self.rows.get(t.id)
            if row is not None and row.master is not parent:
                row.destroy()
                row = None
            if row is None:
                row = DownloadRow(parent, self, t)
                self.rows[t.id] = row
            if separated and i == pending_count:
                self.divider.grid(row=i, column=0, sticky="ew", padx=12, pady=12)
            position = i - pending_count if parent is self.finished_frame else i
            row.grid(row=position + int(separated and i >= pending_count),
                     column=0, sticky="ew", pady=4, padx=4)
        if tasks:
            self.empty_lbl.grid_forget()
        else:
            self.empty_lbl.grid(row=0, column=0, pady=60)

    def _update_panes(self):
        split = self.state() == "zoomed" or bool(self.attributes("-fullscreen"))
        if split == self._split:
            return
        self._finish_drag(commit=False, sync=False)
        self._split = split
        self.content.grid_columnconfigure(2, weight=int(split), uniform="panes" if split else "")
        if split:
            self.pane_divider.grid(row=0, column=1, sticky="ns", padx=8)
            self.finished_frame.grid(row=0, column=2, sticky="nsew")
        else:
            self.finished_frame.grid_remove()
            self.pane_divider.grid_remove()
        self.sync_rows()

    def begin_drag(self, row, event):
        if row.task.status == engine.COMPLETED or self._drag_row is not None:
            return
        self._drag_row = row
        self._drag_y = event.y_root
        self._drag_offset = event.y_root - row.winfo_rooty()
        self._drag_width, self._drag_height = row.winfo_width(), row.winfo_height()
        self._drag_x = row.winfo_rootx()
        self._drag_order = [self.rows[t.id] for t in self.dm.ordered_tasks()
                            if t.status != engine.COMPLETED]
        self._drop_index = self._drag_order.index(row)
        self._drag_slots = []
        self._drag_positions = {}
        background = self._apply_appearance_mode(self.cget("fg_color"))
        for item in self._drag_order:
            info = item.grid_info()
            x, y, w, h = item.winfo_x(), item.winfo_y(), item.winfo_width(), item.winfo_height()
            slot = tk.Frame(self.list_frame, height=h, width=w, bg=background)
            item.grid_remove()
            slot.grid(**info)
            self._drag_slots.append(slot)
            self._drag_positions[item] = float(y)
            if item is not row:
                tk.Place.configure(item, x=x, y=y, width=w, height=h)
        # Newly created placeholders stack above existing sibling rows. Raise
        # every animated row after ALL slots exist, including across slot boundaries.
        for item in self._drag_order:
            if item is not row:
                item.lift()
        self.update_idletasks()
        # A translucent, borderless copy floats above the hollow queue slot.
        self._ghost = tk.Toplevel(self)
        self._ghost.withdraw()
        self._ghost.overrideredirect(True)
        self._ghost.transient(self)
        self._ghost.attributes("-alpha", 0.78)
        self._ghost.geometry(f"{self._drag_width}x{self._drag_height}+{self._drag_x}+{event.y_root - self._drag_offset}")
        self._ghost_row = DownloadRow(self._ghost, self, row.task)
        self._ghost_row.pack(fill="both", expand=True)
        self._ghost.deiconify()
        self._ghost.lift()
        self.grab_set()
        self._drag_scroll_counter = 0
        self._animate_drag()

    def drag_motion(self, event):
        if self._drag_row is not None:
            self._drag_y = event.y_root
            self._position_drop()

    def _position_drop(self):
        canvas = self.list_frame._parent_canvas
        top = canvas.winfo_rooty()
        bottom = top + canvas.winfo_height()
        y = max(top, min(self._drag_y - self._drag_offset, bottom - self._drag_height))
        self._ghost.geometry(f"+{self._drag_x}+{y}")
        center = y + self._drag_height / 2 - self.list_frame.winfo_rooty()
        self._drop_index = min(range(len(self._drag_slots)), key=lambda i:
                               abs(center - (self._drag_slots[i].winfo_y()
                                             + self._drag_slots[i].winfo_height() / 2)))

    def _animate_drag(self):
        if self._drag_row is None:
            return
        canvas = self.list_frame._parent_canvas
        top = canvas.winfo_rooty()
        bottom = top + canvas.winfo_height()
        self._drag_scroll_counter += 1
        if self._drag_scroll_counter % 4 == 0:
            if self._drag_y < top + 28:
                canvas.yview_scroll(-1, "units")
            elif self._drag_y > bottom - 28:
                canvas.yview_scroll(1, "units")
        self._position_drop()
        order = [r for r in self._drag_order if r is not self._drag_row]
        order.insert(self._drop_index, self._drag_row)
        for item, slot in zip(order, self._drag_slots):
            if item is self._drag_row:
                continue
            current = self._drag_positions[item]
            target = slot.winfo_y()
            current = target if abs(target - current) < 1 else current + (target - current) * 0.28
            self._drag_positions[item] = current
            tk.Place.configure(item, y=round(current))
        self._drag_after = self.after(16, self._animate_drag)

    def end_drag(self, event):
        if self._drag_row is None:
            return
        self._drag_y = event.y_root
        self._position_drop()
        self._finish_drag(commit=True)

    def _finish_drag(self, commit=False, sync=True):
        if self._drag_row is None:
            return
        if self._drag_after is not None:
            self.after_cancel(self._drag_after)
            self._drag_after = None
        if commit:
            self.dm.move(self._drag_row.task, self._drop_index)
        self.grab_release()
        self._ghost.destroy()
        for item in self._drag_order:
            item.place_forget()
        for slot in self._drag_slots:
            slot.destroy()
        self._drag_row = None
        if sync:
            self.sync_rows()
        if commit:
            self.dm.save_state()

    def _tick(self):
        self._update_panes()
        self.dm.pump()
        self.dm.resolve_filenames()
        with self.dm.lock:
            tasks = list(self.dm.tasks)
        layout = tuple((t.id, t.status == engine.COMPLETED) for t in self.dm.ordered_tasks())
        if layout != self._layout:
            self.sync_rows()
        for t in tasks:
            row = self.rows.get(t.id)
            if row:
                row.refresh()
        if self._drag_row:
            self._ghost_row.refresh()
        active = [t for t in tasks if t.status in engine.ACTIVE_STATUSES]
        if active:
            total_speed = sum(t.speed for t in active)
            self.status_lbl.configure(
                text=f"{len(active)} active  •  {human_bytes(total_speed)}/s total")
            sizes = [(t.downloaded, t.total) for t in active]
            if all(total is not None and total > 0 for _, total in sizes):
                self._taskbar_progress.update(
                    sum(min(downloaded, total) for downloaded, total in sizes),
                    sum(total for _, total in sizes),
                )
            else:
                self._taskbar_progress.update(0, None)
        else:
            done = sum(1 for t in tasks if t.status == engine.COMPLETED)
            self.status_lbl.configure(text=f"{len(tasks)} downloads  •  {done} completed" if tasks else "")
            self._taskbar_progress.update(0, 0)
        self.dm.save_state()
        self.after(300, self._tick)

    def _on_close(self):
        self._finish_drag(commit=False, sync=False)
        self.dm.shutdown()
        self.destroy()

    def destroy(self):
        self._taskbar_progress.close()
        super().destroy()


if __name__ == "__main__":
    instance = SingleInstance(APP_DIR)
    try:
        if instance.is_primary:
            app = App()
            instance.watch(app)
            app.mainloop()
    finally:
        instance.close()
