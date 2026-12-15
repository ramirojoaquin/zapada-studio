"""MuseScore 4 without a window (Qt offscreen): PDF from MusicXML and conversion of MuseScore scores to MusicXML."""
from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path

from zapada.errors import CodedError
from zapada.runtime.addons import find_musescore, is_musescore_available
from zapada.runtime.processes import hidden_window_options

ENGRAVE_TIMEOUT_SECONDS = 900
LOG_ERROR_MARKERS = ("failed load notation", "failed convert")


def engrave_pdf(musicxml_path: Path, pdf_path: Path) -> None:
    run_musescore(musicxml_path, pdf_path)


def engrave_pdf_if_available(musicxml_path: Path, pdf_path: Path) -> bool:
    """Engraves the PDF unless MuseScore is not installed (it is an optional add-on): then no PDF is written and it
    says so by returning False. Any other MuseScore failure is raised."""
    if not is_musescore_available():
        return False
    engrave_pdf(musicxml_path, pdf_path)
    return True


def run_musescore(source_path: Path, target_path: Path) -> None:
    """MuseScore picks the output format from the extension of `target_path` (pdf, musicxml, mxl...)."""
    musescore = find_musescore()
    if not musescore.is_file():
        raise CodedError("musescore-missing", path=str(musescore))
    target_path.parent.mkdir(parents=True, exist_ok=True)
    environment = musescore_environment(os.environ, sys.platform)
    try:
        result = subprocess.run(
            [str(musescore), "-o", str(target_path), str(source_path)],
            capture_output=True, text=True, env=environment, timeout=ENGRAVE_TIMEOUT_SECONDS, check=False,
            **hidden_window_options(),
        )
    except subprocess.TimeoutExpired as error:
        raise CodedError("musescore-timeout", seconds=ENGRAVE_TIMEOUT_SECONDS) from error
    if result.returncode != 0 or not target_path.is_file():
        detail = "\n".join(read_musescore_errors(environment) or (result.stdout + result.stderr).splitlines()[-10:])
        raise CodedError("musescore-failed", detail, exit_code=result.returncode)


def musescore_environment(base: Mapping[str, str], platform: str) -> dict[str, str]:
    """MuseScore without a window. Linux and macOS builds carry Qt's offscreen platform plugin; the Windows build only
    carries `windows`, and asked for offscreen it shows a modal "no Qt platform plugin" dialog and waits forever. In
    conversion mode (`-o`) the Windows build opens no window anyway, so there the inherited setting is removed."""
    environment = dict(base)
    if platform == "win32":
        environment.pop("QT_QPA_PLATFORM", None)
    else:
        environment["QT_QPA_PLATFORM"] = "offscreen"
    return environment


def read_musescore_log(environment: dict[str, str]) -> str:
    """MuseScore does not write its errors to the console: they are in the last file of its logs folder."""
    data_home = Path(environment.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    logs = sorted((data_home / "MuseScore" / "MuseScore4" / "logs").glob("MuseScore_*.log"))
    return logs[-1].read_text(encoding="utf-8", errors="replace") if logs else ""


def read_musescore_errors(environment: dict[str, str]) -> list[str]:
    lines = read_musescore_log(environment).splitlines()
    return [line.split(" | ", 3)[-1][:400] for line in lines
            if any(marker in line for marker in LOG_ERROR_MARKERS)][:10]
