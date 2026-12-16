"""score: notes.json (seconds, unquantized) to a MusicXML and PDF draft.

Progress goes out through the zapada.progress protocol, one step per stage. The tempo map (alignment or Beat
This) and the MuseScore engraving report no internal progress: their steps are indeterminate.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from music21 import key

from omr_tools.align import ONSET_GROUP_SECONDS, AlignmentRejected, align_performance, group_onsets
from omr_tools.beats import load_or_track_beats
from omr_tools.build_score import detect_key
from omr_tools.full_score import DraftLabels, PartInput, build_full_score
from omr_tools.grid import estimate_fixed_beats, quantize_notes
from omr_tools.lyric_notes import attach_lyrics
from omr_tools.score_reference import load_reference
from omr_tools.tempo_map import (
    SOURCE_ALIGNMENT,
    SOURCE_ALIGNMENT_DOWNBEATS,
    SOURCE_BEAT_TRACKER,
    SOURCE_DOWNBEATS,
    SOURCE_FIXED,
    TempoMap,
    filter_notes_to_span,
    read_downbeats,
    save_tempo_map,
    tempo_map_from_alignment,
    tempo_map_from_beat_tracker,
    tempo_map_from_downbeats,
)
from zapada.errors import CodedError, run_cli
from zapada.lyrics.document import read_lyrics_document
from zapada.progress import PlannedStep, ProgressReporter
from zapada.runtime.musescore import engrave_pdf_if_available
from zapada.score.beat_map import build_beat_map, read_beats_file, read_section_edges
from zapada.score.score_parts import (
    PIANO_TRACK,
    STAFF_GRAND,
    STAFF_PERCUSSION,
    ScorePart,
    build_score_part,
    known_instrument,
    select_score_parts,
)
from zapada.transcription.hands import split_hands
from zapada.transcription.notes_io import apply_saved_hands, write_text_atomically
from zapada.works.work import (
    ANALYSIS_DIR_NAME,
    AUDIO_FILE_NAME,
    BEATS_FILE_NAME,
    NOTE_SOURCE_ORDER,
    TRANSCRIPTION_DIR_NAME,
    WORK_FILE_NAME,
    WorkPaths,
)

PARTS_VERSION = 1
PLAN = (PlannedStep("read-notes", 1), PlannedStep("tempo-map", 10), PlannedStep("quantize", 1),
        PlannedStep("build-score", 3), PlannedStep("write-musicxml", 1), PlannedStep("engrave", 6))
MIN_MATCHED_RATIO = 0.3  # with fewer anchored score events, the alignment is not reliable
SOURCE_DESCRIPTIONS = {
    SOURCE_ALIGNMENT: "alignment with the score (score/omr.musicxml)",
    SOURCE_ALIGNMENT_DOWNBEATS: "alignment with the score (score/omr.musicxml) corrected with marked downbeats",
    SOURCE_DOWNBEATS: "downbeats marked in the app, Beat This beats",
    SOURCE_BEAT_TRACKER: "Beat This beats and downbeats",
    SOURCE_FIXED: "fixed tempo estimated from the notes (not following rubato)",
}


def find_source(transcription_dir: Path, requested: str | None) -> str:
    candidates = (requested,) if requested else NOTE_SOURCE_ORDER
    for source in candidates:
        if (transcription_dir / "midi" / f"{source}.notes.json").is_file():
            return source
    raise CodedError("notes-missing", directory=str(transcription_dir / "midi"), searched=", ".join(candidates))


def tracked_beats(transcription_dir: Path, notes: list[dict]) -> tuple[list[float], list[float], bool]:
    """The work's beat map (`zapada.score.beat_map`): the Beat This beats and downbeats of analysis/beats.json (shared
    with the metronome), with a missed or an extra beat of the tracker repaired and the jitter smoothed per section of
    the song, as the exported score reads them; with no audio or file, a fixed tempo."""
    paths = WorkPaths(transcription_dir.parent)
    audio_path = transcription_dir / AUDIO_FILE_NAME
    beats_file = transcription_dir / ANALYSIS_DIR_NAME / BEATS_FILE_NAME
    if audio_path.is_file():
        beats, downbeats = load_or_track_beats(audio_path, beats_file)
    else:
        document = read_beats_file(beats_file)
        if document is None:
            beats, downbeats = estimate_fixed_beats(notes)
            return beats, downbeats, False
        beats, downbeats = document.beats, document.downbeats
    beat_map = build_beat_map(beats, downbeats, read_section_edges(paths.structure_file))
    if beat_map is None:
        return beats, downbeats, True
    return [float(value) for value in beat_map.beats], beat_map.downbeats, True


def align_with_reference(reference_path: Path, notes: list[dict], taps: list[float]) -> TempoMap | None:
    """Tempo map from the OMR score, or None (with a warning) if the alignment is not reliable."""
    try:
        reference = load_reference(reference_path)
        performance_events = group_onsets([(note["start"], note["pitch"]) for note in notes], ONSET_GROUP_SECONDS)
        alignment = align_performance(reference.events, performance_events, reference.measure_boundaries())
    except (CodedError, AlignmentRejected) as error:
        print(f"Warning: could not align with {reference_path.name} ({error}); using another tempo source",
              file=sys.stderr)
        return None
    ratio = alignment.matched_events / alignment.score_events
    if ratio < MIN_MATCHED_RATIO:
        print(f"Warning: the alignment with {reference_path.name} anchored only {ratio:.0%} of the score; "
              "using another tempo source", file=sys.stderr)
        return None
    return tempo_map_from_alignment(reference, alignment, taps)


def build_tempo_map(transcription_dir: Path, source: str, notes: list[dict]) -> TempoMap:
    """Priority: alignment with the OMR score, marked downbeats, beat tracking."""
    taps = read_downbeats(transcription_dir / "markers.json")
    reference_path = transcription_dir / "score" / "omr.musicxml"
    if reference_path.is_file():
        tempo_map = align_with_reference(reference_path, notes, taps)
        if tempo_map is not None:
            return tempo_map
    beats, downbeats, is_tracked = tracked_beats(transcription_dir, notes)
    if len(taps) >= 2:
        return tempo_map_from_downbeats(taps, beats, downbeats if is_tracked else [])
    if not is_tracked:
        print("Warning: there is no audio.wav, using a fixed tempo estimated from the notes (not following rubato)",
              file=sys.stderr)
    return tempo_map_from_beat_tracker(notes, beats, downbeats, SOURCE_BEAT_TRACKER if is_tracked else SOURCE_FIXED)


def assign_hands(notes_path: Path, notes: list[dict]) -> list[dict]:
    """Notes with their hand: corrections saved in the app (`<source>.hands.json`) win and the rest is split."""
    corrected = apply_saved_hands(notes_path, notes)
    return [dict(note, hand=hand) for note, hand in zip(corrected, split_hands(corrected), strict=True)]


def load_part_notes(transcription_dir: Path, part: ScorePart, lyrics: dict | None) -> list[dict]:
    """The notes of a part, sorted, with their hand (keyboards) or their syllable (voice with lyrics)."""
    notes_path = transcription_dir / "midi" / f"{part.source}.notes.json"
    if not notes_path.is_file():
        return []
    notes = sorted(json.loads(notes_path.read_text(encoding="utf-8"))["notes"],
                   key=lambda item: (item["start"], item["pitch"]))
    if part.staff == STAFF_GRAND and notes:
        notes = assign_hands(notes_path, notes)
    if part.has_lyrics and lyrics is not None:
        notes, unplaced = attach_lyrics(notes, lyrics)
        if unplaced:
            print(f"Warning: {unplaced} lyric syllables did not land on any note of {part.name}", file=sys.stderr)
    return notes


def output_name(transcription_dir: Path, requested: str | None) -> str:
    """The name of the score files: the requested source, or the first one that exists (the usual one),
    or the piano one if the work only has band tracks."""
    if requested:
        return find_source(transcription_dir, requested)
    return next((source for source in NOTE_SOURCE_ORDER
                 if (transcription_dir / "midi" / f"{source}.notes.json").is_file()), NOTE_SOURCE_ORDER[0])


def parts_for(work_root: Path, name: str, requested: str | None) -> list[ScorePart]:
    """The parts of the score: a source requested by hand gives the usual piano score; otherwise, one part per
    transcribed track (zapada.score.score_parts)."""
    if requested:
        piano = known_instrument(PIANO_TRACK)
        return [build_score_part(PIANO_TRACK, name, piano.name, piano)]
    return select_score_parts(WorkPaths(work_root))


def draft_score(transcription_dir: Path, name: str, parts: list[ScorePart], title: str,
                reporter: ProgressReporter, labels: DraftLabels = DraftLabels()) -> tuple[Path, Path, dict]:
    with reporter.step("read-notes"):
        lyrics = read_lyrics_document(transcription_dir / "lyrics" / "lyrics.json")
        loaded = [(part, load_part_notes(transcription_dir, part, lyrics)) for part in parts]
        for part, notes in loaded:
            if not notes:
                print(f"Warning: {part.name} has no notes and is left out of the score", file=sys.stderr)
        loaded = [(part, notes) for part, notes in loaded if notes]
        if not loaded:
            raise CodedError("notes-empty", source=name)
        primary = next((notes for part, notes in loaded if part.source == name), None)
        tempo_notes = primary or sorted((note for part, notes in loaded if part.staff != STAFF_PERCUSSION
                                         for note in notes),
                                        key=lambda item: (item["start"], item["pitch"])) or loaded[0][1]
    with reporter.step("tempo-map"):
        tempo_map = build_tempo_map(transcription_dir, name, tempo_notes)
    with reporter.step("quantize"):
        for warning in tempo_map.warnings:
            print(f"Warning: {warning}", file=sys.stderr)
        inputs = []
        for part, notes in loaded:
            kept_notes, span_warnings = filter_notes_to_span(notes, tempo_map.span)
            for warning in span_warnings:
                print(f"Warning: {part.name}: {warning}", file=sys.stderr)
            if kept_notes:
                inputs.append(PartInput(part, quantize_notes(kept_notes, tempo_map.beats)))
            else:
                print(f"Warning: {part.name} has no notes within the tempo span and is left out of the score",
                      file=sys.stderr)
        if not inputs:
            raise CodedError("notes-outside-tempo-span")
    with reporter.step("build-score"):
        pitched = [note for entry in inputs if entry.part.staff != STAFF_PERCUSSION for note in entry.notes]
        tonality = detect_key(pitched) if pitched else key.Key("C")
        score, rows = build_full_score(inputs, tempo_map.measures, tempo_map.beats, title, tonality, labels)
        for row, entry in zip(rows, inputs, strict=False):
            row["notes"] = len(entry.notes)

    score_dir = transcription_dir / "score"
    musicxml_path = score_dir / f"{name}.musicxml"
    pdf_path = score_dir / f"{name}.pdf"
    with reporter.step("write-musicxml"):
        score_dir.mkdir(parents=True, exist_ok=True)
        save_tempo_map(tempo_map, score_dir / f"{name}.tempo.json")
        write_text_atomically(
            score_dir / f"{name}.parts.json",
            json.dumps({"version": PARTS_VERSION, "source": name, "parts": rows}, ensure_ascii=False, indent=2) + "\n")
        score.write("musicxml", fp=str(musicxml_path))
    reporter.start("engrave")
    if engrave_pdf_if_available(musicxml_path, pdf_path):
        reporter.done("engrave")
    else:
        reporter.skip("engrave")
    summary = {"notes": sum(len(entry.notes) for entry in inputs), "measures": len(tempo_map.measures),
               "key": str(tonality), "parts": len(rows), "tempo_source": tempo_map.source, "span": tempo_map.span,
               "details": tempo_map.details}
    return musicxml_path, pdf_path, summary


def describe_tempo_map(summary: dict) -> str:
    text = f"Tempo map: {SOURCE_DESCRIPTIONS[summary['tempo_source']]}"
    alignment = summary["details"].get("alignment")
    if alignment:
        text += (f"; {alignment['matched_events']} of {alignment['score_events']} score events anchored "
                 f"to {alignment['performance_events']} performed events")
    if summary["details"].get("downbeats_used"):
        text += f"; {summary['details']['downbeats_used']} marked downbeats used"
    if summary["span"]:
        text += f"; span {summary['span'][0]:.2f} a {summary['span'][1]:.2f} s"
    return text


def parse_arguments(argv: list[str] | None = None) -> tuple[argparse.Namespace, DraftLabels]:
    """The command line of the score step and the draft texts it carries; the app adds the texts after the work
    folder, so options and positionals may come in any order."""
    parser = argparse.ArgumentParser(prog="score", description="notes.json to a score draft (MusicXML and PDF)")
    parser.add_argument("work_dir", type=Path, help="Work folder (with Transcription/) or the Transcription folder")
    parser.add_argument("source", nargs="?", help="Source: piano-stem or midi (by default the first one that exists)")
    defaults = DraftLabels()
    parser.add_argument("--composer", default=defaults.composer, help="Composer line of the draft")
    parser.add_argument("--right-hand", default=defaults.right_hand,
                        help="Staff name of a keyboard's right hand ({part} is the part's name)")
    parser.add_argument("--left-hand", default=defaults.left_hand,
                        help="Staff name of a keyboard's left hand ({part} is the part's name)")
    arguments = parser.parse_intermixed_args(argv)
    return arguments, DraftLabels(arguments.composer, arguments.right_hand, arguments.left_hand)


def main() -> int:
    arguments, labels = parse_arguments()
    root = arguments.work_dir.expanduser().resolve()
    transcription_dir = root / TRANSCRIPTION_DIR_NAME if (root / TRANSCRIPTION_DIR_NAME).is_dir() else root
    name = output_name(transcription_dir, arguments.source)
    work_file = transcription_dir / WORK_FILE_NAME
    title = json.loads(work_file.read_text(encoding="utf-8")).get("title",
                                                                  root.name) if work_file.is_file() else root.name
    reporter = ProgressReporter()
    reporter.plan(PLAN)
    parts = parts_for(transcription_dir.parent, name, arguments.source)
    musicxml_path, pdf_path, summary = draft_score(transcription_dir, name, parts, title, reporter, labels)
    print(f"Draft ready ({name}): {summary['parts']} parts, {summary['measures']} measures, {summary['notes']} notes, "
          f"key {summary['key']}", file=sys.stderr)
    print(f"  {describe_tempo_map(summary)}", file=sys.stderr)
    print(f"  MusicXML: {musicxml_path}", file=sys.stderr)
    print(f"  PDF:      {pdf_path if pdf_path.is_file() else 'not made (MuseScore is not installed)'}",
          file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(run_cli(main))
