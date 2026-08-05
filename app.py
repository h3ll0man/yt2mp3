"""YouTube to MP3 extraction web app.

A small Flask application that downloads the audio track of a YouTube video
and converts it to MP3 using yt-dlp + ffmpeg.
"""

import os
import re
import shutil
import tempfile
import threading
import uuid

from flask import (
    Flask,
    jsonify,
    render_template,
    request,
    send_file,
    abort,
)
from yt_dlp import YoutubeDL

app = Flask(__name__)

# Directory where finished MP3 files are stored before download.
DOWNLOAD_DIR = os.path.join(tempfile.gettempdir(), "yt2mp3_downloads")
os.makedirs(DOWNLOAD_DIR, exist_ok=True)

# In-memory job registry: job_id -> job state dict.
jobs = {}
jobs_lock = threading.Lock()

YOUTUBE_RE = re.compile(
    r"^(https?://)?(www\.)?"
    r"(youtube\.com/(watch\?v=|shorts/|embed/)|youtu\.be/)"
    r"[\w\-]+",
    re.IGNORECASE,
)


def ffmpeg_available():
    """Return True if an ffmpeg executable is on PATH."""
    return shutil.which("ffmpeg") is not None


def _set_job(job_id, **fields):
    with jobs_lock:
        jobs.setdefault(job_id, {}).update(fields)


def _get_job(job_id):
    with jobs_lock:
        job = jobs.get(job_id)
        return dict(job) if job else None


def _progress_hook(job_id):
    def hook(d):
        if d.get("status") == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate")
            downloaded = d.get("downloaded_bytes", 0)
            percent = (downloaded / total * 100) if total else 0
            _set_job(job_id, status="downloading", percent=round(percent, 1))
        elif d.get("status") == "finished":
            _set_job(job_id, status="converting", percent=100)

    return hook


def _run_job(job_id, url):
    """Download and convert a single video in a background thread."""
    out_template = os.path.join(DOWNLOAD_DIR, f"{job_id}.%(ext)s")
    ydl_opts = {
        "format": "bestaudio/best",
        "outtmpl": out_template,
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "progress_hooks": [_progress_hook(job_id)],
        "postprocessors": [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "192",
            }
        ],
    }

    try:
        with YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)
        title = info.get("title", "audio")
        mp3_path = os.path.join(DOWNLOAD_DIR, f"{job_id}.mp3")
        if not os.path.exists(mp3_path):
            raise FileNotFoundError("MP3 output not found after conversion.")
        safe_title = re.sub(r'[\\/:*?"<>|]', "_", title).strip() or "audio"
        _set_job(
            job_id,
            status="done",
            percent=100,
            title=title,
            filename=f"{safe_title}.mp3",
            path=mp3_path,
        )
    except Exception as exc:  # noqa: BLE001 - surface any failure to the client
        _set_job(job_id, status="error", error=str(exc))


@app.route("/")
def index():
    return render_template("index.html", ffmpeg=ffmpeg_available())


@app.route("/api/convert", methods=["POST"])
def convert():
    if not ffmpeg_available():
        return (
            jsonify(
                {
                    "error": "ffmpeg is not installed. Install it and restart "
                    "the app to enable MP3 conversion."
                }
            ),
            503,
        )

    data = request.get_json(silent=True) or {}
    url = (data.get("url") or "").strip()
    if not url:
        return jsonify({"error": "Please provide a YouTube URL."}), 400
    if not YOUTUBE_RE.match(url):
        return jsonify({"error": "That does not look like a YouTube URL."}), 400

    job_id = uuid.uuid4().hex
    _set_job(job_id, status="queued", percent=0)
    thread = threading.Thread(target=_run_job, args=(job_id, url), daemon=True)
    thread.start()
    return jsonify({"job_id": job_id})


@app.route("/api/status/<job_id>")
def status(job_id):
    job = _get_job(job_id)
    if not job:
        return jsonify({"error": "Unknown job."}), 404
    payload = {k: v for k, v in job.items() if k != "path"}
    return jsonify(payload)


@app.route("/api/download/<job_id>")
def download(job_id):
    job = _get_job(job_id)
    if not job or job.get("status") != "done":
        abort(404)
    path = job.get("path")
    if not path or not os.path.exists(path):
        abort(404)
    return send_file(
        path,
        as_attachment=True,
        download_name=job.get("filename", "audio.mp3"),
        mimetype="audio/mpeg",
    )


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=True)
