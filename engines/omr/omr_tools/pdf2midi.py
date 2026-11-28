"""Reconocimiento óptico de partituras (PDF o imagen) con Audiveris y paso de MusicXML a MIDI y notes.json con music21.

El avance de Audiveris sale por el protocolo de piano_lab.progress y se lee de su log (cuántas hojas tiene el libro y
cada paso de StepMonitoring que termina por hoja). El comando completo (con la notación digital y el PDF grabado) es
`import_score`.
"""
from __future__ import annotations

import copy
import os
import re
import subprocess
import zipfile
from pathlib import Path

import mido

from omr_tools.paths import OmrOutputs
from omr_tools.tempo_marking import TempoChoice, choose_tempo, impose_tempo
from piano_lab.errors import CodedError
from piano_lab.notes_io import MAX_PITCH, MIN_PITCH, write_midi_file, write_notes_file
from piano_lab.progress import ProgressReporter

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
            tail = (tail + [line.rstrip()])[-LOG_TAIL_LINES:]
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


def split_partially_tied_chords(score) -> int:
    """Separa en notas sueltas los acordes en los que solo algunos miembros están ligados. music21 guarda la ligadura de
    un acorde entero: al escribir el MIDI funde el acorde con el anterior y los miembros sin ligadura no se vuelven a
    tocar, aunque la partitura los repite. Devuelve cuántos acordes separó."""
    from music21 import chord

    split = 0
    for chord_element in list(score.recurse().getElementsByClass(chord.Chord)):
        if len({member.tie.type if member.tie else None for member in chord_element.notes}) < 2:
            continue
        site, offset = chord_element.activeSite, chord_element.offset
        site.remove(chord_element)
        for member in chord_element.notes:
            member.duration = copy.deepcopy(chord_element.duration)
            site.insert(offset, member)
        split += 1
    return split


def write_midi_and_notes(musicxml_path: Path, outputs: OmrOutputs, source: str = "omr",
                         tempo_override: float | None = None) -> dict:
    """MusicXML a MIDI (music21) y a notes.json con la mano según el pentagrama.

    El tempo sale de la marca de metrónomo de la partitura, de su palabra de tempo o es 120 (tempo_marking.py);
    `tempo_override` (negras por minuto) lo reemplaza. El MIDI del reconocimiento óptico conserva el tempo y el compás
    de la partitura (excepción documentada en docs/formats.md). El de la notación digital se reescribe con el
    contrato (120 BPM fijos, piano, pista 1 derecha y pista 2 izquierda) a partir de las mismas notas en segundos,
    que suenan igual."""
    from music21 import converter

    choice = TempoChoice(tempo_override, "manual") if tempo_override else choose_tempo(musicxml_path)
    try:
        parsed = converter.parse(str(musicxml_path))
    except Exception as error:  # music21 lanza muchos tipos de excepción propios ante un archivo que no entiende
        raise CodedError("score-unreadable", str(error), name=musicxml_path.name) from error
    if choice.source in ("word", "manual"):
        impose_tempo(parsed, choice.bpm)
    split_partially_tied_chords(parsed)
    outputs.midi.parent.mkdir(parents=True, exist_ok=True)
    parsed.write("midi", fp=str(outputs.midi))
    notes = [note for note in notes_from_midi(outputs.midi) if MIN_PITCH <= note["pitch"] <= MAX_PITCH]
    if not notes:
        raise CodedError("score-no-notes", name=musicxml_path.name)
    write_notes_file(outputs.notes, source, notes, [])
    if source != "omr":
        write_midi_file(outputs.midi, notes, [])
    measure_count = len(parsed.parts[0].getElementsByClass("Measure")) if parsed.parts else 0
    return {"notes": len(notes), "measures": measure_count, "parts": len(parsed.parts), "tempo": choice}


def notes_from_midi(midi_path: Path) -> list[dict]:
    """Notas en segundos respetando el mapa de tempo del MIDI; la primera pista con notas es la mano derecha y las
    demás la izquierda. Si todas las notas están en una sola pista (una partitura de un pentagrama) la mano queda sin
    asignar (None)."""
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
        open_notes: dict[int, list[tuple[int, int]]] = {}  # por altura, en orden de ataque: dos voces pueden repetirla a la vez
        ticks = 0
        for message in track:
            ticks += message.time
            if message.type == "note_on" and message.velocity > 0:
                open_notes.setdefault(message.note, []).append((ticks, message.velocity))
            elif message.type in ("note_off", "note_on") and open_notes.get(message.note):
                start_ticks, velocity = open_notes[message.note].pop(0)
                notes.append({
                    "pitch": message.note,
                    "start": round(ticks_to_seconds(start_ticks), 4),
                    "end": round(ticks_to_seconds(ticks), 4),
                    "velocity": velocity,
                    "track": track_number,
                })
    note_tracks = sorted({note["track"] for note in notes})
    for note in notes:
        is_right = note["track"] == note_tracks[0]
        note["hand"] = None if len(note_tracks) < 2 else "R" if is_right else "L"
        del note["track"]
    return sorted(notes, key=lambda note: (note["start"], note["pitch"]))
