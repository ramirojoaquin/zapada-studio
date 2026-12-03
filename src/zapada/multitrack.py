"""Vista multipista sin interfaz: qué carriles tiene una obra, con qué dibujo y qué acordes suenan en cada tramo.

Reglas de los carriles (docs/app.md, "Vista multipista"):

- Un carril por instrumento con sonido, en el orden del menú Parte (parts.available_parts).
- No son carriles la mezcla de una obra sin separar ni las pistas silenciosas.
- Con curación de Otros, Otros no es carril (su sonido está en sus unidades) y una familia con unidades hijas
  (Vientos con Trompeta y Saxo) tampoco: los carriles son las hojas.
- Una obra con más de 1 carril abre en multipista; con 1 (o ninguno) abre directo en el visor de su instrumento.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import numpy as np

from zapada import stems
from zapada.curated_tracks import CuratedTracks, read_curated_tracks
from zapada.harmony import Key, read_chord
from zapada.instruments.catalog import InstrumentNotFoundError, load_catalog
from zapada.parts import MIX_PART, REASON_SILENT, Part, available_parts
from zapada.track_notes import DRUM_TRACK
from zapada.work import WorkPaths

# Cómo se dibuja cada carril (docs/app.md): la voz con su curva y la letra, los teclados con las 2 manos, la guitarra
# con sus acordes y rasgueos, la batería con una fila por pieza y el resto con un rollo chico en su rango.
DRAWING_VOICE = "voice"
DRAWING_KEYS = "keys"
DRAWING_GUITAR = "guitar"
DRAWING_DRUMS = "drums"
DRAWING_MELODIC = "melodic"
DRAWING_BY_CATALOG_FAMILY = {"voice": DRAWING_VOICE, "keyboard": DRAWING_KEYS, "percussion": DRAWING_DRUMS}
# Una cuerda pulsada que baja de Mi2 es un bajo: se dibuja como rollo, sin acordes.
GUITAR_LOWEST_PITCH = 40
# Rango por omisión de un instrumento sin rango en su ficha (la voz del coro, el rollo genérico): Do2 a Do6.
DEFAULT_RANGE = (36, 84)
# Un acorde de la fila de acordes necesita al menos 3 clases de altura sonando a la vez.
MIN_CHORD_PITCH_CLASSES = 3
# Sin compases, la fila de acordes lee cada este tramo (segundos).
CHORD_FALLBACK_STEP = 0.5


@dataclass(frozen=True)
class Lane:
    """Un carril: la pista (la misma clave que el mezclador y el menú Parte), su nombre de unidad curada (vacío en
    las pistas de stems.json), la ficha con que se transcribe, el dibujo, el rango de alturas, el audio de su onda y
    el estado de sus notas."""

    track: str
    name: str
    instrument: str
    drawing: str
    range_low: int
    range_high: int
    audio_file: Path | None
    notes_source: str
    has_notes: bool
    can_transcribe: bool
    is_unit: bool


@dataclass(frozen=True)
class ChordSpan:
    """Un acorde de la fila global: desde, hasta y su símbolo (`Am7`, `C/G`)."""

    start: float
    end: float
    symbol: str


@cache
def _catalog():
    return load_catalog()


def instrument_drawing(instrument_id: str) -> str:
    """El dibujo del carril según la familia de la ficha; una ficha desconocida es un rollo."""
    try:
        instrument = _catalog().get(instrument_id)
    except InstrumentNotFoundError:
        return DRAWING_MELODIC
    if instrument.family == "fretted":
        is_guitar = instrument.range_low is not None and instrument.range_low >= GUITAR_LOWEST_PITCH
        return DRAWING_GUITAR if is_guitar else DRAWING_MELODIC
    return DRAWING_BY_CATALOG_FAMILY.get(instrument.family, DRAWING_MELODIC)


def instrument_range(instrument_id: str) -> tuple[int, int]:
    """Rango de alturas de la ficha; sin ficha o sin rango (coro, rollo, batería), DEFAULT_RANGE."""
    try:
        instrument = _catalog().get(instrument_id)
    except InstrumentNotFoundError:
        return DEFAULT_RANGE
    if instrument.range_low is None or instrument.range_high is None:
        return DEFAULT_RANGE
    return instrument.range_low, instrument.range_high


def lane_audio_file(paths: WorkPaths, manifest: stems.StemsManifest, curated: CuratedTracks | None,
                    track: str) -> Path | None:
    """El audio del que sale la onda del carril: la pista de stems.json o el archivo de la unidad curada; None si no
    está en disco (la batería separada en piezas sin su pista entera, por ejemplo)."""
    entry = manifest.entry(track)
    unit = curated.unit(track) if curated is not None else None
    if entry is not None:
        path = paths.stems_dir / entry.file
    elif unit is not None:
        path = paths.stems_dir / unit.file
    else:
        return None
    return path if path.is_file() else None


def _is_lane(part: Part, curated: CuratedTracks | None) -> bool:
    if part.track == MIX_PART or part.reason == REASON_SILENT:
        return False
    if curated is None or not curated.units:
        return True
    if part.track == stems.OTHERS_STEM:
        return False
    unit = curated.unit(part.track)
    return unit is None or not unit.children


def build_lanes(work_root: Path, parts: Sequence[Part] | None = None) -> list[Lane]:
    """Los carriles de la obra. `parts` evita releer el menú Parte si ya se leyó; lanza CodedError si stems.json,
    tracks.json o curation.json están rotos."""
    paths = WorkPaths(Path(work_root))
    manifest = stems.read_manifest_or_none(paths.stems_manifest_file)
    if manifest is None:
        return []
    parts = available_parts(paths.root) if parts is None else parts
    curated = read_curated_tracks(paths.curation_file)
    lanes = []
    for part in parts:
        if not _is_lane(part, curated):
            continue
        low, high = instrument_range(part.instrument)
        drawing = DRAWING_DRUMS if part.track == DRUM_TRACK else instrument_drawing(part.instrument)
        lanes.append(Lane(part.track, part.name, part.instrument, drawing, low, high,
                          lane_audio_file(paths, manifest, curated, part.track), part.notes_source, part.has_notes,
                          part.can_transcribe, bool(part.name)))
    return lanes


def is_multitrack(lanes: Sequence[Lane]) -> bool:
    """La obra abre en multipista si tiene más de 1 instrumento."""
    return len(lanes) > 1


def chord_moments(measure_times: Sequence[float], duration: float) -> list[float]:
    """Dónde cambia de tramo la fila de acordes: en cada tiempo fuerte y en la mitad de cada compás (2 tiempos en 4/4),
    o cada CHORD_FALLBACK_STEP segundos sin compases. Incluye el final."""
    if len(measure_times) >= 2:
        downbeats = np.asarray(measure_times, dtype=float)
        halves = (downbeats[:-1] + downbeats[1:]) / 2
        moments = np.sort(np.concatenate([downbeats, halves]))
        return [float(moment) for moment in moments if moment < duration] + [duration]
    count = int(np.ceil(duration / CHORD_FALLBACK_STEP))
    return [index * CHORD_FALLBACK_STEP for index in range(count)] + [duration]


def read_chord_spans(starts: np.ndarray, ends: np.ndarray, pitches: np.ndarray, moments: Sequence[float],
                     key: Key | None) -> list[ChordSpan]:
    """La fila de acordes de las notas con altura de la obra: en cada tramo entre 2 momentos, el acorde de las notas
    que suenan en su centro, leído como lo lee el panel del acorde (harmony.read_chord con la tonalidad). Los tramos
    sin acorde (menos de 3 clases de altura) quedan vacíos y los repetidos se unen."""
    spans: list[ChordSpan] = []
    for left, right in zip(moments[:-1], moments[1:]):
        center = (left + right) / 2
        sounding = pitches[(starts <= center) & (ends > center)]
        if len(set(int(pitch) % 12 for pitch in sounding)) < MIN_CHORD_PITCH_CLASSES:
            continue
        reading = read_chord(sorted(int(pitch) for pitch in set(sounding.tolist())), key)
        if reading is None or not reading.symbol:
            continue
        if spans and spans[-1].symbol == reading.symbol and abs(spans[-1].end - left) < 1e-6:
            spans[-1] = ChordSpan(spans[-1].start, right, reading.symbol)
        else:
            spans.append(ChordSpan(left, right, reading.symbol))
    return spans
