#!/usr/bin/env bash
# Builds the Linux AppImage of Zapada Studio from this checkout:
#   1. downloads the pinned sources (packaging/sources.json) in parallel, checking each sha256;
#   2. builds the native part in an ubuntu:22.04 container (packaging/linux/build-native.sh), once per output folder;
#   3. assembles the app folder (scripts/build-bundle.py) with the AI engine manifests;
#   4. adds the desktop entry, icon and AppStream metadata and packs it with appimagetool and the static type2 runtime.
#
#   scripts/build-appimage.sh <work folder> <engine manifests folder> [--rebuild-native]
#
# The AppImage ends in <work folder>/Zapada-Studio-<version>-x86_64.AppImage. Needs docker, uv and Python 3.12.
set -euo pipefail

REPOSITORY=$(cd "$(dirname "$0")/.." && pwd)
WORK=$(realpath -m "${1:?work folder}")
MANIFESTS=$(realpath "${2:?engine manifests folder (scripts/build-engine-manifests.py)}")
SOURCES=$WORK/sources
NATIVE=$WORK/native-linux
APPDIR=$WORK/AppDir
# ubuntu:22.04 pinned by digest (glibc 2.35).
BUILD_IMAGE=ubuntu@sha256:b000e69a50ff940390233025e7a337fb8469b509e2334fa4d018ac30f3e18cdb
PYTHON=${PYTHON:-python3}
VERSION=$("$PYTHON" -c "import tomllib; print(tomllib.load(open('$REPOSITORY/pyproject.toml', 'rb'))['project']['version'])")
DESKTOP_ID=io.github.ramirojoaquin.ZapadaStudio

mkdir -p "$WORK"
"$PYTHON" "$REPOSITORY/scripts/fetch-sources.py" "$SOURCES" --platform linux

if [ "${3:-}" = "--rebuild-native" ] || [ ! -x "$NATIVE/AppRun" ]; then
    docker run --rm -v "$WORK:/work" "$BUILD_IMAGE" rm -rf /work/native-linux
    mkdir -p "$NATIVE"
    docker run --rm -v "$SOURCES:/sources:ro" -v "$REPOSITORY/packaging:/packaging:ro" -v "$NATIVE:/out" \
        "$BUILD_IMAGE" bash /packaging/linux/build-native.sh
fi

"$PYTHON" "$REPOSITORY/scripts/build-bundle.py" "$APPDIR" --platform linux --sources "$SOURCES" --native "$NATIVE" \
    --manifests "$MANIFESTS" --python-platform x86_64-manylinux_2_34

install -m 755 "$NATIVE/AppRun" "$APPDIR/AppRun"
install -m 644 "$REPOSITORY/packaging/linux/$DESKTOP_ID.desktop" "$APPDIR/$DESKTOP_ID.desktop"
install -m 644 "$REPOSITORY/assets/zapada.svg" "$APPDIR/zapada.svg"
install -m 644 "$REPOSITORY/assets/brand/png/zapada-icon-256.png" "$APPDIR/.DirIcon"
install -D -m 644 "$REPOSITORY/packaging/linux/$DESKTOP_ID.metainfo.xml" \
    "$APPDIR/usr/share/metainfo/$DESKTOP_ID.appdata.xml"

OUTPUT="$WORK/Zapada-Studio-$VERSION-x86_64.AppImage"
chmod +x "$SOURCES/appimagetool-x86_64.AppImage"
# appimagetool is itself an AppImage: extract-and-run avoids needing FUSE on the build machine.
APPIMAGE_EXTRACT_AND_RUN=1 ARCH=x86_64 "$SOURCES/appimagetool-x86_64.AppImage" --no-appstream \
    --runtime-file "$SOURCES/runtime-x86_64" --comp zstd "$APPDIR" "$OUTPUT"
sha256sum "$OUTPUT" > "$OUTPUT.sha256"
ls -l "$OUTPUT"
