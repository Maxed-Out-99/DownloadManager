"""Download engine: resumable, self-healing HTTP downloads.

Every download streams to a .part file. Interruptions (dropped connections,
server hiccups, expiring CDN links) are handled by re-requesting the ORIGINAL
url with a Range header, which gets a fresh signed CDN link from
HuggingFace/Civitai and continues exactly where it left off. Downloads only
fail permanently on genuine auth/not-found errors.
"""

import json
import os
import re
import threading
import time
import uuid
from collections import deque
from urllib.parse import urlparse, unquote, urlencode, parse_qsl, urlunparse

import requests

CHUNK_SIZE = 256 * 1024
SPEED_WINDOW = 5.0          # seconds of samples for speed calc
MAX_BACKOFF = 60            # cap between reconnect attempts
CONNECT_TIMEOUT = 15
READ_TIMEOUT = 60           # a stalled connection recovers after this

# statuses
QUEUED = "queued"
STARTING = "starting"
DOWNLOADING = "downloading"
RECONNECTING = "reconnecting"
PAUSED = "paused"
COMPLETED = "completed"
ERROR = "error"
CANCELED = "canceled"

ACTIVE_STATUSES = (STARTING, DOWNLOADING, RECONNECTING)


def sanitize_filename(name):
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    return name or "download"


def filename_from_cd(cd):
    """Parse a Content-Disposition header for the real filename."""
    if not cd:
        return None
    m = re.search(r"filename\*\s*=\s*(?:UTF-8|utf-8)''([^;]+)", cd)
    if m:
        return sanitize_filename(unquote(m.group(1).strip().strip('"')))
    m = re.search(r'filename\s*=\s*"([^"]+)"', cd)
    if m:
        return sanitize_filename(m.group(1))
    m = re.search(r"filename\s*=\s*([^;]+)", cd)
    if m:
        return sanitize_filename(m.group(1).strip())
    return None


def filename_from_url(url):
    path = urlparse(url).path
    name = unquote(os.path.basename(path))
    return sanitize_filename(name) if name else None


def add_query_param(url, key, value):
    parts = urlparse(url)
    q = dict(parse_qsl(parts.query))
    q[key] = value
    return urlunparse(parts._replace(query=urlencode(q)))


# Civitai serves the same API from several domains (.com, plus the .red / .green
# variants). Match them all, or the API key never gets attached.
CIVITAI_HOST_RE = re.compile(r"(^|\.)civitai\.(com|red|green)$", re.I)
HF_HOST_RE = re.compile(r"(^|\.)(huggingface\.co|hf\.co)$", re.I)


def is_civitai(host):
    return bool(CIVITAI_HOST_RE.search(host.split(":")[0]))


def is_huggingface(host):
    return bool(HF_HOST_RE.search(host.split(":")[0]))


def human_bytes(n):
    if n is None:
        return "?"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024


def human_eta(seconds):
    if seconds is None or seconds < 0 or seconds > 30 * 86400:
        return "--"
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m {seconds % 60}s"
    return f"{seconds // 3600}h {(seconds % 3600) // 60}m"


class FatalDownloadError(Exception):
    pass


class Task:
    def __init__(self, url, dest_dir, filename=None, task_id=None):
        self.id = task_id or uuid.uuid4().hex[:12]
        self.url = url
        self.dest_dir = dest_dir
        self.filename = filename            # None until known from server
        self.total = None                   # bytes, None if unknown
        self.downloaded = 0
        self.status = QUEUED
        self.error_msg = ""
        self.etag = None
        self.added_at = time.time()
        self.retry_count = 0

        # runtime only
        self.speed = 0.0
        self.eta = None
        self._samples = deque()
        self._pause = threading.Event()
        self._cancel = threading.Event()
        self._thread = None

    # ---------- persistence ----------
    def to_dict(self):
        return {
            "id": self.id, "url": self.url, "dest_dir": self.dest_dir,
            "filename": self.filename, "total": self.total,
            "status": self.status, "error_msg": self.error_msg,
            "etag": self.etag, "added_at": self.added_at,
        }

    @classmethod
    def from_dict(cls, d):
        t = cls(d["url"], d["dest_dir"], d.get("filename"), d.get("id"))
        t.total = d.get("total")
        t.status = d.get("status", PAUSED)
        t.error_msg = d.get("error_msg", "")
        t.etag = d.get("etag")
        t.added_at = d.get("added_at", time.time())
        # anything that was mid-flight when the app closed becomes paused
        if t.status in ACTIVE_STATUSES or t.status == QUEUED:
            t.status = PAUSED
        t.refresh_downloaded_from_disk()
        return t

    # ---------- paths ----------
    def part_path(self):
        if not self.filename:
            return os.path.join(self.dest_dir, f".dm_{self.id}.part")
        return os.path.join(self.dest_dir, self.filename + ".part")

    def final_path(self):
        return os.path.join(self.dest_dir, self.filename) if self.filename else None

    def refresh_downloaded_from_disk(self):
        if self.status == COMPLETED:
            p = self.final_path()
            if p and os.path.exists(p):
                self.downloaded = os.path.getsize(p)
            return
        p = self.part_path()
        self.downloaded = os.path.getsize(p) if os.path.exists(p) else 0

    # ---------- speed ----------
    def _tick_speed(self):
        now = time.time()
        self._samples.append((now, self.downloaded))
        while self._samples and now - self._samples[0][0] > SPEED_WINDOW:
            self._samples.popleft()
        if len(self._samples) >= 2:
            dt = self._samples[-1][0] - self._samples[0][0]
            db = self._samples[-1][1] - self._samples[0][1]
            self.speed = db / dt if dt > 0 else 0.0
            if self.total and self.speed > 1:
                self.eta = (self.total - self.downloaded) / self.speed
            else:
                self.eta = None

    def reset_speed(self):
        self._samples.clear()
        self.speed = 0.0
        self.eta = None


class DownloadManager:
    def __init__(self, state_path, get_settings):
        """get_settings: callable returning the current settings dict."""
        self.state_path = state_path
        self.get_settings = get_settings
        self.tasks = []
        self.lock = threading.RLock()
        self._dirty = False
        self.load_state()

    # ==================== public API ====================
    def add(self, url, dest_dir, filename=None):
        url = url.strip()
        os.makedirs(dest_dir, exist_ok=True)
        task = Task(url, dest_dir, filename)
        if not task.filename:
            task.filename = None  # resolved from server headers at start
        with self.lock:
            self.tasks.insert(0, task)
        self._dirty = True
        self.pump()
        return task

    def pause(self, task):
        if task.status in ACTIVE_STATUSES:
            task._pause.set()
        elif task.status == QUEUED:
            task.status = PAUSED
            self._dirty = True

    def resume(self, task):
        if task.status in (PAUSED, ERROR, CANCELED):
            task._pause.clear()
            task._cancel.clear()
            task.error_msg = ""
            task.status = QUEUED
            task.refresh_downloaded_from_disk()
            self._dirty = True
            self.pump()

    def cancel(self, task):
        """Stop and discard partial data."""
        if task.status in ACTIVE_STATUSES:
            task._cancel.set()
        else:
            self._delete_part(task)
            task.status = CANCELED
            task.downloaded = 0
            self._dirty = True

    def remove(self, task):
        """Remove from the list. Keeps a completed file, deletes partials."""
        if task.status in ACTIVE_STATUSES:
            task._cancel.set()
            # thread will clean up; drop it from the list now
        if task.status != COMPLETED:
            self._delete_part(task)
        with self.lock:
            if task in self.tasks:
                self.tasks.remove(task)
        self._dirty = True
        self.pump()

    def pause_all(self):
        with self.lock:
            for t in self.tasks:
                self.pause(t)

    def resume_all(self):
        with self.lock:
            for t in self.tasks:
                if t.status in (PAUSED, ERROR):
                    self.resume(t)

    def shutdown(self):
        with self.lock:
            for t in self.tasks:
                if t.status in ACTIVE_STATUSES:
                    t._pause.set()
        # give worker threads a moment to close files
        deadline = time.time() + 5
        for t in list(self.tasks):
            th = t._thread
            if th and th.is_alive():
                th.join(max(0.1, deadline - time.time()))
            if t.status in ACTIVE_STATUSES or t.status == QUEUED:
                t.status = PAUSED
        self.save_state(force=True)

    # ==================== scheduling ====================
    def pump(self):
        """Start queued tasks while there are free slots."""
        max_conc = int(self.get_settings().get("max_concurrent", 2))
        with self.lock:
            active = sum(1 for t in self.tasks if t.status in ACTIVE_STATUSES)
            for t in reversed(self.tasks):  # oldest added first
                if active >= max_conc:
                    break
                if t.status == QUEUED and (t._thread is None or not t._thread.is_alive()):
                    t.status = STARTING
                    t._thread = threading.Thread(target=self._worker, args=(t,), daemon=True)
                    t._thread.start()
                    active += 1
        self._dirty = True

    # ==================== worker ====================
    def _auth_for(self, url):
        """Return (possibly modified url, headers) with the right credentials."""
        s = self.get_settings()
        # identity: no gzip, so Content-Length and Range offsets are real bytes
        headers = {"User-Agent": "ModelDownloadManager/1.0",
                   "Accept-Encoding": "identity"}
        host = urlparse(url).netloc.lower()
        if is_huggingface(host) and s.get("hf_token"):
            headers["Authorization"] = f"Bearer {s['hf_token'].strip()}"
        if is_civitai(host) and s.get("civitai_key"):
            # query param survives the redirect to the CDN
            url = add_query_param(url, "token", s["civitai_key"].strip())
        return url, headers

    def _worker(self, task):
        session = requests.Session()
        backoff = 1
        try:
            while True:
                if task._cancel.is_set():
                    self._finish_cancel(task)
                    return
                if task._pause.is_set():
                    task.status = PAUSED
                    self._dirty = True
                    return
                try:
                    done = self._attempt(session, task)
                    if done:
                        return
                    backoff = 1  # made progress; reset
                except FatalDownloadError as e:
                    task.status = ERROR
                    task.error_msg = str(e)
                    self._dirty = True
                    self.pump()
                    return
                except (requests.RequestException, OSError) as e:
                    if task._cancel.is_set():
                        self._finish_cancel(task)
                        return
                    if task._pause.is_set():
                        task.status = PAUSED
                        self._dirty = True
                        return
                    task.retry_count += 1
                    task.status = RECONNECTING
                    task.error_msg = f"{type(e).__name__}: retrying"
                    task.reset_speed()
                    self._dirty = True
                    # interruptible backoff sleep
                    end = time.time() + backoff
                    while time.time() < end:
                        if task._cancel.is_set() or task._pause.is_set():
                            break
                        time.sleep(0.2)
                    backoff = min(MAX_BACKOFF, backoff * 2)
        finally:
            session.close()
            self.pump()

    def _attempt(self, session, task):
        """One connection attempt. Returns True when the download finished.
        Returning False (or raising a requests error) means: retry/resume."""
        url, headers = self._auth_for(task.url)
        task.refresh_downloaded_from_disk()
        existing = task.downloaded
        if existing > 0:
            headers["Range"] = f"bytes={existing}-"
            if task.etag and not task.etag.startswith("W/"):
                headers["If-Range"] = task.etag

        task.status = STARTING if existing == 0 else RECONNECTING
        with session.get(url, headers=headers, stream=True, allow_redirects=True,
                         timeout=(CONNECT_TIMEOUT, READ_TIMEOUT)) as r:
            if r.status_code == 416:
                # our part file may already be the whole file
                probe = session.get(url, headers={**headers, "Range": "bytes=0-0"},
                                    timeout=(CONNECT_TIMEOUT, READ_TIMEOUT), stream=True)
                cr = probe.headers.get("Content-Range", "")
                probe.close()
                m = re.search(r"/(\d+)\s*$", cr)
                if m and existing == int(m.group(1)):
                    task.total = existing
                    return self._finalize(task)
                # size mismatch: file changed on server, start over
                self._delete_part(task)
                task.downloaded = 0
                return False

            self._check_fatal(r, task)

            if r.status_code == 206:
                mode = "ab"
                m = re.search(r"/(\d+)\s*$", r.headers.get("Content-Range", ""))
                if m:
                    task.total = int(m.group(1))
            else:  # 200: full body (server ignored Range, or fresh start)
                mode = "wb"
                if existing > 0:
                    task.downloaded = 0
                cl = r.headers.get("Content-Length")
                task.total = int(cl) if cl and cl.isdigit() else None

            # lock in the real filename on first contact
            if not task.filename:
                name = filename_from_cd(r.headers.get("Content-Disposition")) \
                    or filename_from_url(task.url) or f"download_{task.id}"
                task.filename = self._dedupe_name(task.dest_dir, name)
            new_etag = r.headers.get("ETag")
            if new_etag:
                task.etag = new_etag

            task.status = DOWNLOADING
            task.reset_speed()
            self._dirty = True

            part = task.part_path()
            os.makedirs(task.dest_dir, exist_ok=True)
            with open(part, mode) as f:
                for chunk in r.iter_content(CHUNK_SIZE):
                    if task._cancel.is_set():
                        f.close()
                        self._finish_cancel(task)
                        return True
                    if task._pause.is_set():
                        f.flush()
                        task.status = PAUSED
                        task.reset_speed()
                        self._dirty = True
                        return True
                    if chunk:
                        f.write(chunk)
                        task.downloaded += len(chunk)
                        task._tick_speed()

        # stream ended without an exception — is it actually complete?
        if task.total is not None and task.downloaded < task.total:
            # premature end (this is the failure Chrome gives up on) — resume
            raise requests.ConnectionError("stream ended early")
        return self._finalize(task)

    def _check_fatal(self, r, task):
        if r.status_code < 400:
            # got an html page instead of a file -> login wall
            ct = r.headers.get("Content-Type", "")
            cl = r.headers.get("Content-Length")
            if "text/html" in ct and (not cl or int(cl) < 1024 * 1024):
                host = urlparse(task.url).netloc.lower()
                hint = ("Add your HuggingFace token in Settings." if is_huggingface(host)
                        else "Add your Civitai API key in Settings." if is_civitai(host)
                        else "The link may require a login.")
                raise FatalDownloadError(f"Server sent a webpage, not the file. {hint}")
            return
        if r.status_code in (500, 502, 503, 504, 429, 408):
            raise requests.HTTPError(f"HTTP {r.status_code}", response=r)  # transient
        host = urlparse(task.url).netloc.lower()
        if r.status_code in (401, 403):
            have_key = bool(self.get_settings().get("civitai_key", "").strip())
            if is_huggingface(host):
                raise FatalDownloadError(
                    f"HTTP {r.status_code}: access denied. This repo may be gated — "
                    "add your HuggingFace token in Settings and accept the license on the model page.")
            if is_civitai(host):
                raise FatalDownloadError(
                    f"HTTP {r.status_code}: access denied. Your Civitai API key was rejected — "
                    "check that it is still valid at civitai.com/user/account, and that your "
                    "account can access this model (some need early access or a purchase)."
                    if have_key else
                    f"HTTP {r.status_code}: access denied. Add your Civitai API key in Settings.")
            raise FatalDownloadError(f"HTTP {r.status_code}: access denied.")
        if r.status_code in (404, 410):
            raise FatalDownloadError("HTTP 404: file not found — check the link.")
        raise FatalDownloadError(f"HTTP {r.status_code}: {r.reason}")

    def _finalize(self, task):
        part = task.part_path()
        final = os.path.join(task.dest_dir, self._dedupe_name(task.dest_dir, task.filename))
        task.filename = os.path.basename(final)
        os.replace(part, final)
        task.status = COMPLETED
        task.speed = 0.0
        task.eta = None
        task.error_msg = ""
        self._dirty = True
        return True

    def _finish_cancel(self, task):
        self._delete_part(task)
        task.status = CANCELED
        task.downloaded = 0
        task.reset_speed()
        self._dirty = True

    def _delete_part(self, task):
        try:
            p = task.part_path()
            if os.path.exists(p):
                os.remove(p)
        except OSError:
            pass

    @staticmethod
    def _dedupe_name(dest_dir, name):
        """If the FINAL file already exists, add (1), (2)... The .part keeps
        the original name so resumes find it."""
        if not os.path.exists(os.path.join(dest_dir, name)):
            return name
        base, ext = os.path.splitext(name)
        i = 1
        while os.path.exists(os.path.join(dest_dir, f"{base} ({i}){ext}")):
            i += 1
        return f"{base} ({i}){ext}"

    # ==================== state ====================
    def load_state(self):
        try:
            with open(self.state_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            with self.lock:
                self.tasks = [Task.from_dict(d) for d in data.get("tasks", [])]
        except (OSError, ValueError, KeyError):
            self.tasks = []

    def save_state(self, force=False):
        if not self._dirty and not force:
            return
        self._dirty = False
        with self.lock:
            data = {"tasks": [t.to_dict() for t in self.tasks]}
        tmp = self.state_path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=1)
            os.replace(tmp, self.state_path)
        except OSError:
            pass
