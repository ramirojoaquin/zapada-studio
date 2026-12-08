"""Instaladores de lo que no viaja con el repositorio: el piano abierto, el modelo de texto de Audiveris, el lanzador del
escritorio, el entorno de Transkun solo para CPU y las traducciones.

Reemplazan a los scripts de bash: corren igual en Linux, Windows y macOS. Las descargas usan el descargador de
zapada.model_downloads (varias conexiones por rangos, reintentos, `.part` que se retoma y sha256 antes de dejar el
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
from collections.abc import Callable, Sequence
from pathlib import Path

from zapada import engines
from zapada.errors import CodedError, run_cli
from zapada.model_downloads import ModelFile, download_model_file, file_sha256

PIANO_ROOT_VARIABLE = "ZAPADA_PIANO_ROOT"
DOWNLOAD_CONNECTIONS = 16
PROGRESS_STEP_PERCENT = 10

TESSDATA_COMMIT = "ced78752cc61322fb554c280d13360b35b8684e4"
TESSDATA_FILE = ModelFile(
    name="eng.traineddata", sha256="daa0c97d651c19fba3b25e81317cd697e9908c8208090c94c3905381c23fc047", size=23466654,
    urls=(f"https://raw.githubusercontent.com/tesseract-ocr/tessdata/{TESSDATA_COMMIT}/eng.traineddata",))
TESSDATA_CONNECTIONS = 4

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
    "dejá sfizz_render.exe en ~/.local/bin y sfizz.dll en ~/.local/lib (o apuntá ZAPADA_LIBSFIZZ a la DLL).")

DESKTOP_ENTRY = """[Desktop Entry]
Type=Application
Name=Zapada Studio
Comment=Reproductor y transcripción de piano con piano roll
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


def piano_root() -> Path:
    return Path(os.environ.get(PIANO_ROOT_VARIABLE) or engines.MODELS_DIR / "piano")


def local_directory(name: str) -> Path:
    """~/.local/<name>: donde la instalación deja binarios (bin) y bibliotecas (lib), en las tres plataformas."""
    return Path.home() / ".local" / name


def executable_name(name: str) -> str:
    return f"{name}.exe" if sys.platform == "win32" else name


def install_tessdata(target_directory: Path | None = None) -> Path:
    """eng.traineddata de tesseract-ocr/tessdata (Apache 2.0) en engines/omr/vendor/tessdata. Es el modelo completo, con
    el motor legacy: el paquete del sistema solo trae LSTM y Audiveris pide el legacy. Idempotente."""
    directory = target_directory or engines.ENGINES["omr"].directory / "vendor" / "tessdata"
    target = directory / TESSDATA_FILE.name
    if target.is_file() and file_sha256(target) == TESSDATA_FILE.sha256:
        say(f"tessdata ya instalado: {target}")
        return target
    download(TESSDATA_FILE, directory, TESSDATA_CONNECTIONS)
    say(f"tessdata instalado: {target}")
    return target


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
    destination = local_directory("bin") / executable_name("sfizz_render")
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
    from zapada.sfizz_library import libsfizz_candidates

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
    """Salamander Grand Piano V3 (SFZ, CC-BY 3.0) en <ruta local>, el renderizador sfizz_render (BSD-2-Clause,
    compilado de las fuentes oficiales) en ~/.local/bin y libsfizz en ~/.local/lib. Idempotente. Necesita cmake y un
    compilador de C++ (y Ninja si está) en Linux y macOS; en Windows solo baja el piano y explica el resto."""
    root = root or piano_root()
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


def install_desktop() -> int:
    """Instala el lanzador de Zapada Studio en el menú de aplicaciones (solo archivos en ~/.local/share). Solo Linux:
    en Windows y macOS el empaquetado trae su propio acceso."""
    if not sys.platform.startswith("linux"):
        say(f"install-desktop no aplica en {sys.platform}: el acceso al menú lo trae el empaquetado de cada sistema.")
        return 0
    entry = desktop_entry_path()
    icon_directory = entry.parents[1] / "icons" / "hicolor" / "scalable" / "apps"
    entry.parent.mkdir(parents=True, exist_ok=True)
    icon_directory.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(engines.REPOSITORY_DIR / "assets" / "zapada.svg", icon_directory / "zapada.svg")
    (entry.parent / "zapada.desktop").unlink(missing_ok=True)
    command = " ".join(f'"{part}"' if " " in part else part for part in (*engines.CLI_PROGRAM, "app"))
    entry.write_text(DESKTOP_ENTRY.format(command=command), encoding="utf-8")
    if shutil.which("update-desktop-database"):
        subprocess.run(["update-desktop-database", str(entry.parent)], check=False)
    say(f"Instalado: {entry}")
    return 0


def build_transkun_cpu(arguments: Sequence[str]) -> int:
    """Arma el entorno de Transkun con PyTorch solo para CPU (sin las ruedas de NVIDIA CUDA): para computadoras sin GPU
    NVIDIA. Uso: build-transkun-cpu [carpeta-del-entorno] (por omisión engines/transkun/.venv). Instala lo mismo que
    engines/transkun/pyproject.toml con el índice CPU de PyTorch (uv pip --torch-backend cpu; `uv sync` todavía no lo
    admite). No toca pyproject.toml ni uv.lock. Se niega a pisar un entorno que ya existe."""
    engine_directory = engines.ENGINES["transkun"].directory
    venv_directory = Path(arguments[0]) if arguments else engine_directory / ".venv"
    if shutil.which("uv") is None:
        print("Falta uv: https://docs.astral.sh/uv/", file=sys.stderr)
        return 1
    if venv_directory.exists():
        print(f"Ya existe {venv_directory}: borralo a mano o elegí otra carpeta", file=sys.stderr)
        return 1
    python = engines.venv_python(venv_directory)
    version = (engine_directory / ".python-version").read_text(encoding="utf-8").strip()
    run_tool(["uv", "venv", "--python", version, venv_directory])
    run_tool(["uv", "pip", "install", "--python", python, "--torch-backend", "cpu", "-r",
              engine_directory / "pyproject.toml"])
    run_tool([python, "-c", "import torch; print('PyTorch', torch.__version__, '| CUDA disponible:', torch.cuda.is_available())"])
    size = sum(path.stat().st_size for path in venv_directory.rglob("*") if path.is_file())
    say(f"{venv_directory}: {size >> 20} MB")
    return 0


def translation_sources(application_directory: Path) -> list[Path]:
    """Los .py de la app cuyos textos se extraen: keyboard.py y falling_roll.py usan su propia tr() y se extraen de
    i18n/visualization_strings.py."""
    sources = sorted(path for path in application_directory.glob("*.py") if path.name not in TRANSLATION_EXCLUDED_SOURCES)
    return [*sources, application_directory / TRANSLATION_EXTRA_SOURCE]


def update_translations() -> int:
    """Extrae los textos de la interfaz (inglés) a la traducción al español y la compila a .qm. Después de editar
    textos hay que completar las traducciones nuevas en el .ts."""
    application_directory = engines.SOURCE_DIR / "zapada" / "app"
    translations = application_directory / "i18n" / "zapada_es.ts"
    scripts = Path(sys.executable).parent
    lupdate, lrelease = (shutil.which(name, path=str(scripts)) or name for name in ("pyside6-lupdate", "pyside6-lrelease"))
    run_tool([lupdate, "-no-obsolete", "-target-language", "es_ES", *translation_sources(application_directory), "-ts",
              translations])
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
    install_tessdata()
    return 0


def run_install_tessdata(arguments: Sequence[str]) -> int:
    return run_installer(install_tessdata_command)


def run_install_desktop(arguments: Sequence[str]) -> int:
    return run_installer(install_desktop)


def run_build_transkun_cpu(arguments: Sequence[str]) -> int:
    return run_installer(lambda: build_transkun_cpu(arguments))


def run_update_translations(arguments: Sequence[str]) -> int:
    return run_installer(update_translations)
