"""Optical music recognition (PDF or image) with Audiveris and the step from MusicXML to MIDI and notes.json with
Verovio.

Audiveris progress goes out through the zapada.progress protocol and is read from its log (how many sheets the book
has and each StepMonitoring step that finishes per sheet). The complete command (with digital notation and the
engraved PDF) is `import_score`.
"""
from __future__ import annotations

import os
import re
import subprocess
from collections import deque
from pathlib import Path

from omr_tools.paths import OmrOutputs
from omr_tools.score_notes import DEFAULT_VELOCITY, read_score
from omr_tools.tempo_marking import TempoChoice, choose_tempo, read_tempo_marks
from zapada.errors import CodedError
from zapada.progress import ProgressReporter
from zapada.transcription.notes_io import MAX_PITCH, MIN_PITCH, TempoMap, write_midi_file, write_notes_file

ENGINE_DIR = Path(__file__).resolve().parent.parent
AUDIVERIS_BIN = ENGINE_DIR / "vendor" / "audiveris" / "bin" / "Audiveris"
# Resolution at which Audiveris rasterizes the vector PDF (its default is 300)
PDF_RESOLUTION_DPI = int(os.environ.get("ZAPADA_OMR_PDF_DPI", "300"))
# No hairpins: when the rhythm of a measure fails, the Audiveris 5.11 exporter throws a NullPointerException while
# sorting the wedges by time (PartwiseBuilder.WedgeIterators) and discards the whole measure. An impossible minimum
# length (in interlines) leaves them undetected. The wedge is lost, not the notes.
# implicitTuplets: when the rhythm of a measure does not close, Audiveris tries virtual triplets. Without this, triplets
# the score does not label (the "simile" of a sonata) are exported without the notes that do not fit in the measure.
AUDIVERIS_CONSTANTS = {
    "org.audiveris.omr.image.ImageLoading.pdfResolution": str(PDF_RESOLUTION_DPI),
    "org.audiveris.omr.sheet.curve.WedgesBuilder.minLengthLow": "500",
    "org.audiveris.omr.sheet.curve.WedgesBuilder.minLengthHigh": "500",
    "org.audiveris.omr.sheet.ProcessingSwitches.implicitTuplets": "true",
}

# Steps Audiveris 5.11 announces per sheet in its log (StepMonitoring), from LOAD to PAGE.
AUDIVERIS_STEPS = (
    "LOAD", "BINARY", "SCALE", "GRID", "HEADERS", "STEM_SEEDS", "BEAMS", "LEDGERS", "HEADS", "STEMS", "REDUCTION",
    "CUE_BEAMS", "TEXTS", "MEASURES", "CHORDS", "CURVES", "SYMBOLS", "LINKS", "RHYTHMS", "PAGE",
)
SHEET_COUNT_PATTERN = re.compile(r"\| (\d+) sheets? in ")
STEP_PATTERN = re.compile(r"StepMonitoring\s+\d+\s+\| (\w+)\s*$")
LOG_TAIL_LINES = 15


class AudiverisProgress:
    """Counts sheets and steps of the Audiveris log; `sheets_done` is fractional (steps done / steps per sheet)."""

    def __init__(self) -> None:
        self.sheet_count: int | None = None
        self.steps_seen = 0

    def read_line(self, line: str) -> bool:
        """True if the line changed the progress."""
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
    """Runs Audiveris in batch over a PDF or an image, reporting processed sheets, and returns the exported .mxl."""
    if not AUDIVERIS_BIN.is_file():
        raise CodedError("audiveris-missing", path=str(AUDIVERIS_BIN))
    constants = [argument for key, value in AUDIVERIS_CONSTANTS.items() for argument in ("-constant", f"{key}={value}")]
    command = [str(AUDIVERIS_BIN), "-batch", "-transcribe", "-export", "-output", str(work_dir), *constants,
               str(score_path)]
    progress = AudiverisProgress()
    tail: deque[str] = deque(maxlen=LOG_TAIL_LINES)
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                          errors="replace") as process:
        for line in process.stdout:
            tail.append(line.rstrip())
            if progress.read_line(line):
                reporter.update("audiveris", progress.sheets_done, progress.sheet_count, "sheets")
    exported = sorted(work_dir.glob("*.mxl"))
    if process.returncode != 0 or not exported:
        detail = "\n".join(tail)
        raise CodedError("audiveris-failed", detail, exit_code=process.returncode)
    return exported[0]


def write_midi_and_notes(musicxml_path: Path, outputs: OmrOutputs, source: str = "omr",
                         tempo_override: float | None = None) -> dict:
    """MusicXML to notes.json and MIDI with the notes Verovio reads, the same reader that draws the staff
    (score_notes.py).

    The time in quarter notes comes from Verovio; the seconds, from the tempo map of the score: the initial tempo
    (metronome mark, tempo word or 120, tempo_marking.py) and each metronome or word change, at its position with the
    repeats unfolded. `tempo_override` (quarter notes per minute) replaces the initial one and scales the whole map by
    new / initial. The hand is the staff (top right, bottom left) and each note carries the id of the Verovio element
    (`score_id`). The MIDI is written from those same notes and with that map (exception in docs/formats.md)."""
    initial = choose_tempo(musicxml_path)
    reading = read_score(musicxml_path)
    points = [(0.0, initial.bpm)]
    marks = read_tempo_marks(musicxml_path)
    for measure, start in reading.measure_starts:
        points.extend((start + mark.offset, mark.bpm) for mark in marks if mark.measure == measure and start
                      + mark.offset > 0)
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
    pedal = [{"start": tempo_map.seconds_at(span.start), "end": tempo_map.seconds_at(span.end)}
             for span in reading.pedal]
    write_notes_file(outputs.notes, source, notes, pedal)
    write_midi_file(outputs.midi, notes, pedal, tempo_map)
    return {"notes": len(notes), "measures": reading.measures, "staves": reading.staves, "tempo": choice}
