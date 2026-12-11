"""Chords read from the audio: the analysis/chords.json document (contract in docs/formats.md) and its conversion to
the spans of the app's chord row.

Chordino gives the spans with its own changes; the app reads them with its harmony (`zapada.score.harmony`) so the
symbol, the spelling and the degrees come out the same as with the chords of the notes.
"""
from __future__ import annotations

import bisect
import itertools
import json
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path

import numpy as np

from zapada.chords.chordino import A_PITCH_CLASS, RawChord
from zapada.chords.nnls_chroma import NnlsChroma
from zapada.errors import CodedError
from zapada.files import write_text_atomically
from zapada.score.harmony import Key, chord_label, estimate_key, find_key, read_chord
from zapada.works.multitrack import ChordSpan

CHORDS_VERSION = 1
ENGINE_NAME = "chordino"
# A span of the app's grid takes the chord that covers at least this fraction of its length.
MIN_MOMENT_COVERAGE = 0.4
# Octaves of the reading: root and chord notes above middle C, bass one octave lower.
READ_ROOT_MIDI = 48
READ_BASS_MIDI = 36


@dataclass(frozen=True)
class ChordSegment:
    """A span of the document: root and bass as pitch classes (C = 0), and the type suffix (`m7`, `dim`...)."""

    start: float
    end: float
    symbol: str
    root: int
    bass: int | None
    suffix: str


@dataclass
class ChordsDocument:
    key: str | None
    tuning_hz: float
    chords: list[ChordSegment] = field(default_factory=list)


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


def build_chords_document(chords: Sequence[RawChord], chroma: NnlsChroma) -> ChordsDocument:
    key = estimate_chroma_key(chroma)
    segments = [segment for raw in chords if (segment := read_raw_chord(raw, key)) is not None]
    return ChordsDocument(None if key is None else key.label(), chroma.tuning_hz, merge_equal_chords(segments))


def merge_equal_chords(segments: Sequence[ChordSegment]) -> list[ChordSegment]:
    merged: list[ChordSegment] = []
    for segment in segments:
        previous = merged[-1] if merged else None
        if previous is not None and previous.symbol == segment.symbol and abs(previous.end - segment.start) < 1e-6:
            merged[-1] = ChordSegment(previous.start, segment.end, previous.symbol, previous.root, previous.bass,
                                      previous.suffix)
        else:
            merged.append(segment)
    return merged


def write_chords_file(path: Path, document: ChordsDocument) -> None:
    payload = {
        "version": CHORDS_VERSION,
        "engine": ENGINE_NAME,
        "key": document.key,
        "tuning_hz": round(document.tuning_hz, 2),
        "chords": [{"start": round(segment.start, 3), "end": round(segment.end, 3), "symbol": segment.symbol,
                    "root": segment.root, "bass": segment.bass, "suffix": segment.suffix}
                   for segment in document.chords],
    }
    write_text_atomically(path, json.dumps(payload, ensure_ascii=False, indent=1))


def read_chords_file(path: Path) -> ChordsDocument:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload.get("version") != CHORDS_VERSION:
            raise CodedError("chords-unreadable", f"version {payload.get('version')}", path=str(path))
        segments = [ChordSegment(float(entry["start"]), float(entry["end"]), str(entry["symbol"]), int(entry["root"]),
                                 None if entry["bass"] is None else int(entry["bass"]), str(entry["suffix"]))
                    for entry in payload["chords"]]
        return ChordsDocument(payload.get("key"), float(payload.get("tuning_hz", 440.0)), segments)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        raise CodedError("chords-unreadable", str(error), path=str(path)) from error


def document_key(document: ChordsDocument) -> Key | None:
    return None if document.key is None else find_key(document.key)


def find_chord_at(segments: Sequence[ChordSegment], seconds: float) -> ChordSegment | None:
    """The span sounding at `seconds` (spans are sorted and do not overlap); None in a gap."""
    index = bisect.bisect_right([segment.start for segment in segments], seconds) - 1
    if index < 0 or seconds >= segments[index].end:
        return None
    return segments[index]


def chord_symbols_by_duration(document: ChordsDocument | None) -> list[str]:
    """The symbols of the song, each repeated as many times as seconds it sounds (at least 1): what sounds most weighs
        more when suggesting the capo."""
    if document is None:
        return []
    return [segment.symbol for segment in document.chords
            for _ in range(max(1, round(segment.end - segment.start)))]


def restyle_chords(spans: Sequence[ChordSpan], key: Key | None, style: str, is_simplified: bool) -> list[ChordSpan]:
    """The same spans with the text of `chord_label` (names, degrees or both; simplified to the triad)."""
    if style == "names" and not is_simplified:
        return list(spans)
    return [replace(span, symbol=chord_label(span.symbol, key, style, is_simplified)) for span in spans]


def chord_spans_on_moments(segments: Sequence[ChordSegment], moments: Sequence[float]) -> list[ChordSpan]:
    """The app's chord row (`ChordSpan`) over the work's grid: in each span between 2 moments the chord that covers it
        most wins (with at least MIN_MOMENT_COVERAGE of its length); repeated ones are merged."""
    starts = np.array([segment.start for segment in segments])
    ends = np.array([segment.end for segment in segments])
    spans: list[ChordSpan] = []
    for left, right in itertools.pairwise(moments):
        if right <= left or len(segments) == 0:
            continue
        overlaps = np.minimum(ends, right) - np.maximum(starts, left)
        best = int(np.argmax(overlaps))
        if overlaps[best] < MIN_MOMENT_COVERAGE * (right - left):
            continue
        symbol = segments[best].symbol
        if spans and spans[-1].symbol == symbol and abs(spans[-1].end - left) < 1e-6:
            spans[-1] = ChordSpan(spans[-1].start, right, symbol)
        else:
            spans.append(ChordSpan(left, right, symbol))
    return spans
