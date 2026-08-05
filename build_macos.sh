#!/bin/bash
#
# Build yt2mp3.app for macOS (Apple Silicon / arm64).
#
# Produces a fully self-contained yt2mp3-macos.zip containing yt2mp3.app with
# ffmpeg, ffprobe and node bundled inside, so the app needs no Python, Node,
# Homebrew or ffmpeg installed on the target machine.
#
# Run this ON a Mac -- PyInstaller cannot cross-compile, so the Windows build
# machine cannot produce this artifact.
#
#   chmod +x build_macos.sh && ./build_macos.sh
#
set -euo pipefail

APP_NAME="yt2mp3"
BUNDLE_ID="net.yt2mp3.app"
STAGE_DIR="yt2mp3-macos"
OUT_ZIP="yt2mp3-macos.zip"

# Pinned dependency versions. Bump deliberately, and update the ffmpeg
# checksums below to match the new build (they are published next to the zips).
NODE_VERSION="22.18.0"
FFMPEG_BUILD="1785661721_N-125892-g406c5a37aa"
FFMPEG_BASE="https://ffmpeg.martin-riedl.de/download/macos/arm64/${FFMPEG_BUILD}"
FFMPEG_SHA256="2d96af0e28b81d5215d8b9a6dec4e751b5b97408205ccfae5760084fa107d936"
FFPROBE_SHA256="0e60dca1df67bffc0b232d54e9833de3508787af6822aec60233dd4f2687645e"

VENDOR_DIR="vendor/macos-arm64"

say()  { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }
warn() { printf '\033[1;33m[warn] %s\033[0m\n' "$*"; }
die()  { printf '\033[1;31m[error] %s\033[0m\n' "$*" >&2; exit 1; }

# ---------------------------------------------------------------- preflight --
say "Checking the build machine"

[ "$(uname -s)" = "Darwin" ] || die "This script must run on macOS."
if [ "$(uname -m)" != "arm64" ]; then
    die "Expected an Apple Silicon (arm64) Mac; found $(uname -m).
This script pins arm64 ffmpeg/node binaries, so the resulting app would not run."
fi

command -v curl     >/dev/null || die "curl is required."
command -v shasum   >/dev/null || die "shasum is required."
command -v ditto    >/dev/null || die "ditto is required."
command -v codesign >/dev/null || die "codesign is required (install Xcode command line tools:
  xcode-select --install)"

PYTHON="${PYTHON:-python3}"
command -v "$PYTHON" >/dev/null || die "'$PYTHON' not found. Install Python 3.11+ from python.org."

# Tk 8.5 (shipped with Apple's system Python) has long-standing crash and
# rendering bugs on macOS. The python.org installers bundle Tk 8.6.
TK_VERSION="$("$PYTHON" -c 'import tkinter; print(tkinter.TkVersion)' 2>/dev/null || true)"
[ -n "$TK_VERSION" ] || die "'$PYTHON' has no working tkinter.
Install Python from https://www.python.org/downloads/macos/ (its installer includes Tk 8.6),
then re-run with:  PYTHON=/usr/local/bin/python3 ./build_macos.sh"
case "$TK_VERSION" in
    8.6|8.7|9.*) : ;;
    *) die "Tk $TK_VERSION is too old (need 8.6+). You are probably using Apple's system Python.
Install Python from python.org and re-run with PYTHON=<that python3> ./build_macos.sh" ;;
esac

PY_ARCH="$("$PYTHON" -c 'import platform; print(platform.machine())')"
[ "$PY_ARCH" = "arm64" ] || die "'$PYTHON' is $PY_ARCH, not arm64.
Install the arm64 (or universal2) build of Python from python.org."

echo "python : $("$PYTHON" -c 'import sys; print(sys.version.split()[0], sys.executable)')"
echo "tk     : $TK_VERSION"
echo "arch   : $PY_ARCH"

# ------------------------------------------------------------ python deps ---
say "Installing build dependencies"
# yt-dlp-ejs is required to solve YouTube's JS "n challenge"; without it
# YouTube refuses to serve real audio formats.
"$PYTHON" -m pip install --upgrade pip >/dev/null
"$PYTHON" -m pip install --upgrade yt-dlp yt-dlp-ejs pyinstaller

# ------------------------------------------------------ vendored binaries ---
mkdir -p "$VENDOR_DIR"

verify() {  # verify <file> <expected-sha256>
    echo "$2  $1" | shasum -a 256 -c - >/dev/null \
        || die "Checksum mismatch for $1 -- refusing to bundle it."
    echo "  checksum OK: $(basename "$1")"
}

if [ ! -x "$VENDOR_DIR/node" ]; then
    say "Downloading Node ${NODE_VERSION} (darwin-arm64)"
    NODE_TGZ="node-v${NODE_VERSION}-darwin-arm64.tar.gz"
    (
        cd "$VENDOR_DIR"
        curl -fL --retry 3 -o "$NODE_TGZ" \
            "https://nodejs.org/dist/v${NODE_VERSION}/${NODE_TGZ}"
        # Verify against Node's own published checksum file.
        curl -fL --retry 3 -o SHASUMS256.txt \
            "https://nodejs.org/dist/v${NODE_VERSION}/SHASUMS256.txt"
        grep " ${NODE_TGZ}\$" SHASUMS256.txt | shasum -a 256 -c - \
            || { echo "Node checksum mismatch" >&2; exit 1; }
        tar -xzf "$NODE_TGZ"
        mv "node-v${NODE_VERSION}-darwin-arm64/bin/node" node
        rm -rf "node-v${NODE_VERSION}-darwin-arm64" "$NODE_TGZ" SHASUMS256.txt
    )
    chmod +x "$VENDOR_DIR/node"
else
    echo "node already vendored, skipping download"
fi

if [ ! -x "$VENDOR_DIR/ffmpeg" ] || [ ! -x "$VENDOR_DIR/ffprobe" ]; then
    say "Downloading static ffmpeg + ffprobe (arm64)"
    (
        cd "$VENDOR_DIR"
        curl -fL --retry 3 -o ffmpeg.zip  "${FFMPEG_BASE}/ffmpeg.zip"
        curl -fL --retry 3 -o ffprobe.zip "${FFMPEG_BASE}/ffprobe.zip"
        verify ffmpeg.zip  "$FFMPEG_SHA256"
        verify ffprobe.zip "$FFPROBE_SHA256"
        unzip -oq ffmpeg.zip
        unzip -oq ffprobe.zip
        rm -f ffmpeg.zip ffprobe.zip
    )
    chmod +x "$VENDOR_DIR/ffmpeg" "$VENDOR_DIR/ffprobe"
    # Downloaded binaries carry a quarantine flag that would block execution.
    xattr -dr com.apple.quarantine "$VENDOR_DIR" 2>/dev/null || true
else
    echo "ffmpeg/ffprobe already vendored, skipping download"
fi

for b in node ffmpeg ffprobe; do
    [ -x "$VENDOR_DIR/$b" ] || die "$VENDOR_DIR/$b missing or not executable."
done

# ------------------------------------------------------------------ build ---
say "Building $APP_NAME.app with PyInstaller"
rm -rf build dist "$APP_NAME.spec"

# --collect-all yt_dlp_ejs is REQUIRED: yt-dlp's bundled PyInstaller hook only
# collects the package's .js data files, and `import yt_dlp_ejs` sits inside a
# try/except, so the module itself would otherwise be dropped from the bundle.
# --onedir (not --onefile) is the normal shape for a .app: it launches far
# faster and avoids re-extracting ~200 MB of binaries on every start.
"$PYTHON" -m PyInstaller \
    --noconfirm --clean --onedir --windowed \
    --name "$APP_NAME" \
    --osx-bundle-identifier "$BUNDLE_ID" \
    --collect-all yt_dlp_ejs \
    --collect-data yt_dlp \
    gui.py

APP="dist/${APP_NAME}.app"
[ -d "$APP" ] || die "PyInstaller did not produce $APP"

# ------------------------------------------------------ bundle the binaries --
say "Bundling ffmpeg, ffprobe and node into the app"
# gui.py prepends its own directory to PATH at startup, and inside a .app that
# directory is Contents/MacOS -- so binaries placed here are found automatically.
MACOS_DIR="$APP/Contents/MacOS"
cp "$VENDOR_DIR/ffmpeg" "$VENDOR_DIR/ffprobe" "$VENDOR_DIR/node" "$MACOS_DIR/"
chmod +x "$MACOS_DIR/ffmpeg" "$MACOS_DIR/ffprobe" "$MACOS_DIR/node"

# --------------------------------------------------------------- codesign ---
say "Ad-hoc signing"
# On Apple Silicon every executable needs at least an ad-hoc signature to run.
# Sign the binaries we added first, then re-seal the bundle: copying files in
# invalidates the signature PyInstaller applied. `--deep` is deprecated and
# unreliable, so the nested binaries are signed explicitly instead.
for b in ffmpeg ffprobe node; do
    codesign --force --sign - --timestamp=none "$MACOS_DIR/$b"
done
codesign --force --sign - --timestamp=none "$APP"
codesign --verify --verbose=2 "$APP" || warn "Bundle verification reported issues."

# ------------------------------------------------------------- smoke test ---
say "Smoke-testing the bundled binaries"
"$MACOS_DIR/ffmpeg" -version | head -n 1
"$MACOS_DIR/ffprobe" -version | head -n 1
echo "node $("$MACOS_DIR/node" -v)"

# ---------------------------------------------------------------- package ---
say "Packaging $OUT_ZIP"
rm -rf "$STAGE_DIR" "$OUT_ZIP"
mkdir -p "$STAGE_DIR"
cp -R "$APP" "$STAGE_DIR/"
if [ -f README-macos.txt ]; then
    cp README-macos.txt "$STAGE_DIR/README.txt"
else
    warn "README-macos.txt not found; packaging without a README."
fi

# ditto, not zip: it preserves the symlinks and metadata inside a .app bundle.
ditto -c -k --sequesterRsrc --keepParent "$STAGE_DIR" "$OUT_ZIP"

# Build artifacts are not part of the deliverable.
rm -rf build "$APP_NAME.spec"

say "Done"
echo "Bundle : $APP"
echo "Zip    : $OUT_ZIP ($(du -h "$OUT_ZIP" | cut -f1))"
echo
echo "The app is ad-hoc signed but NOT notarized, so on first launch macOS will"
echo "refuse it. Right-click yt2mp3.app -> Open -> Open, or run:"
echo "    xattr -dr com.apple.quarantine /path/to/yt2mp3.app"
