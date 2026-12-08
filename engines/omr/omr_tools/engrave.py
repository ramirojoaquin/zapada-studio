"""MuseScore 4 sin ventana (Qt offscreen): PDF desde MusicXML y conversión de partituras de MuseScore a MusicXML."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

from zapada.errors import CodedError
from zapada.runtime import locations

MUSESCORE_PROGRAM = "MuseScore4.AppImage"
ENGRAVE_TIMEOUT_SECONDS = 900
LOG_ERROR_MARKERS = ("failed load notation", "failed convert")


def engrave_pdf(musicxml_path: Path, pdf_path: Path) -> None:
    run_musescore(musicxml_path, pdf_path)


def run_musescore(source_path: Path, target_path: Path) -> None:
    """MuseScore elige el formato de salida por la extensión de `target_path` (pdf, musicxml, mxl...)."""
    musescore = Path(os.environ.get("MUSESCORE_BIN") or locations.bin_dir() / MUSESCORE_PROGRAM)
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
    """MuseScore no escribe sus errores en la consola: están en el último archivo de su carpeta de logs."""
    data_home = Path(environment.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    logs = sorted((data_home / "MuseScore" / "MuseScore4" / "logs").glob("MuseScore_*.log"))
    return logs[-1].read_text(encoding="utf-8", errors="replace") if logs else ""


def read_musescore_errors(environment: dict[str, str]) -> list[str]:
    lines = read_musescore_log(environment).splitlines()
    return [line.split(" | ", 3)[-1][:400] for line in lines if any(marker in line for marker in LOG_ERROR_MARKERS)][:10]
