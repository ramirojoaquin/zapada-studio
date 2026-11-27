"""PDF de partitura impresa a MusicXML y MIDI con Audiveris (OMR) y music21.

El avance sale por el protocolo de piano_lab.progress: el de Audiveris se lee de su log (cuántas hojas tiene el
libro y cada paso de StepMonitoring que termina por hoja); MuseScore no informa avance y su paso es indeterminado.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

import mido

from omr_tools.engrave import engrave_pdf
from omr_tools.musicxml_repair import RepairReport, repair_musicxml
from omr_tools.paths import OmrOutputs, resolve_omr_outputs
from piano_lab.progress import PlannedStep, ProgressReporter

ENGINE_DIR = Path(__file__).resolve().parent.parent
AUDIVERIS_BIN = ENGINE_DIR / "vendor" / "audiveris" / "bin" / "Audiveris"
RIGHT_HAND_TRACK = 1  # music21 escribe el pentagrama superior primero
# Resolución a la que Audiveris rasteriza el PDF vectorial (su valor por defecto es 300)
PDF_RESOLUTION_DPI = int(os.environ.get("OMR_PDF_DPI", "300"))
# Sin hairpins: cuando falla el ritmo de un compás, el exportador de Audiveris 5.11 lanza NullPointerException al ordenar
# los reguladores por su tiempo (PartwiseBuilder.WedgeIterators) y descarta el compás entero. Un largo mínimo imposible
# (en interlíneas) los deja sin detectar. Se pierde el regulador, no las notas.
AUDIVERIS_CONSTANTS = {
    "org.audiveris.omr.image.ImageLoading.pdfResolution": str(PDF_RESOLUTION_DPI),
    "org.audiveris.omr.sheet.curve.WedgesBuilder.minLengthLow": "500",
    "org.audiveris.omr.sheet.curve.WedgesBuilder.minLengthHigh": "500",
}

# Pasos que Audiveris 5.11 anuncia por hoja en su log (StepMonitoring), de LOAD a PAGE.
AUDIVERIS_STEPS = (
    "LOAD", "BINARY", "SCALE", "GRID", "HEADERS", "STEM_SEEDS", "BEAMS", "LEDGERS", "HEADS", "STEMS", "REDUCTION",
    "CUE_BEAMS", "TEXTS", "MEASURES", "CHORDS", "CURVES", "SYMBOLS", "LINKS", "RHYTHMS", "PAGE",
)
SHEET_COUNT_PATTERN = re.compile(r"\| (\d+) sheets? in ")
STEP_PATTERN = re.compile(r"StepMonitoring\s+\d+\s+\| (\w+)\s*$")
LOG_TAIL_LINES = 15
PLAN = (PlannedStep("audiveris", 30), PlannedStep("extract", 1), PlannedStep("repair", 2),
        PlannedStep("write-midi", 2), PlannedStep("engrave", 6))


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


def run_audiveris(pdf_path: Path, work_dir: Path, reporter: ProgressReporter) -> Path:
    """Corre Audiveris en lote, informando hojas procesadas, y devuelve el .mxl exportado."""
    if not AUDIVERIS_BIN.is_file():
        raise FileNotFoundError(f"Falta Audiveris en {AUDIVERIS_BIN}: ver docs/omr.md para reinstalarlo")
    constants = [argument for key, value in AUDIVERIS_CONSTANTS.items() for argument in ("-constant", f"{key}={value}")]
    command = [str(AUDIVERIS_BIN), "-batch", "-transcribe", "-export", "-output", str(work_dir), *constants, str(pdf_path)]
    progress = AudiverisProgress()
    tail: list[str] = []
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                          errors="replace") as process:
        for line in process.stdout:
            tail = (tail + [line.rstrip()])[-LOG_TAIL_LINES:]
            if progress.read_line(line):
                reporter.update("audiveris", progress.sheets_done, progress.sheet_count, "sheets")
    exported = sorted(work_dir.glob("*.mxl"))
    if process.returncode != 0 or not exported:
        detail = "\n".join(tail)
        raise RuntimeError(f"Audiveris no produjo MusicXML (código {process.returncode}):\n{detail}")
    return exported[0]


def extract_musicxml(compressed_path: Path, target: Path) -> None:
    """Descomprime el .mxl: el MusicXML principal es el que nombra META-INF/container.xml; acá es el único .xml fuera de META-INF."""
    with zipfile.ZipFile(compressed_path) as archive:
        names = [name for name in archive.namelist() if name.endswith(".xml") and not name.startswith("META-INF")]
        if len(names) != 1:
            raise RuntimeError(f"El .mxl tiene {len(names)} archivos MusicXML, se esperaba 1: {names}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(archive.read(names[0]))


def write_midi_and_notes(musicxml_path: Path, outputs: OmrOutputs) -> dict:
    """MusicXML a MIDI (music21) y a notes.json con la mano según el pentagrama."""
    from music21 import converter

    parsed = converter.parse(str(musicxml_path))
    outputs.midi.parent.mkdir(parents=True, exist_ok=True)
    parsed.write("midi", fp=str(outputs.midi))
    notes = notes_from_midi(outputs.midi)
    document = {"version": 1, "source": "omr", "notes": notes, "pedal": []}
    outputs.notes.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
    measure_count = len(parsed.parts[0].getElementsByClass("Measure")) if parsed.parts else 0
    return {"notes": len(notes), "measures": measure_count, "parts": len(parsed.parts)}


def notes_from_midi(midi_path: Path) -> list[dict]:
    """Notas en segundos respetando el mapa de tempo del MIDI; pista 1 = mano derecha, las demás = izquierda."""
    midi_file = mido.MidiFile(str(midi_path))
    tempo_changes = [(0, 500000)]
    for track in midi_file.tracks:
        ticks = 0
        for message in track:
            ticks += message.time
            if message.type == "set_tempo":
                tempo_changes.append((ticks, message.tempo))
    tempo_changes = sorted(set(tempo_changes))

    def ticks_to_seconds(ticks: int) -> float:
        seconds, previous_ticks, tempo = 0.0, 0, tempo_changes[0][1]
        for change_ticks, change_tempo in tempo_changes:
            if change_ticks >= ticks:
                break
            seconds += mido.tick2second(change_ticks - previous_ticks, midi_file.ticks_per_beat, tempo)
            previous_ticks, tempo = change_ticks, change_tempo
        return seconds + mido.tick2second(ticks - previous_ticks, midi_file.ticks_per_beat, tempo)

    notes = []
    for track_number, track in enumerate(midi_file.tracks):
        open_notes: dict[int, tuple[int, int]] = {}
        ticks = 0
        for message in track:
            ticks += message.time
            if message.type == "note_on" and message.velocity > 0:
                open_notes[message.note] = (ticks, message.velocity)
            elif message.type in ("note_off", "note_on") and message.note in open_notes:
                start_ticks, velocity = open_notes.pop(message.note)
                notes.append({
                    "pitch": message.note,
                    "start": round(ticks_to_seconds(start_ticks), 4),
                    "end": round(ticks_to_seconds(ticks), 4),
                    "velocity": velocity,
                    "hand": "R" if track_number == RIGHT_HAND_TRACK else "L",
                })
    return sorted(notes, key=lambda note: (note["start"], note["pitch"]))


def engrave(musicxml_path: Path) -> str | None:
    """Graba el PDF junto al MusicXML. Devuelve el motivo si MuseScore falla."""
    try:
        engrave_pdf(musicxml_path, musicxml_path.with_suffix(".pdf"))
    except (RuntimeError, FileNotFoundError, subprocess.TimeoutExpired) as error:
        return str(error)
    return None


def convert_pdf(pdf_path: Path, output_dir: Path, reporter: ProgressReporter) -> dict:
    """PDF a MusicXML reparado, MIDI, notes.json y PDF grabado. Si MuseScore falla, `pdf_error` lleva el motivo."""
    outputs = resolve_omr_outputs(output_dir)
    scratch_root = Path(os.environ.get("PIANO_LAB_SCRATCH", "<ruta local>"))
    scratch_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch_root, prefix="omr-") as work_name:
        with reporter.step("audiveris"):
            exported = run_audiveris(pdf_path, Path(work_name), reporter)
        raw_musicxml = Path(work_name) / "raw.musicxml"
        with reporter.step("extract"):
            extract_musicxml(exported, raw_musicxml)
        with reporter.step("repair"):
            repair = repair_musicxml(raw_musicxml, outputs.musicxml)
        with reporter.step("write-midi"):
            summary = write_midi_and_notes(outputs.musicxml, outputs) | {"midi": str(outputs.midi)}
        reporter.start("engrave")
        pdf_error = engrave(outputs.musicxml)
        if pdf_error is None:
            reporter.done("engrave")
        else:
            reporter.fail("engrave", pdf_error)
        for log_file in Path(work_name).glob("*.log"):
            shutil.copy(log_file, outputs.musicxml.with_suffix(".log"))
    summary["musicxml"] = str(outputs.musicxml)
    summary["repair"] = repair
    if pdf_error is None:
        summary["pdf"] = str(outputs.musicxml.with_suffix(".pdf"))
    else:
        summary["pdf_error"] = pdf_error
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(prog="pdf2midi", description="Partitura PDF a MusicXML y MIDI (OMR con Audiveris)")
    parser.add_argument("pdf", type=Path, help="PDF de la partitura impresa")
    parser.add_argument("output_dir", type=Path, help="Carpeta de salida (o la carpeta Transcripcion de una obra)")
    arguments = parser.parse_args()
    if not arguments.pdf.is_file():
        print(f"No existe el PDF: {arguments.pdf}", file=sys.stderr)
        return 1
    arguments.output_dir.mkdir(parents=True, exist_ok=True)
    reporter = ProgressReporter()
    reporter.plan(PLAN)
    summary = convert_pdf(arguments.pdf.resolve(), arguments.output_dir.resolve(), reporter)
    print(f"OMR listo: {summary['measures']} compases, {summary['notes']} notas, {summary['parts']} partes",
          file=sys.stderr)
    print(f"  MusicXML: {summary['musicxml']}", file=sys.stderr)
    print(f"  MIDI:     {summary['midi']}", file=sys.stderr)
    repair: RepairReport = summary["repair"]
    print(f"  Reparación: {repair.time_signatures_set} cambios de compás, {repair.tuplets_completed} tresillos completados, "
          f"{repair.events_dropped} notas descartadas en {repair.measures_rebuilt} compases", file=sys.stderr)
    if "pdf_error" in summary:
        print(f"  PDF: falló. {summary['pdf_error']}", file=sys.stderr)
        return 2
    print(f"  PDF:      {summary['pdf']}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
