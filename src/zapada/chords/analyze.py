# SPDX-License-Identifier: GPL-2.0-or-later
# Runs the GPL-2.0-or-later ports of NNLS Chroma and Chordino (Matthias Mauch, c4dm/nnls-chroma) as its own process.
"""Chords from audio: NNLS Chroma and Chordino over audio.wav, written to analysis/chords.json.

Runs as a queue job in its own process (zapada-studio chords <work-folder>); the app never imports this module or the
NNLS Chroma and Chordino ports it uses, it only reads the document (`zapada.chords.document`). It only needs audio.wav
and the CPU. Contract in docs/formats.md.
"""
from __future__ import annotations

import argparse
import sys
import time
from collections.abc import Sequence
from pathlib import Path

import numpy as np
import soundfile

from zapada.chords.chordino import A_PITCH_CLASS, RawChord, estimate_chords
from zapada.chords.document import (
    AUDIO_HARMONIC,
    AUDIO_MIX,
    ChordsDocument,
    ChordSegment,
    merge_equal_chords,
    write_chords_file,
)
from zapada.chords.harmonic_mix import HarmonicSource, build_harmonic_mix, select_harmonic_sources
from zapada.chords.nnls_chroma import NnlsChroma, compute_nnls_chroma
from zapada.errors import CodedError, run_cli
from zapada.progress import CPU_DEVICE, PlannedStep, ProgressReporter
from zapada.score.harmony import Key, estimate_key, read_chord
from zapada.works.stages import CHORDS_STAGE
from zapada.works.work import WorkPaths

GROUP = CHORDS_STAGE
# Octaves of the reading: root and chord notes above middle C, bass one octave lower.
READ_ROOT_MIDI = 48
READ_BASS_MIDI = 36
PLAN = (PlannedStep("read-audio", 1, GROUP), PlannedStep("chroma", 8, GROUP), PlannedStep("chords", 1, GROUP))


def estimate_chroma_key(chroma: NnlsChroma) -> Key | None:
    """The key of the whole chromagram (bass and treble of the 12 classes, A = 0 in the chromagram)."""
    weights = np.roll(chroma.treble.sum(axis=0) + chroma.bass.sum(axis=0), A_PITCH_CLASS)
    if not np.any(weights > 0):
        return None
    estimate = estimate_key(range(12), weights.tolist())
    return None if estimate is None else estimate.key


def read_raw_chord(raw: RawChord, key: Key | None) -> ChordSegment | None:
    """Reads a Chordino span with the app's harmony. None if it gives no symbol."""
    state = raw.state
    pitches = [READ_ROOT_MIDI + state.root + (tone - state.root) % 12 for tone in state.tones]
    if state.bass is not None:
        pitches.append(READ_BASS_MIDI + state.bass)
    reading = read_chord(pitches, key)
    if reading is None or not reading.symbol:
        return None
    return ChordSegment(raw.start, raw.end, reading.symbol, state.root, state.bass, state.suffix)


def build_chords_document(chords: Sequence[RawChord], chroma: NnlsChroma, audio: str = AUDIO_MIX) -> ChordsDocument:
    key = estimate_chroma_key(chroma)
    segments = [segment for raw in chords if (segment := read_raw_chord(raw, key)) is not None]
    return ChordsDocument(None if key is None else key.label(), chroma.tuning_hz, merge_equal_chords(segments), audio)


def analyze_chords(audio_file: Path, reporter: ProgressReporter,
                   sources: Sequence[HarmonicSource] = ()) -> ChordsDocument:
    """The chords of an audio file: reading, NNLS chromagram and Chordino's Viterbi. With `sources` (the separated
    tracks that carry the chords, from the curation) the chords are read from their sum, the harmonic mix, which has
    no drums, percussion or vocals; if none of them can be read the whole mix is used."""
    reporter.plan(PLAN)
    with reporter.step("read-audio"):
        try:
            samples, sample_rate = soundfile.read(str(audio_file), dtype="float32", always_2d=True)
        except (OSError, soundfile.LibsndfileError) as error:
            raise CodedError("chords-failed", f"could not read {audio_file.name}: {error}") from error
        audio = AUDIO_MIX
        harmonic = build_harmonic_mix(sources, sample_rate, len(samples)) if sources else None
        if harmonic is not None:
            samples, audio = harmonic[:, np.newaxis], AUDIO_HARMONIC
    duration = len(samples) / sample_rate
    reporter.device("chroma", CPU_DEVICE)
    with reporter.step("chroma"):
        chroma = compute_nnls_chroma(samples, sample_rate)
    with reporter.step("chords"):
        return build_chords_document(estimate_chords(chroma, duration), chroma, audio)


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="chords", description="Chords of a work from its audio")
    parser.add_argument("work_dir", type=Path, help="work folder")
    options = parser.parse_args(arguments)
    paths = WorkPaths(options.work_dir.expanduser().resolve())
    started = time.perf_counter()
    document = analyze_chords(paths.audio_file, ProgressReporter(), select_harmonic_sources(paths))
    write_chords_file(paths.chords_file, document)
    print(f"Chords: {len(document.chords)} segments, key {document.key}, tuning {document.tuning_hz:.1f} Hz, "
          f"audio {document.audio}, "
          f"{time.perf_counter() - started:.1f} s", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(run_cli(main))
