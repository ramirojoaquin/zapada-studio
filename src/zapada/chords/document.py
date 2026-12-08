"""Acordes leídos del audio: el documento analysis/chords.json (contrato en docs/formats.md) y su paso a los tramos
de la fila de acordes de la app.

Chordino da los tramos con sus propios cambios; la app los lee con su armonía (`zapada.score.harmony`) para que el
símbolo, la ortografía y los grados salgan igual que con los acordes de las notas.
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
from zapada.score.harmony import Key, chord_label, estimate_key, find_key, read_chord
from zapada.transcription.notes_io import write_text_atomically
from zapada.works.multitrack import ChordSpan

CHORDS_VERSION = 1
ENGINE_NAME = "chordino"
# Un tramo de la grilla de la app toma el acorde que cubre al menos esta parte de su largo.
MIN_MOMENT_COVERAGE = 0.4
# Octavas de la lectura: raíz y notas del acorde sobre el do central, bajo una octava más abajo.
READ_ROOT_MIDI = 48
READ_BASS_MIDI = 36


@dataclass(frozen=True)
class ChordSegment:
    """Un tramo del documento: raíz y bajo como clases de altura (C = 0), y el sufijo del tipo (`m7`, `dim`...)."""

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
    """La tonalidad de todo el cromagrama (graves y agudos de las 12 clases, A = 0 en el cromagrama)."""
    weights = np.roll(chroma.treble.sum(axis=0) + chroma.bass.sum(axis=0), A_PITCH_CLASS)
    if not np.any(weights > 0):
        return None
    estimate = estimate_key(range(12), weights.tolist())
    return None if estimate is None else estimate.key


def read_raw_chord(raw: RawChord, key: Key | None) -> ChordSegment | None:
    """Lee un tramo de Chordino con la armonía de la app. None si no da un símbolo."""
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
            raise CodedError("chords-unreadable", f"versión {payload.get('version')}", path=str(path))
        segments = [ChordSegment(float(entry["start"]), float(entry["end"]), str(entry["symbol"]), int(entry["root"]),
                                 None if entry["bass"] is None else int(entry["bass"]), str(entry["suffix"]))
                    for entry in payload["chords"]]
        return ChordsDocument(payload.get("key"), float(payload.get("tuning_hz", 440.0)), segments)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        raise CodedError("chords-unreadable", str(error), path=str(path)) from error


def document_key(document: ChordsDocument) -> Key | None:
    return None if document.key is None else find_key(document.key)


def find_chord_at(segments: Sequence[ChordSegment], seconds: float) -> ChordSegment | None:
    """El tramo que suena en `seconds` (los tramos están ordenados y no se solapan); None en un hueco."""
    index = bisect.bisect_right([segment.start for segment in segments], seconds) - 1
    if index < 0 or seconds >= segments[index].end:
        return None
    return segments[index]


def chord_symbols_by_duration(document: ChordsDocument | None) -> list[str]:
    """Los símbolos de la canción, cada uno repetido tantas veces como segundos suena (al menos 1): lo que más suena
    pesa más al sugerir la cejilla."""
    if document is None:
        return []
    return [segment.symbol for segment in document.chords
            for _ in range(max(1, round(segment.end - segment.start)))]


def restyle_chords(spans: Sequence[ChordSpan], key: Key | None, style: str, is_simplified: bool) -> list[ChordSpan]:
    """Los mismos tramos con el texto de `chord_label` (nombres, grados o ambos; simplificado a la tríada)."""
    if style == "names" and not is_simplified:
        return list(spans)
    return [replace(span, symbol=chord_label(span.symbol, key, style, is_simplified)) for span in spans]


def chord_spans_on_moments(segments: Sequence[ChordSegment], moments: Sequence[float]) -> list[ChordSpan]:
    """La fila de acordes de la app (`ChordSpan`) sobre la grilla de la obra: en cada tramo entre 2 momentos gana el
    acorde que más lo cubre (con al menos MIN_MOMENT_COVERAGE de su largo); los repetidos se unen."""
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
