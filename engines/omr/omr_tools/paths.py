"""Rutas de salida: una carpeta Transcripcion usa el contrato de docs/formats.md; otra carpeta recibe los archivos sueltos."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

WORK_FILE_NAME = "obra.json"


@dataclass(frozen=True)
class OmrOutputs:
    musicxml: Path
    midi: Path
    notes: Path


def resolve_omr_outputs(output_dir: Path) -> OmrOutputs:
    """Si `output_dir` tiene obra.json es una carpeta Transcripcion: score/ y midi/; si no, todo en la misma carpeta."""
    if (output_dir / WORK_FILE_NAME).is_file():
        return OmrOutputs(
            musicxml=output_dir / "score" / "omr.musicxml",
            midi=output_dir / "midi" / "omr.mid",
            notes=output_dir / "midi" / "omr.notes.json",
        )
    return OmrOutputs(
        musicxml=output_dir / "omr.musicxml",
        midi=output_dir / "omr.mid",
        notes=output_dir / "omr.notes.json",
    )
