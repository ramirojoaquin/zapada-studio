"""Output paths: a Transcripcion folder follows the contract of docs/formats.md; any other folder receives the loose
files."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from zapada.works.work import WORK_FILE_NAME


@dataclass(frozen=True)
class OmrOutputs:
    musicxml: Path
    midi: Path
    notes: Path


def resolve_omr_outputs(output_dir: Path, source: str = "omr", is_work_folder: bool = False) -> OmrOutputs:
    """If `output_dir` has obra.json it is a Transcripcion folder: score/ and midi/; otherwise everything goes in the
    same folder. `source` is the notes source: "omr" (optical recognition) or "notation" (digital notation).
    `is_work_folder` forces that contract when obra.json does not exist yet (fetch writes it last)."""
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
