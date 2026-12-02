"""Informe de la importación de una partitura (score/<fuente>.report.json): el tempo elegido y, si la partitura se leyó
de una imagen, cuánto reparó la lectura óptica. Lo escribe engines/omr y lo lee la app; solo usa la biblioteca estándar.

{"tempo": {"bpm": 55.0, "source": "word", "word": "adagio"},
 "repair": {"measures_repaired": 3, "tuplets_inferred": 12, "tuplets_completed": 0, "notes_cut": 0}}

`repair` es null en la notación digital (MusicXML, MuseScore...), que no se lee ópticamente. Contrato en docs/formats.md."""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path

logger = logging.getLogger(__name__)

REPORT_SUFFIX = ".report.json"
# Negras por minuto que acepta el cambio de tempo
MIN_TEMPO_BPM = 20.0
MAX_TEMPO_BPM = 300.0


def report_path(musicxml: Path) -> Path:
    """score/omr.musicxml -> score/omr.report.json."""
    return musicxml.with_name(f"{musicxml.stem}{REPORT_SUFFIX}")


def read_report(path: Path) -> dict:
    """El informe; vacío si todavía no existe o no se puede leer (una obra anterior a este archivo no lo tiene)."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:
        logger.warning("No se pudo leer el informe %s: %s", path, error)
        return {}


def write_report(path: Path, report: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def tempo_bpm(report: dict) -> float | None:
    """Negras por minuto elegidas para la partitura; None sin informe."""
    bpm = (report.get("tempo") or {}).get("bpm")
    return float(bpm) if bpm else None


def notes_cut(report: dict) -> int:
    return int((report.get("repair") or {}).get("notes_cut", 0))


def measures_repaired(report: dict) -> int:
    return int((report.get("repair") or {}).get("measures_repaired", 0))
