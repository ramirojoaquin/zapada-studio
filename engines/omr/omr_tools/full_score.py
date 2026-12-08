"""La partitura de todas las instrumentos de una obra: una parte por pista transcrita, con su clave, su tono escrito, su
letra (la voz principal) o su pentagrama de percusión (la batería). Las partes salen de `zapada.score.score_parts`."""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from collections.abc import Callable

from music21 import clef, instrument, interval, key, layout, metadata, note, percussion, stream, tempo

from omr_tools.build_score import build_part, tempo_marks
from omr_tools.grid import QuantizedNote, notatable_length
from zapada.instruments.percussion import piece_for_gm_note
from zapada.score.score_parts import STAFF_GRAND, STAFF_PERCUSSION, ClefSpec, ScorePart

CYMBAL_LANES = frozenset({"crash", "ride", "hihat"})
OPEN_HIHAT_PIECE = "hihat_open"
PERCUSSION_BOTTOM_LINE = 4 * 7 + 2  # mi 4: la línea de abajo del pentagrama de percusión, en pasos diatónicos
STEP_NAMES = "CDEFGAB"
RIGHT_CLEF = ClefSpec("G", 2)
LEFT_CLEF = ClefSpec("F", 4)


@dataclass
class PartInput:
    """Una parte con sus notas ya cuantizadas (con la mano en las de un teclado)."""

    part: ScorePart
    notes: list[QuantizedNote]


def lyric_by_start(notes: list[QuantizedNote]) -> dict[Fraction, str]:
    result: dict[Fraction, str] = {}
    for quantized in notes:
        if quantized.lyric and quantized.start not in result:
            result[quantized.start] = quantized.lyric
    return result


def clef_object(spec: ClefSpec) -> clef.Clef:
    if spec.sign == "percussion":
        return clef.PercussionClef()
    made = clef.clefFromString(f"{spec.sign}{spec.line}")
    made.octaveChange = spec.octave_change
    return made


def drum_events(notes: list[QuantizedNote]) -> list[tuple[Fraction, Fraction, list[int]]]:
    """Golpes de batería por ataque: cada uno dura hasta el siguiente o hasta el fin de su pulso (sin cruzar la barra
    del compás), así no hay ligaduras."""
    by_start: dict[Fraction, set[int]] = {}
    for quantized in notes:
        by_start.setdefault(quantized.start, set()).add(quantized.pitch)
    starts = sorted(by_start)
    events = []
    for index, start in enumerate(starts):
        next_start = starts[index + 1] if index + 1 < len(starts) else None
        beat_end = Fraction(int(start) + 1)
        end = min(beat_end, next_start) if next_start is not None else beat_end
        events.append((start, notatable_length(start, end, next_start), sorted(by_start[start])))
    return events


def piece_instrument(gm_note: int, name: str) -> instrument.UnpitchedPercussion:
    """Un instrumento por pieza del kit: MuseScore dibuja la altura de cada golpe solo si el pentagrama tiene un
    instrumento por pieza, y music21 junta los de la misma clase, por eso cada pieza tiene su subclase."""
    made = type(f"DrumPiece{gm_note}", (instrument.UnpitchedPercussion,), {})()
    made.instrumentName = name
    made.percMapPitch = gm_note
    return made


def drum_pieces(notes: list[QuantizedNote]) -> dict[int, instrument.UnpitchedPercussion]:
    pieces = {}
    for gm_note in sorted({quantized.pitch for quantized in notes}):
        piece = piece_for_gm_note(gm_note)
        if piece is not None:
            pieces[gm_note] = piece_instrument(gm_note, piece.name)
    return pieces


def drum_note(gm_note: int, instruments: dict[int, instrument.UnpitchedPercussion]) -> note.Unpitched:
    """Un golpe en su línea del pentagrama de percusión (la posición de la ficha de la pieza), con cabeza de x en los
    platillos y de x en círculo en el hi-hat abierto."""
    piece = piece_for_gm_note(gm_note)
    diatonic = PERCUSSION_BOTTOM_LINE + piece.staff_position
    element = note.Unpitched()
    element.displayStep = STEP_NAMES[diatonic % 7]
    element.displayOctave = diatonic // 7
    element.storedInstrument = instruments[gm_note]
    if piece.id == OPEN_HIHAT_PIECE:
        element.notehead = "circle-x"
    elif piece.lane in CYMBAL_LANES:
        element.notehead = "x"
    return element


def drum_factory(gm_notes: list[int], instruments: dict[int, instrument.UnpitchedPercussion]) -> Callable:
    def make():
        elements = [drum_note(gm_note, instruments) for gm_note in gm_notes]
        return elements[0] if len(elements) == 1 else percussion.PercussionChord(elements)

    return make


def transposing_instrument(part: ScorePart) -> instrument.Instrument:
    made = instrument.Instrument()
    made.instrumentName = part.name
    made.transposition = interval.Interval(part.transposition)
    return made


def build_pitched_part(part: ScorePart, notes: list[QuantizedNote], measures: list[tuple[int, int]],
                       tonality: key.Key, clef_spec: ClefSpec, name: str) -> stream.Part:
    """Una parte con altura. Si la ficha pide otro tono (clarinete, saxos), las notas y la armadura se escriben
    en ese tono y el MusicXML lleva `<transpose>`; si no, las notas quedan a su altura real."""
    shift = part.transposition
    written_key = tonality.transpose(-shift) if shift else tonality
    written = [QuantizedNote(q.pitch - shift, q.start, q.end, q.velocity, q.hand, q.lyric) for q in notes]
    built = build_part(written, measures, written_key, clef_object(clef_spec), name,
                       lyrics=lyric_by_start(written) if part.has_lyrics else None,
                       instruments=[transposing_instrument(part)] if shift else None)
    if shift:
        built.atSoundingPitch = False
    return built


def build_drum_part(part: ScorePart, notes: list[QuantizedNote], measures: list[tuple[int, int]],
                    tonality: key.Key) -> stream.Part:
    pieces = drum_pieces(notes)
    known = [quantized for quantized in notes if quantized.pitch in pieces]
    return build_part(known, measures, tonality, clef_object(part.clef), part.name, events=drum_events(known),
                      make_factory=lambda gm_notes: drum_factory(gm_notes, pieces), with_key=False,
                      instruments=list(pieces.values()))


def build_part_staves(entry: PartInput, measures: list[tuple[int, int]], tonality: key.Key) -> list[stream.Part]:
    part = entry.part
    if part.staff == STAFF_PERCUSSION:
        return [build_drum_part(part, entry.notes, measures, tonality)]
    if part.staff == STAFF_GRAND:
        right = [quantized for quantized in entry.notes if quantized.hand != "L"]
        left = [quantized for quantized in entry.notes if quantized.hand == "L"]
        return [build_pitched_part(part, right, measures, tonality, RIGHT_CLEF, f"{part.name}, mano derecha"),
                build_pitched_part(part, left, measures, tonality, LEFT_CLEF, f"{part.name}, mano izquierda")]
    return [build_pitched_part(part, entry.notes, measures, tonality, part.clef, part.name)]


def clef_label(spec: ClefSpec) -> str:
    return spec.sign + (f"{spec.octave_change:+d}" if spec.octave_change else "")


def build_full_score(inputs: list[PartInput], measures: list[tuple[int, int]], beats: list[float], title: str,
                     tonality: key.Key) -> tuple[stream.Score, list[dict]]:
    """La partitura con todas las partes en orden. Devuelve también, por parte, qué `<part>` del MusicXML son suyos
    (un teclado lleva 2, uno por mano) para que el visor pueda mostrar una sola."""
    score = stream.Score()
    score.metadata = metadata.Metadata(title=title, composer="Borrador automático")
    built_parts: list[stream.Part] = []
    rows: list[dict] = []
    for entry in inputs:
        staves = build_part_staves(entry, measures, tonality)
        if entry.part.staff == STAFF_GRAND:
            score.insert(0, layout.StaffGroup(staves, name=entry.part.name, symbol="brace"))
        rows.append({"track": entry.part.track, "name": entry.part.name, "instrument": entry.part.instrument,
                     "family": entry.part.family, "staff": entry.part.staff, "clef": clef_label(entry.part.clef),
                     "transposition": entry.part.transposition,
                     "parts": list(range(len(built_parts), len(built_parts) + len(staves)))})
        built_parts.extend(staves)
    for number, bpm in tempo_marks(beats, measures):
        built_parts[0].getElementsByClass(stream.Measure)[number].insert(0, tempo.MetronomeMark(number=bpm))
    for built in built_parts:
        score.insert(0, built)
    return score, rows
