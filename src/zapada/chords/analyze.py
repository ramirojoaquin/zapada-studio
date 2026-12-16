# SPDX-License-Identifier: GPL-2.0-or-later
# Runs the GPL-2.0-or-later port of NNLS Chroma (Matthias Mauch, c4dm/nnls-chroma) as its own process.
"""Chords of a work, hybrid: what the harmonic mix sounds like (NNLS Chroma) fused with the transcribed notes of the
accompaniment parts and the bass line, per beat, decoded in 2 levels (general and expanded) and written to
analysis/chords.json.

Runs as a queue job in its own process (zapada-studio chords <work-folder>); the app never imports this module or the
NNLS Chroma port it uses, it only reads the document (`zapada.chords.document`). It needs audio.wav and the CPU; it
reads the separated tracks, the beats and the notes of the parts when they exist and falls back to what there is
(without parts, the audio alone; without beats, a fixed grid). Contract in docs/formats.md.
"""
from __future__ import annotations

import argparse
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path

import numpy as np
import soundfile

from zapada.chords.decoding import DecodedChord, DecodingParameters, decode_expanded, decode_general, pitch_class_totals
from zapada.chords.document import (
    AUDIO_HARMONIC,
    AUDIO_MIX,
    ChordsDocument,
    ChordSegment,
    ExpandedSegment,
    merge_equal_chords,
    write_chords_file,
)
from zapada.chords.evidence import BeatGrid, FusionWeights, PartNotes, build_beat_grid, gather_evidence
from zapada.chords.harmonic_mix import HarmonicSource, build_harmonic_mix, select_harmonic_sources
from zapada.chords.harmony_parts import read_part_notes
from zapada.chords.nnls_chroma import NnlsChroma, compute_nnls_chroma
from zapada.chords.vocabulary import Chord
from zapada.errors import CodedError, run_cli
from zapada.progress import CPU_DEVICE, PlannedStep, ProgressReporter
from zapada.score.beat_map import build_beat_map, read_beats_file
from zapada.score.harmony import Key, chord_symbol, estimate_key, parse_chord_symbol
from zapada.works.markers import read_markers_file
from zapada.works.stages import CHORDS_STAGE
from zapada.works.work import WorkPaths

GROUP = CHORDS_STAGE
PLAN = (PlannedStep("read-audio", 1, GROUP), PlannedStep("chroma", 8, GROUP), PlannedStep("chords", 2, GROUP))


@dataclass(frozen=True)
class Beats:
    """The beat grid the chords are aligned to: beats and downbeats in seconds."""

    beats: list[float] = field(default_factory=list)
    downbeats: list[float] = field(default_factory=list)


@dataclass(frozen=True)
class HybridSettings:
    """The fusion and the decoding (the defaults are the tuned ones; the evaluation scripts change them)."""

    fusion: FusionWeights = field(default_factory=FusionWeights)
    decoding: DecodingParameters = field(default_factory=DecodingParameters)


def read_work_beats(paths: WorkPaths) -> Beats:
    """The beat map of the work (`analysis/beats.json` repaired, with the bars marked by hand); empty without it. The
    sections are not used: they are made from the chords."""
    document = read_beats_file(paths.beats_file)
    if document is None:
        return Beats()
    marked = [beat.time for beat in read_markers_file(paths.markers_file).downbeats]
    beat_map = build_beat_map(document.beats, document.downbeats, None, marked)
    if beat_map is None:
        return Beats()
    return Beats([float(beat) for beat in beat_map.beats], beat_map.downbeats)


def estimate_song_key(totals: np.ndarray) -> Key | None:
    if not np.any(totals > 0):
        return None
    estimate = estimate_key(range(12), totals.tolist())
    return None if estimate is None else estimate.key


def name_chord(chord: Chord, start: float, end: float, key: Key | None) -> ChordSegment:
    """A decoded chord written with the app's harmony (`Am7`, `C/E`, `Am9`)."""
    symbol = chord_symbol(chord.root, chord.intervals, chord.bass, key)
    parts = parse_chord_symbol(symbol)
    return ChordSegment(start, end, symbol, chord.root, None if chord.bass == chord.root else chord.bass,
                        "" if parts is None else parts.suffix)


def read_two_levels(chroma: NnlsChroma | None, parts: Sequence[PartNotes], beats: Beats, duration: float,
                    settings: HybridSettings = HybridSettings()) -> tuple[list[ChordSegment], list[ExpandedSegment],
                                                                         Key | None, dict[str, float]]:
    """The general and expanded chords from the evidence (no chord stretches are dropped), the key and the reliability
    found for each part."""
    grid = build_beat_grid(beats.beats, beats.downbeats, duration)
    evidence = gather_evidence(chroma, parts, grid, settings.fusion)
    halves, _ = grid.halves()
    half_evidence = gather_evidence(chroma, parts, halves, settings.fusion, evidence.reliabilities)
    key = estimate_song_key(pitch_class_totals(evidence, settings.decoding))
    key_scale = None if key is None else (key.tonic_pitch_class(), key.mode)
    general = decode_general(evidence, grid, settings.decoding, key_scale)
    expanded = decode_expanded(general, half_evidence, halves, settings.decoding, key_scale)
    return (*name_levels(general, expanded, grid, halves, key), key, evidence.reliabilities)


def name_levels(general: Sequence[DecodedChord], expanded: Sequence[DecodedChord], grid: BeatGrid, halves: BeatGrid,
                key: Key | None) -> tuple[list[ChordSegment], list[ExpandedSegment]]:
    """Both levels as document spans, without the "no chord" stretches; neighbours written the same are one general
    span, and each expanded span points to the index of its general span in the written list."""
    written: dict[int, int] = {}
    general_segments: list[ChordSegment] = []
    for index, region in enumerate(general):
        if region.chord.is_empty:
            continue
        named = name_chord(region.chord, float(grid.starts[region.first]), float(grid.ends[region.last - 1]), key)
        previous = general_segments[-1] if general_segments else None
        if previous is not None and previous.symbol == named.symbol and abs(previous.end - named.start) < 1e-6:
            general_segments[-1] = replace(previous, end=named.end)
        else:
            general_segments.append(named)
        written[index] = len(general_segments) - 1
    expanded_segments: list[ExpandedSegment] = []
    for stretch in expanded:
        if stretch.chord.is_empty or stretch.general not in written:
            continue
        named = name_chord(stretch.chord, float(halves.starts[stretch.first]), float(halves.ends[stretch.last - 1]),
                           key)
        expanded_segments.append(ExpandedSegment(**vars(named), general=written[stretch.general],
                                                 is_passing=stretch.is_passing))
    return general_segments, list(merge_equal_chords(expanded_segments))


def read_audio(audio_file: Path, sources: Sequence[HarmonicSource]) -> tuple[np.ndarray, int, str]:
    """The samples the chords are read from: the harmonic mix of `sources` (the separated tracks that carry the
    chords) or, if none can be read, the whole mix."""
    try:
        samples, sample_rate = soundfile.read(str(audio_file), dtype="float32", always_2d=True)
    except (OSError, soundfile.LibsndfileError) as error:
        raise CodedError("chords-failed", f"could not read {audio_file.name}: {error}") from error
    harmonic = build_harmonic_mix(sources, sample_rate, len(samples)) if sources else None
    if harmonic is not None:
        return harmonic[:, np.newaxis], sample_rate, AUDIO_HARMONIC
    return samples, sample_rate, AUDIO_MIX


def analyze_chords(audio_file: Path, reporter: ProgressReporter, sources: Sequence[HarmonicSource] = (),
                   parts: Sequence[PartNotes] = (), beats: Beats = Beats(),
                   settings: HybridSettings = HybridSettings()) -> ChordsDocument:
    """The chords of a work: its harmonic mix (or the whole mix), the notes of its parts and its beats."""
    reporter.plan(PLAN)
    with reporter.step("read-audio"):
        samples, sample_rate, audio = read_audio(audio_file, sources)
    duration = len(samples) / sample_rate
    reporter.device("chroma", CPU_DEVICE)
    with reporter.step("chroma"):
        chroma = compute_nnls_chroma(samples, sample_rate)
    with reporter.step("chords"):
        general, expanded, key, reliabilities = read_two_levels(chroma, parts, beats, duration, settings)
    used = {part.track: str(part.role) for part in parts if reliabilities.get(part.track, 0.0) > 0}
    # Audio only when no part's notes could be read; parts read but not trusted are a reading of both all the same.
    return ChordsDocument(None if key is None else key.label(), chroma.tuning_hz, general, expanded, audio, used,
                          is_audio_only=not parts)


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="chords", description="Chords of a work from its audio and its notes")
    parser.add_argument("work_dir", type=Path, help="work folder")
    options = parser.parse_args(arguments)
    paths = WorkPaths(options.work_dir.expanduser().resolve())
    started = time.perf_counter()
    document = analyze_chords(paths.audio_file, ProgressReporter(), select_harmonic_sources(paths),
                              read_part_notes(paths), read_work_beats(paths))
    write_chords_file(paths.chords_file, document)
    print(f"Chords: {len(document.general)} general and {len(document.expanded)} expanded, key {document.key}, "
          f"tuning {document.tuning_hz:.1f} Hz, audio {document.audio}, parts {sorted(document.parts)}, "
          f"{time.perf_counter() - started:.1f} s", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(run_cli(main))
