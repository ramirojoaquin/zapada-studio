"""Third-party programs installed with one click into the vendor location (`zapada.runtime.locations`): Audiveris
(optical music recognition) with the full English tessdata it needs, MuseScore 4 (engraving and MuseScore files) and,
on demand, OpenUtau-Chiaki's command line with the CHiAKi voice inside (the singing voice of `sing-lyrics`).

Each package is the official release file, verified by the sha256 that GitHub publishes for it, and unpacked without
administrator rights into `<vendor>/<add-on>`:
- an AppImage is extracted with its own `--appimage-extract`, so it runs without FUSE;
- a .deb is unpacked here (an `ar` archive whose `data.tar` is compressed with zstd, xz or gzip);
- a .dmg is mounted read-only with `hdiutil` and its .app copied with `ditto`;
- an .msi gets an administrative install (`msiexec /a`), which only unpacks its files;
- a .tar.gz or a .zip (a .nupkg is a zip) is unpacked here, keeping only the folder of the program.

The CHiAKi voice comes inside the official OpenUtau-Chiaki packages, which its terms name as its download; its terms
say that downloading it accepts them, so `install-addon openutau` needs `--accept-terms` (the app asks first,
docs/licenses.md).

`addon.json` in the add-on folder records the version and the executable relative to that folder: the score engine
finds the programs through it. Standard library and filelock only (zstandard is imported when a .deb is unpacked): the
score engine imports this module in its own process.
"""
from __future__ import annotations

import argparse
import io
import json
import logging
import os
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import BinaryIO

from filelock import FileLock

from zapada.errors import CodedError, run_cli
from zapada.files import write_json_atomically
from zapada.progress import PlannedStep, ProgressReporter
from zapada.runtime import locations
from zapada.runtime.model_downloads import ModelFile, download_model_file, file_sha256
from zapada.runtime.processes import hidden_window_options

AUDIVERIS = "audiveris"
MUSESCORE = "musescore"
OPENUTAU = "openutau"
# The add-ons the first start downloads; OpenUtau only comes when the person asks for the singing voice and accepts its
# terms.
ADDONS = (AUDIVERIS, MUSESCORE)
ON_DEMAND_ADDONS = (OPENUTAU,)
INSTALLABLE_ADDONS = (*ADDONS, *ON_DEMAND_ADDONS)
DISPLAY_NAMES = {MUSESCORE: "MuseScore", AUDIVERIS: "Audiveris", OPENUTAU: "OpenUtau-Chiaki"}
# Add-ons whose terms are accepted on install, with the date of the terms they bundle.
TERMS_DATES = {OPENUTAU: "2026-12-07"}
ACCEPT_TERMS_ARGUMENT = "--accept-terms"
LINUX, WINDOWS, MACOS = "linux", "win32", "darwin"

AUDIVERIS_VERSION = "5.11.0"
MUSESCORE_VERSION = "4.7.8"
AUDIVERIS_RELEASE = f"https://github.com/Audiveris/audiveris/releases/download/{AUDIVERIS_VERSION}"
MUSESCORE_RELEASE = f"https://github.com/musescore/MuseScore/releases/download/v{MUSESCORE_VERSION}"
MUSESCORE_BUILD = f"MuseScore-Studio-{MUSESCORE_VERSION}.261202124"
OPENUTAU_VERSION = "1.2.1"
OPENUTAU_RELEASE = f"https://github.com/chiakich/OpenUtau-chiaki/releases/download/v{OPENUTAU_VERSION}"
# The voice inside the package: its folder, relative to the add-on folder, and its version (character.yaml).
CHIAKI_FOLDER = "Singers/Chiaki"
CHIAKI_VERSION = "1.8"

ADDON_FILE_NAME = "addon.json"
DOWNLOADS_FOLDER = ".downloads"
LOCK_NAME = ".install.lock"
DOWNLOAD_STEP = "download-addon"
INSTALL_STEP = "install-addon"
logger = logging.getLogger(__name__)

DOWNLOAD_CONNECTIONS = 8
UNPACK_TIMEOUT_SECONDS = 30 * 60

TESSDATA = "tessdata"
TESSDATA_COMMIT = "ced78752cc61322fb554c280d13360b35b8684e4"
TESSDATA_FILE = ModelFile(
    name="eng.traineddata", sha256="daa0c97d651c19fba3b25e81317cd697e9908c8208090c94c3905381c23fc047", size=23466654,
    urls=(f"https://raw.githubusercontent.com/tesseract-ocr/tessdata/{TESSDATA_COMMIT}/eng.traineddata",))
TESSDATA_CONNECTIONS = 4

# A development checkout keeps Audiveris and tessdata in engines/omr/vendor (ignored by git); it is only read, after
# the vendor location.
DEVELOPMENT_VENDOR_DIR = Path(__file__).resolve().parents[3] / "engines" / "omr" / "vendor"
DEVELOPMENT_EXECUTABLES = {AUDIVERIS: DEVELOPMENT_VENDOR_DIR / "audiveris" / "bin" / "Audiveris"}


@dataclass(frozen=True)
class AddonPackage:
    """The release file of an add-on for one system: how it is unpacked (`appimage`, `deb`, `dmg`, `msi`, `tar` or
    `zip`), the folder of the archive whose contents are kept (a .deb installs under /opt/<name>) and the executable
    to look for after unpacking, by its path relative to the add-on folder or, for an .msi whose layout is not fixed,
    by its file name."""

    addon: str
    version: str
    kind: str
    file: ModelFile
    executable: str
    archive_root: str = ""


def _github_file(release: str, name: str, sha256: str, size: int) -> ModelFile:
    return ModelFile(name=name, sha256=sha256, size=size, urls=(f"{release}/{name}",))


# Sizes and sha256 are the ones GitHub publishes for each release asset ("digest").
ADDON_PACKAGES: dict[tuple[str, str], AddonPackage] = {
    (AUDIVERIS, LINUX): AddonPackage(
        AUDIVERIS, AUDIVERIS_VERSION, "deb", _github_file(
            AUDIVERIS_RELEASE, f"Audiveris-{AUDIVERIS_VERSION}-ubuntu22.04-x86_64.deb",
            "ae714594f40e54b1a4951fc3f914f08ae38fe5d07b7f2283b1a904fdb6e0a318", 78048872),
        "bin/Audiveris", archive_root="opt/audiveris"),
    (AUDIVERIS, MACOS): AddonPackage(
        AUDIVERIS, AUDIVERIS_VERSION, "dmg", _github_file(
            AUDIVERIS_RELEASE, f"Audiveris-{AUDIVERIS_VERSION}-macosx-arm64.dmg",
            "17491af8b6d40153b031dd1f0815e37213f0999ef23f10586af46706e59b2eb6", 84929243),
        "Audiveris.app/Contents/MacOS/Audiveris"),
    (AUDIVERIS, WINDOWS): AddonPackage(
        AUDIVERIS, AUDIVERIS_VERSION, "msi", _github_file(
            AUDIVERIS_RELEASE, f"Audiveris-{AUDIVERIS_VERSION}-windows-x86_64.msi",
            "ac221b0d39a90e32b7f43dbf9f5d5a45ff8b5424076af21b65278955688dac71", 85062430),
        "Audiveris.exe"),
    (MUSESCORE, LINUX): AddonPackage(
        MUSESCORE, MUSESCORE_VERSION, "appimage", _github_file(
            MUSESCORE_RELEASE, f"{MUSESCORE_BUILD}-x86_64.AppImage",
            "afd44bd4917225b6ec6e7030ed2e9085250ac5f33e5ff617d7f9cdab7b4d5979", 192752120),
        "squashfs-root/AppRun"),
    (MUSESCORE, MACOS): AddonPackage(
        MUSESCORE, MUSESCORE_VERSION, "dmg", _github_file(
            MUSESCORE_RELEASE, f"{MUSESCORE_BUILD}.dmg",
            "9d6f24d9cdf7293a1c6e9c5486e8f281ea18c91bf6794c48bc20ded255e63207", 207020503),
        "MuseScore 4.app/Contents/MacOS/mscore"),
    (MUSESCORE, WINDOWS): AddonPackage(
        MUSESCORE, MUSESCORE_VERSION, "msi", _github_file(
            MUSESCORE_RELEASE, f"{MUSESCORE_BUILD}-x86_64.msi",
            "1c0e0b3d25c5ca67aaffef0e6930a04c52e1e2c75c94170902bcff8b33c12dad", 134897664),
        "MuseScore4.exe"),
    # OpenUtau-Chiaki publishes its command line alone only for Linux; on Windows its portable zip and on macOS the
    # full package of its updater (a zip) carry the same command line, the voice and their runtime.
    (OPENUTAU, LINUX): AddonPackage(
        OPENUTAU, OPENUTAU_VERSION, "tar", _github_file(
            OPENUTAU_RELEASE, "OpenUtau-Chiaki-cli-linux-x64.tar.gz",
            "70a0af12d1c595e42cf829af56980dc3c14ca77379a7117a39ac79a14bf22f1f", 570282908),
        "OpenUtau.Cli"),
    (OPENUTAU, MACOS): AddonPackage(
        OPENUTAU, OPENUTAU_VERSION, "zip", _github_file(
            OPENUTAU_RELEASE, f"OpenUtau.Chiaki-{OPENUTAU_VERSION}-osx-arm64-full.nupkg",
            "1dfad5203bf4226ac9967c74713ac69f506ea83affa270684a379fb3a1332ac6", 610885588),
        "OpenUtau.Cli", archive_root="lib/app/Contents/MacOS"),
    (OPENUTAU, WINDOWS): AddonPackage(
        OPENUTAU, OPENUTAU_VERSION, "zip", _github_file(
            OPENUTAU_RELEASE, "OpenUtau-Chiaki-win-x64-Portable.zip",
            "70d2cd5fc90f7318057e946d51d71143d61ade6b74f61bab31403a2a6a679862", 619317373),
        "OpenUtau.Cli.exe", archive_root="current"),
}

ProgressCallback = Callable[[int, int], None]


def addon_dir(addon: str, environ: Mapping[str, str] | None = None) -> Path:
    return locations.vendor_dir(environ) / addon


def read_installed(addon: str, environ: Mapping[str, str] | None = None) -> dict | None:
    """The `addon.json` of an installed add-on, or None if it is not installed (or the file cannot be read)."""
    path = addon_dir(addon, environ) / ADDON_FILE_NAME
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return record if isinstance(record, dict) and isinstance(record.get("executable"), str) else None


def find_executable(addon: str, environ: Mapping[str, str] | None = None) -> Path | None:
    """The executable of an installed add-on: the one `addon.json` records, or the development checkout's one."""
    record = read_installed(addon, environ)
    if record is not None:
        executable = addon_dir(addon, environ) / record["executable"]
        if executable.is_file():
            return executable
    development = DEVELOPMENT_EXECUTABLES.get(addon)
    return development if development is not None and development.is_file() else None


MUSESCORE_APPIMAGE = "MuseScore4.AppImage"
MUSESCORE_WINDOWS_EXECUTABLE = "MuseScore4.exe"
MUSESCORE_MACOS_EXECUTABLE = Path("/Applications/MuseScore 4.app/Contents/MacOS/mscore")
MUSESCORE_COMMANDS = ("mscore4portable", "mscore")


def find_musescore() -> Path:
    """The MuseScore 4 executable: ZAPADA_MUSESCORE_BIN, then the one installed with one click (vendor location), the
    app data `bin` folder (AppImage on Linux, exe on Windows), the standard macOS install and the commands on the
    PATH. If there is none it is the `bin` folder path, which is not a file."""
    configured = os.environ.get("ZAPADA_MUSESCORE_BIN")
    if configured:
        return Path(configured)
    installed = find_executable(MUSESCORE)
    if installed is not None:
        return installed
    bundled = locations.bin_dir() / (MUSESCORE_WINDOWS_EXECUTABLE if sys.platform == "win32" else MUSESCORE_APPIMAGE)
    candidates = [bundled, MUSESCORE_MACOS_EXECUTABLE]
    candidates.extend(Path(found) for command in MUSESCORE_COMMANDS if (found := shutil.which(command)))
    return next((candidate for candidate in candidates if candidate.is_file()), bundled)


OPENUTAU_DIR_VARIABLE = "ZAPADA_OPENUTAU_DIR"


def find_openutau(environ: Mapping[str, str] | None = None) -> Path | None:
    """The command line of OpenUtau-Chiaki (the CHiAKi voice is in its `Singers/Chiaki`): the one in the folder of
    ZAPADA_OPENUTAU_DIR, else the one installed with `install-addon openutau`; None if there is none."""
    environ = os.environ if environ is None else environ
    configured = environ.get(OPENUTAU_DIR_VARIABLE)
    if configured:
        folder = Path(configured)
        found = next((folder / name for name in ("OpenUtau.Cli", "OpenUtau.Cli.exe") if (folder / name).is_file()),
                     None)
        return found
    return find_executable(OPENUTAU, environ)


def is_musescore_available() -> bool:
    return find_musescore().is_file()


def tessdata_target(environ: Mapping[str, str] | None = None) -> Path:
    return locations.vendor_dir(environ) / TESSDATA


def find_tessdata(environ: Mapping[str, str] | None = None) -> Path | None:
    """The folder with the full eng.traineddata Audiveris needs: the vendor one, or the development checkout's one."""
    for folder in (tessdata_target(environ), DEVELOPMENT_VENDOR_DIR / TESSDATA):
        if (folder / TESSDATA_FILE.name).is_file():
            return folder
    return None


def package_for(addon: str, platform: str | None = None) -> AddonPackage:
    platform = sys.platform if platform is None else platform
    key = (addon, LINUX if platform.startswith("linux") else platform)
    if key not in ADDON_PACKAGES:
        raise CodedError("addon-unsupported", addon=addon, platform=platform)
    return ADDON_PACKAGES[key]


def install_tessdata(target_directory: Path | None = None, on_bytes: ProgressCallback | None = None) -> Path:
    """eng.traineddata of tesseract-ocr/tessdata (Apache 2.0) in the vendor location: the full model, with the legacy
    engine Audiveris asks for (the system package only brings LSTM). Idempotent."""
    directory = target_directory or tessdata_target()
    target = directory / TESSDATA_FILE.name
    if target.is_file() and file_sha256(target) == TESSDATA_FILE.sha256:
        return target
    return download_model_file(TESSDATA_FILE, directory, on_bytes or (lambda done, total: None), TESSDATA_CONNECTIONS)


def strip_root(name: str, root: str) -> str | None:
    """The path of an archive member inside `root` (without it), or None if the member is outside it or is the root."""
    parts = PurePosixPath(name).parts
    parts = parts[1:] if parts and parts[0] == "." else parts
    root_parts = PurePosixPath(root).parts if root else ()
    if tuple(parts[:len(root_parts)]) != root_parts or len(parts) == len(root_parts):
        return None
    return "/".join(parts[len(root_parts):])


def read_ar_member(archive: BinaryIO, prefix: str) -> tuple[str, bytes]:
    """The first member of an `ar` archive (the container of a .deb) whose name starts with `prefix`."""
    if archive.read(8) != b"!<arch>\n":
        raise CodedError("addon-unpack-failed", "not an ar archive")
    while header := archive.read(60):
        if len(header) < 60:
            break
        name = header[:16].decode("ascii").strip().rstrip("/")
        size = int(header[48:58].decode("ascii").strip())
        if name.startswith(prefix):
            return name, archive.read(size)
        archive.seek(size + size % 2, io.SEEK_CUR)
    raise CodedError("addon-unpack-failed", f"no {prefix} member in the package")


@contextmanager
def open_data_tar(name: str, content: bytes) -> Iterator[tarfile.TarFile]:
    """The data tarball of a .deb as a stream: zstd through zstandard, gzip and xz through tarfile."""
    if name.endswith(".zst"):
        import zstandard

        reader = zstandard.ZstdDecompressor().stream_reader(io.BytesIO(content))
        with reader, tarfile.open(fileobj=reader, mode="r|") as tar:
            yield tar
    else:
        with tarfile.open(fileobj=io.BytesIO(content), mode="r|*") as tar:
            yield tar


def unpack_deb(package_file: Path, destination: Path, archive_root: str) -> None:
    """Unpacks the files of a .deb under `archive_root` into `destination` (as `tar --strip-components`)."""
    with package_file.open("rb") as archive:
        name, content = read_ar_member(archive, "data.tar")
    with open_data_tar(name, content) as tar:
        for member in tar:
            relative = strip_root(member.name, archive_root)
            if relative is None:
                continue
            member.name = relative
            if member.islnk():
                linked = strip_root(member.linkname, archive_root)
                if linked is None:
                    continue
                member.linkname = linked
            tar.extract(member, destination, filter="data")


def unpack_tar(package_file: Path, destination: Path, archive_root: str) -> None:
    """Unpacks the files of a .tar.gz under `archive_root` into `destination`, with their permissions (the
    executables stay executable) and nothing outside it."""
    with tarfile.open(package_file, mode="r:*") as tar:
        for member in tar:
            relative = strip_root(member.name, archive_root)
            if relative is None:
                continue
            member.name = relative
            if member.islnk():
                linked = strip_root(member.linkname, archive_root)
                if linked is None:
                    continue
                member.linkname = linked
            tar.extract(member, destination, filter="data")


def unpack_zip(package_file: Path, destination: Path, archive_root: str) -> None:
    """Unpacks the files of a zip under `archive_root` into `destination`. A member that would land outside it is
    refused; the Unix permissions the zip keeps are restored (zipfile drops them), so its executables run."""
    root = destination.resolve()
    with zipfile.ZipFile(package_file) as archive:
        for member in archive.infolist():
            relative = strip_root(member.filename.rstrip("/"), archive_root)
            if relative is None or member.is_dir():
                continue
            target = (destination / relative).resolve()
            if not target.is_relative_to(root):
                raise CodedError("addon-unpack-failed", f"{member.filename} points outside the add-on folder")
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(member) as source, target.open("wb") as output:
                shutil.copyfileobj(source, output)
            mode = member.external_attr >> 16
            if mode & stat.S_IXUSR:
                target.chmod(target.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def run_tool(command: str | Sequence[str | Path], **options) -> subprocess.CompletedProcess:
    """Runs an unpacking tool with no window. A string is a Windows command line passed as it is (see
    `msiexec_command`). A tool that does not end in UNPACK_TIMEOUT_SECONDS is killed: with its window hidden, a dialog
    waiting for a click would otherwise hang the install for ever."""
    arguments = command if isinstance(command, str) else [str(part) for part in command]
    program = command.split(maxsplit=1)[0] if isinstance(command, str) else Path(str(command[0])).name
    try:
        return subprocess.run(arguments, check=True, capture_output=True, timeout=UNPACK_TIMEOUT_SECONDS, **options,
                              **hidden_window_options())
    except FileNotFoundError as error:
        raise CodedError("addon-unpack-failed", str(error)) from error
    except subprocess.TimeoutExpired as error:
        raise CodedError("addon-unpack-failed", f"{program}: no answer in {UNPACK_TIMEOUT_SECONDS} s") from error
    except subprocess.CalledProcessError as error:
        output = (error.stderr or error.stdout or b"").decode("utf-8", "replace").strip()
        raise CodedError("addon-unpack-failed", f"{program}: {output[-500:]}") from error


def unpack_appimage(package_file: Path, destination: Path) -> None:
    """An AppImage extracts itself into `squashfs-root` of the current folder; its runtime needs no FUSE for that."""
    package_file.chmod(0o755)
    run_tool([package_file, "--appimage-extract"], cwd=destination)


def unpack_dmg(package_file: Path, destination: Path) -> None:
    """Mounts the disk image read-only and copies its applications. Some images ask to accept a license on the
    terminal: the answer goes on stdin."""
    with tempfile.TemporaryDirectory(prefix="zapada-dmg-") as mount_point:
        run_tool(["hdiutil", "attach", "-nobrowse", "-readonly", "-noautoopen", "-mountpoint", mount_point,
                  package_file], input=b"Y\n")
        try:
            applications = sorted(Path(mount_point).glob("*.app"))
            if not applications:
                raise CodedError("addon-unpack-failed", f"no application in {package_file.name}")
            for application in applications:
                run_tool(["ditto", application, destination / application.name])
        finally:
            run_tool(["hdiutil", "detach", "-quiet", mount_point])


def msiexec_command(package_file: Path, destination: Path, log_file: Path) -> str:
    """The command line of the administrative install. msiexec reads its own command line and wants the quotes on the
    value of a property (TARGETDIR="C:\\a b"): the list form would quote the whole pair when the path has a space (as
    in "Zapada Studio"), and msiexec then waits on a hidden "Command line options" dialog."""
    return f'msiexec /a "{package_file}" /qn /L*v "{log_file}" TARGETDIR="{destination}"'


def unpack_msi(package_file: Path, destination: Path) -> None:
    """An administrative install only unpacks the files of the .msi (no registry, no shortcuts, no administrator). Its
    log stays next to the package, for a failure to be read."""
    log_file = package_file.with_suffix(".log")
    try:
        run_tool(msiexec_command(package_file, destination, log_file))
    except CodedError:
        logger.error("msiexec could not unpack %s, its log is %s", package_file, log_file)
        raise


def locate_executable(folder: Path, package: AddonPackage) -> Path:
    """Where the executable ended up: at its fixed relative path, or found by name (an .msi keeps its own folders)."""
    fixed = folder / package.executable
    if fixed.is_file():
        return fixed
    if package.kind == "msi":
        found = sorted(folder.rglob(package.executable), key=lambda path: len(path.parts))
        if found:
            return found[0]
    raise CodedError("addon-unpack-failed", f"{package.executable} is not in the unpacked {package.addon}")


def unpack(package: AddonPackage, package_file: Path, destination: Path) -> Path:
    """Unpacks the package into `destination` and returns its executable."""
    destination.mkdir(parents=True)
    if package.kind == "deb":
        unpack_deb(package_file, destination, package.archive_root)
    elif package.kind == "appimage":
        unpack_appimage(package_file, destination)
    elif package.kind == "dmg":
        unpack_dmg(package_file, destination)
    elif package.kind == "msi":
        unpack_msi(package_file, destination)
    elif package.kind == "tar":
        unpack_tar(package_file, destination, package.archive_root)
    elif package.kind == "zip":
        unpack_zip(package_file, destination, package.archive_root)
    else:
        raise CodedError("addon-unpack-failed", f"unknown package kind {package.kind}")
    executable = locate_executable(destination, package)
    executable.chmod(executable.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return executable


def is_installed(package: AddonPackage, environ: Mapping[str, str] | None = None) -> bool:
    record = read_installed(package.addon, environ)
    return (record is not None and record.get("version") == package.version
            and (addon_dir(package.addon, environ) / record["executable"]).is_file())


def pending_bytes(addon: str, platform: str | None = None, environ: Mapping[str, str] | None = None) -> int:
    """What installing the add-on still downloads: its package unless it is installed, plus the tessdata of Audiveris
    unless they are there. 0 when it is complete; the system without a package of it raises `addon-unsupported`."""
    package = package_for(addon, platform)
    pending = 0 if is_installed(package, environ) else package.file.size
    if addon == AUDIVERIS and not (tessdata_target(environ) / TESSDATA_FILE.name).is_file():
        pending += TESSDATA_FILE.size
    return pending


def install_addon(addon: str, reporter: ProgressReporter | None = None, platform: str | None = None,
                  environ: Mapping[str, str] | None = None, on_bytes: ProgressCallback | None = None,
                  is_terms_accepted: bool = False) -> Path:
    """Downloads, verifies and unpacks an add-on (and, with Audiveris, its tessdata) into the vendor location; returns
    its executable. The new folder replaces the old one only once it is complete. Idempotent: an installed add-on of
    the same version is left as is. `on_bytes(done, total)` also follows the download (the first start window adds it
    to its own progress). An add-on with terms (TERMS_DATES) is not downloaded until they are accepted
    (`addon-terms-not-accepted`); the date of the accepted terms goes into `addon.json`."""
    package = package_for(addon, platform)
    if addon in TERMS_DATES and not is_terms_accepted:
        raise CodedError("addon-terms-not-accepted", addon=DISPLAY_NAMES[addon])
    reporter = reporter or ProgressReporter()
    vendor = locations.vendor_dir(environ)
    vendor.mkdir(parents=True, exist_ok=True)
    reporter.plan([PlannedStep(DOWNLOAD_STEP, 0.8), PlannedStep(INSTALL_STEP, 0.2)])
    with FileLock(vendor / LOCK_NAME):
        if is_installed(package, environ):
            reporter.skip(DOWNLOAD_STEP)
            reporter.skip(INSTALL_STEP)
            if addon == AUDIVERIS:
                install_tessdata(on_bytes=on_bytes)
            return addon_dir(addon, environ) / read_installed(addon, environ)["executable"]
        downloads = vendor / DOWNLOADS_FOLDER
        extra_files = [TESSDATA_FILE] if addon == AUDIVERIS else []
        total = package.file.size + sum(extra.size for extra in extra_files)

        def follow(done: int) -> None:
            reporter.update(DOWNLOAD_STEP, done, total, "bytes")
            if on_bytes is not None:
                on_bytes(done, total)

        with reporter.step(DOWNLOAD_STEP):
            package_file = download_model_file(package.file, downloads, lambda done, _size: follow(done),
                                               DOWNLOAD_CONNECTIONS)
            if addon == AUDIVERIS:
                install_tessdata(on_bytes=lambda done, _size: follow(package.file.size + done))
        with reporter.step(INSTALL_STEP):
            target = addon_dir(addon, environ)
            partial = target.with_name(f"{addon}.partial")
            shutil.rmtree(partial, ignore_errors=True)
            executable = unpack(package, package_file, partial)
            relative = executable.relative_to(partial).as_posix()
            record = {"addon": addon, "version": package.version, "executable": relative}
            if addon in TERMS_DATES:
                record["terms_accepted"] = TERMS_DATES[addon]
            write_json_atomically(partial / ADDON_FILE_NAME, record)
            shutil.rmtree(target, ignore_errors=True)
            partial.replace(target)
            package_file.unlink(missing_ok=True)
    return target / relative


def run_install_addon(arguments: Sequence[str]) -> int:
    """install-addon <audiveris|musescore|openutau> [--accept-terms]: the command the app queues from the "is not
    installed" notice, and for OpenUtau once the person accepted the CHiAKi terms."""
    parser = argparse.ArgumentParser(prog="install-addon")
    parser.add_argument("addon", choices=INSTALLABLE_ADDONS)
    parser.add_argument(ACCEPT_TERMS_ARGUMENT, action="store_true",
                        help="the person accepted the terms of what the add-on bundles (the CHiAKi voice)")
    options = parser.parse_args(arguments)

    def install() -> int:
        executable = install_addon(options.addon, is_terms_accepted=options.accept_terms)
        print(f"Installed: {executable}", flush=True)
        return 0

    return run_cli(install)

