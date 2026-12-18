"""export-score in the score engine: the scores of a work engraved again from its notes (zapada.works.score_export
says what is asked and where the files go).

    python -m omr_tools.export_cli <work-folder> --output-dir <folder> --name <name> [options of export-score]

Steps: the notes of the chosen parts, the bar grid (one meter over the work's beat map), the key the app shows, the
MusicXML of the full score and of each part (score_writer and musicxml_finish) and their PDF, engraved by MuseScore
with a style per kind of score (hidden empty staves in the full score, multi-measure rests in the parts). A score work
keeps its imported score (zapada.works.score_export.export_imported_score).
"""
from __future__ import annotations

import json
import sys
import tempfile
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from omr_tools.grid import DUPLE_DIVISIONS, beat_position, quantize_notes
from omr_tools.musicxml_finish import (
    FULL_SCORE_STAFF_MM,
    PAPER_SIZES_MM,
    PART_STAFF_MM,
    Layout,
    engraving_copy,
    finish_musicxml,
)
from omr_tools.note_cleanup import cleaned_notes, grid_divisions
from omr_tools.score_cli import load_part_notes, tracked_beats
from omr_tools.score_writer import ExportInput, ScoreContent, build_export_score
from omr_tools.tempo_map import read_downbeats
from zapada.chords.document import read_chords_file
from zapada.errors import CodedError, ErrorInfo, run_cli
from zapada.lyrics.document import read_lyrics_document
from zapada.progress import PlannedStep, ProgressReporter, run_cancellable_job
from zapada.runtime.musescore import engrave_pdfs, engraving_style
from zapada.score.beat_map import read_work_beat_map
from zapada.score.harmony import Key, find_key, transpose_symbol
from zapada.score.meter import BarGrid, build_bar_grid, playback_tempos, tempo_marks
from zapada.score.score_parts import STAFF_PERCUSSION, ScorePart, select_score_parts
from zapada.score.score_plan import PlannedPart, plan_score
from zapada.score.work_key import work_key
from zapada.structure.document import read_structure_file
from zapada.transcription.glides import GLIDE_KEY, Glide, parse_glide
from zapada.works import score_export
from zapada.works.multitrack import read_work_chords
from zapada.works.score_export import (
    FORMAT_PDF,
    LABEL_CREDIT,
    LABEL_SUBTITLE,
    LANE_LABEL_PREFIX,
    SECTION_LABEL_PREFIX,
    ScoreExportRequest,
    full_score_file,
    part_file_name,
    score_text_content,
    write_file,
    write_part_files,
)
from zapada.works.work import TRANSCRIPTION_DIR_NAME, WORK_FILE_NAME, WorkPaths

READ_STEP = "read-notes"
BUILD_STEP = "build-score"
ENGRAVE_STEP = "engrave"
PLAN = (PlannedStep(READ_STEP, 1), PlannedStep(BUILD_STEP, 4), PlannedStep(ENGRAVE_STEP, 6))
DEFAULT_KEY = "C major"


@dataclass
class LoadedWork:
    title: str
    composer: str
    parts: list[ScorePart]
    notes: dict[str, list[dict]]


def read_work_title(paths: WorkPaths) -> tuple[str, str]:
    work_file = paths.transcription_dir / WORK_FILE_NAME
    document = json.loads(work_file.read_text(encoding="utf-8")) if work_file.is_file() else {}
    return str(document.get("title") or paths.root.name), str(document.get("artist") or "")


def load_work(paths: WorkPaths, tracks: tuple[str, ...]) -> LoadedWork:
    """The parts the scores carry (all of them, or `tracks` in score order) with their notes."""
    parts = select_score_parts(paths)
    if tracks:
        missing = [track for track in tracks if track not in {part.track for part in parts}]
        if missing:
            raise CodedError("score-export-part-missing", track=missing[0])
        parts = [part for part in parts if part.track in tracks]
    lyrics = read_lyrics_document(paths.lyrics_file)
    notes = {part.track: load_part_notes(paths.transcription_dir, part, lyrics) for part in parts}
    parts = [part for part in parts if notes[part.track]]
    if not parts:
        raise CodedError("notes-empty", source=", ".join(tracks) or paths.root.name)
    title, composer = read_work_title(paths)
    return LoadedWork(title, composer, parts, notes)


def bar_grid(paths: WorkPaths, notes: list[dict]) -> BarGrid:
    """One meter over the work's beat map (the bars marked by hand win); without beats, the engine's fallbacks."""
    start = min(note["start"] for note in notes)
    end = max(note["end"] for note in notes)
    beat_map = read_work_beat_map(paths.beats_file, paths.structure_file, read_downbeats(paths.markers_file))
    if beat_map is not None and len(beat_map) >= 2:
        beats, downbeats = [float(value) for value in beat_map.beats], beat_map.downbeats
    else:
        beats, downbeats, _ = tracked_beats(paths.transcription_dir, notes)
    return build_bar_grid(beats, downbeats, start, end)


def quarter_position(seconds: float, beats: list[float]) -> Fraction:
    return Fraction(round(beat_position(seconds, beats) * 12), 12)


def chord_marks(paths: WorkPaths, grid: BarGrid, loaded: LoadedWork, key: Key | None) -> list[tuple[Fraction, str]]:
    """The chords above the harmony staves: the general ones of analysis/chords.json or, without them, those the
    multitrack reads from the pitched parts; each starts on the nearest beat and is spelled in the work's key (C#m,
    not Dbm, under 4 sharps)."""
    if paths.chords_file.is_file():
        spans = [(segment.start, segment.symbol) for segment in read_chords_file(paths.chords_file).general]
    else:
        note_sets = []
        for part in loaded.parts:
            if part.staff == STAFF_PERCUSSION or part.family == "voice":
                continue
            notes = loaded.notes[part.track]
            note_sets.append(tuple([note[field] for note in notes] for field in ("start", "end", "pitch")))
        measure_times = [grid.beats[start] for start, _ in grid.bars]
        spans = [(span.start, span.symbol) for span in read_work_chords(note_sets, measure_times, grid.beats[-1])[0]]
    marks = []
    for start, found in spans:
        symbol = transpose_symbol(found, 0, key) if found and found != "N" else found
        position = Fraction(round(beat_position(start, grid.beats)))
        if position >= 0 and symbol and symbol != "N" and (not marks or marks[-1][1] != symbol):
            if marks and marks[-1][0] == position:
                marks[-1] = (position, symbol)
            else:
                marks.append((position, symbol))
    return marks


def rehearsal_marks(paths: WorkPaths, grid: BarGrid, section_names: dict[str, str]) -> list[tuple[int, str]]:
    """A rehearsal mark at the bar each song section starts on: its name with its number, or its letter."""
    if not paths.structure_file.is_file():
        return []
    starts = [grid.beats[start] for start, _ in grid.bars]
    marks: dict[int, str] = {}
    for section in read_structure_file(paths.structure_file).sections:
        index = min(range(len(starts)), key=lambda position: abs(starts[position] - section.start))
        name = section_names.get(section.label, "")
        text = f"{name} {section.number}" if name and section.number else name or section.group
        marks.setdefault(index, text)
    return sorted(marks.items())


def plan_parts(request: ScoreExportRequest, loaded: LoadedWork) -> list[PlannedPart]:
    pitches = {track: [note["pitch"] for note in notes] for track, notes in loaded.notes.items()}
    lead = next((part.track for part in loaded.parts if part.has_lyrics), "")
    return plan_score(loaded.parts, pitches, request.part_names, request.targets, request.tablature, lead)


def export_inputs(planned: list[PlannedPart], loaded: LoadedWork, grid: BarGrid) -> list[ExportInput]:
    inputs = []
    for entry in planned:
        notes = loaded.notes[entry.track]
        divisions = DUPLE_DIVISIONS
        if not entry.is_percussion:
            notes = cleaned_notes([dict(note, pitch=entry.fit_pitch(note["pitch"])) for note in notes], grid.beats)
            divisions = grid_divisions(notes, grid.beats)
        quantized = quantize_notes(notes, grid.beats, divisions)
        inputs.append(ExportInput(entry, list(quantized)))
    return inputs


def score_bytes(inputs: list[ExportInput], grid: BarGrid, key: Key, content: ScoreContent, layout: Layout) -> bytes:
    with tempfile.TemporaryDirectory() as folder:
        built = build_export_score(inputs, grid.bars, grid.meter, key, content)
        target = Path(folder) / "score.musicxml"
        built.score.write("musicxml", fp=str(target))
        return finish_musicxml(target.read_bytes(), built.staves, layout, built.ottavas, built.chords,
                               playback_tempos(grid))


def part_glides(loaded: LoadedWork, inputs: list[ExportInput]) -> list[list[Glide]]:
    """The real glide curves of the notes of each part, in time order (the MIDI follows them in its pitch bend)."""
    return [[glide for note in sorted(loaded.notes[entry.planned.part.track], key=lambda note: note["start"])
             if (glide := parse_glide(note.get(GLIDE_KEY))) is not None] for entry in inputs]


def export_transcribed_score(request: ScoreExportRequest, reporter: ProgressReporter) -> list[Path]:
    paths = WorkPaths(request.work_root)
    with reporter.step(READ_STEP):
        loaded = load_work(paths, request.tracks)
        grid = bar_grid(paths, [note for notes in loaded.notes.values() for note in notes])
        key = work_key(paths) or find_key(DEFAULT_KEY)
        planned = plan_parts(request, loaded)
    reporter.start(BUILD_STEP)
    content = ScoreContent(title=loaded.title, chords=chord_marks(paths, grid, loaded, key),
                           rehearsals=rehearsal_marks(paths, grid, request.prefixed_labels(SECTION_LABEL_PREFIX)),
                           tempos=tempo_marks(grid), lane_names=request.prefixed_labels(LANE_LABEL_PREFIX))
    inputs = export_inputs(planned, loaded, grid)
    documents: list[tuple[str, bytes, bool]] = []  # (file name or "" for the full score, MusicXML, is a part)
    glides: list[list[list[Glide]]] = []  # the glide curves of the parts of each document
    curves = part_glides(loaded, inputs)
    total = int(request.is_full_score) + (len(inputs) if request.is_part_files else 0)
    if request.is_full_score:
        layout = Layout(request.paper, loaded.title, request.label(LABEL_SUBTITLE), request.label(LABEL_CREDIT),
                        loaded.composer)
        documents.append(("", score_bytes(inputs, grid, key, content, layout), False))
        glides.append(curves)
        reporter.update(BUILD_STEP, 1, total, "sheets")
    if request.is_part_files:
        for entry in inputs:
            layout = Layout(request.paper, loaded.title, entry.planned.part.name, request.label(LABEL_CREDIT),
                            loaded.composer, is_part=True)
            documents.append((entry.planned.part.name, score_bytes([entry], grid, key, content, layout), True))
            glides.append([curves[inputs.index(entry)]])
            reporter.update(BUILD_STEP, len(documents), total, "sheets")
    reporter.done(BUILD_STEP)
    return write_documents(request, documents, reporter, glides)


def write_documents(request: ScoreExportRequest, documents: list[tuple[str, bytes, bool]],
                    reporter: ProgressReporter, glides: list[list[list[Glide]]]) -> list[Path]:
    written: list[Path] = []
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        pdfs: dict[int, Path] = {}
        if FORMAT_PDF in request.formats:
            reporter.start(ENGRAVE_STEP)
            pdfs = engrave_documents(request, documents, root)
            reporter.done(ENGRAVE_STEP)
        else:
            reporter.skip(ENGRAVE_STEP)
        part_files: dict[str, bytes | Path] = {}
        for index, (name, musicxml, is_part) in enumerate(documents):
            for score_format in request.formats:
                file_name = part_file_name(request, name, score_format) if is_part else \
                    full_score_file(request, score_format).name
                content: bytes | Path = pdfs[index] if score_format == FORMAT_PDF else score_text_content(
                    musicxml, score_format, Path(file_name).stem, glides[index])
                if is_part:
                    part_files[file_name] = content
                else:
                    written.append(write_file(full_score_file(request, score_format), content))
        if part_files:
            written += write_part_files(request, part_files)
    return written


def engrave_documents(request: ScoreExportRequest, documents: list[tuple[str, bytes, bool]],
                      folder: Path) -> dict[int, Path]:
    """The PDF of each document: the full score and the parts in two MuseScore launches, each with its style."""
    pdfs: dict[int, Path] = {}
    for is_part, staff_mm in ((False, FULL_SCORE_STAFF_MM), (True, PART_STAFF_MM)):
        chosen = [(index, musicxml) for index, (_, musicxml, part) in enumerate(documents) if part == is_part]
        if not chosen:
            continue
        style = folder / f"style-{int(is_part)}.mss"
        style.write_text(engraving_style(PAPER_SIZES_MM[request.paper], staff_mm, not is_part), encoding="utf-8")
        jobs = []
        for index, musicxml in chosen:
            source = folder / f"score-{index}.musicxml"
            source.write_bytes(engraving_copy(musicxml))
            pdfs[index] = folder / f"score-{index}.pdf"
            jobs.append((source, pdfs[index]))
        engrave_pdfs(jobs, style, folder)
    return pdfs


def main(arguments: list[str] | None = None) -> int:
    request = score_export.request_from_arguments(arguments)
    paths = WorkPaths(request.work_root)
    if not (paths.root / TRANSCRIPTION_DIR_NAME).is_dir():
        raise CodedError("work-file-missing", path=str(paths.root))
    reporter = ProgressReporter()
    is_imported = score_export.is_score_work(paths)
    reporter.plan([PlannedStep(score_export.WRITE_STEP)] if is_imported else list(PLAN))

    def export() -> None:
        if is_imported:
            reporter.start(score_export.WRITE_STEP)
            written = score_export.export_imported_score(request, reporter)
            reporter.done(score_export.WRITE_STEP)
        else:
            written = export_transcribed_score(request, reporter)
        print("Score exported: " + ", ".join(str(path) for path in written), file=sys.stderr)

    return run_cancellable_job(export, reporter, lambda: BUILD_STEP, f"the score export to {request.output_dir}",
                               lambda error: ErrorInfo("export-unwritable", {"path": str(request.output_dir)},
                                                       str(error)))


if __name__ == "__main__":
    sys.exit(run_cli(main))
