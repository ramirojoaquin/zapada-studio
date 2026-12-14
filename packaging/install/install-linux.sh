#!/bin/sh
# One-line install of Zapada Studio on Linux (x86_64):
#   curl -fsSL https://github.com/ramirojoaquin/zapada-studio/releases/latest/download/install-linux.sh | sh
# Downloads the newest AppImage to ~/.local/bin, checks its sha256 against latest.json, makes it executable and adds
# it to the applications menu. Without FUSE (fusermount) it is set to run extracted. Nothing outside your home.
set -eu

RELEASES=${ZAPADA_RELEASES_URL:-https://github.com/ramirojoaquin/zapada-studio/releases/latest/download}
TARGET_DIR="${XDG_BIN_HOME:-$HOME/.local/bin}"
TARGET="$TARGET_DIR/Zapada-Studio.AppImage"

[ "$(uname -m)" = "x86_64" ] || { echo "Zapada Studio for Linux needs an x86_64 computer." >&2; exit 1; }
LATEST=$(curl -fsSL "$RELEASES/latest.json")
# latest.json writes each installer on its own line: {"key": "linux-x86_64", "url": ..., "sha256": ..., "size": ...}
LINE=$(printf '%s\n' "$LATEST" | grep '"key": "linux-x86_64"')
URL=$(printf '%s' "$LINE" | sed 's/.*"url": "\([^"]*\)".*/\1/')
SHA256=$(printf '%s' "$LINE" | sed 's/.*"sha256": "\([0-9a-f]*\)".*/\1/')
VERSION=$(printf '%s\n' "$LATEST" | sed -n 's/.*"version": "\([^"]*\)".*/\1/p' | head -n 1)

mkdir -p "$TARGET_DIR"
echo "Downloading Zapada Studio $VERSION..."
curl -fL --retry 3 --progress-bar -o "$TARGET.part" "$URL"
echo "$SHA256  $TARGET.part" | sha256sum -c --quiet - || { rm -f "$TARGET.part"; echo "The download is damaged." >&2; exit 1; }
chmod +x "$TARGET.part"
mv "$TARGET.part" "$TARGET"

if ! command -v fusermount3 >/dev/null 2>&1 && ! command -v fusermount >/dev/null 2>&1; then
    export APPIMAGE_EXTRACT_AND_RUN=1
    echo "This system has no FUSE: Zapada Studio will run extracted (it starts a little slower)."
fi
"$TARGET" --cli install-desktop
echo "Zapada Studio $VERSION is installed in $TARGET and in the applications menu."
