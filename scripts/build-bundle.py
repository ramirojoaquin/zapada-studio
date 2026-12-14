"""Assembles the folder of the installed app (the layout of docs/formats.md, "AI engine of the installed app"):
the embedded Python with the base packages in its site-packages, the code, uv, Deno, the native libraries and
programs, the General MIDI soundfont and the AI engine manifests. The packaging of each system (AppImage, .app, MSI)
wraps it.

    python scripts/build-bundle.py <output> --platform linux|win32|darwin --sources <cache> --native <folder>
        --manifests <folder> [--python-platform x86_64-manylinux_2_34]

<cache> holds the files of packaging/sources.json (scripts/fetch-sources.py), <folder> the native build (lib/, bin/ and
the launcher), and the manifests come from scripts/build-engine-manifests.py.
"""
from __future__ import annotations

import argparse
import json
import py_compile
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path

REPOSITORY_DIR = Path(__file__).resolve().parents[1]
APP_FOLDERS = ("src", "engines", "assets")
APP_FILES = ("pyproject.toml", "LICENSE", "README.md")
IGNORED_IN_APP = shutil.ignore_patterns("__pycache__", "*.pyc", ".venv", "vendor", "state", ".pytest_cache")
# Python's own tests and tools the app never runs.
PYTHON_UNUSED = ("test", "idlelib", "tkinter", "turtledemo", "ensurepip", "lib2to3", "pydoc_data")
# Qt developer tools of the PySide6 wheel (the installed app does not edit .ui files or translations).
QT_UNUSED = ("designer", "assistant", "linguist", "lupdate", "lrelease", "qmlls", "qmllint", "qmlformat",
             "Designer.app", "Assistant.app", "Linguist.app", "examples", "include", "glue", "typesystems", "doc")
# Windows only (the MSI pays for every file it installs): what the app never runs, so the
# bundle has far fewer files and megabytes.
PYTHON_UNUSED_WINDOWS = ("tcl", "Scripts")
PACKAGES_UNUSED = ("pip", "setuptools", "pkg_resources", "wheel", "_distutils_hack")
# Folders of the packages that only hold their own tests.
TEST_FOLDERS = ("tests", "SelfTest")
# Qt modules of the essentials wheel that no code imports (tests/test_architecture.py): Qt Quick, QML, the designer and
# the Help, Sql and UiTools modules, each as its libraries, its Python module and its stubs.
QT_UNUSED_MODULES = ("Qt6Quick*", "Qt6Qml*", "Qt6Lottie*", "Qt6Labs*", "Qt6Designer*", "Qt6Help*", "Qt6Sql*",
                     "Qt6UiTools*", "QtQuick*", "QtQml*", "QtDesigner*", "QtHelp*", "QtSql*", "QtUiTools*")
# Folders of the Qt wheel: QML modules, plugins of unused modules and the Qt Quick tooling.
QT_UNUSED_FOLDERS = ("qml", "plugins/designer", "plugins/qmltooling", "plugins/sqldrivers", "plugins/generic",
                     "plugins/platforminputcontexts", "plugins/vectorimageformats")
# Type stubs nothing reads at run time (librosa's are read by lazy_loader, so they stay), and the files that only
# build extension modules: import libraries, Cython sources and C headers.
STUB_PACKAGES = ("PySide6", "numpy", "scipy", "matplotlib", "numba", "sklearn")
BUILD_FILE_SUFFIXES = (".lib", ".a", ".pyx", ".pxd", ".h")
# Verovio always loads Bravura and Leipzig; the other music fonts are never selected.
VEROVIO_UNUSED_FONTS = ("Gootville", "Leland", "Petaluma")
# Packages kept as folders because they read their own files by path (Numba caches next to the source, lazy_loader
# reads the .pyi stubs) or load data from it. Every other package made only of .py files goes in the zip.
ZIP_EXCLUDED_PACKAGES = ("numba", "librosa", "lazy_loader", "pooch", "joblib", "qtpy", "qtawesome")
# yt-dlp reads the JavaScript of its YouTube challenge solver with importlib.resources, which works inside a zip.
ZIP_DATA_SUFFIXES = {"yt_dlp": (".js",)}
STDLIB_ARCHIVE = "python312.zip"
PACKAGES_ARCHIVE = "zapada-packages.zip"
PLATFORM_LAYOUT = {
    "linux": {"python": "bin/python3", "site_packages": "lib/python3.12/site-packages", "uv": "uv", "deno": "deno"},
    "darwin": {"python": "bin/python3", "site_packages": "lib/python3.12/site-packages", "uv": "uv", "deno": "deno"},
    "win32": {"python": "python.exe", "site_packages": "Lib/site-packages", "uv": "uv.exe", "deno": "deno.exe"},
}
ARCHIVES = {"linux": ("python-linux.tar.gz", "uv-linux.tar.gz", "deno-linux.zip"),
            "darwin": ("python-macos.tar.gz", "uv-macos.tar.gz", "deno-macos.zip"),
            "win32": ("python-windows.tar.gz", "uv-windows.zip", "deno-windows.zip")}
PTH_NAME = "zapada-app.pth"


def say(text: str) -> None:
    print(text, flush=True)


def unpack_python(archive: Path, target: Path) -> None:
    """python-build-standalone install_only archives hold one `python/` folder."""
    with tarfile.open(archive) as tar:
        tar.extractall(target.parent, filter="data")
    if target.parent / "python" != target:
        (target.parent / "python").rename(target)


def unpack_program(archive: Path, bin_folder: Path, name: str) -> Path:
    bin_folder.mkdir(parents=True, exist_ok=True)
    target = bin_folder / name
    if archive.suffix == ".zip":
        with zipfile.ZipFile(archive) as bundle_zip:
            target.write_bytes(bundle_zip.read(name))
    else:
        with tarfile.open(archive) as tar:
            member = next(member for member in tar.getmembers() if Path(member.name).name == name)
            target.write_bytes(tar.extractfile(member).read())
    target.chmod(0o755)
    return target


def export_requirements(folder: Path) -> Path:
    """The base dependencies of uv.lock with their hashes (no extras: the AI engine is downloaded on first start)."""
    requirements = folder / "requirements.txt"
    subprocess.run(["uv", "export", "--frozen", "--no-dev", "--no-emit-project", "--format", "requirements-txt",
                    "--no-header", "--quiet", "-o", str(requirements)], cwd=REPOSITORY_DIR, check=True)
    return requirements


def install_base(python: Path, site_packages: Path, requirements: Path, python_platform: str | None) -> None:
    command = ["uv", "pip", "install", "--python", str(python), "--target", str(site_packages), "--require-hashes",
               "--no-deps", "--only-binary", ":all:", "--link-mode", "copy", "--no-cache", "--compile-bytecode",
               "--quiet", "-r", str(requirements)]
    if python_platform:
        command += ["--python-platform", python_platform]
    subprocess.run(command, check=True)


def copy_app(target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    for folder in APP_FOLDERS:
        shutil.copytree(REPOSITORY_DIR / folder, target / folder, ignore=IGNORED_IN_APP)
    for name in APP_FILES:
        shutil.copy2(REPOSITORY_DIR / name, target / name)


def remove_unused(python_home: Path, site_packages: Path, platform: str) -> None:
    standard_library = python_home / ("Lib" if platform == "win32" else "lib/python3.12")
    for name in PYTHON_UNUSED:
        shutil.rmtree(standard_library / name, ignore_errors=True)
    qt_folder = site_packages / "PySide6"
    for name in QT_UNUSED:
        for path in [*qt_folder.glob(name), *qt_folder.glob(f"Qt/{name}"), *qt_folder.glob(f"{name}.exe")]:
            if path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink()


def remove_matching(folder: Path, patterns: tuple[str, ...]) -> None:
    for pattern in patterns:
        for path in sorted(folder.glob(pattern)):
            if path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink()


def prune_windows(python_home: Path, site_packages: Path) -> None:
    """Drops from the Windows bundle what the app never runs: the Tcl/Tk files, pip and its kin, the tests of every
    package, the Qt modules nobody imports (and their stubs, QML files and translations but Qt's own), the type stubs
    of PySide6 and NumPy, and the Verovio music fonts that are never selected."""
    remove_matching(python_home, PYTHON_UNUSED_WINDOWS)
    remove_matching(python_home / "DLLs", ("_tkinter.pyd", "tcl*.dll", "tk*.dll"))
    for name in PACKAGES_UNUSED:
        remove_matching(site_packages, (name, f"{name}-*.dist-info"))
    for folder in TEST_FOLDERS:
        for path in sorted(site_packages.rglob(folder)):
            if path.is_dir():
                shutil.rmtree(path)
    qt_folder = site_packages / "PySide6"
    remove_matching(qt_folder, QT_UNUSED_MODULES)
    remove_matching(qt_folder, tuple(f"{name}.*" for name in QT_UNUSED_MODULES if name.startswith("Qt") and
                                     not name.startswith("Qt6")))
    remove_matching(qt_folder, QT_UNUSED_FOLDERS)
    remove_matching(qt_folder / "Qt", QT_UNUSED_FOLDERS)
    translations = qt_folder / "translations"
    if translations.is_dir():
        for path in translations.glob("*.qm"):
            if not path.name.startswith("qtbase_"):
                path.unlink()
    for name in STUB_PACKAGES:
        for path in (site_packages / name).rglob("*.pyi"):
            path.unlink()
    for suffix in BUILD_FILE_SUFFIXES:
        for path in site_packages.rglob(f"*{suffix}"):
            path.unlink()
    shutil.rmtree(site_packages / "matplotlib" / "mpl-data" / "sample_data", ignore_errors=True)
    remove_matching(site_packages / "verovio" / "data", tuple(f"{font}*" for font in VEROVIO_UNUSED_FONTS))


def is_only_python(folder: Path) -> bool:
    """A folder with nothing but .py files (and their bytecode): no extension module, no data file, but for the
    packages that read theirs through importlib.resources, which zipimport serves."""
    allowed = (".py", ".pyc", *ZIP_DATA_SUFFIXES.get(folder.name, ()))
    return (folder / "__init__.py").is_file() and all(
        path.suffix in allowed or path.name == "py.typed" for path in folder.rglob("*") if path.is_file())


def write_archive(archive: Path, root: Path, folders: list[Path]) -> int:
    """The .py of every folder and its bytecode, uncompressed (the MSI's own cabinets compress it better), at the same
    relative paths from `root`. The bytecode is unchecked-hash: zipimport loads it without comparing it to the
    source, which stays in the archive for tracebacks. The folders are removed from the disk. Returns the file count."""
    count = 0
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_STORED) as zipped, tempfile.TemporaryDirectory() as scratch:
        compiled = Path(scratch) / "module.pyc"
        for folder in folders:
            files = sorted(path for path in folder.rglob("*") if path.is_file()) if folder.is_dir() else [folder]
            for path in files:
                if "__pycache__" in path.parts or path.suffix == ".pyc":
                    continue
                name = path.relative_to(root).as_posix()
                zipped.write(path, name)
                if path.suffix == ".py":
                    py_compile.compile(str(path), cfile=str(compiled), dfile=f"{archive.name}/{name}", doraise=True,
                                       invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH)
                    zipped.write(compiled, name + "c")
                count += 1
            if folder.is_dir():
                shutil.rmtree(folder)
            else:
                folder.unlink()
    return count


def zip_modules(standard_library: Path, site_packages: Path, archive_directory: Path) -> None:
    """The standard library into python312.zip next to the interpreter (Python looks there on its own; only os.py,
    which marks the folder as the standard library, stays loose) and every pure Python package into one archive that
    zapada-app.pth adds to sys.path. The extension modules, the Qt plugins and the data files stay as files: a
    zipped package cannot load a DLL or read a path. Their .dist-info folders stay too, for importlib.metadata."""
    if sys.version_info[:2] != (3, 12):
        raise SystemExit("the bytecode in the archives is only valid for the Python 3.12 of the bundle")
    standard_files = [path for path in sorted(standard_library.iterdir())
                      if path.name not in ("site-packages", "lib-dynload", "os.py")]
    write_archive(archive_directory / STDLIB_ARCHIVE, standard_library, standard_files)
    packages = [path for path in sorted(site_packages.iterdir())
                if path.is_dir() and path.name.isidentifier() and path.name != "__pycache__"
                and path.name not in ZIP_EXCLUDED_PACKAGES and is_only_python(path)]
    write_archive(site_packages / PACKAGES_ARCHIVE, site_packages, packages)
    with (site_packages / PTH_NAME).open("a", encoding="utf-8") as pth:
        pth.write(f"{PACKAGES_ARCHIVE}\n")


def check_zipped_imports(python: Path) -> None:
    """Starts the bundled Python and imports what comes out of the archives, so a broken layout fails the build
    and not the installed app."""
    code = ("import encodings, json, os, ssl, sqlite3, multiprocessing, importlib.metadata, yt_dlp, mido, zipimport;"
            "from yt_dlp.extractor.youtube.jsc._builtin.vendor import load_script;"
            "assert load_script('yt.solver.core.js'), 'the solver of yt-dlp is not readable';"
            "assert isinstance(json.__loader__, zipimport.zipimporter), json.__loader__;"
            "assert isinstance(yt_dlp.__loader__, zipimport.zipimporter), yt_dlp.__loader__")
    subprocess.run([str(python), "-I", "-c", code], check=True)


def copy_native(native: Path, root: Path) -> None:
    for folder in ("lib", "bin"):
        if (native / folder).is_dir():
            shutil.copytree(native / folder, root / folder, dirs_exist_ok=True, symlinks=True)


def copy_shared(sources: Path, manifests: Path, root: Path, platform: str) -> None:
    soundfonts = root / "share" / "soundfonts"
    soundfonts.mkdir(parents=True, exist_ok=True)
    for name in ("MuseScore_General.sf3", "MuseScore_General_License.md"):
        shutil.copy2(sources / name, soundfonts / name)
    engines = root / "share" / "engines"
    engines.mkdir(parents=True, exist_ok=True)
    copied = [shutil.copy2(manifest, engines / manifest.name)
              for manifest in sorted(manifests.glob(f"{platform}-*.json"))]
    if not copied:
        raise SystemExit(f"no {platform}-*.json manifest in {manifests}")


def compile_bytecode(python: Path, root: Path) -> None:
    """Bytecode of the app written at build time with the embedded Python (uv already compiled the packages): an
    AppImage is read-only, so without it every start would compile the whole app again."""
    for folder in (root / "app" / "src", root / "app" / "engines"):
        subprocess.run([str(python), "-I", "-m", "compileall", "-q", "-j", "0", "-x", r"/tests?/", str(folder)],
                       check=True, stdout=subprocess.DEVNULL)


def folder_size(folder: Path) -> int:
    return sum(path.stat().st_size for path in folder.rglob("*") if path.is_file() and not path.is_symlink())


def build(output: Path, platform: str, sources: Path, native: Path, manifests: Path,
          python_platform: str | None) -> Path:
    if output.exists():
        shutil.rmtree(output)
    output.mkdir(parents=True)
    layout = PLATFORM_LAYOUT[platform]
    python_archive, uv_archive, deno_archive = ARCHIVES[platform]
    python_home = output / "python"
    say(f"Python into {python_home}")
    unpack_python(sources / python_archive, python_home)
    python = python_home / layout["python"]
    site_packages = python_home / layout["site_packages"]
    unpack_program(sources / uv_archive, output / "bin", layout["uv"])
    # The JavaScript runtime yt-dlp needs for YouTube: a clean machine has no Node.js or Deno of its own.
    unpack_program(sources / deno_archive, output / "bin", layout["deno"])
    with tempfile.TemporaryDirectory(prefix="zapada-bundle-") as folder:
        say("Base packages from uv.lock")
        install_base(python, site_packages, export_requirements(Path(folder)), python_platform)
    say("App code, native part, soundfont and engine manifests")
    copy_app(output / "app")
    # Relative to site-packages: python/lib/python3.12/site-packages, or python/Lib/site-packages on Windows.
    (site_packages / PTH_NAME).write_text("../../../../app/src\n" if platform != "win32" else "../../../app/src\n",
                                          encoding="utf-8")
    copy_native(native, output)
    copy_shared(sources, manifests, output, platform)
    remove_unused(python_home, site_packages, platform)
    if platform == "win32":
        prune_windows(python_home, site_packages)
    compile_bytecode(python, output)
    if platform == "win32":
        zip_modules(python_home / "Lib", site_packages, python_home)
        check_zipped_imports(python)
    (output / "bundle.json").write_text(json.dumps({"platform": platform, "python": "3.12"}, indent=2) + "\n",
                                        encoding="utf-8")
    say(f"Bundle ready: {output} ({folder_size(output) / 1e6:.0f} MB)")
    return output


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("output", type=Path)
    parser.add_argument("--platform", required=True, choices=sorted(PLATFORM_LAYOUT))
    parser.add_argument("--sources", type=Path, required=True)
    parser.add_argument("--native", type=Path, required=True)
    parser.add_argument("--manifests", type=Path, required=True)
    parser.add_argument("--python-platform", help="uv's target platform for the wheels (the Linux glibc floor)")
    arguments = parser.parse_args()
    build(arguments.output, arguments.platform, arguments.sources, arguments.native, arguments.manifests,
          arguments.python_platform)
    return 0


if __name__ == "__main__":
    sys.exit(main())
