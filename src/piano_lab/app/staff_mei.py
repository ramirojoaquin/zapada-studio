"""Pentagrama de gran arpa fijo para el visor de notas: arma un MEI mínimo con las notas que suenan y lo graba con
Verovio. Sin compás, sin barras, sin cursor y sin ritmo: cada pentagrama lleva un acorde de redondas.

Corre en el hilo de la interfaz: grabar un acorde cuesta unos 3 ms y el resultado se guarda por conjunto de notas."""
from __future__ import annotations

from collections import OrderedDict
from collections.abc import Sequence
from dataclasses import dataclass
from xml.sax.saxutils import quoteattr

import verovio

from piano_lab.app.note_index import HAND_LEFT, HAND_RIGHT
from piano_lab.app.score_engraving import RESOURCE_PATH, EngravingError, convert_svg
from piano_lab.harmony import Key, SpelledNote, read_chord

# Do central: de esta altura para arriba, una nota sin mano va al pentagrama de arriba.
TREBLE_LOWEST_PITCH = 60
# Notas invisibles que reservan el alto de cada pentagrama (Do6 arriba y Mi2 abajo, con sus líneas adicionales):
# el pentagrama no salta de tamaño cada vez que cambia el acorde, salvo que este se salga de ese rango.
RESERVED_TREBLE_TOP = ("c", 6)
RESERVED_BASS_BOTTOM = ("e", 2)
# Cuántos dibujos se guardan en la caché (uno por conjunto de notas, tonalidad y color de tinta).
MAX_CACHED_STAVES = 128
# Tamaño de Verovio (porcentaje) y margen de la página en sus unidades.
STAFF_SCALE = 40
PAGE_MARGIN = 30
# Código de MEI de cada alteración.
DISPLAYED_ACCIDENTALS = {2: "x", 1: "s", 0: "n", -1: "f", -2: "ff"}
GESTURAL_ACCIDENTALS = {2: "ss", 1: "s", -1: "f", -2: "ff"}


@dataclass(frozen=True)
class StaffNote:
    """Una nota ya escrita (letra, alteración y octava) con su mano y el color con que se pinta."""

    spelled: SpelledNote
    hand: int
    color: str


def is_treble_note(midi: int, hand: int) -> bool:
    """Mano derecha arriba, izquierda abajo; sin mano, por la altura."""
    if hand == HAND_RIGHT:
        return True
    if hand == HAND_LEFT:
        return False
    return midi >= TREBLE_LOWEST_PITCH


def spell_sounding_notes(notes: Sequence[tuple[int, int]], key: Key | None) -> dict[int, SpelledNote]:
    """Ortografía de cada altura que suena, leída como acorde para que sus notas se escriban bien (Fa# y no Solb en
    un acorde de Re mayor); con tonalidad, la de su escala."""
    reading = read_chord([pitch for pitch, _hand in notes], key)
    if reading is None:
        return {}
    return {note.midi: note for note in reading.spelled}


def key_signature_text(key: Key | None) -> str:
    if key is None or key.sharps == 0:
        return "0"
    return f"{key.sharps}s" if key.sharps > 0 else f"{-key.sharps}f"


def _note_markup(note: StaffNote, key: Key | None) -> str:
    spelled = note.spelled
    signature_alter = key.alter_for_letter(spelled.letter) if key is not None else 0
    attributes = [f'pname="{spelled.letter.lower()}"', f'oct="{spelled.octave}"', f"color={quoteattr(note.color)}"]
    if spelled.alter != signature_alter:
        attributes.append(f'accid="{DISPLAYED_ACCIDENTALS[spelled.alter]}"')
    elif spelled.alter != 0:
        attributes.append(f'accid.ges="{GESTURAL_ACCIDENTALS[spelled.alter]}"')
    return f"<note {' '.join(attributes)}/>"


def _staff_markup(number: int, notes: Sequence[StaffNote], key: Key | None, reserved: tuple[str, int]) -> str:
    content = "<mSpace/>" if not notes else (
        '<chord dur="1">' + "".join(_note_markup(note, key) for note in notes) + "</chord>")
    letter, octave = reserved
    reserve = f'<layer n="2"><note dur="1" pname="{letter}" oct="{octave}" accid="s" visible="false"/></layer>'
    return f'<staff n="{number}"><layer n="1">{content}</layer>{reserve}</staff>'


def build_staff_mei(notes: Sequence[StaffNote], key: Key | None) -> str:
    """MEI de una sola medida con el pentagrama de sol (arriba) y el de fa (abajo) unidos por una llave."""
    treble = [note for note in notes if is_treble_note(note.spelled.midi, note.hand)]
    bass = [note for note in notes if not is_treble_note(note.spelled.midi, note.hand)]
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<mei xmlns="http://www.music-encoding.org/ns/mei" meiversion="5.0"><meiHead><fileDesc><titleStmt><title/>'
        "</titleStmt><pubStmt/></fileDesc></meiHead><music><body><mdiv><score>"
        f'<scoreDef key.sig="{key_signature_text(key)}"><staffGrp symbol="brace" bar.thru="false">'
        '<staffDef n="1" lines="5" clef.shape="G" clef.line="2"/>'
        '<staffDef n="2" lines="5" clef.shape="F" clef.line="4"/></staffGrp></scoreDef>'
        f'<section><measure n="1" right="invis">{_staff_markup(1, treble, key, ("c", 6))}'
        f'{_staff_markup(2, bass, key, ("e", 2))}</measure></section></score></mdiv></body></music></mei>'
    )


@dataclass(frozen=True)
class StaffDrawing:
    """El SVG listo para QtSvg y su tamaño."""

    svg: bytes
    width: float
    height: float


_toolkit: verovio.toolkit | None = None
_cache: OrderedDict[tuple, StaffDrawing] = OrderedDict()


def _staff_toolkit() -> verovio.toolkit:
    global _toolkit
    if _toolkit is None:
        verovio.enableLog(verovio.LOG_OFF)
        verovio.setDefaultResourcePath(RESOURCE_PATH)
        _toolkit = verovio.toolkit()
        _toolkit.setOptions({
            "svgViewBox": True, "svgRemoveXlink": True, "footer": "none", "header": "none", "breaks": "none",
            "adjustPageHeight": True, "adjustPageWidth": True, "scale": STAFF_SCALE,
            "pageMarginLeft": PAGE_MARGIN, "pageMarginRight": PAGE_MARGIN, "pageMarginTop": PAGE_MARGIN,
            "pageMarginBottom": PAGE_MARGIN,
        })
    return _toolkit


def render_staff(notes: Sequence[StaffNote], key: Key | None, ink: str) -> StaffDrawing:
    """Dibujo del acorde (o del pentagrama vacío); repetir el mismo conjunto sale de la caché."""
    cache_key = (tuple(sorted((note.spelled.midi, note.spelled.letter, note.spelled.alter, note.hand, note.color)
                              for note in notes)), key, ink)
    cached = _cache.get(cache_key)
    if cached is not None:
        _cache.move_to_end(cache_key)
        return cached
    toolkit = _staff_toolkit()
    if not toolkit.loadData(build_staff_mei(notes, key)):
        raise EngravingError("score-render-failed", name="static-staff")
    svg, width, height, _factor = convert_svg(toolkit.renderToSVG(1), ink, "static-staff")
    drawing = StaffDrawing(svg, width, height)
    _cache[cache_key] = drawing
    if len(_cache) > MAX_CACHED_STAVES:
        _cache.popitem(last=False)
    return drawing
