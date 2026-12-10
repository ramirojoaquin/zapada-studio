"""Instaladores de lo que no viaja con el repositorio: el piano abierto, el modelo de texto de Audiveris, el lanzador del
escritorio, el entorno de Transkun solo para CPU y las traducciones.

Reemplazan a los scripts de bash: corren igual en Linux, Windows y macOS. Las descargas usan el descargador de
zapada.runtime.model_downloads (varias conexiones por rangos, reintentos, `.part` que se retoma y sha256 antes de dejar el
archivo en su lugar), sin aria2c ni curl. Compilar sfizz necesita cmake y un compilador de C++, y solo se hace en Linux
y macOS: en Windows se imprime el paso manual.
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
from zapada.runtime.translation_languages import TRANSLATION_TARGETS

DOWNLOAD_CONNECTIONS = 16
PROGRESS_STEP_PERCENT = 10

SALAMANDER_FILE = ModelFile(
    name="SalamanderGrandPianoV3_48khz24bit.tar.bz2",
    # El autor no publica un sha256: este es propio. El sha1 es el que archive.org publica en los metadatos del ítem.
    sha256="04a4442f2432d846f7a6aaf7156e83e06a84342f4d7475e6e070587b3b28ef21", size=1448107335,
    urls=("https://archive.org/download/SalamanderGrandPianoV3/SalamanderGrandPianoV3_48khz24bit.tar.bz2",))
SALAMANDER_SHA1 = "90dfa11fa1f812a1cd956f38e66bc82820c918aa"
SALAMANDER_FOLDER = "salamander-grand-piano-v3"
SALAMANDER_SFZ = "SalamanderGrandPianoV3.sfz"

SFIZZ_VERSION = "1.2.3"
SFIZZ_FILE = ModelFile(
    name=f"sfizz-{SFIZZ_VERSION}.tar.gz",
    # El proyecto no publica un sha256: este es propio.
    sha256="a9339eac7620d7f0f6b44bdfe860680fab73e66efad4b5f15b21198dd9436822", size=19102967,
    urls=(f"https://github.com/sfztools/sfizz/releases/download/{SFIZZ_VERSION}/sfizz-{SFIZZ_VERSION}.tar.gz",))
SFIZZ_COMMON_OPTIONS = ("-DCMAKE_BUILD_TYPE=Release", "-DSFIZZ_JACK=OFF", "-DSFIZZ_LV2=OFF", "-DSFIZZ_VST=OFF",
                        "-DSFIZZ_PUREDATA=OFF", "-DSFIZZ_TESTS=OFF")
SFIZZ_WINDOWS_STEP = (
    "En Windows sfizz no se compila desde acá: bajá el instalador oficial de https://github.com/sfztools/sfizz/releases, "
    "dejá sfizz_render.exe en la carpeta de programas y sfizz.dll en la de bibliotecas (ver docs/formats.md, "
    "Ubicaciones; o apuntá ZAPADA_LIBSFIZZ a la DLL).")

DESKTOP_ENTRY = """[Desktop Entry]
Type=Application
Name=Zapada Studio
GenericName=Práctica musical
Comment={description}
Keywords=música;tema;oído;transcripción;partitura;piano;guitarra;letra;metrónomo;práctica;
Exec={command}
Icon=zapada
Terminal=false
Categories=AudioVideo;Audio;Music;
StartupWMClass=zapada
"""

TRANSLATION_EXCLUDED_SOURCES = ("keyboard.py", "falling_roll.py")
TRANSLATION_EXTRA_SOURCE = Path("i18n") / "visualization_strings.py"


class InstallError(RuntimeError):
    """Una instalación que no pudo terminar; el mensaje (en español) se muestra tal cual en la terminal."""


def say(message: str) -> None:
    print(message, flush=True)


def progress_printer(label: str) -> Callable[[int, int], None]:
    """Imprime el avance de una descarga cada PROGRESS_STEP_PERCENT por ciento."""
    last_step = -1

    def report(done: int, total: int) -> None:
        nonlocal last_step
        step = (done * 100 // max(total, 1)) // PROGRESS_STEP_PERCENT
        if step != last_step:
            last_step = step
            say(f"{label}: {min(100, step * PROGRESS_STEP_PERCENT)} %")

    return report


def download(model_file: ModelFile, directory: Path, connections: int = DOWNLOAD_CONNECTIONS) -> Path:
    """Baja y verifica un archivo en `directory`; sale con el CodedError del descargador si no se puede."""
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
    """Los miembros del tar sin su primera carpeta (como `tar --strip-components=1`); descarta la carpeta raíz."""
    stripped = []
    for member in members:
        parts = Path(member.name).parts[1:]
        if parts:
            member.name = "/".join(parts)
            stripped.append(member)
    return stripped


def extract_piano(archive: Path, piano_directory: Path) -> None:
    """Descomprime el piano a una carpeta `.partial` y recién entonces la deja en su lugar."""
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
        say(f"Piano ya instalado en {piano_directory}")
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
    subprocess.run([str(part) for part in command], check=True)


def build_sfizz(work: Path, build_options: Sequence[str], target: str | None) -> Path:
    """Baja sfizz, lo compila con cmake (Ninja si está) y devuelve la carpeta de la compilación."""
    archive = download(SFIZZ_FILE, work)
    with tarfile.open(archive, "r:gz") as tar:
        tar.extractall(work, filter="data")
    source, build = work / f"sfizz-{SFIZZ_VERSION}", work / "build"
    generator = ["-G", "Ninja"] if shutil.which("ninja") else []
    run_tool(["cmake", "-S", source, "-B", build, *generator, *SFIZZ_COMMON_OPTIONS, *build_options])
    target_options = ["--target", target] if target else []
    run_tool(["cmake", "--build", build, *target_options, f"-j{os.cpu_count() or 1}"])
    return build


def install_sfizz_render(root: Path) -> Path:
    destination = locations.bin_dir() / executable_name("sfizz_render")
    if destination.is_file():
        say(f"sfizz_render ya instalado en {destination.parent}")
        return destination
    with tempfile.TemporaryDirectory(dir=root, prefix=".build-sfizz.") as work:
        build = build_sfizz(Path(work), ("-DSFIZZ_RENDER=ON", "-DSFIZZ_SHARED=OFF"), None)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(build / "library" / "bin" / "sfizz_render", destination)
    destination.chmod(0o755)
    return destination


def install_libsfizz(root: Path) -> Path:
    """La biblioteca compartida para el piano en vivo de la app (la carga por ctypes; ZAPADA_LIBSFIZZ apunta a otra)."""
    from zapada.audio.sfizz_library import libsfizz_candidates

    destination = libsfizz_candidates()[0]
    if destination.is_file():
        say(f"libsfizz ya instalada en {destination.parent}")
        return destination
    with tempfile.TemporaryDirectory(dir=root, prefix=".build-libsfizz.") as work:
        build = build_sfizz(Path(work), ("-DSFIZZ_RENDER=OFF", "-DSFIZZ_SHARED=ON"), "sfizz_shared")
        built = sorted(path for path in (build / "library" / "lib").glob("libsfizz*") if not path.is_symlink())
        if not built:
            raise InstallError(f"la compilación no dejó libsfizz en {build}")
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(built[0], destination)
    return destination


def install_piano_sound(root: Path | None = None) -> int:
    """Salamander Grand Piano V3 (SFZ, CC-BY 3.0) en la carpeta del piano (zapada.runtime.locations), el renderizador sfizz_render (BSD-2-Clause,
    compilado de las fuentes oficiales) en la carpeta de programas y libsfizz en la de bibliotecas (zapada.runtime.locations). Idempotente. Necesita cmake y un
    compilador de C++ (y Ninja si está) en Linux y macOS; en Windows solo baja el piano y explica el resto."""
    root = root or locations.piano_dir()
    root.mkdir(parents=True, exist_ok=True)
    piano = install_salamander(root)
    if sys.platform == "win32":
        say(SFIZZ_WINDOWS_STEP)
        say(f"Piano listo: {piano / SALAMANDER_SFZ}")
        return 0
    if shutil.which("cmake") is None:
        say("Falta cmake (y un compilador de C++) para compilar sfizz: instalalo y volvé a correr este comando.")
        return 1
    renderer = install_sfizz_render(root)
    library = install_libsfizz(root)
    say(f"Listo: {piano / SALAMANDER_SFZ}, {renderer} y {library}")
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
    (entry.parent / "zapada.desktop").unlink(missing_ok=True)
    entry.write_text(DESKTOP_ENTRY.format(command=desktop_command(environ), description=read_description()),
                     encoding="utf-8")
    if shutil.which("update-desktop-database"):
        subprocess.run(["update-desktop-database", str(entry.parent)], check=False)
    return entry


def install_desktop() -> int:
    """Installs the Zapada Studio launcher in the applications menu. Linux only: on Windows and macOS the installer
    brings its own shortcut."""
    if not sys.platform.startswith("linux"):
        say(f"install-desktop no aplica en {sys.platform}: el acceso al menú lo trae el empaquetado de cada sistema.")
        return 0
    say(f"Instalado: {write_desktop_entry()}")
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
    """Los .py de la app y de sus subpaquetes cuyos textos se extraen: keyboard.py y falling_roll.py usan su propia
    tr() y se extraen de i18n/visualization_strings.py, que va al final."""
    extra = application_directory / TRANSLATION_EXTRA_SOURCE
    sources = sorted(path for path in application_directory.rglob("*.py")
                     if path.name not in TRANSLATION_EXCLUDED_SOURCES and path != extra)
    return [*sources, extra]


def update_translations(translations_directory: Path | None = None,
                        targets: Mapping[str, str] = TRANSLATION_TARGETS) -> int:
    """Extrae los textos de la interfaz (inglés) a un zapada_<código>.ts por idioma y compila cada uno a .qm. Después de
    editar textos hay que completar las traducciones nuevas en cada .ts."""
    application_directory = engines.SOURCE_DIR / "zapada" / "app"
    directory = translations_directory or application_directory / "i18n"
    scripts = Path(sys.executable).parent
    lupdate, lrelease = (shutil.which(name, path=str(scripts)) or name for name in ("pyside6-lupdate", "pyside6-lrelease"))
    sources = translation_sources(application_directory)
    for code, target_language in targets.items():
        translations = directory / f"zapada_{code}.ts"
        run_tool([lupdate, "-no-obsolete", "-target-language", target_language, *sources, "-ts", translations])
        run_tool([lrelease, translations, "-qm", translations.with_suffix(".qm")])
    return 0


def run_installer(install: Callable[[], int]) -> int:
    """Corre un instalador como comando: los errores esperados (descarga, compilación, instalación) salen como una línea
    en stderr y código 1, no como un traceback."""
    try:
        return run_cli(install)
    except InstallError as error:
        print(f"Error: {error}", file=sys.stderr)
    except subprocess.CalledProcessError as error:
        print(f"Error: falló `{' '.join(map(str, error.cmd))}` (código {error.returncode})", file=sys.stderr)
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


def run_update_translations(arguments: Sequence[str]) -> int:
    return run_installer(update_translations)
