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


def resolve_omr_outputs(output_dir: Path, source: str = "omr", is_work_folder: bool = False) -> OmrOutputs:
    """Si `output_dir` tiene obra.json es una carpeta Transcripcion: score/ y midi/; si no, todo en la misma carpeta.
    `source` es la fuente de notas: "omr" (reconocimiento óptico) o "notation" (notación digital).
    `is_work_folder` fuerza ese contrato cuando obra.json todavía no existe (fetch lo escribe al final)."""
    if is_work_folder or (output_dir / WORK_FILE_NAME).is_file():
        return OmrOutputs(
            musicxml=output_dir / "score" / f"{source}.musicxml",
            midi=output_dir / "midi" / f"{source}.mid",
            notes=output_dir / "midi" / f"{source}.notes.json",
        )
    return OmrOutputs(
        musicxml=output_dir / f"{source}.musicxml",
        midi=output_dir / f"{source}.mid",
        notes=output_dir / f"{source}.notes.json",
    )
