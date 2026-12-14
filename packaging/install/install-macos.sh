#!/bin/sh
# One-line install of Zapada Studio on macOS (Apple Silicon):
#   curl -fsSL https://github.com/ramirojoaquin/zapada-studio/releases/latest/download/install-macos.sh | sh
# Downloads the newest .dmg with curl (so macOS does not mark it as downloaded from the internet and does not ask to
# "Open Anyway"), checks its sha256 against latest.json and copies the app to /Applications (or ~/Applications).
set -eu

RELEASES=${ZAPADA_RELEASES_URL:-https://github.com/ramirojoaquin/zapada-studio/releases/latest/download}
[ "$(uname -m)" = "arm64" ] || { echo "Zapada Studio for macOS needs a Mac with Apple Silicon (M1 or newer)." >&2; exit 1; }
LATEST=$(curl -fsSL "$RELEASES/latest.json")
LINE=$(printf '%s\n' "$LATEST" | grep '"key": "macos-arm64"')
URL=$(printf '%s' "$LINE" | sed 's/.*"url": "\([^"]*\)".*/\1/')
SHA256=$(printf '%s' "$LINE" | sed 's/.*"sha256": "\([0-9a-f]*\)".*/\1/')
VERSION=$(printf '%s\n' "$LATEST" | sed -n 's/.*"version": "\([^"]*\)".*/\1/p' | head -n 1)

WORK=$(mktemp -d)
trap 'hdiutil detach -quiet "$WORK/volume" 2>/dev/null || true; rm -rf "$WORK"' EXIT
echo "Downloading Zapada Studio $VERSION..."
curl -fL --retry 3 --progress-bar -o "$WORK/zapada.dmg" "$URL"
echo "$SHA256  $WORK/zapada.dmg" | shasum -a 256 -c --quiet - || { echo "The download is damaged." >&2; exit 1; }
hdiutil attach -quiet -nobrowse -mountpoint "$WORK/volume" "$WORK/zapada.dmg"
DESTINATION=/Applications
[ -w "$DESTINATION" ] || { DESTINATION="$HOME/Applications"; mkdir -p "$DESTINATION"; }
rm -rf "$DESTINATION/Zapada Studio.app"
ditto "$WORK/volume/Zapada Studio.app" "$DESTINATION/Zapada Studio.app"
echo "Zapada Studio $VERSION is installed in $DESTINATION. Open it from Launchpad or Applications."
