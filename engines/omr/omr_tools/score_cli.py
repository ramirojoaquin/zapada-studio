"""score: notes.json (segundos, sin cuantizar) a un borrador MusicXML y PDF.

El avance sale por el protocolo de zapada.progress, un paso por etapa. El mapa de tempo (alineación o Beat
This) y el grabado con MuseScore no informan avance interno: sus pasos son indeterminados.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from omr_tools.align import ONSET_GROUP_SECONDS, align_performance, group_onsets
from omr_tools.beats import load_or_track_beats
from omr_tools.build_score import detect_key
from omr_tools.engrave import engrave_pdf
from omr_tools.full_score import PartInput, build_full_score
from omr_tools.grid import estimate_fixed_beats, quantize_notes
from omr_tools.lyric_notes import attach_lyrics
from music21 import key
from zapada.lyrics.document import read_lyrics_document
from zapada.score.score_parts import (PIANO_TRACK, STAFF_GRAND, STAFF_PERCUSSION, ScorePart, build_score_part,
                                known_instrument, select_score_parts)
from zapada.works.work import WorkPaths
from zapada.transcription.hands import split_hands
from zapada.transcription.notes_io import apply_saved_hands
from zapada.errors import CodedError, run_cli
from zapada.progress import PlannedStep, ProgressReporter
from omr_tools.score_reference import load_reference
from omr_tools.tempo_map import (SOURCE_ALIGNMENT, SOURCE_ALIGNMENT_DOWNBEATS, SOURCE_BEAT_TRACKER, SOURCE_DOWNBEATS,
                                 SOURCE_FIXED, TempoMap, filter_notes_to_span, read_downbeats, save_tempo_map,
                                 tempo_map_from_alignment, tempo_map_from_beat_tracker, tempo_map_from_downbeats)

SOURCE_ORDER = ("piano-stem", "audio", "midi")
PARTS_VERSION = 1
PLAN = (PlannedStep("read-notes", 1), PlannedStep("tempo-map", 10), PlannedStep("quantize", 1),
        PlannedStep("build-score", 3), PlannedStep("write-musicxml", 1), PlannedStep("engrave", 6))
MIN_MATCHED_RATIO = 0.3  # con menos eventos de partitura anclados, la alineación no es confiable
SOURCE_DESCRIPTIONS = {
    SOURCE_ALIGNMENT: "alineación con la partitura (score/omr.musicxml)",
    SOURCE_ALIGNMENT_DOWNBEATS: "alineación con la partitura (score/omr.musicxml) corregida con tiempos fuertes marcados",
    SOURCE_DOWNBEATS: "tiempos fuertes marcados en la app, pulsos de Beat This",
    SOURCE_BEAT_TRACKER: "pulsos y tiempos fuertes de Beat This",
    SOURCE_FIXED: "tempo fijo estimado de las notas (sin seguir el rubato)",
}


def find_source(transcription_dir: Path, requested: str | None) -> str:
    candidates = (requested,) if requested else SOURCE_ORDER
    for source in candidates:
        if (transcription_dir / "midi" / f"{source}.notes.json").is_file():
            return source
    raise CodedError("notes-missing", directory=str(transcription_dir / "midi"), searched=", ".join(candidates))


def tracked_beats(transcription_dir: Path, source: str, notes: list[dict]) -> tuple[list[float], list[float], bool]:
    """Pulsos y tiempos fuertes de Beat This (o de la caché); si no hay audio ni caché, un tempo fijo."""
    audio_path = transcription_dir / "audio.wav"
    beats_cache = transcription_dir / "score" / f"{source}.beats.json"
    if audio_path.is_file():
        beats, downbeats = load_or_track_beats(audio_path, beats_cache)
        return beats, downbeats, True
    if beats_cache.is_file():
        cached = json.loads(beats_cache.read_text(encoding="utf-8"))
        return cached["beats"], cached["downbeats"], True
    beats, downbeats = estimate_fixed_beats(notes)
    return beats, downbeats, False


def align_with_reference(reference_path: Path, notes: list[dict], taps: list[float]) -> TempoMap | None:
    """Mapa de tempo desde la partitura del OMR, o None (con aviso) si la alineación no es confiable."""
    try:
        reference = load_reference(reference_path)
        performance_events = group_onsets([(note["start"], note["pitch"]) for note in notes], ONSET_GROUP_SECONDS)
        alignment = align_performance(reference.events, performance_events, reference.measure_boundaries())
    except (CodedError, ValueError) as error:
        print(f"Aviso: no se pudo alinear con {reference_path.name} ({error}); se usa otra fuente de tempo",
              file=sys.stderr)
        return None
    ratio = alignment.matched_events / alignment.score_events
    if ratio < MIN_MATCHED_RATIO:
        print(f"Aviso: la alineación con {reference_path.name} ancló solo {ratio:.0%} de la partitura; "
              "se usa otra fuente de tempo", file=sys.stderr)
        return None
    return tempo_map_from_alignment(reference, alignment, taps)


def build_tempo_map(transcription_dir: Path, source: str, notes: list[dict]) -> TempoMap:
    """Prioridad: alineación con la partitura del OMR, tiempos fuertes marcados, seguimiento de pulsos."""
    taps = read_downbeats(transcription_dir / "markers.json")
    reference_path = transcription_dir / "score" / "omr.musicxml"
    if reference_path.is_file():
        tempo_map = align_with_reference(reference_path, notes, taps)
        if tempo_map is not None:
            return tempo_map
    beats, downbeats, is_tracked = tracked_beats(transcription_dir, source, notes)
    if len(taps) >= 2:
        return tempo_map_from_downbeats(taps, beats, downbeats if is_tracked else [])
    if not is_tracked:
        print("Aviso: no hay audio.wav, se usa un tempo fijo estimado de las notas (sin seguir el rubato)", file=sys.stderr)
    return tempo_map_from_beat_tracker(notes, beats, downbeats, SOURCE_BEAT_TRACKER if is_tracked else SOURCE_FIXED)


def assign_hands(notes_path: Path, notes: list[dict]) -> list[dict]:
    """Notas con su mano: las correcciones guardadas en la app (`<fuente>.hands.json`) mandan y el resto se reparte."""
    corrected = apply_saved_hands(notes_path, notes)
    return [dict(note, hand=hand) for note, hand in zip(corrected, split_hands(corrected), strict=True)]


def load_part_notes(transcription_dir: Path, part: ScorePart, lyrics: dict | None) -> list[dict]:
    """Las notas de una parte, ordenadas, con su mano (los teclados) o su sílaba (la voz con letra)."""
    notes_path = transcription_dir / "midi" / f"{part.source}.notes.json"
    if not notes_path.is_file():
        return []
    notes = sorted(json.loads(notes_path.read_text(encoding="utf-8"))["notes"], key=lambda item: (item["start"], item["pitch"]))
    if part.staff == STAFF_GRAND and notes:
        notes = assign_hands(notes_path, notes)
    if part.has_lyrics and lyrics is not None:
        notes, unplaced = attach_lyrics(notes, lyrics)
        if unplaced:
            print(f"Aviso: {unplaced} sílabas de la letra no cayeron en ninguna nota de {part.name}", file=sys.stderr)
    return notes


def output_name(transcription_dir: Path, requested: str | None) -> str:
    """El nombre de los archivos de la partitura: la fuente que se pidió, o la primera que exista (la de siempre),
    o la del piano si la obra solo tiene pistas de una banda."""
    if requested:
        return find_source(transcription_dir, requested)
    return next((source for source in SOURCE_ORDER if (transcription_dir / "midi" / f"{source}.notes.json").is_file()),
                SOURCE_ORDER[0])


def parts_for(work_root: Path, name: str, requested: str | None) -> list[ScorePart]:
    """Las partes de la partitura: una fuente pedida a mano da la partitura de siempre, de piano; si no, una parte por
    pista transcrita (zapada.score.score_parts)."""
    if requested:
        piano = known_instrument(PIANO_TRACK)
        return [build_score_part(PIANO_TRACK, name, piano.name, piano)]
    return select_score_parts(WorkPaths(work_root))


def draft_score(transcription_dir: Path, name: str, parts: list[ScorePart], title: str,
                reporter: ProgressReporter) -> tuple[Path, Path, dict]:
    with reporter.step("read-notes"):
        lyrics = read_lyrics_document(transcription_dir / "lyrics" / "lyrics.json")
        loaded = [(part, load_part_notes(transcription_dir, part, lyrics)) for part in parts]
        for part, notes in loaded:
            if not notes:
                print(f"Aviso: {part.name} no tiene notas y no entra en la partitura", file=sys.stderr)
        loaded = [(part, notes) for part, notes in loaded if notes]
        if not loaded:
            raise CodedError("notes-empty", source=name)
        primary = next((notes for part, notes in loaded if part.source == name), None)
        tempo_notes = primary or sorted((note for part, notes in loaded if part.staff != STAFF_PERCUSSION for note in notes),
                                        key=lambda item: (item["start"], item["pitch"])) or loaded[0][1]
    with reporter.step("tempo-map"):
        tempo_map = build_tempo_map(transcription_dir, name, tempo_notes)
    with reporter.step("quantize"):
        for warning in tempo_map.warnings:
            print(f"Aviso: {warning}", file=sys.stderr)
        inputs = []
        for part, notes in loaded:
            kept_notes, span_warnings = filter_notes_to_span(notes, tempo_map.span)
            for warning in span_warnings:
                print(f"Aviso: {part.name}: {warning}", file=sys.stderr)
            if kept_notes:
                inputs.append(PartInput(part, quantize_notes(kept_notes, tempo_map.beats)))
            else:
                print(f"Aviso: {part.name} no tiene notas dentro del tramo del tempo y no entra en la partitura",
                      file=sys.stderr)
        if not inputs:
            raise CodedError("notes-outside-tempo-span")
    with reporter.step("build-score"):
        pitched = [note for entry in inputs if entry.part.staff != STAFF_PERCUSSION for note in entry.notes]
        tonality = detect_key(pitched) if pitched else key.Key("C")
        score, rows = build_full_score(inputs, tempo_map.measures, tempo_map.beats, title, tonality)
        for row, entry in zip(rows, inputs, strict=False):
            row["notes"] = len(entry.notes)

    score_dir = transcription_dir / "score"
    musicxml_path = score_dir / f"{name}.musicxml"
    pdf_path = score_dir / f"{name}.pdf"
    with reporter.step("write-musicxml"):
        score_dir.mkdir(parents=True, exist_ok=True)
        save_tempo_map(tempo_map, score_dir / f"{name}.tempo.json")
        (score_dir / f"{name}.parts.json").write_text(
            json.dumps({"version": PARTS_VERSION, "source": name, "parts": rows}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8")
        score.write("musicxml", fp=str(musicxml_path))
    with reporter.step("engrave"):
        engrave_pdf(musicxml_path, pdf_path)
    summary = {"notes": sum(len(entry.notes) for entry in inputs), "measures": len(tempo_map.measures),
               "key": str(tonality), "parts": len(rows), "tempo_source": tempo_map.source, "span": tempo_map.span,
               "details": tempo_map.details}
    return musicxml_path, pdf_path, summary


def describe_tempo_map(summary: dict) -> str:
    text = f"Mapa de tempo: {SOURCE_DESCRIPTIONS[summary['tempo_source']]}"
    alignment = summary["details"].get("alignment")
    if alignment:
        text += (f"; {alignment['matched_events']} de {alignment['score_events']} eventos de la partitura anclados "
                 f"a {alignment['performance_events']} eventos interpretados")
    if summary["details"].get("downbeats_used"):
        text += f"; {summary['details']['downbeats_used']} tiempos fuertes marcados usados"
    if summary["span"]:
        text += f"; tramo {summary['span'][0]:.2f} a {summary['span'][1]:.2f} s"
    return text


def main() -> int:
    parser = argparse.ArgumentParser(prog="score", description="notes.json a borrador de partitura (MusicXML y PDF)")
    parser.add_argument("work_dir", type=Path, help="Carpeta de la obra (con Transcripcion/) o la carpeta Transcripcion")
    parser.add_argument("source", nargs="?", help="Fuente: audio o midi (por defecto la primera que exista)")
    arguments = parser.parse_args()
    root = arguments.work_dir.expanduser().resolve()
    transcription_dir = root / "Transcripcion" if (root / "Transcripcion").is_dir() else root
    name = output_name(transcription_dir, arguments.source)
    work_file = transcription_dir / "obra.json"
    title = json.loads(work_file.read_text(encoding="utf-8")).get("title", root.name) if work_file.is_file() else root.name
    reporter = ProgressReporter()
    reporter.plan(PLAN)
    parts = parts_for(transcription_dir.parent, name, arguments.source)
    musicxml_path, pdf_path, summary = draft_score(transcription_dir, name, parts, title, reporter)
    print(f"Borrador listo ({name}): {summary['parts']} partes, {summary['measures']} compases, {summary['notes']} notas, "
          f"tonalidad {summary['key']}", file=sys.stderr)
    print(f"  {describe_tempo_map(summary)}", file=sys.stderr)
    print(f"  MusicXML: {musicxml_path}", file=sys.stderr)
    print(f"  PDF:      {pdf_path}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(run_cli(main))
