"""Reconocimiento óptico de partituras (PDF o imagen) con Audiveris y paso de MusicXML a MIDI y notes.json con Verovio.

El avance de Audiveris sale por el protocolo de zapada.progress y se lee de su log (cuántas hojas tiene el libro y
cada paso de StepMonitoring que termina por hoja). El comando completo (con la notación digital y el PDF grabado) es
`import_score`.
"""
from __future__ import annotations

import os
import re
import subprocess
import zipfile
from pathlib import Path

from omr_tools.paths import OmrOutputs
from omr_tools.score_notes import DEFAULT_VELOCITY, read_score
from omr_tools.tempo_marking import TempoChoice, choose_tempo, read_tempo_marks
from zapada.errors import CodedError
from zapada.transcription.notes_io import MAX_PITCH, MIN_PITCH, TempoMap, write_midi_file, write_notes_file
from zapada.progress import ProgressReporter

ENGINE_DIR = Path(__file__).resolve().parent.parent
AUDIVERIS_BIN = ENGINE_DIR / "vendor" / "audiveris" / "bin" / "Audiveris"
# Resolución a la que Audiveris rasteriza el PDF vectorial (su valor por defecto es 300)
PDF_RESOLUTION_DPI = int(os.environ.get("OMR_PDF_DPI", "300"))
# Sin hairpins: cuando falla el ritmo de un compás, el exportador de Audiveris 5.11 lanza NullPointerException al ordenar
# los reguladores por su tiempo (PartwiseBuilder.WedgeIterators) y descarta el compás entero. Un largo mínimo imposible
# (en interlíneas) los deja sin detectar. Se pierde el regulador, no las notas.
# implicitTuplets: cuando el ritmo de un compás no cierra, Audiveris prueba tresillos virtuales. Sin esto los tresillos que la
# partitura no rotula (el "simile" de la Claro de luna) se exportan sin las notas que no caben en el compás.
AUDIVERIS_CONSTANTS = {
    "org.audiveris.omr.image.ImageLoading.pdfResolution": str(PDF_RESOLUTION_DPI),
    "org.audiveris.omr.sheet.curve.WedgesBuilder.minLengthLow": "500",
    "org.audiveris.omr.sheet.curve.WedgesBuilder.minLengthHigh": "500",
    "org.audiveris.omr.sheet.ProcessingSwitches.implicitTuplets": "true",
}

# Pasos que Audiveris 5.11 anuncia por hoja en su log (StepMonitoring), de LOAD a PAGE.
AUDIVERIS_STEPS = (
    "LOAD", "BINARY", "SCALE", "GRID", "HEADERS", "STEM_SEEDS", "BEAMS", "LEDGERS", "HEADS", "STEMS", "REDUCTION",
    "CUE_BEAMS", "TEXTS", "MEASURES", "CHORDS", "CURVES", "SYMBOLS", "LINKS", "RHYTHMS", "PAGE",
)
SHEET_COUNT_PATTERN = re.compile(r"\| (\d+) sheets? in ")
STEP_PATTERN = re.compile(r"StepMonitoring\s+\d+\s+\| (\w+)\s*$")
LOG_TAIL_LINES = 15


class AudiverisProgress:
    """Cuenta hojas y pasos del log de Audiveris; `sheets_done` es fraccionario (pasos hechos / pasos por hoja)."""

    def __init__(self) -> None:
        self.sheet_count: int | None = None
        self.steps_seen = 0

    def read_line(self, line: str) -> bool:
        """True si la línea cambió el avance."""
        count = SHEET_COUNT_PATTERN.search(line)
        if count and self.sheet_count is None:
            self.sheet_count = int(count.group(1))
            return True
        step = STEP_PATTERN.search(line)
        if step and step.group(1) in AUDIVERIS_STEPS:
            self.steps_seen += 1
            return True
        return False

    @property
    def sheets_done(self) -> float:
        done = self.steps_seen / len(AUDIVERIS_STEPS)
        return done if self.sheet_count is None else min(done, float(self.sheet_count))


def run_audiveris(score_path: Path, work_dir: Path, reporter: ProgressReporter) -> Path:
    """Corre Audiveris en lote sobre un PDF o una imagen, informando hojas procesadas, y devuelve el .mxl exportado."""
    if not AUDIVERIS_BIN.is_file():
        raise CodedError("audiveris-missing", path=str(AUDIVERIS_BIN))
    constants = [argument for key, value in AUDIVERIS_CONSTANTS.items() for argument in ("-constant", f"{key}={value}")]
    command = [str(AUDIVERIS_BIN), "-batch", "-transcribe", "-export", "-output", str(work_dir), *constants, str(score_path)]
    progress = AudiverisProgress()
    tail: list[str] = []
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                          errors="replace") as process:
        for line in process.stdout:
            tail = ([*tail, line.rstrip()])[-LOG_TAIL_LINES:]
            if progress.read_line(line):
                reporter.update("audiveris", progress.sheets_done, progress.sheet_count, "sheets")
    exported = sorted(work_dir.glob("*.mxl"))
    if process.returncode != 0 or not exported:
        detail = "\n".join(tail)
        raise CodedError("audiveris-failed", detail, exit_code=process.returncode)
    return exported[0]


def extract_musicxml(compressed_path: Path, target: Path) -> None:
    """Descomprime el .mxl: el MusicXML principal es el que nombra META-INF/container.xml; acá es el único .xml fuera de META-INF."""
    with zipfile.ZipFile(compressed_path) as archive:
        names = [name for name in archive.namelist() if name.endswith(".xml") and not name.startswith("META-INF")]
        if len(names) != 1:
            raise CodedError("mxl-unexpected-files", ", ".join(names), count=len(names))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(archive.read(names[0]))


def write_midi_and_notes(musicxml_path: Path, outputs: OmrOutputs, source: str = "omr",
                         tempo_override: float | None = None) -> dict:
    """MusicXML a notes.json y MIDI con las notas que lee Verovio, el mismo lector que dibuja la pauta (score_notes.py).

    El tiempo en negras sale de Verovio; los segundos, del mapa de tempo de la partitura: el tempo inicial (marca de
    metrónomo, palabra de tempo o 120, tempo_marking.py) y cada cambio de metrónomo o de palabra, en su posición con las
    repeticiones desplegadas. `tempo_override` (negras por minuto) reemplaza el inicial y escala todo el mapa por
    nuevo / inicial. La mano es el pentagrama (arriba derecha, abajo izquierda) y cada nota lleva el id del elemento de
    Verovio (`score_id`). El MIDI se escribe de esas mismas notas y con ese mapa (excepción en docs/formats.md)."""
    initial = choose_tempo(musicxml_path)
    reading = read_score(musicxml_path)
    points = [(0.0, initial.bpm)]
    marks = read_tempo_marks(musicxml_path)
    for measure, start in reading.measure_starts:
        points.extend((start + mark.offset, mark.bpm) for mark in marks if mark.measure == measure and start + mark.offset > 0)
    tempo_map = TempoMap(points)
    choice = initial
    if tempo_override:
        tempo_map = tempo_map.scaled(tempo_override / initial.bpm)
        choice = TempoChoice(tempo_override, "manual")
    notes = [{"pitch": note.pitch, "start": tempo_map.seconds_at(note.start), "end": tempo_map.seconds_at(note.end),
              "velocity": DEFAULT_VELOCITY, "hand": note.hand, "score_id": note.score_id}
             for note in reading.notes if MIN_PITCH <= note.pitch <= MAX_PITCH]
    if not notes:
        raise CodedError("score-no-notes", name=musicxml_path.name)
    pedal = [{"start": tempo_map.seconds_at(span.start), "end": tempo_map.seconds_at(span.end)} for span in reading.pedal]
    write_notes_file(outputs.notes, source, notes, pedal)
    write_midi_file(outputs.midi, notes, pedal, tempo_map)
    return {"notes": len(notes), "measures": reading.measures, "staves": reading.staves, "tempo": choice}
