#!/usr/bin/env bash
# Builds the .deb and the .rpm of Zapada Studio (x86_64) with nfpm from the app folder that build-appimage.sh made:
#
#   scripts/build-linux-packages.sh <app folder (<work>/AppDir)> <output folder>
#
# Ends in <output>/Zapada-Studio-<version>-x86_64.deb and .rpm. The .rpm is signed with the private key in
# LINUX_REPO_GPG_KEY (armored) when the variable is set, unsigned otherwise. Needs nfpm in PATH (or NFPM) and Python.
set -euo pipefail

REPOSITORY=$(cd "$(dirname "$0")/.." && pwd)
APPDIR=$(realpath "${1:?app folder (<work>/AppDir)}")
OUTPUT=$(realpath -m "${2:?output folder}")
PYTHON=${PYTHON:-python3}
NFPM=${NFPM:-nfpm}
VERSION=$("$PYTHON" "$REPOSITORY/scripts/check-release-version.py")
SCRATCH=$(mktemp -d)
trap 'rm -rf "$SCRATCH"' EXIT

mkdir -p "$OUTPUT"
export VERSION APPDIR RPM_KEY_FILE=""
if [ -n "${LINUX_REPO_GPG_KEY:-}" ]; then
    (umask 077 && printf '%s\n' "$LINUX_REPO_GPG_KEY" > "$SCRATCH/signing-key.asc")
    RPM_KEY_FILE="$SCRATCH/signing-key.asc"
else
    echo "::warning::LINUX_REPO_GPG_KEY is not set: the .rpm is not signed."
fi

# The marker tells the app which package manager updates it (zapada.runtime.update_install.system_package_manager).
for format in deb rpm; do
    case $format in deb) manager=apt ;; rpm) manager=dnf ;; esac
    export PACKAGE_MARKER="$SCRATCH/system-package-$format"
    echo "$manager" > "$PACKAGE_MARKER"
    # nfpm does not expand variables in the file paths, so the configuration is filled in first.
    envsubst '$VERSION $APPDIR $PACKAGE_MARKER $RPM_KEY_FILE' < "$REPOSITORY/packaging/linux/nfpm.yaml" > "$SCRATCH/nfpm.yaml"
    "$NFPM" package --config "$SCRATCH/nfpm.yaml" --packager "$format" \
        --target "$OUTPUT/Zapada-Studio-$VERSION-x86_64.$format"
done
ls -l "$OUTPUT"
