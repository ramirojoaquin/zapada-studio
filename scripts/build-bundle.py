"""Assembles the folder of the installed app (the layout of docs/formats.md, "Motor de IA de la app instalada"):
the embedded Python with the base packages in its site-packages, the code, uv, the native libraries and programs, the
General MIDI soundfont and the AI engine manifests. The packaging of each system (AppImage, .app, MSI) wraps it.

    python scripts/build-bundle.py <output> --platform linux|win32|darwin --sources <cache> --native <folder>
        --manifests <folder> [--python-platform x86_64-manylinux_2_34]

<cache> holds the files of packaging/sources.json (scripts/fetch-sources.py), <folder> the native build (lib/, bin/ and
the launcher), and the manifests come from scripts/build-engine-manifests.py.
"""
from __future__ import annotations

import argparse
import json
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
PLATFORM_LAYOUT = {
    "linux": {"python": "bin/python3", "site_packages": "lib/python3.12/site-packages", "uv": "uv"},
    "darwin": {"python": "bin/python3", "site_packages": "lib/python3.12/site-packages", "uv": "uv"},
    "win32": {"python": "python.exe", "site_packages": "Lib/site-packages", "uv": "uv.exe"},
}
ARCHIVES = {"linux": ("python-linux.tar.gz", "uv-linux.tar.gz"), "darwin": ("python-macos.tar.gz", "uv-macos.tar.gz"),
            "win32": ("python-windows.tar.gz", "uv-windows.zip")}
PTH_NAME = "zapada-app.pth"


def say(text: str) -> None:
    print(text, flush=True)


def unpack_python(archive: Path, target: Path) -> None:
    """python-build-standalone install_only archives hold one `python/` folder."""
    with tarfile.open(archive) as tar:
        tar.extractall(target.parent, filter="data")
    if target.parent / "python" != target:
        (target.parent / "python").rename(target)


def unpack_uv(archive: Path, bin_folder: Path, name: str) -> Path:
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
    python_archive, uv_archive = ARCHIVES[platform]
    python_home = output / "python"
    say(f"Python into {python_home}")
    unpack_python(sources / python_archive, python_home)
    python = python_home / layout["python"]
    site_packages = python_home / layout["site_packages"]
    unpack_uv(sources / uv_archive, output / "bin", layout["uv"])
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
    compile_bytecode(python, output)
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
