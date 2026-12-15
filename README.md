# Model Download Manager

A resumable download manager for big model files (HuggingFace, Civitai, anything HTTP).
Built for ComfyUI model hoarding: downloads never die mid-way — if the connection
drops or the CDN link expires, it reconnects automatically and continues from the
exact byte it stopped at.

Windows only — the launcher uses `pythonw`, and the GUI is untested elsewhere.

## Install

Requires Python 3.9+ (developed on 3.11).

```
git clone https://github.com/<you>/model-download-manager.git
cd model-download-manager
pip install -r requirements.txt
```

## Start it

Double-click **`Launch MDM.bat`**, or run `pythonw app.py`.
Run `powershell -ExecutionPolicy Bypass -File "Create shortcut.ps1"` to create
or update a desktop shortcut with the app's download-arrow icon.

Launching it again brings the existing window forward (and restores it if
minimized). Only one instance runs per app folder, so downloads and saved state
are managed by a single process.

`settings.json` and `state.json` are created on first run and are yours alone —
they're gitignored, since `settings.json` holds your API tokens.
See `settings.example.json` for the shape.

## Use it

1. Copy a download link (e.g. the "download" link on a HuggingFace file page, or a
   Civitai download button link).
2. Click **+ Add download** — the link is auto-pasted from your clipboard.
3. Pick the folder (your ComfyUI `models\checkpoints`, `models\loras`, etc. —
   folders you've used before appear in the dropdown).
4. Click **Start download**, or check **Start later** and choose a local date and
   time. A scheduled download shows its start time and offers **Start now** and
   **Change time** on its row.

Scheduled downloads are saved across restarts. The app starts an overdue download
when you reopen it. To start at the chosen time, keep the app open and your PC
awake; a scheduled download waits in the normal queue if all slots are busy.

- **Pause / Resume** any time — resumes from where it stopped, even after closing
  the app or rebooting.
- Unfinished downloads run top to bottom. New downloads join the end of that
  queue. Drag the dotted grip on the right to change priority; the order is saved
  across restarts and **Pause all / Resume all**. Running downloads keep going;
  the new order controls which eligible download starts when a slot opens.
- Completed downloads appear below a plain divider, most recently finished first.
  Older history without completion timestamps uses its original added time.
- **Reconnecting** (orange) means the connection hiccuped and it's retrying by
  itself. You don't need to do anything.
- Files download as `name.part` and are renamed only when 100% complete, so you
  never end up with a silently-truncated model file.

## Settings (⚙)

- **HuggingFace token** — only needed for gated repos (huggingface.co/settings/tokens).
- **Civitai API key** — needed for most Civitai downloads (civitai.com/user/account → API Keys).
- **Simultaneous downloads** — how many run at once (rest wait in queue).
- **Folder shortcuts** — pin your ComfyUI model folders for one-click selection.

## Files

- `app.py` — the GUI (customtkinter)
- `engine.py` — the download engine (requests, HTTP Range resume, auto-retry)
- `settings.json` / `state.json` — your settings and download list (created on first run)

Planned: a details panel showing the original URL, and a Clear All button next
to Pause/Resume All.

## License

MIT — see [LICENSE](LICENSE).
