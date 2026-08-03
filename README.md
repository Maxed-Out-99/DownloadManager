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

Double-click **`Model Download Manager.bat`**, or run `pythonw app.py`.

`settings.json` and `state.json` are created on first run and are yours alone —
they're gitignored, since `settings.json` holds your API tokens.
See `settings.example.json` for the shape.

## Use it

1. Copy a download link (e.g. the "download" link on a HuggingFace file page, or a
   Civitai download button link).
2. Click **+ Add download** — the link is auto-pasted from your clipboard.
3. Pick the folder (your ComfyUI `models\checkpoints`, `models\loras`, etc. —
   folders you've used before appear in the dropdown).

- **Pause / Resume** any time — resumes from where it stopped, even after closing
  the app or rebooting.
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

## Known issues

- **Resume All may not resume everything** *(possibly fixed — needs
  confirmation).* With more than `max_concurrent` downloads paused, only that
  many restarted; the rest stayed paused instead of returning to the queue. If
  you hit this, please open an issue with your `max_concurrent` setting and how
  many downloads were paused.

Planned: per-download scheduling (start at a set time), a details panel showing
the original URL, and a Clear All button next to Pause/Resume All.

## License

MIT — see [LICENSE](LICENSE).
