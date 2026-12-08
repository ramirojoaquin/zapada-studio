"""Arma la partitura (music21) desde notas cuantizadas: dos manos, compases, tonalidad y tempo."""
from __future__ import annotations

import itertools
from collections.abc import Callable
from fractions import Fraction
from statistics import median

from music21 import chord, clef, duration, instrument, key, layout, metadata, meter, note, pitch, stream, tempo, tie

from omr_tools.grid import QuantizedNote, notatable_length

TEMPO_CHANGE_RATIO = 0.15
MAX_FLAT_KEY_SHARPS = 0


def detect_key(notes: list[QuantizedNote]) -> key.Key:
    """Tonalidad por el análisis de Krumhansl de music21, con cada nota pesada por su duración."""
    profile = stream.Stream()
    for quantized in notes:
        profile.insert(0, note.Note(quantized.pitch, quarterLength=float(quantized.end - quantized.start)))
    return profile.analyze("key")


def spell_pitch(midi_number: int, tonality: key.Key) -> pitch.Pitch:
    """Ortografía según la tonalidad: notas de la escala con su nombre y las cromáticas con bemoles o sostenidos según la armadura."""
    scale_names = {degree.pitchClass: degree.name for degree in (tonality.pitchFromDegree(d) for d in range(1, 8))}
    if tonality.mode == "minor":
        scale_names[tonality.pitchFromDegree(7).transpose(1).pitchClass] = tonality.pitchFromDegree(7).transpose(1).name
    candidate = pitch.Pitch(midi=midi_number)
    wanted = scale_names.get(candidate.pitchClass)
    options = [candidate, candidate.getEnharmonic()]
    if wanted is not None:
        for option in options:
            if option.name == wanted:
                return option
    prefers_flats = tonality.sharps <= MAX_FLAT_KEY_SHARPS
    has_sharp = "#" in candidate.name
    return candidate.getEnharmonic() if (prefers_flats and has_sharp) else candidate


def decompose(length: Fraction) -> list[duration.Duration]:
    """Parte una duración en figuras escribibles (se atan entre sí)."""
    full = duration.Duration(quarterLength=length)
    if full.type != "complex":
        return [full]
    return [duration.Duration(quarterLength=component.quarterLength) for component in full.components]


def _tied(elements: list, tie_in: bool, tie_out: bool) -> None:
    """Liga las figuras de una nota partida; `tie_in`/`tie_out` la unen con el compás anterior/siguiente."""
    last = len(elements) - 1
    for index, element in enumerate(elements):
        continues_before = index > 0 or tie_in
        continues_after = index < last or tie_out
        if continues_before and continues_after:
            element.tie = tie.Tie("continue")
        elif continues_after:
            element.tie = tie.Tie("start")
        elif continues_before:
            element.tie = tie.Tie("stop")


def _is_triplet_position(value: Fraction) -> bool:
    return value.denominator % 3 == 0


def _writable_segments(start: Fraction, end: Fraction) -> list[tuple[Fraction, Fraction]]:
    """Parte un tramo que mezcla cuadrícula binaria y de tresillos para que cada trozo se pueda escribir;
    un trozo de tresillo que cruza un pulso se corta en el pulso, así cada grupo de tresillo queda completo."""
    return [piece for segment_start, segment_end in _grid_segments(start, end)
            for piece in _split_triplets_at_beats(segment_start, segment_end)]


def _split_triplets_at_beats(start: Fraction, end: Fraction) -> list[tuple[Fraction, Fraction]]:
    if not (_is_triplet_position(start) or _is_triplet_position(end)):
        return [(start, end)]
    inner_beats = [Fraction(beat) for beat in range(int(start) + 1, -(-end.numerator // end.denominator))]
    cuts = [start, *inner_beats, end]
    return [(a, b) for a, b in itertools.pairwise(cuts) if b > a]


def _grid_segments(start: Fraction, end: Fraction) -> list[tuple[Fraction, Fraction]]:
    if _is_triplet_position(start) == _is_triplet_position(end):
        return [(start, end)]
    first_beat = Fraction(-(-start.numerator // start.denominator))
    last_beat = Fraction(end.numerator // end.denominator)
    if first_beat <= last_beat:
        cuts = [start, first_beat, last_beat, end]
        return [(a, b) for a, b in itertools.pairwise(cuts) if b > a]
    divisions = 3 if _is_triplet_position(start) else 4
    snapped = Fraction(round(end * divisions), divisions)
    return [(start, snapped)] if snapped > start else [(start, end)]


def _emit(measure: stream.Measure, offset: Fraction, length: Fraction, factory, tie_in: bool = False,
          tie_out: bool = False) -> None:
    segments = _writable_segments(offset, offset + length)
    if len(segments) > 1:
        for index, (start, end) in enumerate(segments):
            _emit_segment(measure, start, end - start, factory, tie_in or index > 0,
                          tie_out or index < len(segments) - 1)
        return
    _emit_segment(measure, offset, length, factory, tie_in, tie_out)


def _emit_segment(measure: stream.Measure, offset: Fraction, length: Fraction, factory, tie_in: bool = False,
                  tie_out: bool = False) -> None:
    pieces = decompose(length)
    created = []
    position = offset
    for piece in pieces:
        element = factory()
        element.duration = piece
        measure.insert(position, element)
        created.append(element)
        position += Fraction(piece.quarterLength).limit_denominator(48)
    if not isinstance(created[0], note.Rest):
        _tied(created, tie_in, tie_out)


def chords_for_hand(hand_notes: list[QuantizedNote]) -> list[tuple[Fraction, Fraction, list[int]]]:
    """Ataques simultáneos como acordes; cada uno dura hasta su fin o hasta el siguiente ataque de esa mano."""
    by_start: dict[Fraction, list[QuantizedNote]] = {}
    for quantized in hand_notes:
        by_start.setdefault(quantized.start, []).append(quantized)
    starts = sorted(by_start)
    result = []
    for index, start in enumerate(starts):
        longest_end = max(quantized.end for quantized in by_start[start])
        limit = starts[index + 1] if index + 1 < len(starts) else longest_end
        end = longest_end if index + 1 == len(starts) else min(longest_end, limit)
        pitches = sorted({quantized.pitch for quantized in by_start[start]})
        result.append((start, notatable_length(start, end, limit if index + 1 < len(starts) else None), pitches))
    return result


def build_part(hand_notes: list[QuantizedNote], measures: list[tuple[int, int]], tonality: key.Key,
               clef_object: clef.Clef, part_name: str, *, events: list[tuple[Fraction, Fraction, list[int]]] | None = None,
               make_factory: Callable[[list[int]], Callable] | None = None, lyrics: dict[Fraction, str] | None = None,
               with_key: bool = True, instruments: list[instrument.Instrument] | None = None) -> stream.Part:
    """Una voz de la partitura. `events` (inicio, largo, alturas) y `make_factory` (qué se escribe por evento) los
    cambia la batería; `lyrics` pone una sílaba en el inicio de cada evento que la tenga."""
    part = stream.Part()
    part.partName = part_name
    for each in instruments or []:
        part.insert(0, each)
    if make_factory is None:
        def make_factory(pitches: list[int]) -> Callable:
            return _chord_factory(pitches, tonality)
    chords_by_measure: dict[int, list[tuple[Fraction, Fraction, list[int], bool, bool]]] = {}
    boundaries = [(start, start + length) for start, length in measures]
    for start, length, pitches in events if events is not None else chords_for_hand(hand_notes):
        for number, (measure_start, measure_end) in enumerate(boundaries):
            piece_start = max(start, Fraction(measure_start))
            piece_end = min(start + length, Fraction(measure_end))
            if piece_end > piece_start:
                chords_by_measure.setdefault(number, []).append(
                    (piece_start, piece_end - piece_start, pitches, piece_start > start, piece_end < start + length)
                )

    previous_numerator = None
    typical = int(median(length for _, length in measures))
    for number, (measure_start, measure_length) in enumerate(measures):
        measure = stream.Measure(number=number + 1)
        is_pickup = number == 0 and measure_start > 0 and measure_length < typical
        numerator = typical if is_pickup else measure_length
        if number == 0:
            measure.insert(0, clef_object)
            if with_key:
                measure.insert(0, key.KeySignature(tonality.sharps))
        if numerator != previous_numerator:
            measure.insert(0, meter.TimeSignature(f"{numerator}/4"))
            previous_numerator = numerator
        if is_pickup:
            measure.paddingLeft = typical - measure_length
        cursor = Fraction(0)
        for piece_start, piece_length, pitches, tie_in, tie_out in sorted(
            chords_by_measure.get(number, []), key=lambda piece: piece[0]
        ):
            offset = piece_start - measure_start
            if offset > cursor:
                _emit(measure, cursor, offset - cursor, note.Rest)
            elif offset < cursor:
                continue
            factory = make_factory(pitches)
            if lyrics and not tie_in and piece_start in lyrics:
                factory = with_lyric(factory, lyrics[piece_start])
            _emit(measure, offset, piece_length, factory, tie_in, tie_out)
            cursor = offset + piece_length
        if cursor < measure_length:
            _emit(measure, cursor, Fraction(measure_length) - cursor, note.Rest)
        part.append(measure)
    part.makeBeams(inPlace=True)
    part.makeAccidentals(inPlace=True)
    return part


def with_lyric(factory: Callable, text: str) -> Callable:
    """La sílaba va solo en la primera figura del evento (las ligaduras de una nota partida no la repiten)."""
    pending = [text]
    continues_before, continues_after = text.startswith("-") and len(text) > 1, text.endswith("-") and len(text) > 1
    syllabic = {(False, False): "single", (False, True): "begin", (True, True): "middle", (True, False): "end"}[
        (continues_before, continues_after)]
    plain = text[1:] if continues_before else text
    plain = plain[:-1] if continues_after else plain

    def make():
        element = factory()
        if pending:
            pending.pop()
            element.lyrics = [note.Lyric(text=plain, syllabic=syllabic)]
        return element

    return make


def _chord_factory(pitches: list[int], tonality: key.Key):
    spelled = [spell_pitch(midi_number, tonality) for midi_number in pitches]
    if len(spelled) == 1:
        return lambda: note.Note(spelled[0])
    return lambda: chord.Chord([pitch.Pitch(p.nameWithOctave) for p in spelled])


def tempo_marks(beats: list[float], measures: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Marcas de metrónomo (compás, ppm): una al inicio y otra cada vez que el tempo suavizado cambia un 15 %."""
    marks: list[tuple[int, int]] = []
    last = None
    for number, (start, length) in enumerate(measures):
        end = min(start + length, len(beats) - 1)
        if end <= start:
            continue
        bpm = 60.0 * (end - start) / (beats[end] - beats[start])
        if last is None or abs(bpm - last) / last >= TEMPO_CHANGE_RATIO:
            rounded = int(round(bpm / 5.0) * 5) or 5
            marks.append((number, rounded))
            last = bpm
    return marks


def build_score(notes: list[QuantizedNote], measures: list[tuple[int, int]], beats: list[float], title: str) -> stream.Score:
    tonality = detect_key(notes)
    right = [quantized for quantized in notes if quantized.hand == "R"]
    left = [quantized for quantized in notes if quantized.hand == "L"]
    right_part = build_part(right, measures, tonality, clef.TrebleClef(), "Mano derecha")
    left_part = build_part(left, measures, tonality, clef.BassClef(), "Mano izquierda")
    for number, bpm in tempo_marks(beats, measures):
        right_part.getElementsByClass(stream.Measure)[number].insert(0, tempo.MetronomeMark(number=bpm))
    score = stream.Score()
    score.metadata = metadata.Metadata(title=title, composer="Borrador automático")
    score.insert(0, right_part)
    score.insert(0, left_part)
    score.insert(0, layout.StaffGroup([right_part, left_part], name="Piano", abbreviation="Pno.", symbol="brace"))
    return score
