"""Chords of the work: the analysis/chords.json document (contract in docs/formats.md), with its 2 levels, and its
conversion to the spans of the app's chord row.

- General level (`general`): one chord per harmonic region (`Am7`, `C/E`), what the app shows by default.
- Expanded level (`expanded`): inside each general chord, the extensions and alterations as they sound (`Am9`,
  `Csus4`) and the passing chords; each stretch says which general chord it belongs to.

The analysis that writes it runs in its own process (`zapada.chords.analyze`); this module only reads and writes the
document and turns it into the spans of the app.
"""
from __future__ import annotations

import bisect
import itertools
import json
import logging
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path

import numpy as np

from zapada.errors import CodedError
from zapada.files import write_text_atomically
from zapada.formats import CHORDS_VERSION, check_format
from zapada.score.harmony import Key, chord_label, find_key
from zapada.works.multitrack import ChordSpan

LOGGER = logging.getLogger(__name__)

ENGINE_NAME = "zapada-hybrid"
# Which audio the chords were read from: the whole mix, or the harmonic mix (separated tracks without drums and vocals).
AUDIO_MIX = "mix"
AUDIO_HARMONIC = "harmonic"
# The 2 levels of the chords and the one shown by default.
LEVEL_GENERAL = "general"
LEVEL_EXPANDED = "expanded"
CHORD_LEVELS = (LEVEL_GENERAL, LEVEL_EXPANDED)
# A span of the app's grid takes the chord that covers at least this fraction of its length.
MIN_MOMENT_COVERAGE = 0.4


@dataclass(frozen=True)
class ChordSegment:
    """A span of the document: root and bass as pitch classes (C = 0), and the type suffix (`m7`, `dim`...)."""

    start: float
    end: float
    symbol: str
    root: int
    bass: int | None
    suffix: str


@dataclass(frozen=True)
class ExpandedSegment(ChordSegment):
    """A span of the expanded level: `general` is the index of the general chord it lies in and `is_passing` says it
    is a passing chord (another root or quality, for a moment) instead of a color of that chord."""

    general: int = 0
    is_passing: bool = False


@dataclass
class ChordsDocument:
    """The chords of a work: key, tuning, both levels, the audio they were read from, the role of each part whose
    notes were part of the evidence (track to `accompaniment`, `bass` or `melody`) and whether they come from the
    audio alone (no part's notes could be read: the step is redone once they exist)."""

    key: str | None
    tuning_hz: float
    general: list[ChordSegment] = field(default_factory=list)
    expanded: list[ExpandedSegment] = field(default_factory=list)
    audio: str = AUDIO_MIX
    parts: dict[str, str] = field(default_factory=dict)
    is_audio_only: bool = False

    def segments(self, level: str = LEVEL_GENERAL) -> list[ChordSegment]:
        """The chords of a level (`general` or `expanded`)."""
        return list(self.expanded) if level == LEVEL_EXPANDED else list(self.general)


def merge_identity(segment: ChordSegment) -> tuple:
    if isinstance(segment, ExpandedSegment):
        return segment.symbol, segment.general, segment.is_passing
    return (segment.symbol,)


def merge_equal_chords(segments: Sequence[ChordSegment]) -> list[ChordSegment]:
    """Neighbours with the same symbol (and, in the expanded level, the same general chord and passing mark) become
    one span."""
    merged: list[ChordSegment] = []
    for segment in segments:
        previous = merged[-1] if merged else None
        if previous is not None and merge_identity(previous) == merge_identity(segment) \
                and abs(previous.end - segment.start) < 1e-6:
            merged[-1] = replace(previous, end=segment.end)
        else:
            merged.append(segment)
    return merged


def segment_payload(segment: ChordSegment) -> dict:
    payload = {"start": round(segment.start, 3), "end": round(segment.end, 3), "symbol": segment.symbol,
               "root": segment.root, "bass": segment.bass, "suffix": segment.suffix}
    if isinstance(segment, ExpandedSegment):
        payload |= {"general": segment.general, "passing": segment.is_passing}
    return payload


def write_chords_file(path: Path, document: ChordsDocument) -> None:
    payload = {
        "version": CHORDS_VERSION,
        "engine": ENGINE_NAME,
        "audio": document.audio,
        "parts": document.parts,
        "audio_only": document.is_audio_only,
        "key": document.key,
        "tuning_hz": round(document.tuning_hz, 2),
        "general": [segment_payload(segment) for segment in document.general],
        "expanded": [segment_payload(segment) for segment in document.expanded],
    }
    write_text_atomically(path, json.dumps(payload, ensure_ascii=False, indent=1))


def read_segment(entry: dict) -> ChordSegment:
    return ChordSegment(float(entry["start"]), float(entry["end"]), str(entry["symbol"]), int(entry["root"]),
                        None if entry["bass"] is None else int(entry["bass"]), str(entry["suffix"]))


def read_chords_file(path: Path) -> ChordsDocument:
    """The document; `outdated-format` for another version and `chords-unreadable` if it is damaged (an expanded
    span that points to no general chord included)."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        check_format(payload, CHORDS_VERSION, path)
        general = [read_segment(entry) for entry in payload["general"]]
        expanded = [ExpandedSegment(**vars(read_segment(entry)), general=int(entry["general"]),
                                    is_passing=bool(entry["passing"])) for entry in payload["expanded"]]
        if any(not 0 <= segment.general < len(general) for segment in expanded):
            raise ValueError("an expanded chord points to no general chord")
        parts = {str(track): str(role) for track, role in dict(payload.get("parts", {})).items()}
        return ChordsDocument(payload.get("key"), float(payload.get("tuning_hz", 440.0)), general, expanded,
                              str(payload.get("audio", AUDIO_MIX)), parts, bool(payload["audio_only"]))
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        raise CodedError("chords-unreadable", str(error), path=str(path)) from error


def is_read_from_audio_only(path: Path) -> bool:
    """Whether the chords file says it was read from the audio alone, without reading its chords (the pipeline asks
    this for every work it lists); False if there is no readable file, which the chords step reports when it runs."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return False
    except (OSError, ValueError) as error:
        LOGGER.warning("Could not read %s: %s", path, error)
        return False
    return isinstance(payload, dict) and payload.get("audio_only") is True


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
    return [segment.symbol for segment in document.general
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
