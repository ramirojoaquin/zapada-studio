#!/usr/bin/env bash
# Builds the native part of the Linux bundle inside an ubuntu:22.04 container (glibc 2.35: the highest GLIBC symbol
# the AppImage requires is GLIBC_2.35, so it runs on glibc 2.35 or newer): libplacebo, libmpv, zapada-stretch (the pitch
# and tempo engine, from native/stretch), sfizz, FluidSynth, PortAudio and the launcher, plus the FFmpeg shared build.
# Every media library is LGPL: mpv is built with -Dgpl=false, FFmpeg is the LGPL build (no GPL parts, no x264) and
# nothing links a GPL library; the end of this script fails the build if that stops being true. Every library ends in
# /out/lib with RUNPATH $ORIGIN and every program in /out/bin with RUNPATH $ORIGIN/../lib.
#
#   docker run --rm -v <cache>:/sources:ro -v <repo>/packaging:/packaging:ro -v <repo>/native:/native:ro \
#       -v <out>:/out ubuntu:22.04 bash /packaging/linux/build-native.sh
#
# /sources holds the files of packaging/sources.json (scripts/fetch-sources.py already checked their sha256).
set -euo pipefail

SOURCES=/sources
OUT=/out
PREFIX=/opt/native
JOBS=${JOBS:-$(nproc)}
export DEBIAN_FRONTEND=noninteractive

apt-get update -qq
apt-get install -y -qq --no-install-recommends \
    build-essential cmake pkg-config ninja-build python3-pip python3-venv xz-utils bzip2 ca-certificates file \
    patchelf nasm libass-dev libfreetype-dev libfribidi-dev libharfbuzz-dev libfontconfig-dev \
    libpulse-dev libasound2-dev libsndfile1-dev libegl-dev libgl-dev libvulkan-dev libluajit-5.1-dev zlib1g-dev

python3 -m venv /opt/build-tools
# libvulkan-dev only for its headers: libplacebo includes them even with Vulkan disabled.
# Meson from PyPI: mpv 0.42 needs a newer one than Ubuntu 22.04's. glad2 and jinja2 generate libplacebo's GL loader.
/opt/build-tools/bin/pip install --quiet --only-binary=:all: --require-hashes -r /packaging/linux/build-tools.txt
export PATH=/opt/build-tools/bin:$PATH

mkdir -p /build "$PREFIX/lib" "$PREFIX/bin" "$OUT/lib" "$OUT/bin"
cd /build
for archive in mpv-0.42.0.tar.gz libplacebo-7.387.0.tar.gz sfizz-1.2.3.tar.gz fluidsynth-2.6.3.tar.gz \
               portaudio-19.7.0.tar.gz; do
    tar xf "$SOURCES/$archive"
done
mkdir ffmpeg && tar xf "$SOURCES/ffmpeg-linux.tar.xz" -C ffmpeg --strip-components=1
mkdir python && tar xf "$SOURCES/python-linux.tar.gz" -C python --strip-components=1

# FFmpeg: the shared build goes into the prefix with its pkg-config files pointing there.
cp -a ffmpeg/include ffmpeg/lib "$PREFIX/"
sed -i "s|^prefix=.*|prefix=$PREFIX|" "$PREFIX"/lib/pkgconfig/*.pc
export PKG_CONFIG_PATH="$PREFIX/lib/pkgconfig:$PREFIX/lib/x86_64-linux-gnu/pkgconfig"
export LD_LIBRARY_PATH="$PREFIX/lib:$PREFIX/lib/x86_64-linux-gnu"

meson_build() {
    local folder=$1; shift
    meson setup "$folder/build" "$folder" --prefix="$PREFIX" --libdir=lib --buildtype=release "$@"
    ninja -C "$folder/build" -j "$JOBS" install
}

meson_build libplacebo-7.387.0 -Dvulkan=disabled -Dopengl=enabled -Dd3d11=disabled -Dshaderc=disabled \
    -Dglslang=disabled -Dlcms=disabled -Ddovi=disabled -Dlibdovi=disabled -Dxxhash=disabled -Dunwind=disabled \
    -Ddemos=false -Dtests=false

# Lua because the app sets osc and ytdl, options that only exist with it. -Dgpl=false makes the LGPL-2.1-or-later
# build: it refuses the GPL-only parts (X11, CD, DVD and DVB input, JACK, OSS, libcaca, Direct3D), none of which the
# app uses (it draws through the render API and plays through PulseAudio or ALSA). The GPL time-stretch library is off by name
# so an installed copy is never picked up.
meson_build mpv-0.42.0 -Dgpl=false -Drubberband=disabled -Dlibmpv=true -Dcplayer=false -Dlua=luajit -Djavascript=disabled -Dmanpage-build=disabled \
    -Dhtml-build=disabled -Dpdf-build=disabled -Dvulkan=disabled -Dx11=disabled -Dwayland=disabled -Ddrm=disabled \
    -Dgbm=disabled -Dvaapi=disabled -Dvdpau=disabled -Dlibarchive=disabled -Dcdda=disabled -Ddvdnav=disabled \
    -Dlibbluray=disabled -Duchardet=disabled -Dlcms2=disabled -Dzimg=disabled \
    -Djack=disabled -Dsdl2-audio=disabled -Dopenal=disabled -Dpulse=enabled -Dpipewire=disabled -Dalsa=enabled \
    -Dgl=enabled -Degl=enabled

cmake -S portaudio-19.7.0 -B portaudio-19.7.0/build -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$PREFIX" \
    -DCMAKE_INSTALL_LIBDIR=lib -DPA_USE_JACK=OFF -DPA_USE_ALSA=ON -DPA_BUILD_SHARED=ON -DPA_BUILD_STATIC=OFF
ninja -C portaudio-19.7.0/build install

cmake -S fluidsynth-2.6.3 -B fluidsynth-2.6.3/build -G Ninja -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_INSTALL_PREFIX="$PREFIX" -DCMAKE_INSTALL_LIBDIR=lib -Denable-libsndfile=ON -Denable-pulseaudio=ON \
    -Denable-alsa=ON -Denable-jack=OFF -Denable-pipewire=OFF -Denable-sdl3=OFF -Denable-readline=OFF \
    -Denable-dbus=OFF -Denable-libinstpatch=OFF -Denable-lash=OFF -Denable-ladspa=OFF -Denable-systemd=OFF \
    -Denable-openmp=OFF -Denable-ipv6=OFF -Denable-network=OFF -Denable-portaudio=OFF
ninja -C fluidsynth-2.6.3/build install

cmake -S sfizz-1.2.3 -B sfizz-1.2.3/build -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$PREFIX" \
    -DCMAKE_INSTALL_LIBDIR=lib -DSFIZZ_JACK=OFF -DSFIZZ_RENDER=ON -DSFIZZ_SHARED=ON -DSFIZZ_LV2=OFF \
    -DSFIZZ_LV2_UI=OFF -DSFIZZ_VST=OFF -DSFIZZ_AU=OFF -DSFIZZ_PUREDATA=OFF -DSFIZZ_DEMOS=OFF -DSFIZZ_DEVTOOLS=OFF \
    -DSFIZZ_TESTS=OFF -DSFIZZ_BENCHMARKS=OFF
# sfizz's install target does not build its shared library first: build both targets and copy them.
ninja -C sfizz-1.2.3/build sfizz_shared sfizz_render
cp -a sfizz-1.2.3/build/library/lib/libsfizz.so* "$PREFIX/lib/"
cp sfizz-1.2.3/build/library/bin/sfizz_render "$PREFIX/bin/"

# The pitch and tempo engine (Signalsmith Stretch, header only, vendored in native/stretch).
cmake -S /native/stretch -B /build/stretch -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$PREFIX"
ninja -C /build/stretch install

# The launcher, against the embedded Python.
gcc -O2 -o "$OUT/AppRun" /packaging/launcher/launcher.c -I python/include/python3.12 -L python/lib -lpython3.12 \
    -Wl,-rpath,'$ORIGIN/python/lib'

# The libraries the app loads, and everything they need that a desktop does not already have. What the AppImage
# excludelist names (libc, libGL, libEGL, libX11, libasound, libfontconfig, libfreetype...) stays on the system: every
# Linux desktop installs it, and a bundled copy would break there. libasound is the clearest case: the system's ALSA
# loads its own plugins (the PipeWire and PulseAudio bridges) and configuration from the distribution's paths, so a
# copy built on Ubuntu 22.04 finds no sound server on Fedora. Minimal containers lack these libraries; the release
# self-test installs the ones a desktop has (.github/workflows/release.yml) instead of bundling them.
EXCLUDED='^(linux-vdso|libc\.so|libm\.so|libmvec\.so|libdl\.so|librt\.so|libpthread\.so|ld-linux|libresolv\.so|libutil\.so|libGL|libEGL|libGLX|libGLdispatch|libOpenGL|libdrm|libgbm|libX|libxcb|libwayland|libasound\.so|libfontconfig|libfreetype|libharfbuzz\.so|libz\.so|libexpat|libgcc_s|libstdc\+\+|libuuid|libdbus|libglib|libgobject|libgthread|libgio|libsystemd|libudev|libcom_err|libgpg-error|libselinux|libpcre)'
collect() {
    local binary=$1
    ldd "$binary" | awk '/=> \//{print $1" "$3}' | while read -r name path; do
        if ! [[ $name =~ $EXCLUDED ]] && [ ! -e "$OUT/lib/$name" ]; then
            cp -L "$path" "$OUT/lib/$name"
            collect "$OUT/lib/$name"
        fi
    done
}
for library in libmpv.so.2 libzapada-stretch.so libsfizz.so.1 libfluidsynth.so.3 libportaudio.so; do
    cp -L "$PREFIX/lib/$library" "$OUT/lib/$library"
    collect "$OUT/lib/$library"
done
for program in ffmpeg ffprobe; do
    cp -L "ffmpeg/bin/$program" "$OUT/bin/$program"
    collect "$OUT/bin/$program"
done
for program in fluidsynth sfizz_render; do
    cp -L "$PREFIX/bin/$program" "$OUT/bin/$program"
    collect "$OUT/bin/$program"
done
for file in "$OUT"/lib/*; do patchelf --set-rpath '$ORIGIN' "$file"; done
for file in "$OUT"/bin/*; do patchelf --set-rpath '$ORIGIN/../lib' "$file"; done
strip --strip-unneeded "$OUT"/lib/* "$OUT"/bin/* 2>/dev/null || true
ls -la "$OUT/lib" "$OUT/bin"

# License check of what is really in /out: no file may need a GPL or nonfree library (every NEEDED entry of every ELF
# file, not only the names this script asks for), none may have been collected, and FFmpeg and libmpv say they are
# the LGPL builds. Libraries that are GPL or GPL-only without a linking exception: GNU readline, the x264, x265, Xvid
# and Postproc codecs, Rubber Band, libcdio, libcaca, libdvdread and libdvdnav, libvidstab, Davs2 and Xavs2, and the
# nonfree fdk-aac. (GMP and FreeType are dual licensed and allow LGPL or a permissive license, so they are fine.)
GPL_LIBRARIES='readline|rubberband|postproc|x264|x265|xvid|fdk|libcdio|libcaca|libdvdread|libdvdnav|libvidstab|davs2|xavs2|libgdbm'
check_lgpl() {
    local failed=0 file
    for file in "$OUT"/lib/* "$OUT"/bin/*; do
        if readelf -d "$file" 2>/dev/null | grep -E -i "NEEDED.*($GPL_LIBRARIES)"; then
            echo "GPL or nonfree library needed by $file" >&2; failed=1
        fi
    done
    if ls "$OUT"/lib | grep -E -i "$GPL_LIBRARIES"; then
        echo "a GPL library was collected" >&2; failed=1
    fi
    if "$OUT/bin/ffmpeg" -hide_banner -buildconf | grep -E -- '--enable-(gpl|nonfree|librubberband|libx264|libx265|libxvid|libfdk-aac|libpostproc|libdavs2|libxavs2|libvidstab|libcdio)'; then
        echo "ffmpeg was built with GPL or nonfree parts" >&2; failed=1
    fi
    if [ "$(strings -a "$OUT/lib/libmpv.so.2" | grep -c -- '-Dgpl=false')" -eq 0 ]; then
        echo "libmpv does not say it was built with -Dgpl=false" >&2; failed=1
    fi
    for file in "$OUT"/lib/* "$OUT"/bin/*; do echo "bundled: $(basename "$file")"; done
    return $failed
}
LD_LIBRARY_PATH="$OUT/lib" check_lgpl || { echo "the native part is not LGPL" >&2; exit 1; }
# The container runs as root: give the output back to the owner of the mounted folder.
chown -R "$(stat -c %u:%g "$OUT")" "$OUT"
