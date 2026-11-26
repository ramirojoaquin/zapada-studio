"""PDF desde MusicXML con MuseScore 4 sin ventana (Qt offscreen)."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

DEFAULT_MUSESCORE = Path("~/.local/bin/MuseScore4.AppImage")
ENGRAVE_TIMEOUT_SECONDS = 900


def engrave_pdf(musicxml_path: Path, pdf_path: Path) -> None:
    musescore = Path(os.environ.get("MUSESCORE_BIN", DEFAULT_MUSESCORE))
    if not musescore.is_file():
        raise FileNotFoundError(f"No encuentro MuseScore 4 en {musescore}: definir MUSESCORE_BIN o instalarlo")
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    environment = os.environ | {"QT_QPA_PLATFORM": "offscreen"}
    result = subprocess.run(
        [str(musescore), "-o", str(pdf_path), str(musicxml_path)],
        capture_output=True, text=True, env=environment, timeout=ENGRAVE_TIMEOUT_SECONDS, check=False,
    )
    if result.returncode != 0 or not pdf_path.is_file():
        tail = "\n".join((result.stdout + result.stderr).splitlines()[-10:])
        raise RuntimeError(f"MuseScore no generó el PDF (código {result.returncode}):\n{tail}")
