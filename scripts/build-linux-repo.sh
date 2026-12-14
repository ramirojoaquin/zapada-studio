#!/usr/bin/env bash
# Builds the APT and DNF repository of Zapada Studio from the packages of one release:
#
#   scripts/build-linux-repo.sh <packages folder> <output folder> <release tag>
#
# The output folder is the tree that https://zapada.studio/linux/ serves (and what linux-repo.tar.gz carries):
#   apt/dists/stable/...             signed Release, InRelease, Release.gpg and Packages (APT)
#   rpm/repodata/...                 repomd.xml with its signature, whose package locations point to the release
#   zapada-archive-keyring.{asc,gpg,deb}, zapada.sources, zapada.repo, README.txt
# The packages are not in it: APT asks for apt/pool/<tag>/<file> (the web server redirects to the GitHub release
# asset) and DNF reads the release address from xml:base. Signs with the private key in LINUX_REPO_GPG_KEY
# (armored, no passphrase); without it the metadata is left unsigned. Needs apt-ftparchive, createrepo_c, gpg and nfpm.
set -euo pipefail

REPOSITORY=$(cd "$(dirname "$0")/.." && pwd)
PACKAGES=$(realpath "${1:?packages folder}")
OUTPUT=$(realpath -m "${2:?output folder}")
TAG=${3:?release tag}
NFPM=${NFPM:-nfpm}
RELEASE_URL=${RELEASE_URL:-https://github.com/ramirojoaquin/zapada-studio/releases/download/$TAG}
LINUX=$REPOSITORY/packaging/linux
SCRATCH=$(mktemp -d)
export GNUPGHOME=$SCRATCH/gnupg
trap 'rm -rf "$SCRATCH"' EXIT

mkdir -p "$GNUPGHOME" && chmod 700 "$GNUPGHOME"
rm -rf "$OUTPUT" && mkdir -p "$OUTPUT/apt" "$OUTPUT/rpm"

if [ -n "${LINUX_REPO_GPG_KEY:-}" ]; then
    printf '%s\n' "$LINUX_REPO_GPG_KEY" | gpg --batch --quiet --import
    SIGNING_KEY=$(gpg --batch --list-secret-keys --with-colons | awk -F: '/^fpr/{print $10; exit}')
    sign() { gpg --batch --yes --pinentry-mode loopback --passphrase '' --local-user "$SIGNING_KEY" "$@"; }
else
    echo "::warning::LINUX_REPO_GPG_KEY is not set: the repository metadata is not signed."
    sign() { return 0; }
fi

# The public key, armored for DNF and binary for APT's Signed-By.
cp "$LINUX/zapada-archive-keyring.asc" "$OUTPUT/zapada-archive-keyring.asc"
gpg --batch --dearmor < "$LINUX/zapada-archive-keyring.asc" > "$OUTPUT/zapada-archive-keyring.gpg"
cp "$LINUX/repo/zapada.sources" "$LINUX/repo/zapada.repo" "$LINUX/repo/README.txt" "$OUTPUT/"
KEYRING="$OUTPUT/zapada-archive-keyring.gpg" SOURCES="$LINUX/repo/zapada.sources" \
    envsubst '$KEYRING $SOURCES' < "$LINUX/nfpm-keyring.yaml" > "$SCRATCH/nfpm-keyring.yaml"
"$NFPM" package --config "$SCRATCH/nfpm-keyring.yaml" --packager deb --target "$OUTPUT/zapada-archive-keyring.deb"

# APT: Packages is made over a pool with the real files, which stays out of the output.
POOL=$SCRATCH/apt
mkdir -p "$POOL/pool/$TAG" "$OUTPUT/apt/dists/stable/main/binary-amd64"
cp "$PACKAGES"/Zapada-Studio-*-x86_64.deb "$POOL/pool/$TAG/"
(cd "$POOL" && apt-ftparchive packages pool) > "$OUTPUT/apt/dists/stable/main/binary-amd64/Packages"
gzip -9nk "$OUTPUT/apt/dists/stable/main/binary-amd64/Packages"
(cd "$OUTPUT/apt/dists/stable" && apt-ftparchive \
    -o APT::FTPArchive::Release::Origin=Zapada \
    -o APT::FTPArchive::Release::Label="Zapada Studio" \
    -o APT::FTPArchive::Release::Suite=stable \
    -o APT::FTPArchive::Release::Codename=stable \
    -o APT::FTPArchive::Release::Architectures=amd64 \
    -o APT::FTPArchive::Release::Components=main \
    -o APT::FTPArchive::Release::Description="Zapada Studio packages (the files are served by GitHub Releases)" \
    release .) > "$SCRATCH/Release"
mv "$SCRATCH/Release" "$OUTPUT/apt/dists/stable/Release"
sign --armor --detach-sign --output "$OUTPUT/apt/dists/stable/Release.gpg" "$OUTPUT/apt/dists/stable/Release"
sign --clearsign --output "$OUTPUT/apt/dists/stable/InRelease" "$OUTPUT/apt/dists/stable/Release"

# DNF: the metadata describes the .rpm where it really is, the release assets, through xml:base.
mkdir -p "$SCRATCH/rpm"
cp "$PACKAGES"/Zapada-Studio-*-x86_64.rpm "$SCRATCH/rpm/"
createrepo_c --quiet --baseurl "$RELEASE_URL/" --outputdir "$OUTPUT/rpm" "$SCRATCH/rpm"
sign --armor --detach-sign --output "$OUTPUT/rpm/repodata/repomd.xml.asc" "$OUTPUT/rpm/repodata/repomd.xml"

find "$OUTPUT" -type f | sort
