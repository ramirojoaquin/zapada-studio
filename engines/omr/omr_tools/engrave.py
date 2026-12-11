"""MuseScore 4 without a window (Qt offscreen): PDF from MusicXML and conversion of MuseScore scores to MusicXML."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from zapada.errors import CodedError
from zapada.runtime import addons, locations

MUSESCORE_APPIMAGE = "MuseScore4.AppImage"
MUSESCORE_WINDOWS_EXECUTABLE = "MuseScore4.exe"
MUSESCORE_MACOS_EXECUTABLE = Path("/Applications/MuseScore 4.app/Contents/MacOS/mscore")
MUSESCORE_COMMANDS = ("mscore4portable", "mscore")
ENGRAVE_TIMEOUT_SECONDS = 900
LOG_ERROR_MARKERS = ("failed load notation", "failed convert")


def find_musescore() -> Path:
    """The MuseScore 4 executable: ZAPADA_MUSESCORE_BIN, then the one installed with one click (vendor location), the
    app data `bin` folder (AppImage on Linux, exe on Windows), the standard macOS install and the commands on the
    PATH."""
    configured = os.environ.get("ZAPADA_MUSESCORE_BIN")
    if configured:
        return Path(configured)
    installed = addons.find_executable(addons.MUSESCORE)
    if installed is not None:
        return installed
    bundled = locations.bin_dir() / (MUSESCORE_WINDOWS_EXECUTABLE if sys.platform == "win32" else MUSESCORE_APPIMAGE)
    candidates = [bundled, MUSESCORE_MACOS_EXECUTABLE]
    candidates.extend(Path(found) for command in MUSESCORE_COMMANDS if (found := shutil.which(command)))
    return next((candidate for candidate in candidates if candidate.is_file()), bundled)


def engrave_pdf(musicxml_path: Path, pdf_path: Path) -> None:
    run_musescore(musicxml_path, pdf_path)


def run_musescore(source_path: Path, target_path: Path) -> None:
    """MuseScore picks the output format from the extension of `target_path` (pdf, musicxml, mxl...)."""
    musescore = find_musescore()
    if not musescore.is_file():
        raise CodedError("musescore-missing", path=str(musescore))
    target_path.parent.mkdir(parents=True, exist_ok=True)
    environment = os.environ | {"QT_QPA_PLATFORM": "offscreen"}
    try:
        result = subprocess.run(
            [str(musescore), "-o", str(target_path), str(source_path)],
            capture_output=True, text=True, env=environment, timeout=ENGRAVE_TIMEOUT_SECONDS, check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise CodedError("musescore-timeout", seconds=ENGRAVE_TIMEOUT_SECONDS) from error
    if result.returncode != 0 or not target_path.is_file():
        detail = "\n".join(read_musescore_errors(environment) or (result.stdout + result.stderr).splitlines()[-10:])
        raise CodedError("musescore-failed", detail, exit_code=result.returncode)


def read_musescore_log(environment: dict[str, str]) -> str:
    """MuseScore does not write its errors to the console: they are in the last file of its logs folder."""
    data_home = Path(environment.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    logs = sorted((data_home / "MuseScore" / "MuseScore4" / "logs").glob("MuseScore_*.log"))
    return logs[-1].read_text(encoding="utf-8", errors="replace") if logs else ""


def read_musescore_errors(environment: dict[str, str]) -> list[str]:
    lines = read_musescore_log(environment).splitlines()
    return [line.split(" | ", 3)[-1][:400] for line in lines
            if any(marker in line for marker in LOG_ERROR_MARKERS)][:10]
