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

brew install --quiet mpv rubberband fluid-synth ffmpeg dylibbundler create-dmg cmake ninja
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

BREW=$(brew --prefix)
cp "$BREW/lib/libmpv.2.dylib" "$BREW/lib/librubberband.3.dylib" "$BREW/lib/libfluidsynth.3.dylib" "$NATIVE/lib/"
cp "$BREW/bin/ffmpeg" "$BREW/bin/ffprobe" "$BREW/bin/fluidsynth" "$NATIVE/bin/"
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
dylibbundler -of -b "${files_to_fix[@]}" -d "$NATIVE/lib" -p @loader_path/../lib/ >/dev/null

rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$RESOURCES"
"$PYTHON" "$REPOSITORY/scripts/build-bundle.py" "$RESOURCES" --platform darwin --sources "$SOURCES" \
    --native "$NATIVE" --manifests "$MANIFESTS"

clang -O2 -DBUNDLE_RELATIVE_ROOT='"../Resources"' "$REPOSITORY/packaging/launcher/launcher.c" \
    -I "$RESOURCES/python/include/python3.12" -L "$RESOURCES/python/lib" -lpython3.12 \
    -Wl,-rpath,@executable_path/../Resources/python/lib -o "$APP/Contents/MacOS/Zapada Studio"
sed "s/@VERSION@/$VERSION/g" "$REPOSITORY/packaging/macos/Info.plist" > "$APP/Contents/Info.plist"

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

DMG="$WORK/Zapada-Studio-$VERSION-arm64.dmg"
rm -f "$DMG"
create-dmg --volname "Zapada Studio" --window-size 600 380 --icon-size 128 --icon "Zapada Studio.app" 150 190 \
    --app-drop-link 450 190 --no-internet-enable "$DMG" "$APP"
tar -C "$WORK" -czf "$WORK/Zapada-Studio-$VERSION-arm64.app.tar.gz" "Zapada Studio.app"
ls -l "$DMG"
