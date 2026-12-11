"""Report of a score import (score/<source>.report.json): the chosen tempo and, if the score was read from an image,
how much the optical reading repaired. Written by engines/omr and read by the app; it only uses the standard library.

{"tempo": {"bpm": 55.0, "source": "word", "word": "adagio"},
 "repair": {"measures_repaired": 3, "tuplets_inferred": 12, "tuplets_completed": 0, "notes_cut": 0}}

`repair` is null in digital notation (MusicXML, MuseScore...), which is not read optically. Contract in
docs/formats.md."""
from __future__ import annotations

import json
import logging
from pathlib import Path

from zapada.files import write_json_atomically

logger = logging.getLogger(__name__)

REPORT_SUFFIX = ".report.json"
# Quarter notes per minute the tempo change accepts
MIN_TEMPO_BPM = 20.0
MAX_TEMPO_BPM = 300.0


def report_path(musicxml: Path) -> Path:
    """score/omr.musicxml -> score/omr.report.json."""
    return musicxml.with_name(f"{musicxml.stem}{REPORT_SUFFIX}")


def read_report(path: Path) -> dict:
    """The report; empty if it does not exist yet or cannot be read (a work from before this file does not have it)."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:
        logger.warning("No se pudo leer el informe %s: %s", path, error)
        return {}


def write_report(path: Path, report: dict) -> None:
    write_json_atomically(path, report)


def tempo_bpm(report: dict) -> float | None:
    """Quarter notes per minute chosen for the score; None without a report."""
    bpm = (report.get("tempo") or {}).get("bpm")
    return float(bpm) if bpm else None


def notes_cut(report: dict) -> int:
    return int((report.get("repair") or {}).get("notes_cut", 0))


def measures_repaired(report: dict) -> int:
    return int((report.get("repair") or {}).get("measures_repaired", 0))
