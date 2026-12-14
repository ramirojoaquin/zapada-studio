"""Installers of what does not travel with the repository in a checkout: the open piano, Audiveris's text model, the
desktop launcher and the translations.

They run the same on Linux, Windows and macOS. Downloads use zapada.runtime.model_downloads (several ranged
connections, retries, a resumable `.part` and sha256 before the file takes its place), without aria2c or curl.
Building sfizz needs cmake and a C++ compiler and only happens on Linux and macOS: on Windows the manual step is
printed. The installed app brings sfizz, its desktop entry and its translations already built.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from zapada.errors import CodedError, run_cli
from zapada.project import read_description
from zapada.runtime import addons, engines, locations
from zapada.runtime.model_downloads import ModelFile, download_model_file
from zapada.runtime.processes import hidden_window_options
from zapada.runtime.translation_catalog import count_unfinished
from zapada.runtime.translation_languages import CATALOG_TARGETS, ENGLISH_CODE

DOWNLOAD_CONNECTIONS = 16
PROGRESS_STEP_PERCENT = 10

SALAMANDER_FILE = ModelFile(
    name="SalamanderGrandPianoV3_48khz24bit.tar.bz2",
    # The author publishes no sha256: this one is ours. The sha1 is the one archive.org publishes in the item metadata.
    sha256="04a4442f2432d846f7a6aaf7156e83e06a84342f4d7475e6e070587b3b28ef21", size=1448107335,
    urls=("https://archive.org/download/SalamanderGrandPianoV3/SalamanderGrandPianoV3_48khz24bit.tar.bz2",))
SALAMANDER_SHA1 = "90dfa11fa1f812a1cd956f38e66bc82820c918aa"
SALAMANDER_FOLDER = "salamander-grand-piano-v3"
SALAMANDER_SFZ = "SalamanderGrandPianoV3.sfz"

SFIZZ_VERSION = "1.2.3"
SFIZZ_FILE = ModelFile(
    name=f"sfizz-{SFIZZ_VERSION}.tar.gz",
    # The project publishes no sha256: this one is ours.
    sha256="a9339eac7620d7f0f6b44bdfe860680fab73e66efad4b5f15b21198dd9436822", size=19102967,
    urls=(f"https://github.com/sfztools/sfizz/releases/download/{SFIZZ_VERSION}/sfizz-{SFIZZ_VERSION}.tar.gz",))
SFIZZ_COMMON_OPTIONS = ("-DCMAKE_BUILD_TYPE=Release", "-DSFIZZ_JACK=OFF", "-DSFIZZ_LV2=OFF", "-DSFIZZ_VST=OFF",
                        "-DSFIZZ_PUREDATA=OFF", "-DSFIZZ_TESTS=OFF")
SFIZZ_WINDOWS_STEP = (
    "On Windows sfizz is not built from here: download the official installer from "
    "https://github.com/sfztools/sfizz/releases, "
    "put sfizz_render.exe in the programs folder and sfizz.dll in the libraries folder (see docs/formats.md, "
    "Locations and configuration; or point ZAPADA_LIBSFIZZ to the DLL).")

DESKTOP_ENTRY = """[Desktop Entry]
Type=Application
Name=Zapada Studio
GenericName=Music practice
Comment={description}
Keywords=music;song;ear;transcription;score;piano;guitar;lyrics;metronome;practice;
Exec={command}
Icon=zapada
Terminal=false
Categories=AudioVideo;Audio;Music;
StartupWMClass=zapada
"""

TRANSLATION_EXCLUDED_SOURCES = ("keyboard.py", "falling_roll.py")
TRANSLATION_EXTRA_SOURCE = Path("i18n") / "visualization_strings.py"


class InstallError(RuntimeError):
    """An installation that could not finish; its message is printed as is in the terminal."""


def say(message: str) -> None:
    print(message, flush=True)


def progress_printer(label: str) -> Callable[[int, int], None]:
    """Prints the progress of a download every PROGRESS_STEP_PERCENT percent."""
    last_step = -1

    def report(done: int, total: int) -> None:
        nonlocal last_step
        step = (done * 100 // max(total, 1)) // PROGRESS_STEP_PERCENT
        if step != last_step:
            last_step = step
            say(f"{label}: {min(100, step * PROGRESS_STEP_PERCENT)} %")

    return report


def download(model_file: ModelFile, directory: Path, connections: int = DOWNLOAD_CONNECTIONS) -> Path:
    """Downloads and checks a file into `directory`; raises the downloader's CodedError if it cannot."""
    return download_model_file(model_file, directory, progress_printer(model_file.name), connections)


def file_digest(path: Path, algorithm: str) -> str:
    digest = hashlib.new(algorithm)
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def executable_name(name: str) -> str:
    return f"{name}.exe" if sys.platform == "win32" else name


def strip_first_component(members: Sequence[tarfile.TarInfo]) -> list[tarfile.TarInfo]:
    """The tar members without their first folder (like `tar --strip-components=1`); drops the root folder."""
    stripped = []
    for member in members:
        parts = Path(member.name).parts[1:]
        if parts:
            member.name = "/".join(parts)
            stripped.append(member)
    return stripped


def extract_piano(archive: Path, piano_directory: Path) -> None:
    """Unpacks the piano into a `.partial` folder and only then moves it into place."""
    partial = piano_directory.with_name(f"{piano_directory.name}.partial")
    shutil.rmtree(partial, ignore_errors=True)
    partial.mkdir(parents=True)
    with tarfile.open(archive, "r:bz2") as tar:
        tar.extractall(partial, members=strip_first_component(tar.getmembers()), filter="data")
    # A half-finished earlier install leaves the folder behind, and replacing a non-empty folder fails.
    shutil.rmtree(piano_directory, ignore_errors=True)
    partial.replace(piano_directory)


def install_salamander(root: Path) -> Path:
    piano_directory = root / SALAMANDER_FOLDER
    if (piano_directory / SALAMANDER_SFZ).is_file():
        say(f"Piano already installed in {piano_directory}")
        return piano_directory
    with tempfile.TemporaryDirectory(dir=root, prefix=".download-salamander.") as work:
        archive = download(SALAMANDER_FILE, Path(work))
        sha1 = file_digest(archive, "sha1")
        if sha1 != SALAMANDER_SHA1:
            raise CodedError("model-hash", f"sha1 distinto en {archive.name}: {sha1}", path=str(archive),
                             origin=SALAMANDER_FILE.urls[0])
        extract_piano(archive, piano_directory)
    return piano_directory


def run_tool(command: Sequence[str | Path]) -> None:
    subprocess.run([str(part) for part in command], check=True, **hidden_window_options())


def build_sfizz(work: Path, build_options: Sequence[str], target: str | None) -> Path:
    """Downloads sfizz, builds it with cmake (Ninja if present) and returns the build folder."""
    archive = download(SFIZZ_FILE, work)
    with tarfile.open(archive, "r:gz") as tar:
        tar.extractall(work, filter="data")
    source, build = work / f"sfizz-{SFIZZ_VERSION}", work / "build"
    generator = ["-G", "Ninja"] if shutil.which("ninja") else []
    run_tool(["cmake", "-S", source, "-B", build, *generator, *SFIZZ_COMMON_OPTIONS, *build_options])
    target_options = ["--target", target] if target else []
    run_tool(["cmake", "--build", build, *target_options, f"-j{os.cpu_count() or 1}"])
    return build


STRETCH_SOURCE_DIR = engines.REPOSITORY_DIR / "native" / "stretch"


def build_stretch() -> int:
    """Builds the zapada-stretch library (Signalsmith Stretch, the pitch and tempo engine) from native/stretch with
    cmake into native/stretch/build, where zapada.audio.stretch finds it in a checkout. The installed app brings it
    built."""
    build = STRETCH_SOURCE_DIR / "build"
    with tempfile.TemporaryDirectory(prefix="zapada-stretch-build.") as work:
        generator = ["-G", "Ninja"] if shutil.which("ninja") else []
        run_tool(["cmake", "-S", STRETCH_SOURCE_DIR, "-B", work, *generator, "-DCMAKE_BUILD_TYPE=Release"])
        run_tool(["cmake", "--build", work, "--config", "Release", f"-j{os.cpu_count() or 1}"])
        run_tool(["cmake", "--install", work, "--config", "Release", "--prefix", work + "/install"])
        built = sorted(path for path in (Path(work) / "install" / "lib").iterdir() if "zapada-stretch" in path.name
                       and not path.name.endswith(".lib"))
        if not built:
            raise InstallError(f"the build left no zapada-stretch library in {work}")
        build.mkdir(parents=True, exist_ok=True)
        for path in built:
            shutil.copy2(path, build / path.name)
    say(f"zapada-stretch built in {build}")
    return 0


def install_sfizz_render(root: Path) -> Path:
    destination = locations.bin_dir() / executable_name("sfizz_render")
    if destination.is_file():
        say(f"sfizz_render already installed in {destination.parent}")
        return destination
    with tempfile.TemporaryDirectory(dir=root, prefix=".build-sfizz.") as work:
        build = build_sfizz(Path(work), ("-DSFIZZ_RENDER=ON", "-DSFIZZ_SHARED=OFF"), None)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(build / "library" / "bin" / "sfizz_render", destination)
    destination.chmod(0o755)
    return destination


def install_libsfizz(root: Path) -> Path:
    """The shared library of the app's live piano (loaded with ctypes; ZAPADA_LIBSFIZZ points to another one)."""
    from zapada.audio.sfizz_library import libsfizz_candidates

    destination = libsfizz_candidates()[0]
    if destination.is_file():
        say(f"libsfizz already installed in {destination.parent}")
        return destination
    with tempfile.TemporaryDirectory(dir=root, prefix=".build-libsfizz.") as work:
        build = build_sfizz(Path(work), ("-DSFIZZ_RENDER=OFF", "-DSFIZZ_SHARED=ON"), "sfizz_shared")
        built = sorted(path for path in (build / "library" / "lib").glob("libsfizz*") if not path.is_symlink())
        if not built:
            raise InstallError(f"the build left no libsfizz in {build}")
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(built[0], destination)
    return destination


def install_piano_sound(root: Path | None = None) -> int:
    """Salamander Grand Piano V3 (SFZ, CC-BY 3.0) in the piano folder, the sfizz_render renderer (BSD-2-Clause, built
    from the official sources) in the programs folder and libsfizz in the libraries folder (zapada.runtime.locations).
    Idempotent. Needs cmake and a C++ compiler (and Ninja if present) on Linux and macOS; on Windows it only downloads
    the piano and explains the rest."""
    root = root or locations.piano_dir()
    root.mkdir(parents=True, exist_ok=True)
    piano = install_salamander(root)
    if sys.platform == "win32":
        say(SFIZZ_WINDOWS_STEP)
        say(f"Piano listo: {piano / SALAMANDER_SFZ}")
        return 0
    if shutil.which("cmake") is None:
        say("cmake (and a C++ compiler) is needed to build sfizz: install it and run this command again.")
        return 1
    renderer = install_sfizz_render(root)
    library = install_libsfizz(root)
    say(f"Done: {piano / SALAMANDER_SFZ}, {renderer} and {library}")
    return 0


def desktop_entry_path() -> Path:
    data_home = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return data_home / "applications" / "zapada-studio.desktop"


APPIMAGE_VARIABLE = "APPIMAGE"
EXTRACT_AND_RUN_VARIABLE = "APPIMAGE_EXTRACT_AND_RUN"


def desktop_command(environ: Mapping[str, str] | None = None) -> str:
    """The Exec line of the menu entry: the AppImage file itself (its runtime exports APPIMAGE), or this Python with
    `-m zapada app` from a checkout. An AppImage that runs without FUSE (APPIMAGE_EXTRACT_AND_RUN=1, set by the
    one-line installer when the system has no fusermount) keeps running that way from the menu."""
    environ = os.environ if environ is None else environ
    appimage = environ.get(APPIMAGE_VARIABLE)
    if appimage and environ.get(EXTRACT_AND_RUN_VARIABLE) == "1":
        parts: tuple[str, ...] = ("env", f"{EXTRACT_AND_RUN_VARIABLE}=1", appimage)
    else:
        parts = (appimage,) if appimage else (*engines.CLI_PROGRAM, "app")
    return " ".join(f'"{part}"' if " " in part else part for part in parts)


def write_desktop_entry(environ: Mapping[str, str] | None = None) -> Path:
    """Writes the Zapada Studio entry of the applications menu and its icons (only files in ~/.local/share)."""
    entry = desktop_entry_path()
    icon_directory = entry.parents[1] / "icons" / "hicolor" / "scalable" / "apps"
    entry.parent.mkdir(parents=True, exist_ok=True)
    icon_directory.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(engines.REPOSITORY_DIR / "assets" / "zapada.svg", icon_directory / "zapada.svg")
    for png in sorted((engines.REPOSITORY_DIR / "assets" / "brand" / "png").glob("zapada-icon-*.png")):
        pixels = png.stem.removeprefix("zapada-icon-")
        sized_directory = icon_directory.parents[1] / f"{pixels}x{pixels}" / "apps"
        sized_directory.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(png, sized_directory / "zapada.png")
    entry.write_text(DESKTOP_ENTRY.format(command=desktop_command(environ), description=read_description()),
                     encoding="utf-8")
    if shutil.which("update-desktop-database"):
        subprocess.run(["update-desktop-database", str(entry.parent)], check=False, **hidden_window_options())
    return entry


def install_desktop() -> int:
    """Installs the Zapada Studio launcher in the applications menu. Linux only: on Windows and macOS the installer
    brings its own shortcut."""
    if not sys.platform.startswith("linux"):
        say(f"install-desktop does not apply on {sys.platform}: the package of each system brings the menu entry.")
        return 0
    say(f"Installed: {write_desktop_entry()}")
    return 0


def ensure_appimage_desktop_entry(environ: Mapping[str, str] | None = None) -> bool:
    """When the app runs from an AppImage, adds it to the applications menu, or points the entry to this AppImage if
    it was moved or replaced. True if the entry was written (the app says so once)."""
    if not sys.platform.startswith("linux") or not (os.environ if environ is None else environ).get(APPIMAGE_VARIABLE):
        return False
    entry = desktop_entry_path()
    expected = f"Exec={desktop_command(environ)}\n"
    if entry.is_file() and expected in entry.read_text(encoding="utf-8"):
        return False
    write_desktop_entry(environ)
    return True


def translation_sources(application_directory: Path) -> list[Path]:
    """The .py files of the app and its subpackages whose texts are extracted: keyboard.py and falling_roll.py use
    their own tr() and are extracted from i18n/visualization_strings.py, which goes last."""
    extra = application_directory / TRANSLATION_EXTRA_SOURCE
    sources = sorted(path for path in application_directory.rglob("*.py")
                     if path.name not in TRANSLATION_EXCLUDED_SOURCES and path != extra)
    return [*sources, extra]


def linguist_tool(name: str) -> str:
    """A Qt Linguist tool (pyside6-lupdate, pyside6-lrelease) from the running environment, else from the PATH."""
    return shutil.which(name, path=str(Path(sys.executable).parent)) or name


def update_translations(translations_directory: Path | None = None,
                        targets: Mapping[str, str] = CATALOG_TARGETS) -> int:
    """Extracts the interface texts (English) to one zapada_<code>.ts per language and compiles the finished ones.
    The English catalog gets only the plural texts (lupdate -pluralonly), for their singular.

    A language is offered in the app only with no unfinished text (the app discovers languages from the .qm files),
    so a catalog with texts left to translate gets no .qm and loses the one it had; the rest of the interface would
    otherwise show up in English. `scripts/translations.py` exports the unfinished texts and imports their
    translations."""
    application_directory = engines.SOURCE_DIR / "zapada" / "app"
    directory = translations_directory or application_directory / "i18n"
    lupdate, lrelease = linguist_tool("pyside6-lupdate"), linguist_tool("pyside6-lrelease")
    sources = translation_sources(application_directory)
    for code, target_language in targets.items():
        translations = directory / f"zapada_{code}.ts"
        compiled = translations.with_suffix(".qm")
        only_plurals = ["-pluralonly"] if code == ENGLISH_CODE else []
        run_tool([lupdate, "-no-obsolete", *only_plurals, "-target-language", target_language, *sources, "-ts",
                  translations])
        unfinished = count_unfinished(translations)
        if unfinished:
            compiled.unlink(missing_ok=True)
            say(f"{code}: {unfinished} texts left to translate, not offered in the app until they are done")
        else:
            run_tool([lrelease, translations, "-qm", compiled])
    return 0


def run_installer(install: Callable[[], int]) -> int:
    """Runs an installer as a command: the expected errors (download, build, installation) come out as one line on
    stderr and exit code 1, not as a traceback."""
    try:
        return run_cli(install)
    except InstallError as error:
        print(f"Error: {error}", file=sys.stderr)
    except subprocess.CalledProcessError as error:
        print(f"Error: `{' '.join(map(str, error.cmd))}` failed (code {error.returncode})", file=sys.stderr)
    return 1


def run_install_piano_sound(arguments: Sequence[str]) -> int:
    return run_installer(install_piano_sound)


def install_tessdata_command() -> int:
    """install-tessdata: the full eng.traineddata in the vendor location (install-addon audiveris also brings it)."""
    target = addons.install_tessdata(on_bytes=progress_printer(addons.TESSDATA_FILE.name))
    say(f"tessdata: {target}")
    return 0


def run_install_tessdata(arguments: Sequence[str]) -> int:
    return run_installer(install_tessdata_command)


def run_install_desktop(arguments: Sequence[str]) -> int:
    return run_installer(install_desktop)


def run_build_stretch(arguments: Sequence[str]) -> int:
    return run_installer(build_stretch)


def run_update_translations(arguments: Sequence[str]) -> int:
    return run_installer(update_translations)
