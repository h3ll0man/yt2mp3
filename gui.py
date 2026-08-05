"""YouTube to MP3 extraction — desktop GUI (Tkinter).

A standalone desktop application that downloads the audio track of one or more
YouTube videos and converts them to MP3 using yt-dlp + ffmpeg. No web server
required. Supports batching multiple links in a queue.
"""

import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from yt_dlp import YoutubeDL


IS_WINDOWS = os.name == "nt"
IS_MACOS = sys.platform == "darwin"


def app_dir():
    """Directory of the running app (works for PyInstaller and source).

    For a frozen app this is the folder holding the executable: next to the
    .exe on Windows, and ``yt2mp3.app/Contents/MacOS`` on macOS — which is
    where the bundled ffmpeg/ffprobe/node binaries live on both platforms.
    """
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def _search_dirs():
    """Directories to look in for bundled binaries, most specific first."""
    dirs = [_APP_DIR]
    # PyInstaller onefile unpacks to a temp dir that is not the exe's folder.
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        dirs.append(meipass)
    if IS_MACOS and getattr(sys, "frozen", False):
        # Also accept binaries placed in the bundle's Resources folder.
        dirs.append(os.path.normpath(os.path.join(_APP_DIR, "..", "Resources")))
    seen, out = set(), []
    for d in dirs:
        if d and d not in seen:
            seen.add(d)
            out.append(d)
    return out


# Make co-located binaries (ffmpeg/ffprobe/node shipped with the app)
# discoverable by anything that searches PATH.
_APP_DIR = app_dir()
for _d in _search_dirs():
    if _d not in os.environ.get("PATH", "").split(os.pathsep):
        os.environ["PATH"] = _d + os.pathsep + os.environ.get("PATH", "")

YOUTUBE_RE = re.compile(
    r"^(https?://)?(www\.)?"
    r"(youtube\.com/(watch\?v=|shorts/|embed/)|youtu\.be/)"
    r"[\w\-]+",
    re.IGNORECASE,
)

QUALITIES = ["320", "256", "192", "128"]


def ffmpeg_available():
    """Return True if an ffmpeg executable is discoverable."""
    return shutil.which("ffmpeg") is not None


# Windows: hide the console window ffmpeg would otherwise pop up.
# Must stay 0 elsewhere — subprocess rejects a non-zero value off Windows.
_NO_WINDOW = 0x08000000 if IS_WINDOWS else 0

# Font used across the UI: Segoe UI is Windows-only, and macOS/Linux would
# silently fall back to an ugly default if we asked for it by name.
if IS_WINDOWS:
    _UI_FONT = "Segoe UI"
elif IS_MACOS:
    _UI_FONT = "SF Pro Text"
else:
    _UI_FONT = "DejaVu Sans"


def _runtime_candidates():
    """Per-platform absolute paths to look for a JS runtime in."""
    if IS_WINDOWS:
        return {
            "deno": [
                os.path.expandvars(r"%USERPROFILE%\.deno\bin\deno.exe"),
                os.path.expandvars(r"%LOCALAPPDATA%\Programs\deno\deno.exe"),
            ],
            "node": [
                r"C:\Program Files\nodejs\node.exe",
                r"C:\Program Files (x86)\nodejs\node.exe",
                os.path.expandvars(r"%LOCALAPPDATA%\Programs\nodejs\node.exe"),
            ],
        }
    home = os.path.expanduser("~")
    return {
        "deno": [
            os.path.join(home, ".deno", "bin", "deno"),
            "/opt/homebrew/bin/deno",
            "/usr/local/bin/deno",
        ],
        "node": [
            "/opt/homebrew/bin/node",  # Homebrew on Apple Silicon
            "/usr/local/bin/node",  # Homebrew on Intel / nodejs.org installer
            "/usr/bin/node",
            os.path.join(home, ".nvm", "current", "bin", "node"),
        ],
    }


def available_js_runtimes():
    """Return a yt-dlp ``js_runtimes`` dict for whatever JS runtime we can find.

    A JS runtime (Deno or Node) lets yt-dlp solve YouTube's JS "n challenge";
    without one, YouTube refuses to serve the real audio formats. Prefers a
    runtime bundled next to the app (so the app has no external dependencies),
    then falls back to PATH and common install locations.
    Returns None when neither runtime is found (yt-dlp then uses its default).
    """
    exe = ".exe" if IS_WINDOWS else ""
    fallbacks = _runtime_candidates()
    found = {}
    for name in ("deno", "node"):
        # A binary shipped with the app always wins over any PATH copy, so the
        # bundled runtime is what actually gets used.
        bundled = [os.path.join(d, name + exe) for d in _search_dirs()]
        path = next((p for p in bundled if os.path.isfile(p)), None)
        if not path:
            path = shutil.which(name)
        if not path:
            path = next(
                (p for p in fallbacks.get(name, []) if os.path.isfile(p)), None
            )
        if path:
            found[name] = {"path": path}
    return found or None


def _bind_mousewheel(canvas):
    """Make ``canvas`` scroll with the mouse wheel on every platform.

    The three toolkits disagree: Windows reports ``delta`` in multiples of 120,
    macOS reports small counts (often +/-1, so dividing by 120 would truncate
    every scroll to zero), and X11 sends Button-4/Button-5 instead of
    ``<MouseWheel>``.

    The bindings are installed with ``bind_all`` only while the pointer is over
    the canvas, and removed when it leaves. Binding to the canvas alone would
    not work, because the wheel event is delivered to whichever child widget is
    under the pointer — and the canvas is almost entirely covered by the track
    rows.
    """

    def on_wheel(event):
        if IS_MACOS:
            step = -int(event.delta)
        else:
            step = -int(event.delta / 120)
        # Very small trackpad deltas must still scroll by at least one unit.
        if step == 0 and event.delta:
            step = -1 if event.delta > 0 else 1
        canvas.yview_scroll(step, "units")
        return "break"

    def bind(_event=None):
        canvas.bind_all("<MouseWheel>", on_wheel)
        canvas.bind_all("<Button-4>", lambda e: canvas.yview_scroll(-1, "units"))
        canvas.bind_all("<Button-5>", lambda e: canvas.yview_scroll(1, "units"))

    def unbind(_event=None):
        for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            try:
                canvas.unbind_all(seq)
            except tk.TclError:
                pass

    canvas.bind("<Enter>", bind, add="+")
    canvas.bind("<Leave>", unbind, add="+")
    # Never leave a global binding pointing at a destroyed widget.
    canvas.bind("<Destroy>", unbind, add="+")



def silent_fraction(path, ffmpeg="ffmpeg", window=120.0, noise="-40dB", min_dur=0.6):
    """Return the fraction (0..1) of the first ``window`` seconds that is silent.

    Used to detect YouTube's anti-download degradation, where a protected video
    is served as ~3s of audio followed by ~7s of digital silence, on a loop.
    """
    try:
        proc = subprocess.run(
            [
                ffmpeg, "-hide_banner", "-nostats", "-t", str(window),
                "-i", path,
                "-af", f"silencedetect=noise={noise}:d={min_dur}",
                "-f", "null", "NUL" if IS_WINDOWS else "/dev/null",
            ],
            capture_output=True, text=True, errors="replace",
            creationflags=_NO_WINDOW,
        )
    except Exception:  # noqa: BLE001 - detection is best-effort only
        return 0.0
    total = 0.0
    for m in re.finditer(r"silence_duration:\s*([\d.]+)", proc.stderr):
        try:
            total += float(m.group(1))
        except ValueError:
            pass
    return min(total / window, 1.0) if window else 0.0


# Substrings that mark a transient/likely-retriable YouTube error.
_RETRIABLE = (
    "http error 403", "http error 429", "http error 5",
    "sign in to confirm", "unable to download", "read timed out",
    "timed out", "connection reset", "connection aborted",
    "temporarily", "please try again", "failed to extract",
    "nsig", "player response", "giving up", "the read operation",
)


def _friendly_error(exc):
    """Turn a yt-dlp / ffmpeg exception into one concise, readable line."""
    msg = str(exc).strip()
    # yt-dlp prefixes errors with "ERROR: " and often the extractor tag.
    msg = re.sub(r"^ERROR:\s*", "", msg)
    msg = re.sub(r"\[[^\]]+\]\s*", "", msg)
    msg = re.sub(r"\s+", " ", msg)
    msg = msg.split(";")[0].split(". ")[0]
    return (msg[:200] + "…") if len(msg) > 200 else (msg or exc.__class__.__name__)


def _is_retriable(exc):
    low = str(exc).lower()
    return any(s in low for s in _RETRIABLE)

# A line carrying a timestamp, e.g. "00:04:25 비의 Rhapsody - 최재훈",
# "1:23 Title", "[12:34] Title", "12:34 - Title".
_TS_LINE_RE = re.compile(
    r"^\s*\[?\(?\s*"
    r"(?P<h>\d{1,2}:)?(?P<m>\d{1,2}):(?P<s>\d{2})"
    r"\s*\)?\]?\s*[-–.)|:]*\s*"
    r"(?P<title>.+?)\s*$"
)


def _sanitize(name):
    """Make a string safe to use as a filename (keeps unicode)."""
    cleaned = re.sub(r'[\\/:*?"<>|]', "_", name).strip().strip(".")
    return cleaned or "untitled"


def _fmt_time(seconds):
    """Format seconds as H:MM:SS (or M:SS when under an hour)."""
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def parse_timestamp_lines(text):
    """Parse a block of text into an ordered list of {seconds, title}.

    Recognises M:SS, MM:SS and H:MM:SS timestamps, optionally bracketed and
    followed by a separator. Non-matching lines are skipped, and only strictly
    increasing timestamps are kept so stray matches don't corrupt the list.
    """
    tracks = []
    for line in (text or "").splitlines():
        m = _TS_LINE_RE.match(line)
        if not m:
            continue
        title = m.group("title").strip()
        if not title:
            continue
        hours = int((m.group("h") or "0:").rstrip(":") or 0)
        minutes = int(m.group("m"))
        secs = int(m.group("s"))
        if secs >= 60 or (m.group("h") and minutes >= 60):
            continue
        total = hours * 3600 + minutes * 60 + secs
        if tracks and total <= tracks[-1]["seconds"]:
            continue
        tracks.append({"seconds": total, "title": title})
    return tracks


def _finalise_tracks(raw, duration):
    """Attach an end time to each {seconds/start, title} entry."""
    tracks = []
    for i, t in enumerate(raw):
        start = t.get("start", t.get("seconds", 0))
        if i + 1 < len(raw):
            end = raw[i + 1].get("start", raw[i + 1].get("seconds"))
        else:
            end = duration
        if end is None or end <= start:
            continue
        tracks.append({"title": t["title"], "start": start, "end": end})
    return tracks


def _tracks_from_comments(info):
    """Return timestamp tracks from the pinned/most-timestamped comment."""
    comments = info.get("comments") or []
    if not comments:
        return []
    best_lines, best_score = [], 0
    for c in comments:
        parsed = parse_timestamp_lines(c.get("text") or "")
        # Prefer a pinned comment; otherwise the one with the most timestamps.
        score = len(parsed) + (100 if c.get("is_pinned") else 0)
        if len(parsed) >= 2 and score > best_score:
            best_lines, best_score = parsed, score
    return best_lines


def fetch_tracks(url, want_comments=True, common=None):
    """Inspect a video and return its splittable tracks.

    Detection order: real chapters -> description timestamps -> pinned/top
    comment timestamps. Returns a dict with title, duration, source and a list
    of {title, start, end} tracks (empty when nothing splittable is found).
    ``common`` is a dict of extra yt-dlp options (e.g. js_runtimes).
    """
    base_opts = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "skip_download": True,
    }
    base_opts.update(common or {})

    # First pass: cheap metadata (chapters + description), no comments.
    with YoutubeDL(base_opts) as ydl:
        info = ydl.extract_info(url, download=False)

    title = info.get("title") or "audio"
    duration = info.get("duration")

    chapters = info.get("chapters") or []
    if chapters:
        raw = [
            {"start": c.get("start_time", 0), "title": c.get("title") or "chapter"}
            for c in chapters
        ]
        return {
            "title": title,
            "duration": duration,
            "source": "chapters",
            "tracks": _finalise_tracks(raw, duration),
        }

    desc_tracks = parse_timestamp_lines(info.get("description") or "")
    if len(desc_tracks) >= 2:
        return {
            "title": title,
            "duration": duration,
            "source": "description",
            "tracks": _finalise_tracks(desc_tracks, duration),
        }

    # Second pass: fetch comments only if needed (slower / flakier).
    if want_comments:
        comment_opts = dict(base_opts)
        comment_opts["getcomments"] = True
        merged_ea = dict(base_opts.get("extractor_args") or {})
        merged_ea["youtube"] = {
            **merged_ea.get("youtube", {}),
            "comment_sort": ["top"],
            "max_comments": ["50", "all", "0", "0"],
        }
        comment_opts["extractor_args"] = merged_ea
        # A comment fetch can transiently fail; retry a little, and never let
        # it sink the whole detection — we still return the base result below.
        info2 = None
        for attempt in range(3):
            try:
                with YoutubeDL(comment_opts) as ydl:
                    info2 = ydl.extract_info(url, download=False)
                break
            except Exception:  # noqa: BLE001 - keep trying, then give up gracefully
                info2 = None
        if info2 is not None:
            duration = info2.get("duration") or duration
            comment_tracks = _tracks_from_comments(info2)
            if len(comment_tracks) >= 2:
                return {
                    "title": title,
                    "duration": duration,
                    "source": "pinned comment",
                    "tracks": _finalise_tracks(comment_tracks, duration),
                }

    return {"title": title, "duration": duration, "source": None, "tracks": []}


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("YouTube → MP3")
        self.geometry("560x600")
        self.minsize(520, 580)
        self.configure(padx=20, pady=20)

        self._busy = False
        self.out_dir = tk.StringVar(
            value=os.path.join(os.path.expanduser("~"), "Downloads")
        )
        self.quality = tk.StringVar(value="192")

        self._build_ui()
        self._check_ffmpeg()

    def _build_ui(self):
        tk.Label(
            self, text="YouTube → MP3", font=(_UI_FONT, 16, "bold")
        ).pack(anchor="w")
        tk.Label(
            self,
            text="Add one or more YouTube links, then extract them all as MP3.",
            fg="#555",
        ).pack(anchor="w", pady=(0, 12))

        # URL entry + Add button
        tk.Label(self, text="YouTube URL").pack(anchor="w")
        add_row = tk.Frame(self)
        add_row.pack(fill="x", pady=(2, 8))
        self.url_entry = tk.Entry(add_row, font=(_UI_FONT, 10))
        self.url_entry.pack(side="left", fill="x", expand=True)
        self.url_entry.bind("<Return>", lambda e: self._add_url())
        tk.Button(add_row, text="Add", width=8, command=self._add_url).pack(
            side="left", padx=(6, 0)
        )

        # Queue list
        list_row = tk.Frame(self)
        list_row.pack(fill="both", expand=True, pady=(0, 8))
        scroll = tk.Scrollbar(list_row)
        scroll.pack(side="right", fill="y")
        self.queue = tk.Listbox(
            list_row, height=7, yscrollcommand=scroll.set, activestyle="none"
        )
        self.queue.pack(side="left", fill="both", expand=True)
        scroll.config(command=self.queue.yview)

        # Queue buttons
        qbtns = tk.Frame(self)
        qbtns.pack(fill="x", pady=(0, 10))
        tk.Button(qbtns, text="Remove selected", command=self._remove_selected).pack(
            side="left"
        )
        tk.Button(qbtns, text="Clear all", command=self._clear_queue).pack(
            side="left", padx=(6, 0)
        )
        tk.Button(
            qbtns, text="Split by tracklist…", command=self._open_manual_split
        ).pack(side="right")

        # Options row
        opts = tk.Frame(self)
        opts.pack(fill="x", pady=(0, 10))
        tk.Label(opts, text="Quality (kbps)").grid(row=0, column=0, sticky="w")
        ttk.Combobox(
            opts,
            textvariable=self.quality,
            values=QUALITIES,
            state="readonly",
            width=8,
        ).grid(row=1, column=0, sticky="w", padx=(0, 12))

        tk.Label(opts, text="Save to").grid(row=0, column=1, sticky="w")
        folder_row = tk.Frame(opts)
        folder_row.grid(row=1, column=1, sticky="we")
        opts.columnconfigure(1, weight=1)
        self.folder_entry = tk.Entry(folder_row, textvariable=self.out_dir)
        self.folder_entry.pack(side="left", fill="x", expand=True)
        tk.Button(folder_row, text="…", width=3, command=self._pick_folder).pack(
            side="left", padx=(4, 0)
        )

        # Action button
        self.go_btn = tk.Button(
            self,
            text="Extract MP3",
            command=self.start,
            bg="#ff4b5c",
            fg="white",
            font=(_UI_FONT, 11, "bold"),
            relief="flat",
            pady=6,
        )
        self.go_btn.pack(fill="x", pady=(4, 10))

        # Progress + status
        self.progress = ttk.Progressbar(self, mode="determinate", maximum=100)
        self.progress.pack(fill="x")
        self.status = tk.Label(self, text="", fg="#333", anchor="w")
        self.status.pack(fill="x", pady=(8, 0))

    def _check_ffmpeg(self):
        if not ffmpeg_available():
            self.go_btn.configure(state="disabled")
            name = "ffmpeg.exe" if IS_WINDOWS else "ffmpeg"
            self._set_status(
                f"⚠️ ffmpeg not found. Keep {name} next to this app.",
                "#b8860b",
            )

    # --- queue management ---
    def _add_url(self):
        url = self.url_entry.get().strip()
        if not url:
            return
        if not YOUTUBE_RE.match(url):
            messagebox.showerror(
                "Invalid URL", "That does not look like a YouTube URL."
            )
            return
        if url in self.queue.get(0, tk.END):
            self.url_entry.delete(0, tk.END)
            return
        self.queue.insert(tk.END, url)
        self.url_entry.delete(0, tk.END)

    def _remove_selected(self):
        for i in reversed(self.queue.curselection()):
            self.queue.delete(i)

    def _clear_queue(self):
        self.queue.delete(0, tk.END)

    def _pick_folder(self):
        chosen = filedialog.askdirectory(initialdir=self.out_dir.get())
        if chosen:
            self.out_dir.set(chosen)

    def _common_opts(self):
        """yt-dlp options shared by info-fetch and download."""
        opts = {}
        # Some videos carry many audio tracks, and YouTube occasionally marks a
        # broken half-bitrate stream as the "original" one (with a bogus
        # language code). yt-dlp's default sort ranks language before bitrate,
        # so it would pick that stream and produce audio that is ~70% digital
        # silence. Rank bitrate first, then language, which keeps the original
        # track whenever the bitrates match.
        opts["format_sort"] = ["abr", "lang"]
        runtimes = available_js_runtimes()
        if runtimes:
            opts["js_runtimes"] = runtimes
            # Fetch the EJS challenge-solver scripts at runtime so a frozen
            # build (which doesn't bundle yt-dlp-ejs) can still solve the JS
            # "n challenge"; without this YouTube serves only images/silence.
            opts["remote_components"] = ["ejs:github"]
        return opts

    # --- thread-safe UI helpers (called via self.after) ---
    def _set_status(self, text, color="#333"):
        self.status.configure(text=text, fg=color)

    def _set_progress(self, value):
        self.progress["value"] = value

    def _ui(self, fn, *args):
        self.after(0, lambda: fn(*args))

    def start(self):
        if self._busy:
            return
        # If the user typed a URL but didn't click Add, add it now.
        if self.url_entry.get().strip():
            self._add_url()

        urls = list(self.queue.get(0, tk.END))
        if not urls:
            messagebox.showwarning(
                "Nothing to do", "Add at least one YouTube URL to the queue."
            )
            return
        out_dir = self.out_dir.get().strip()
        if not os.path.isdir(out_dir):
            messagebox.showerror(
                "Invalid folder", "The selected save folder does not exist."
            )
            return

        self._busy = True
        self.go_btn.configure(state="disabled", text="Working…")
        self._set_progress(0)
        self._set_status(f"Starting… (0/{len(urls)})")
        common = self._common_opts()
        threading.Thread(
            target=self._run_batch,
            args=(urls, out_dir, self.quality.get(), common),
            daemon=True,
        ).start()

    def _progress_hook_factory(self, index, total, phase="Downloading"):
        def hook(d):
            status = d.get("status")
            if status == "downloading":
                tot = d.get("total_bytes") or d.get("total_bytes_estimate")
                downloaded = d.get("downloaded_bytes", 0)
                pct = (downloaded / tot * 100) if tot else 0
                self._ui(self._set_progress, pct)
                self._ui(
                    self._set_status,
                    f"{phase} {index}/{total}… {pct:.1f}%",
                )
            elif status == "finished":
                self._ui(self._set_progress, 100)
                self._ui(
                    self._set_status, f"Processing {index}/{total}…"
                )

        return hook

    def _ask_tracks(self, meta):
        """Show the track dialog on the main thread and block until decided."""
        holder = {}
        done = threading.Event()

        def show():
            dlg = TrackDialog(self, meta)
            self.wait_window(dlg)
            holder["decision"] = dlg.decision
            done.set()

        self.after(0, show)
        done.wait()
        return holder["decision"]

    def _fetch_meta(self, url, common):
        """Lightweight title + duration lookup (no comments)."""
        opts = {
            "quiet": True, "no_warnings": True,
            "noplaylist": True, "skip_download": True,
        }
        opts.update(common or {})
        with YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
        return (info.get("title") or "audio"), info.get("duration")

    def _open_manual_split(self):
        """Let the user paste a timestamp tracklist to split a video by."""
        if self._busy:
            return
        prefill = ""
        sel = self.queue.curselection()
        if sel:
            prefill = self.queue.get(sel[0])
        elif self.url_entry.get().strip():
            prefill = self.url_entry.get().strip()
        elif self.queue.size():
            prefill = self.queue.get(0)
        ManualSplitDialog(self, prefill)

    def _start_manual_split(self, url, tracks, title):
        """Kick off a track-split extraction for a manually supplied tracklist."""
        if self._busy:
            messagebox.showinfo("Busy", "Please wait for the current run to finish.")
            return
        out_dir = self.out_dir.get().strip()
        if not os.path.isdir(out_dir):
            messagebox.showerror(
                "Invalid folder", "The selected save folder does not exist."
            )
            return
        self._busy = True
        self.go_btn.configure(state="disabled", text="Working…")
        self._set_progress(0)
        self._set_status("Starting split…")
        common = self._common_opts()
        threading.Thread(
            target=self._run_manual_split,
            args=(url, tracks, title, out_dir, self.quality.get(), common),
            daemon=True,
        ).start()

    def _run_manual_split(self, url, tracks, title, out_dir, quality, common):
        videos_ok = 0
        tracks_written = 0
        failed = []
        degraded_titles = []
        try:
            written, fails, degraded = self._with_retry(
                self._extract_tracks,
                url, out_dir, quality, tracks, title or "audio", 1, 1, common,
            )
            tracks_written += written
            if degraded:
                degraded_titles.append(title or url)
            if fails:
                failed.append((title or url, f"{len(fails)} track(s) could not be cut"))
            else:
                videos_ok += 1
        except Exception as e:  # noqa: BLE001
            failed.append((title or url, _friendly_error(e)))

        if degraded_titles:
            self._ui(self._warn_degraded, degraded_titles)
        self._ui(self._finish, videos_ok, tracks_written, 0, failed, 1, out_dir)

    def _download_audio(self, url, dest_dir, quality, hook, common=None):
        """Download and convert a video's audio to a single mp3 in dest_dir.

        Returns the path to the produced mp3.
        """
        ydl_opts = {
            "format": "bestaudio/best",
            "outtmpl": os.path.join(dest_dir, "%(title)s.%(ext)s"),
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
            "progress_hooks": [hook],
            "postprocessors": [
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "mp3",
                    "preferredquality": quality,
                }
            ],
        }
        ydl_opts.update(common or {})
        with YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)
        base = ydl.prepare_filename(info)
        mp3_path = os.path.splitext(base)[0] + ".mp3"
        return mp3_path

    def _extract_single(self, url, out_dir, quality, index, total, common=None):
        hook = self._progress_hook_factory(index, total, "Downloading")
        mp3_path = self._download_audio(url, out_dir, quality, hook, common)
        return 1, [], mp3_path  # one file, no per-track failures, path

    def _extract_tracks(
        self, url, out_dir, quality, tracks, video_title, index, total, common=None
    ):
        """Download once, then cut each included track into its own mp3."""
        included = [t for t in tracks if t.get("include", True)]
        with tempfile.TemporaryDirectory(prefix="yt2mp3_") as tmp:
            hook = self._progress_hook_factory(index, total, "Downloading")
            full_mp3 = self._download_audio(url, tmp, quality, hook, common)

            degraded = silent_fraction(full_mp3) > 0.4

            folder = os.path.join(out_dir, _sanitize(video_title))
            os.makedirs(folder, exist_ok=True)

            written = 0
            failures = []
            n = len(included)
            width = max(2, len(str(n)))
            for i, t in enumerate(included, start=1):
                self._ui(self._set_progress, i / n * 100 if n else 100)
                self._ui(
                    self._set_status,
                    f"Splitting {index}/{total}… track {i}/{n}",
                )
                name = f"{str(i).zfill(width)} - {_sanitize(t['title'])}.mp3"
                out_path = os.path.join(folder, name)
                duration = max(0.0, float(t["end"]) - float(t["start"]))
                cmd = [
                    "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                    "-ss", str(t["start"]), "-t", str(duration),
                    "-i", full_mp3,
                    "-c:a", "libmp3lame", "-b:a", f"{quality}k",
                    out_path,
                ]
                try:
                    subprocess.run(
                        cmd, check=True, creationflags=_NO_WINDOW,
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    )
                    written += 1
                except Exception:  # noqa: BLE001 - keep splitting the rest
                    failures.append(t["title"])
            return written, failures, degraded

    def _run_batch(self, urls, out_dir, quality, common=None):
        total = len(urls)
        videos_ok = 0
        tracks_written = 0
        skipped = 0
        failed = []
        degraded_titles = []
        for i, url in enumerate(urls, start=1):
            self._ui(self._set_progress, 0)
            self._ui(self._set_status, f"Fetching info… ({i}/{total})")
            try:
                meta = fetch_tracks(url, common=common)
            except Exception:  # noqa: BLE001 - treat as a plain single download
                meta = {"title": None, "duration": None, "source": None, "tracks": []}

            label = meta.get("title") or url
            try:
                if len(meta.get("tracks") or []) >= 2:
                    decision = self._ask_tracks(meta)
                    if decision["mode"] == "cancel":
                        skipped += 1
                        continue
                    if decision["mode"] == "tracks":
                        written, fails, degraded = self._with_retry(
                            self._extract_tracks,
                            url, out_dir, quality, decision["tracks"],
                            meta.get("title") or "audio", i, total, common,
                        )
                        tracks_written += written
                        if degraded:
                            degraded_titles.append(label)
                        if fails:
                            failed.append(
                                (label, f"{len(fails)} track(s) could not be cut")
                            )
                        else:
                            videos_ok += 1
                        continue

                # No splittable tracks, or user chose single file.
                _, _, mp3_path = self._with_retry(
                    self._extract_single, url, out_dir, quality, i, total, common
                )
                if mp3_path and os.path.isfile(mp3_path) and silent_fraction(mp3_path) > 0.4:
                    degraded_titles.append(label)
                videos_ok += 1
            except Exception as e:  # noqa: BLE001 - record reason and continue
                failed.append((label, _friendly_error(e)))

        if degraded_titles:
            self._ui(self._warn_degraded, degraded_titles)
        self._ui(
            self._finish, videos_ok, tracks_written, skipped, failed, total, out_dir
        )

    def _with_retry(self, fn, *args, attempts=3):
        """Run an extraction, retrying transient YouTube/network errors."""
        last = None
        for n in range(1, attempts + 1):
            try:
                return fn(*args)
            except Exception as e:  # noqa: BLE001
                last = e
                if n >= attempts or not _is_retriable(e):
                    raise
                self._ui(
                    self._set_status,
                    f"Hiccup — retrying ({n}/{attempts - 1})…",
                    "#b8860b",
                )
                time.sleep(2 * n)
        raise last  # pragma: no cover - defensive

    def _warn_degraded(self, titles):
        """Alert the user that some downloads came back mostly silent."""
        listed = "\n".join(f"• {t}" for t in titles[:8])
        messagebox.showwarning(
            "Video appears protected (mostly silent)",
            "YouTube served degraded, mostly-silent audio for:\n\n"
            f"{listed}\n\n"
            "This is rare. Try extracting again — YouTube sometimes serves a "
            "healthy copy on a retry.",
        )

    def _finish(self, videos_ok, tracks_written, skipped, failed, total, out_dir):
        self._busy = False
        self.go_btn.configure(state="normal", text="Extract MP3")
        self._set_progress(100)

        extra = f" ({tracks_written} track files)" if tracks_written else ""
        skip_note = f", {skipped} skipped" if skipped else ""

        if not failed:
            self._set_status(
                f"✅ Done — {videos_ok}/{total} done{extra}{skip_note} → {out_dir}",
                "#2e7d32",
            )
            # Clear the queue after a fully successful batch.
            self._clear_queue()
        elif videos_ok or tracks_written:
            self._set_status(
                f"⚠️ Done — {videos_ok}/{total} done{extra}{skip_note}, "
                f"{len(failed)} failed.",
                "#b8860b",
            )
        else:
            self._set_status(
                f"❌ Done — all {total} failed. See details.",
                "#c62828",
            )

        if failed:
            self._show_failures(failed)

        # Return the bar to empty a moment later so the next run starts fresh.
        self.after(2500, lambda: self._set_progress(0))

    def _show_failures(self, failed):
        """Explain why items failed, with the actual error reason for each."""
        lines = []
        for label, reason in failed:
            short = label if len(label) <= 60 else label[:57] + "…"
            lines.append(f"• {short}\n    → {reason}")
        body = "\n".join(lines)

        tips = (
            "Tips:\n"
            "• Transient YouTube errors were already retried — just try "
            "again.\n"
            "• Make sure the link opens normally in your browser.\n"
            "• Private, members-only and age-restricted videos can't be "
            "extracted."
        )
        messagebox.showerror(
            "Some items failed",
            f"{len(failed)} item(s) couldn't be extracted:\n\n{body}\n\n{tips}",
        )


class TrackDialog(tk.Toplevel):
    """Modal dialog to preview/edit detected tracks before extraction."""

    def __init__(self, parent, meta):
        super().__init__(parent)
        self.decision = {"mode": "cancel", "tracks": []}
        self._rows = []

        self.title("Chapters / tracks detected")
        self.geometry("620x520")
        self.transient(parent)
        self.configure(padx=16, pady=16)
        self.protocol("WM_DELETE_WINDOW", self._cancel)

        title = meta.get("title") or "this video"
        source = meta.get("source") or "unknown"
        tracks = meta.get("tracks") or []

        tk.Label(self, text=title, font=(_UI_FONT, 12, "bold"),
                 wraplength=580, justify="left").pack(anchor="w")
        tk.Label(
            self,
            text=f"{len(tracks)} tracks detected from: {source}.  "
                 "Edit titles, untick any you don't want, then extract.",
            fg="#555", wraplength=580, justify="left",
        ).pack(anchor="w", pady=(0, 8))

        # Scrollable list of tracks.
        container = tk.Frame(self)
        container.pack(fill="both", expand=True)
        canvas = tk.Canvas(container, highlightthickness=0)
        vbar = tk.Scrollbar(container, orient="vertical", command=canvas.yview)
        self._list = tk.Frame(canvas)
        self._list.bind(
            "<Configure>",
            lambda e: canvas.configure(scrollregion=canvas.bbox("all")),
        )
        canvas.create_window((0, 0), window=self._list, anchor="nw")
        canvas.configure(yscrollcommand=vbar.set)
        canvas.pack(side="left", fill="both", expand=True)
        vbar.pack(side="right", fill="y")
        _bind_mousewheel(canvas)

        for idx, t in enumerate(tracks, start=1):
            row = tk.Frame(self._list)
            row.pack(fill="x", pady=1)
            inc = tk.BooleanVar(value=True)
            tk.Checkbutton(row, variable=inc).pack(side="left")
            tk.Label(row, text=f"{idx:02d}", width=3, fg="#888").pack(side="left")
            tk.Label(
                row,
                text=f"{_fmt_time(t['start'])}–{_fmt_time(t['end'])}",
                width=13, fg="#666", anchor="w",
            ).pack(side="left")
            title_var = tk.StringVar(value=t["title"])
            tk.Entry(row, textvariable=title_var).pack(
                side="left", fill="x", expand=True
            )
            self._rows.append((inc, title_var, t["start"], t["end"]))

        # Action buttons.
        btns = tk.Frame(self)
        btns.pack(fill="x", pady=(10, 0))
        tk.Button(btns, text="Cancel", command=self._cancel).pack(side="right")
        tk.Button(btns, text="Extract as single file",
                  command=self._single).pack(side="right", padx=(0, 6))
        tk.Button(
            btns, text="Extract as tracks", command=self._as_tracks,
            bg="#ff4b5c", fg="white", relief="flat", padx=10,
        ).pack(side="right", padx=(0, 6))

        self.grab_set()
        self.update_idletasks()
        # Make sure the dialog is actually seen (not hidden behind the app).
        self.deiconify()
        self.lift()
        self.attributes("-topmost", True)
        self.after(300, lambda: self.attributes("-topmost", False))
        self.focus_force()

    def _collect(self):
        out = []
        for inc, title_var, start, end in self._rows:
            title = title_var.get().strip() or "untitled"
            out.append({"title": title, "start": start, "end": end,
                        "include": bool(inc.get())})
        return out

    def _as_tracks(self):
        chosen = self._collect()
        if not any(t["include"] for t in chosen):
            messagebox.showwarning(
                "No tracks selected", "Tick at least one track to extract.",
                parent=self,
            )
            return
        self.decision = {"mode": "tracks", "tracks": chosen}
        self.destroy()

    def _single(self):
        self.decision = {"mode": "single", "tracks": []}
        self.destroy()

    def _cancel(self):
        self.decision = {"mode": "cancel", "tracks": []}
        self.destroy()


class ManualSplitDialog(tk.Toplevel):
    """Paste a timestamp tracklist to split a video, bypassing auto-detection."""

    def __init__(self, parent, url_prefill=""):
        super().__init__(parent)
        self.parent = parent
        self.title("Split by tracklist")
        self.geometry("560x520")
        self.transient(parent)
        self.configure(padx=16, pady=16)

        tk.Label(
            self, text="Split a video by a pasted tracklist",
            font=(_UI_FONT, 12, "bold"),
        ).pack(anchor="w")
        tk.Label(
            self,
            text="Use this when the app can't auto-detect tracks (e.g. YouTube "
            "hides the comments). Paste one line per track with a timestamp.",
            fg="#555", wraplength=520, justify="left",
        ).pack(anchor="w", pady=(0, 8))

        tk.Label(self, text="YouTube URL").pack(anchor="w")
        self.url_entry = tk.Entry(self)
        self.url_entry.pack(fill="x", pady=(2, 8))
        self.url_entry.insert(0, url_prefill)

        tk.Label(
            self,
            text="Tracklist  (e.g.  0:00 First song  /  3:45 Second song  /  "
            "1:02:10 Later song)",
        ).pack(anchor="w")
        self.text = tk.Text(self, height=12, wrap="none")
        self.text.pack(fill="both", expand=True, pady=(2, 8))
        self.text.insert(
            "1.0",
            "0:00 Track one\n3:45 Track two - Artist\n7:20 Track three\n",
        )

        self.status = tk.Label(self, text="", fg="#666", anchor="w")
        self.status.pack(fill="x")

        btns = tk.Frame(self)
        btns.pack(fill="x", pady=(8, 0))
        tk.Button(btns, text="Cancel", command=self.destroy).pack(side="right")
        self.preview_btn = tk.Button(
            btns, text="Preview tracks →", command=self._preview,
            bg="#ff4b5c", fg="white", relief="flat", padx=10,
        )
        self.preview_btn.pack(side="right", padx=(0, 6))

        self.grab_set()
        self.lift()
        self.focus_force()

    def _set_status(self, text, color="#666"):
        self.status.configure(text=text, fg=color)

    def _preview(self):
        url = self.url_entry.get().strip()
        if not YOUTUBE_RE.match(url):
            messagebox.showerror(
                "Invalid URL", "Enter a valid YouTube URL.", parent=self
            )
            return
        raw = parse_timestamp_lines(self.text.get("1.0", "end"))
        if len(raw) < 2:
            messagebox.showerror(
                "Not enough tracks",
                "I found fewer than 2 timestamps. Each track needs a line that "
                "starts with a time like 0:00, 3:45 or 1:02:10.",
                parent=self,
            )
            return
        self.preview_btn.configure(state="disabled")
        self._set_status("Looking up video length…")
        common = self.parent._common_opts()
        threading.Thread(
            target=self._lookup_and_show, args=(url, raw, common), daemon=True
        ).start()

    def _lookup_and_show(self, url, raw, common):
        try:
            title, duration = self.parent._fetch_meta(url, common)
        except Exception as e:  # noqa: BLE001
            self.after(
                0,
                lambda: (
                    self._set_status(f"Lookup failed: {_friendly_error(e)}", "#c62828"),
                    self.preview_btn.configure(state="normal"),
                ),
            )
            return
        tracks = _finalise_tracks(raw, duration)
        if len(tracks) < 2:
            self.after(
                0,
                lambda: (
                    self._set_status(
                        "Timestamps don't line up with the video length.", "#c62828"
                    ),
                    self.preview_btn.configure(state="normal"),
                ),
            )
            return
        meta = {
            "title": title, "duration": duration,
            "source": "pasted tracklist", "tracks": tracks,
        }
        self.after(0, lambda: self._confirm(url, meta))

    def _confirm(self, url, meta):
        self.preview_btn.configure(state="normal")
        self._set_status("")
        dlg = TrackDialog(self, meta)
        self.wait_window(dlg)
        if dlg.decision["mode"] == "tracks":
            self.destroy()
            self.parent._start_manual_split(url, dlg.decision["tracks"], meta["title"])
        elif dlg.decision["mode"] == "single":
            self.destroy()
            # Fall back to a normal single-file extraction via the queue path.
            if url not in self.parent.queue.get(0, tk.END):
                self.parent.queue.insert("end", url)
            self.parent.start()


if __name__ == "__main__":
    App().mainloop()
