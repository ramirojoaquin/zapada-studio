#!/usr/bin/env bash
# Downloads nfpm (the .deb and .rpm packager, MIT) pinned by version and sha256 into a folder and prints its path:
#
#   scripts/install-nfpm.sh <folder>
#
# Version checked against https://github.com/goreleaser/nfpm/releases on 2026-12-13.
set -euo pipefail

VERSION=2.49.2
SHA256=494554fc9105c0bcea5c5e8e6cb9b4ac155ff5b22f27501c9e9e8d8803ca1c15
FOLDER=$(realpath -m "${1:?folder}")
ARCHIVE=nfpm_${VERSION}_Linux_x86_64.tar.gz

mkdir -p "$FOLDER"
curl -fsSL --retry 3 -o "$FOLDER/$ARCHIVE" "https://github.com/goreleaser/nfpm/releases/download/v$VERSION/$ARCHIVE"
echo "$SHA256  $FOLDER/$ARCHIVE" | sha256sum --check --status
tar -xzf "$FOLDER/$ARCHIVE" -C "$FOLDER" nfpm
rm "$FOLDER/$ARCHIVE"
echo "$FOLDER/nfpm"
