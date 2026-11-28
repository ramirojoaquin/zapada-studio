#!/usr/bin/env bash
# Instala el piano abierto de PianoLab: Salamander Grand Piano V3 (SFZ, CC-BY 3.0) en <ruta local> y el
# renderizador sfizz_render (BSD-2-Clause, compilado de las fuentes oficiales) en ~/.local/bin y libsfizz para el
# piano en vivo en ~/.local/lib. Es idempotente.
# Uso: scripts/install-piano-sound.sh   (necesita aria2c, cmake, ninja y g++)
set -euo pipefail

piano_root="${PIANO_LAB_PIANO_ROOT:-$HOME/zapada-data/piano}"
piano_dir="$piano_root/salamander-grand-piano-v3"
bin_dir="$HOME/.local/bin"

piano_url="https://archive.org/download/SalamanderGrandPianoV3/SalamanderGrandPianoV3_48khz24bit.tar.bz2"
piano_file="SalamanderGrandPianoV3_48khz24bit.tar.bz2"
# sha1 publicado por archive.org en los metadatos del ítem; el sha256 es propio (el autor no publica uno).
piano_sha1="90dfa11fa1f812a1cd956f38e66bc82820c918aa"
piano_sha256="04a4442f2432d846f7a6aaf7156e83e06a84342f4d7475e6e070587b3b28ef21"

sfizz_version="1.2.3"
sfizz_url="https://github.com/sfztools/sfizz/releases/download/$sfizz_version/sfizz-$sfizz_version.tar.gz"
sfizz_file="sfizz-$sfizz_version.tar.gz"
# sha256 propio: el proyecto no publica uno.
sfizz_sha256="a9339eac7620d7f0f6b44bdfe860680fab73e66efad4b5f15b21198dd9436822"

download() { # url archivo carpeta: en 16 conexiones y en una carpeta propia
  aria2c -x16 -s16 -k4M --file-allocation=none --auto-file-renaming=false --allow-overwrite=true \
    -d "$3" -o "$2" "$1"
}

verify() { # archivo algoritmo digest
  local actual
  actual=$("$2"sum "$1" | cut -d' ' -f1)
  [ "$actual" = "$3" ] || { echo "Digest $2 distinto en $1: $actual" >&2; exit 1; }
}

mkdir -p "$piano_root" "$bin_dir"

if [ -f "$piano_dir/SalamanderGrandPianoV3.sfz" ]; then
  echo "Piano ya instalado en $piano_dir"
else
  work=$(mktemp -d "$piano_root/.download-salamander.XXXXXX")
  download "$piano_url" "$piano_file" "$work"
  verify "$work/$piano_file" sha1 "$piano_sha1"
  verify "$work/$piano_file" sha256 "$piano_sha256"
  rm -rf "$piano_dir.partial"
  mkdir -p "$piano_dir.partial"
  tar -xjf "$work/$piano_file" -C "$piano_dir.partial" --strip-components=1
  mv "$piano_dir.partial" "$piano_dir"
  rm -rf "$work"
fi

if [ -x "$bin_dir/sfizz_render" ]; then
  echo "sfizz_render ya instalado en $bin_dir"
else
  work=$(mktemp -d "$piano_root/.build-sfizz.XXXXXX")
  download "$sfizz_url" "$sfizz_file" "$work"
  verify "$work/$sfizz_file" sha256 "$sfizz_sha256"
  tar -xzf "$work/$sfizz_file" -C "$work"
  cmake -S "$work/sfizz-$sfizz_version" -B "$work/build" -G Ninja -DCMAKE_BUILD_TYPE=Release \
    -DSFIZZ_JACK=OFF -DSFIZZ_RENDER=ON -DSFIZZ_LV2=OFF -DSFIZZ_VST=OFF -DSFIZZ_PUREDATA=OFF \
    -DSFIZZ_TESTS=OFF -DSFIZZ_SHARED=OFF
  cmake --build "$work/build" -j"$(nproc)"
  install -m755 "$work/build/library/bin/sfizz_render" "$bin_dir/sfizz_render"
  rm -rf "$work"
fi

# libsfizz compartida para el piano en vivo de la app (la carga por ctypes; PIANO_LAB_LIBSFIZZ apunta a otra).
lib_dir="$HOME/.local/lib"
if [ -f "$lib_dir/libsfizz.so.$sfizz_version" ]; then
  echo "libsfizz ya instalada en $lib_dir"
else
  mkdir -p "$lib_dir"
  work=$(mktemp -d "$piano_root/.build-libsfizz.XXXXXX")
  download "$sfizz_url" "$sfizz_file" "$work"
  verify "$work/$sfizz_file" sha256 "$sfizz_sha256"
  tar -xzf "$work/$sfizz_file" -C "$work"
  cmake -S "$work/sfizz-$sfizz_version" -B "$work/build" -G Ninja -DCMAKE_BUILD_TYPE=Release \
    -DSFIZZ_JACK=OFF -DSFIZZ_RENDER=OFF -DSFIZZ_LV2=OFF -DSFIZZ_VST=OFF -DSFIZZ_PUREDATA=OFF \
    -DSFIZZ_TESTS=OFF -DSFIZZ_SHARED=ON
  cmake --build "$work/build" --target sfizz_shared -j"$(nproc)"
  install -m644 "$work/build/library/lib/libsfizz.so.$sfizz_version" "$lib_dir/libsfizz.so.$sfizz_version"
  ln -sf "libsfizz.so.$sfizz_version" "$lib_dir/libsfizz.so.1"
  rm -rf "$work"
fi

echo "Listo: $piano_dir/SalamanderGrandPianoV3.sfz, $bin_dir/sfizz_render y $lib_dir/libsfizz.so.1"
