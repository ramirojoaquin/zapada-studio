"""The installed app (AppImage, macOS .app, Windows MSI): the native launcher exports ZAPADA_BUNDLE_DIR with the
install folder, laid out the same on the 3 systems:

    <install>/python/        the embedded Python, with the app's own packages
    <install>/app/src/       the zapada package (the same SOURCE_DIR as a checkout)
    <install>/app/engines/   the engines' scripts
    <install>/bin/           ffmpeg, ffprobe, fluidsynth, sfizz_render, uv and deno
    <install>/lib/           libmpv, zapada-stretch, libsfizz, libfluidsynth, libportaudio and what they need
    <install>/share/         the General MIDI soundfont and the AI engine manifests

`activate` (run when the zapada package is imported, so the app, the CLI steps and the processes multiprocessing
spawns all get it) puts `bin` first on PATH, points the libraries the app opens with ctypes to `lib` (the ZAPADA_LIB*
variables, which child processes inherit, and `ctypes.util.find_library` for python-mpv and sounddevice, which only
ask by name) and gives Python the certificates of certifi. Without ZAPADA_BUNDLE_DIR (a development checkout) it does
nothing. Standard library only.
"""
from __future__ import annotations

import ctypes.util
import os
import sys
from collections.abc import Callable, MutableMapping
from pathlib import Path

BUNDLE_DIR_VARIABLE = "ZAPADA_BUNDLE_DIR"
SOUNDFONTS_FOLDER = Path("share") / "soundfonts"
ENGINE_MANIFESTS_FOLDER = Path("share") / "engines"
# The library files of each name ctypes asks for, per system. Windows looks for DLLs on PATH (lib goes there too);
# on Windows and macOS PortAudio comes inside the sounddevice wheel.
BUNDLED_LIBRARIES: dict[str, dict[str, tuple[str, ...]]] = {
    "linux": {"mpv": ("libmpv.so.2",), "stretch": ("libzapada-stretch.so",), "sfizz": ("libsfizz.so.1",),
              "fluidsynth": ("libfluidsynth.so.3",), "portaudio": ("libportaudio.so",)},
    "darwin": {"mpv": ("libmpv.2.dylib",), "stretch": ("libzapada-stretch.dylib",), "sfizz": ("libsfizz.1.dylib",),
               "fluidsynth": ("libfluidsynth.3.dylib",)},
    "win32": {"mpv": ("libmpv-2.dll",), "stretch": ("zapada-stretch.dll",), "sfizz": ("sfizz.dll",),
              "fluidsynth": ("libfluidsynth-3.dll",)},
}
# The variables the app's own loaders read (zapada.audio.stretch and zapada.audio.sfizz_library).
LIBRARY_VARIABLES = {"stretch": "ZAPADA_LIBSTRETCH", "sfizz": "ZAPADA_LIBSFIZZ"}

_original_find_library: Callable[[str], str | None] | None = None


def platform_key(platform: str | None = None) -> str:
    platform = sys.platform if platform is None else platform
    return "linux" if platform.startswith("linux") else platform


def bundle_dir(environ: MutableMapping[str, str] | None = None) -> Path | None:
    """The install folder of the packaged app, or None when it runs from a checkout."""
    value = (os.environ if environ is None else environ).get(BUNDLE_DIR_VARIABLE)
    return Path(value) if value else None


def is_bundled(environ: MutableMapping[str, str] | None = None) -> bool:
    return bundle_dir(environ) is not None


def bundled_library(name: str, bundle: Path, platform: str | None = None) -> Path | None:
    """The file of a bundled library (`mpv`, `stretch`, ...), or None if the bundle does not bring it."""
    for file_name in BUNDLED_LIBRARIES.get(platform_key(platform), {}).get(name, ()):
        candidate = bundle / "lib" / file_name
        if candidate.is_file():
            return candidate
    return None


def bundled_program(name: str, environ: MutableMapping[str, str] | None = None,
                    platform: str | None = None) -> Path | None:
    """The file of a program the bundle brings in `bin` (`deno`, `ffmpeg`...), or None from a checkout or if the bundle
    lacks it. Nothing is looked up on PATH."""
    bundle = bundle_dir(environ)
    if bundle is None:
        return None
    candidate = bundle / "bin" / (f"{name}.exe" if platform_key(platform) == "win32" else name)
    return candidate if candidate.is_file() else None


def soundfont_candidates(environ: MutableMapping[str, str] | None = None) -> tuple[Path, ...]:
    """The General MIDI soundfonts the bundle brings (none from a checkout)."""
    bundle = bundle_dir(environ)
    if bundle is None:
        return ()
    folder = bundle / SOUNDFONTS_FOLDER
    return tuple(sorted(folder.glob("*.sf[23]"))) if folder.is_dir() else ()


def engine_manifests_dir(environ: MutableMapping[str, str] | None = None) -> Path | None:
    bundle = bundle_dir(environ)
    return None if bundle is None else bundle / ENGINE_MANIFESTS_FOLDER


def prepend_to_path(folder: Path, environ: MutableMapping[str, str]) -> None:
    entries = [entry for entry in environ.get("PATH", "").split(os.pathsep) if entry]
    if str(folder) not in entries:
        environ["PATH"] = os.pathsep.join([str(folder), *entries])


def install_library_resolver(bundle: Path, platform: str | None = None) -> None:
    """`ctypes.util.find_library` answers first with the bundled file: on Linux it would need ldconfig, gcc or ld to
    see a library outside the system folders, and a desktop has neither gcc nor ld."""
    global _original_find_library
    if _original_find_library is not None:
        return
    original = ctypes.util.find_library
    _original_find_library = original

    def find_library(name: str) -> str | None:
        bundled = bundled_library(name, bundle, platform)
        return str(bundled) if bundled is not None else original(name)

    ctypes.util.find_library = find_library


def activate(environ: MutableMapping[str, str] | None = None, platform: str | None = None) -> Path | None:
    """Sets up this process (and the ones it starts) to use what the bundle brings; returns the bundle folder, or None
    from a checkout. Idempotent."""
    environ = os.environ if environ is None else environ
    bundle = bundle_dir(environ)
    if bundle is None:
        return None
    prepend_to_path(bundle / "bin", environ)
    if platform_key(platform) == "win32":
        prepend_to_path(bundle / "lib", environ)
    for name, variable in LIBRARY_VARIABLES.items():
        library = bundled_library(name, bundle, platform)
        if library is not None:
            environ.setdefault(variable, str(library))
    install_library_resolver(bundle, platform)
    if "SSL_CERT_FILE" not in environ:
        # The embedded Python has no system certificates on Windows and macOS; certifi comes with the app (yt-dlp).
        import certifi

        environ["SSL_CERT_FILE"] = certifi.where()
    return bundle
