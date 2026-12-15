#!/usr/bin/env bash
# Builds Zapada Studio.app and its .dmg on macOS (Apple Silicon, GitHub Actions macos-15; untested outside CI).
#   scripts/build-macos.sh <work folder> <engine manifests folder>
# Needs Homebrew, uv and Python 3.12. Signs every binary ad hoc (or with $MACOS_SIGNING_IDENTITY, a self-signed
# certificate from the repository secrets, which keeps the microphone permission across updates). Not notarized.
set -euo pipefail

REPOSITORY=$(cd "$(dirname "$0")/.." && pwd)
WORK=$(mkdir -p "${1:?work folder}" && cd "$1" && pwd)
MANIFESTS=$(cd "${2:?engine manifests folder}" && pwd)
SOURCES=$WORK/sources
NATIVE=$WORK/native-macos
APP="$WORK/Zapada Studio.app"
RESOURCES="$APP/Contents/Resources"
PYTHON=${PYTHON:-python3}
IDENTITY=${MACOS_SIGNING_IDENTITY:--}
VERSION=$("$PYTHON" "$REPOSITORY/scripts/check-release-version.py")

# FFmpeg, mpv and FluidSynth are built here, not taken from Homebrew: its FFmpeg and mpv are GPL (x264, x265, a GPL
# time-stretch library) and its FluidSynth links GNU readline (GPL-3.0), and the native libraries the app ships must be
# LGPL or more permissive (docs/licenses.md). Homebrew only supplies the libraries they build
# against, all of them LGPL or more permissive (libass ISC, libplacebo LGPL-2.1+, soxr LGPL-2.1+, LAME LGPL, Opus,
# Vorbis, libvpx, dav1d and OpenH264 BSD, SVT-AV1 BSD-3-Clause-Clear, LuaJIT MIT).
brew install --quiet meson pkgconf libass luajit libplacebo libsoxr lame opus libvorbis libvpx dav1d openh264 svt-av1 \
    glib libsndfile vulkan-headers vulkan-loader molten-vk dylibbundler create-dmg cmake ninja
"$PYTHON" "$REPOSITORY/scripts/fetch-sources.py" "$SOURCES" --platform darwin

# sfizz has no Homebrew formula: build its shared library and sfizz_render. sfizz 1.2.3 (its latest release) takes
# CMAKE_OSX_ARCHITECTURES as the processor and treats anything matching "arm*" as 32-bit ARM, adding -mfpu=neon and
# -mfloat-abi=hard, which Apple clang rejects for arm64. PROJECT_SYSTEM_PROCESSOR is the cache variable sfizz reads
# instead when it is set: aarch64 selects its 64-bit ARM path (NEON is always on there, no extra flags). Its bundled
# atomic_queue writes `Base::template do_pop_any(...)` without template arguments, which clang 19 and newer (Apple
# clang 17) reject by default; the code is valid without the keyword, so that diagnostic is turned off.
rm -rf "$WORK/sfizz-1.2.3" "$NATIVE" && mkdir -p "$NATIVE/lib" "$NATIVE/bin"
tar xf "$SOURCES/sfizz-1.2.3.tar.gz" -C "$WORK"
cmake -S "$WORK/sfizz-1.2.3" -B "$WORK/sfizz-1.2.3/build" -G Ninja -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_OSX_ARCHITECTURES=arm64 -DPROJECT_SYSTEM_PROCESSOR=aarch64 \
    -DCMAKE_CXX_FLAGS=-Wno-missing-template-arg-list-after-template-kw -DSFIZZ_JACK=OFF -DSFIZZ_RENDER=ON \
    -DSFIZZ_SHARED=ON -DSFIZZ_TESTS=OFF -DSFIZZ_BENCHMARKS=OFF -DSFIZZ_DEMOS=OFF -DSFIZZ_DEVTOOLS=OFF
ninja -C "$WORK/sfizz-1.2.3/build" sfizz_shared sfizz_render
cp "$WORK"/sfizz-1.2.3/build/library/lib/libsfizz.1.dylib "$NATIVE/lib/"
cp "$WORK/sfizz-1.2.3/build/library/bin/sfizz_render" "$NATIVE/bin/"

# The pitch and tempo engine (Signalsmith Stretch, header only, vendored in native/stretch).
cmake -S "$REPOSITORY/native/stretch" -B "$WORK/stretch-build" -G Ninja -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_OSX_ARCHITECTURES=arm64
ninja -C "$WORK/stretch-build"
cp "$WORK/stretch-build/libzapada-stretch.dylib" "$NATIVE/lib/"

# FFmpeg 9.1 as the LGPL build (no --enable-gpl, --enable-nonfree or --enable-version3; no x264, x265 or GPL time-stretch library;
# soxr is what the app's mpv resampler option asks for), with the system encoders and decoders of Apple (VideoToolbox,
# AudioToolbox), OpenH264 as the software H.264 encoder and SVT-AV1 as the software AV1 encoder (the app falls
# back to them when VideoToolbox does not work; it never uses libx264).
MEDIA=$WORK/media-prefix
rm -rf "$WORK/ffmpeg-9.1" "$WORK/mpv-0.42.0" "$MEDIA" && mkdir -p "$MEDIA"
tar xf "$SOURCES/ffmpeg-9.1.tar.xz" -C "$WORK"
tar xf "$SOURCES/mpv-0.42.0.tar.gz" -C "$WORK"
BREW=$(brew --prefix)
export PKG_CONFIG_PATH="$MEDIA/lib/pkgconfig:$BREW/lib/pkgconfig"
# LAME ships no pkg-config file, so FFmpeg looks for lame.h and libmp3lame in the compiler's own paths, which do not
# include Homebrew's prefix (/opt/homebrew) on Apple Silicon: they are added by hand.
(cd "$WORK/ffmpeg-9.1" && ./configure --prefix="$MEDIA" --extra-cflags="-I$BREW/include" --extra-ldflags="-L$BREW/lib" \
    --enable-shared --disable-static --disable-doc \
    --disable-ffplay --arch=arm64 --cc=clang --enable-pic --enable-videotoolbox --enable-audiotoolbox \
    --enable-libsoxr --enable-libmp3lame --enable-libopus --enable-libvorbis --enable-libvpx --enable-libdav1d \
    --enable-libopenh264 --enable-libsvtav1 && make -j"$(sysctl -n hw.ncpu)" && make install)

# The license of the FFmpeg that was just built, before anything touches it.
if "$MEDIA/bin/ffmpeg" -hide_banner -buildconf | grep -E -- '--enable-(gpl|nonfree|version3|librubberband|libx264|libx265)'; then
    echo "ffmpeg was built with GPL or nonfree parts" >&2
    exit 1
fi

# libmpv as the LGPL build (-Dgpl=false refuses the GPL-only parts; the GPL time-stretch library is off by name so an installed copy is
# never picked up). Lua because the app sets osc and ytdl, options that only exist with it. The X11 and Wayland
# backends do not exist on macOS. The app draws through the OpenGL render API, which on macOS needs mpv's Cocoa part,
# and that part is written in Swift and only compiles with Vulkan on (mpv 0.42 builds its Swift class MetalLayer only
# then, and its Swift view refers to it): Vulkan is on, with Homebrew's loader, headers and MoltenVK (Apache-2.0)
# that libplacebo already depends on. The app never starts the Vulkan backend.
meson setup "$WORK/mpv-0.42.0/build" "$WORK/mpv-0.42.0" --prefix="$MEDIA" --libdir=lib --buildtype=release \
    -Dgpl=false -Drubberband=disabled -Dlibmpv=true -Dcplayer=false -Dlua=luajit -Djavascript=disabled \
    -Dmanpage-build=disabled -Dhtml-build=disabled -Dpdf-build=disabled -Dvulkan=enabled -Dlibarchive=disabled \
    -Dcdda=disabled -Ddvdnav=disabled -Dlibbluray=disabled -Duchardet=disabled -Dzimg=disabled
ninja -C "$WORK/mpv-0.42.0/build" install

# FluidSynth 2.6.3 from source with GNU readline off (Homebrew's build links it, and readline is GPL-3.0, which would end
# up in the dmg), the same options as the Linux build (packaging/linux/build-native.sh) with CoreAudio as the driver.
rm -rf "$WORK/fluidsynth-2.6.3"
tar xf "$SOURCES/fluidsynth-2.6.3.tar.gz" -C "$WORK"
# CMake gives the library and the binary @rpath install names by default, which dylibbundler cannot resolve; the absolute
# install name dir makes both refer to the media prefix, like the other libraries.
cmake -S "$WORK/fluidsynth-2.6.3" -B "$WORK/fluidsynth-2.6.3/build" -G Ninja -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_OSX_ARCHITECTURES=arm64 -DCMAKE_INSTALL_PREFIX="$MEDIA" -DCMAKE_INSTALL_LIBDIR=lib \
    -DCMAKE_INSTALL_NAME_DIR="$MEDIA/lib" \
    -DCMAKE_PREFIX_PATH="$BREW" -Denable-libsndfile=ON -Denable-coreaudio=ON -Denable-coremidi=ON \
    -Denable-jack=OFF -Denable-pipewire=OFF -Denable-sdl3=OFF -Denable-framework=OFF -Denable-readline=OFF -Denable-dbus=OFF \
    -Denable-libinstpatch=OFF -Denable-lash=OFF -Denable-ladspa=OFF -Denable-openmp=OFF -Denable-ipv6=OFF \
    -Denable-network=OFF -Denable-portaudio=OFF -Denable-pulseaudio=OFF -Denable-alsa=OFF -Denable-oss=OFF
ninja -C "$WORK/fluidsynth-2.6.3/build" install

cp "$MEDIA/lib/libmpv.2.dylib" "$MEDIA/lib/libfluidsynth.3.dylib" "$NATIVE/lib/"
cp "$MEDIA/bin/ffmpeg" "$MEDIA/bin/ffprobe" "$MEDIA/bin/fluidsynth" "$NATIVE/bin/"
chmod u+w "$NATIVE"/lib/* "$NATIVE"/bin/*
# dylibbundler copies every Homebrew dependency into lib and rewrites the paths to them, in a single pass over the
# libraries and the programs: a library both need (FFmpeg's) is copied and rewritten once. @loader_path/../lib/ is
# right from either folder (lib/../lib and bin/../lib), unlike @executable_path, which points next to the program
# that loads the library (the embedded Python for libmpv). dylibbundler also rewrites every LC_RPATH of a file to that
# same path, so a library with several (libmpv) ends with duplicates, which dyld on macOS 15 refuses to load;
# remove_duplicate_rpaths cleans them before signing.
files_to_fix=()
for file in "$NATIVE"/lib/*.dylib "$NATIVE"/bin/*; do
    files_to_fix+=(-x "$file")
done
# dylibbundler asks on the terminal for the path of any library it cannot find and, with its input at EOF, repeats that
# question forever. It gets stdin from /dev/null, its output goes to a log, and the script stops it after 600 s or as
# soon as the log asks for a path. -s lets it find any @rpath reference to a library of the media prefix.
BUNDLER_LOG=$WORK/dylibbundler.log
dylibbundler -of -b "${files_to_fix[@]}" -d "$NATIVE/lib" -p @loader_path/../lib/ -s "$MEDIA/lib" \
    </dev/null >"$BUNDLER_LOG" 2>&1 &
bundler_pid=$!
bundler_started=$SECONDS
while kill -0 "$bundler_pid" 2>/dev/null; do
    if grep -q "Try again" "$BUNDLER_LOG" || [ $((SECONDS - bundler_started)) -ge 600 ]; then
        kill "$bundler_pid" 2>/dev/null || true
        wait "$bundler_pid" 2>/dev/null || true
        tail -n 20 "$BUNDLER_LOG" >&2
        echo "dylibbundler could not resolve a library path" >&2
        exit 1
    fi
    sleep 5
done
if ! wait "$bundler_pid"; then
    tail -n 20 "$BUNDLER_LOG" >&2
    echo "dylibbundler failed" >&2
    exit 1
fi

# License check of what is really bundled: nothing may need a GPL or nonfree library (the dylibs a file links, with
# their own install names), none may be in the folder, and FFmpeg and libmpv say they are the LGPL builds.
GPL_LIBRARIES='readline|rubberband|postproc|x264|x265|xvid|fdk|libcdio|libcaca|libdvdread|libdvdnav|libvidstab|davs2|xavs2|libgdbm'
for file in "$NATIVE"/lib/*.dylib "$NATIVE"/bin/*; do
    if otool -L "$file" | grep -E -i "$GPL_LIBRARIES"; then
        echo "$file needs a GPL or nonfree library" >&2
        exit 1
    fi
done
if ls "$NATIVE/lib" | grep -E -i "$GPL_LIBRARIES"; then
    echo "a GPL library was bundled" >&2
    exit 1
fi
if "$NATIVE/bin/ffmpeg" -hide_banner -buildconf | grep -E -- '--enable-(gpl|nonfree|version3|librubberband|libx264|libx265|libxvid|libfdk-aac|libpostproc|libdavs2|libxavs2|libvidstab|libcdio)'; then
    echo "the bundled ffmpeg was built with GPL or nonfree parts" >&2
    exit 1
fi
if [ "$(strings -a "$NATIVE/lib/libmpv.2.dylib" | grep -c -- '-Dgpl=false')" -eq 0 ]; then
    echo "libmpv does not say it was built with -Dgpl=false" >&2
    exit 1
fi
# The libraries the bundler copied, listed in the build log with their install names for the record.
for file in "$NATIVE"/lib/*.dylib; do echo "bundled: $(basename "$file")"; done

rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$RESOURCES"
"$PYTHON" "$REPOSITORY/scripts/build-bundle.py" "$RESOURCES" --platform darwin --sources "$SOURCES" \
    --native "$NATIVE" --manifests "$MANIFESTS"

clang -O2 -DBUNDLE_RELATIVE_ROOT='"../Resources"' "$REPOSITORY/packaging/launcher/launcher.c" \
    -I "$RESOURCES/python/include/python3.12" -L "$RESOURCES/python/lib" -lpython3.12 \
    -Wl,-rpath,@executable_path/../Resources/python/lib -o "$APP/Contents/MacOS/Zapada Studio"
sed "s/@VERSION@/$VERSION/g" "$REPOSITORY/packaging/macos/Info.plist" > "$APP/Contents/Info.plist"
# One <language>.lproj per language of CFBundleLocalizations: macOS only follows the system language of an app that
# has them, and they carry the translated microphone permission text (scripts/generate-installer-texts.py).
cp -R "$REPOSITORY/packaging/macos/lproj/." "$RESOURCES/"

ICONSET="$WORK/zapada.iconset"
rm -rf "$ICONSET" && mkdir "$ICONSET"
for pixels in 16 32 128 256 512; do
    cp "$REPOSITORY/assets/brand/png/zapada-icon-$pixels.png" "$ICONSET/icon_${pixels}x${pixels}.png"
done
cp "$REPOSITORY/assets/brand/png/zapada-icon-64.png" "$ICONSET/icon_32x32@2x.png"
cp "$REPOSITORY/assets/brand/png/zapada-icon-256.png" "$ICONSET/icon_128x128@2x.png"
cp "$REPOSITORY/assets/brand/png/zapada-icon-512.png" "$ICONSET/icon_256x256@2x.png"
iconutil -c icns "$ICONSET" -o "$RESOURCES/zapada.icns"

# The LC_RPATH entries of a Mach-O file, one per line.
list_rpaths() {
    otool -l "$1" | sed -n '/cmd LC_RPATH/{n;n;s/^ *path \(.*\) (offset [0-9]*)$/\1/p;}'
}

# Leaves a single copy of every LC_RPATH repeated in a Mach-O file (install_name_tool may delete one or all of the
# copies, depending on its version, so the count is checked after each call and the path added back if none is left).
remove_duplicate_rpaths() {
    local file=$1 rpath
    list_rpaths "$file" | sort | uniq -d | while IFS= read -r rpath; do
        while [ "$(list_rpaths "$file" | grep -cxF -- "$rpath")" -gt 1 ]; do
            install_name_tool -delete_rpath "$rpath" "$file"
        done
        if ! list_rpaths "$file" | grep -qxF -- "$rpath"; then
            install_name_tool -add_rpath "$rpath" "$file"
        fi
    done
}

# Universal2 wheels keep only arm64 (about half of Qt), then every Mach-O loses its duplicated rpaths and is signed
# from the inside out.
find "$RESOURCES" -type f \( -name "*.so" -o -name "*.dylib" -o -perm -u+x \) -print0 | while IFS= read -r -d '' file; do
    if file "$file" | grep -q "universal binary"; then
        lipo "$file" -thin arm64 -output "$file.thin" && mv "$file.thin" "$file"
    fi
done
find "$RESOURCES" -type f \( -name "*.so" -o -name "*.dylib" -o -perm -u+x \) -print0 | while IFS= read -r -d '' file; do
    if file "$file" | grep -q "Mach-O"; then
        remove_duplicate_rpaths "$file"
        codesign --force --sign "$IDENTITY" --timestamp=none "$file"
    fi
done
codesign --force --sign "$IDENTITY" --entitlements "$REPOSITORY/packaging/macos/entitlements.plist" \
    --timestamp=none "$APP"
codesign --verify --deep --strict "$APP"

# Every Mach-O file of the app must run on the minimum macOS version the app declares (LSMinimumSystemVersion): the
# Qt for Python wheels (PySide6 6.12) are built with minos 26.0 although their tag says 14.0, so the app declares 26.0; a
# file built for a newer system than the declared one fails the build. minos is the
# platform version of LC_BUILD_VERSION, or the version of LC_VERSION_MIN_MACOSX in older builds.
DECLARED_MINIMUM=$(/usr/libexec/PlistBuddy -c "Print :LSMinimumSystemVersion" "$APP/Contents/Info.plist")
too_new_files=()
while IFS= read -r -d '' file; do
    case "$(file -b "$file")" in
        *Mach-O*) ;;
        *) continue ;;
    esac
    minos=$(otool -l "$file" | awk '
        /cmd LC_BUILD_VERSION/ { section = "minos" }
        /cmd LC_VERSION_MIN_MACOSX/ { section = "version" }
        section == "minos" && $1 == "minos" && !found { print $2; found = 1 }
        section == "version" && $1 == "version" && !found { print $2; found = 1 }
    ')
    # A file without a minos, or with one newer than the declared minimum, fails the build.
    if [ -z "$minos" ] || [ "$(printf '%s\n' "$minos" "$DECLARED_MINIMUM" | sort -V | tail -n 1)" != "$DECLARED_MINIMUM" ]; then
        too_new_files+=("$file (minos ${minos:-missing})")
    fi
done < <(find "$APP" -type f \( -name "*.so" -o -name "*.dylib" -o -perm -u+x \) -print0)
if [ "${#too_new_files[@]}" -gt 0 ]; then
    for entry in "${too_new_files[@]}"; do
        echo "$entry, not within the declared minimum macOS $DECLARED_MINIMUM" >&2
    done
    exit 1
fi
echo "every Mach-O file of the app runs on macOS $DECLARED_MINIMUM or later"

DMG="$WORK/Zapada-Studio-$VERSION-arm64.dmg"
rm -f "$DMG"
# The branded background (scripts/build-installer-art.py) is a multi-resolution TIFF so that Retina shows the @2x one;
# the icon positions match the arrow drawn on it.
DMG_BACKGROUND="$WORK/dmg-background.tiff"
tiffutil -cathidpicheck "$REPOSITORY/packaging/macos/dmg-background.png" \
    "$REPOSITORY/packaging/macos/dmg-background@2x.png" -out "$DMG_BACKGROUND"
create-dmg --volname "Zapada Studio" --volicon "$RESOURCES/zapada.icns" --background "$DMG_BACKGROUND" \
    --window-size 600 380 --icon-size 128 --icon "Zapada Studio.app" 150 190 \
    --app-drop-link 450 190 --no-internet-enable "$DMG" "$APP"
tar -C "$WORK" -czf "$WORK/Zapada-Studio-$VERSION-arm64.app.tar.gz" "Zapada Studio.app"
ls -l "$DMG"
