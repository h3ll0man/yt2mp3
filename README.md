# YT2MP3

🎧 YT2MP3 — A Simple, Trusted YouTube‑to‑MP3 Converter
Tired of sketchy, ad‑filled websites just to convert your own YouTube videos to MP3? YT2MP3 is a clean, lightweight desktop app that makes personal video-to-audio conversion fast, safe, and straightforward.

Built as an educational and experimental project, YT2MP3 shows how local media processing can be done without relying on third‑party services or questionable online tools. Everything runs on your machine, giving you full control over your workflow.

Use it to convert videos you created, content you have permission to download, or media explicitly licensed for free distribution. No tracking, no ads, no mystery servers—just a simple tool that does exactly what you expect.


A small Flask web app that extracts the audio track from a YouTube video and
serves it back as an MP3 download. Powered by [yt-dlp](https://github.com/yt-dlp/yt-dlp)
and [ffmpeg](https://ffmpeg.org/).

## Features

- Two interfaces: a **desktop GUI** (`gui.py`) and a **web app** (`app.py`)
- Clean single-page browser UI (paste link → get MP3)
- **Batch queue** — add multiple links and extract them all in one run
- **Chapter / track splitting** — split long videos into one MP3 per track,
  with an editable preview dialog (see below)
- Selectable MP3 quality (320 / 256 / 192 / 128 kbps)
- **No YouTube login, cookies or browser setup required**
- Live download / conversion progress bar with a Done state that auto-resets
- URL validation and friendly error messages
- Background job processing so the UI stays responsive
- Detects missing ffmpeg and disables conversion with a clear warning

## Splitting long videos into tracks (desktop GUI)

When you extract a long video, the app looks for track boundaries and, if it
finds them, shows a preview dialog before downloading. Detection tries, in order:

1. **Real YouTube chapters** (`info["chapters"]`)
2. **Timestamps in the description** (e.g. `4:25 Song Title`)
3. **Timestamps in the pinned / top comment** — common for music compilations

In the preview dialog you can:

- edit each track's title (used for the filename),
- untick any tracks you don't want,
- choose **Extract as tracks**, **Extract as single file**, or **Cancel**.

### Manual splitting (**Split by tracklist…**)

Sometimes YouTube hides comments from a given session (they show as `0`), so
auto-detection has no tracklist to work with. In that case, use the
**Split by tracklist…** button: paste the timestamped tracklist yourself (for
example, copy it from the pinned comment). Each line should look like
`00:04:25 Song Title`. The same editable preview dialog then appears, so you can
adjust titles, untick tracks, and extract. This never depends on YouTube's
comment API.

Per-track files are written to a subfolder named after the video, with a
zero-padded track number prefix:

```
<save folder>/<Video Title>/01 - <Track Title>.mp3
                            /02 - <Track Title>.mp3
```

## The "mostly silent" audio problem

Some videos ship **many alternate audio tracks** (auto-dubbed languages). On
those, YouTube sometimes marks a **broken, half-bitrate stream as the
"original" track** — often with a bogus language code. yt-dlp's default format
sorting ranks *language* ahead of *bitrate*, so it picks that defective stream,
and you get a few seconds of sound followed by several seconds of digital
silence, looping for the whole track.

The app fixes this by sorting audio formats with **bitrate first, then
language** (`format_sort = ["abr", "lang"]`). The real track is typically ~2.5×
the bitrate of the broken one, so it now wins; when bitrates tie, the original
language is still preferred, so normal videos are unaffected.

After each extraction the app also **checks the result** and warns you if the
audio still comes out mostly silent.

### Other reasons a download can fail

1. **The JavaScript "n challenge."** YouTube requires solving it to hand over
   real media formats; otherwise extraction fails with "format not available."
   This needs a JS runtime plus the EJS solver scripts. **The Windows and
   macOS packages bundle `node` and the solver scripts, so there is nothing to
   install.** (From source, install Node.js ≥ 20 or Deno; the app also sets
   `remote_components ejs:github` as a fallback.)
2. **Genuinely restricted videos.** Private, members-only, age-restricted and
   region-blocked videos cannot be extracted.

### No cookies or YouTube login required

Earlier versions exposed a **Browser cookies** picker and a `cookies.txt`
field, on the theory that the periodic silence was caused by not being signed
in. That turned out to be wrong — the cause was the mislabeled audio track
described above, and the `format_sort` fix resolves it outright.

Verified with no cookies at all: the previously affected video downloads at
abr ≈ 132 kbps with **0.0 % silence**, and its 42-track pinned-comment
tracklist is detected normally. The cookie options have therefore been removed
from the UI and from `_common_opts()`.

## Requirements

- Python 3.11+ (on macOS, use a build from python.org — Apple's system Python
  ships the buggy Tk 8.5)
- **ffmpeg** on your `PATH` (required for MP3 conversion)

Neither is needed to run the prebuilt Windows/macOS packages, which bundle
everything.

## Setup

```powershell
cd yt2mp3
pip install -r requirements.txt
```

### Installing ffmpeg (Windows)

ffmpeg is required. The easiest options:

```powershell
# Using winget
winget install Gyan.FFmpeg

# or using Chocolatey
choco install ffmpeg
```

After installing, **open a new terminal** so the updated `PATH` takes effect,
then verify:

```powershell
ffmpeg -version
```

### Installing ffmpeg (macOS)

```bash
brew install ffmpeg
```

Then verify with `ffmpeg -version`. (Only needed when running from source —
`build_macos.sh` downloads its own verified static build.)

## Running

Two interfaces are included — use whichever you prefer.

### Desktop GUI (Tkinter, no browser)

```powershell
python gui.py
```

A window opens where you can paste a URL, pick the MP3 quality and save
folder, and watch a progress bar. Tkinter ships with Python, so there's
nothing extra to install.

### Web app (browser)

```powershell
python app.py
```

Open http://127.0.0.1:5000 in your browser, paste a YouTube URL, and click
**Extract MP3**.

## Building the standalone apps

Both builds bundle `ffmpeg`, `ffprobe` and `node` alongside the executable, so
the shipped app needs no Python, Node, Homebrew or ffmpeg on the target machine.
`gui.py` prepends its own directory to `PATH` at startup, which is what makes
those co-located binaries discoverable.

> **PyInstaller cannot cross-compile.** Each platform's app must be built on
> that platform — a Mac build cannot be produced from Windows, or vice versa.

`--collect-all yt_dlp_ejs` is required on both platforms. yt-dlp's bundled
PyInstaller hook only collects that package's `.js` data files, and
`import yt_dlp_ejs` sits inside a `try`/`except`, so the module itself would
otherwise be silently dropped — and YouTube would then refuse to serve real
audio formats ("Requested format is not available").

### Windows

```powershell
python -m PyInstaller --noconfirm --clean --onefile --windowed --name yt2mp3 `
  --collect-all yt_dlp_ejs --collect-data yt_dlp gui.py
```

Then copy `yt2mp3.exe` next to `ffmpeg.exe`, `ffprobe.exe` and `node.exe` in
`yt2mp3-windows\` and zip that folder.

### macOS (Apple Silicon)

Run [`build_macos.sh`](build_macos.sh) **on an Apple Silicon Mac**:

```bash
chmod +x build_macos.sh
./build_macos.sh
```

It performs the whole pipeline: preflight checks, dependency download with
checksum verification, the PyInstaller build, bundling, signing and packaging
into `yt2mp3-macos.zip`.

- **Python must come from [python.org](https://www.python.org/downloads/macos/)**,
  not Apple's system `python3`. The system one ships Tk 8.5, which is buggy on
  macOS; the script aborts unless it finds Tk 8.6+ on an arm64 interpreter.
  Override the interpreter with `PYTHON=/usr/local/bin/python3 ./build_macos.sh`.
- Dependencies are **version-pinned and checksum-verified**: Node against
  nodejs.org's own `SHASUMS256.txt`, and the static ffmpeg/ffprobe against
  SHA-256 hashes pinned in the script. A mismatch aborts the build rather than
  bundling an unverified binary.
- The build is `--onedir` (not `--onefile`), the normal shape for a `.app`: it
  launches much faster and avoids re-extracting ~200 MB on every start.
- Binaries are copied into `yt2mp3.app/Contents/MacOS/`, which is what
  `dirname(sys.executable)` resolves to inside a bundle.
- The app is **ad-hoc signed** (`codesign -s -`), which is the minimum for
  Apple Silicon to run it at all, but it is *not* notarized — so Gatekeeper
  blocks the first launch. `README-macos.txt` documents the right-click → Open
  and `xattr -dr com.apple.quarantine` workarounds. Nested binaries are signed
  individually before the bundle is re-sealed, because `--deep` is deprecated
  and unreliable.
- Packaging uses `ditto`, not `zip`, to preserve the symlinks and metadata
  inside a `.app`.

This targets **arm64 only**. A `universal2` build would need a universal2
Python plus fat builds of every dependency; Intel Macs can still run from
source with `python gui.py`.

## How it works

| Endpoint | Purpose |
| --- | --- |
| `GET /` | Serves the web UI |
| `POST /api/convert` | Validates the URL and starts a background job |
| `GET /api/status/<job_id>` | Returns job progress/status (polled by the UI) |
| `GET /api/download/<job_id>` | Streams the finished MP3 as a download |

Finished files are written to a temporary directory
(`%TEMP%\yt2mp3_downloads`).

## Notes & disclaimer

- Only download content you have the right to. Respect YouTube's Terms of
  Service and applicable copyright law.
- This app is intended for local/personal use. For production you would want
  authentication, rate limiting, persistent job storage, and cleanup of old
  files.
