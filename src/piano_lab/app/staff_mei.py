"""Pentagrama de gran arpa fijo para el visor de notas: arma un MEI mínimo con las notas que suenan y lo graba con
Verovio. Sin compás, sin barras, sin cursor y sin ritmo: cada pentagrama lleva un acorde de redondas.

Espacios invisibles antes del acorde lo separan de la armadura (el widget elige cuántos), las líneas se cortan poco
después del acorde y una marca "Ped." va siempre debajo, vaciada con el pedal arriba, para que el alto no salte. Del
SVG se lee dónde quedó cada cabeza de nota, para anotarla al costado.

Corre en el hilo de la interfaz: grabar un acorde cuesta unos 3 ms y el resultado se guarda por conjunto de notas."""
from __future__ import annotations

from collections import OrderedDict
import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass
from xml.sax.saxutils import quoteattr

import verovio

from piano_lab.app.note_index import HAND_LEFT, HAND_RIGHT
from piano_lab.app.score_engraving import RESOURCE_PATH, EngravingError, convert_svg
from piano_lab.harmony import Key, SpelledNote, read_chord

logger = logging.getLogger(__name__)

# Do central: de esta altura para arriba, una nota sin mano va al pentagrama de arriba.
TREBLE_LOWEST_PITCH = 60
# Notas invisibles que reservan el alto de cada pentagrama (La5 arriba y Mi2 abajo, con sus líneas adicionales):
# el pentagrama no salta de tamaño cada vez que cambia el acorde, salvo que este se salga de ese rango.
RESERVED_TREBLE_TOP = ("a", 5)
RESERVED_BASS_BOTTOM = ("e", 2)
# Cuántos dibujos se guardan en la caché (uno por conjunto de notas, tonalidad y color de tinta).
MAX_CACHED_STAVES = 128
# Tamaño de Verovio (porcentaje), margen de la página en sus unidades (más a la izquierda, para que entre la llave) y
# distancia entre los dos pentagramas: con poco aire el pentagrama ocupa más alto del panel.
STAFF_SCALE = 40
PAGE_MARGIN = 6
PAGE_MARGIN_LEFT = 24
SPACING_STAFF = 10
# Ancho de una cabeza de redonda en unidades de Verovio (1,69 espacios de 180 unidades).
NOTEHEAD_WIDTH_UNITS = 1.69 * 180
# Ancho de una clave y de una alteración de la armadura, en las mismas unidades (2,75 y 1 espacio): con ellos se sabe
# dónde termina la armadura.
CLEF_WIDTH_UNITS = 2.75 * 180
KEY_ACCIDENTAL_WIDTH_UNITS = 1.0 * 180
# Cuánto siguen las líneas después del acorde (unidades del SVG): Verovio deja el espacio de una redonda entera y
# las líneas se cortan acá, cerca de donde empiezan las líneas guía.
TRAILING_SPACE = 12
# Id del elemento al que se ancla la marca de pedal y prefijo del id de cada nota (seguido de su altura MIDI).
PEDAL_ANCHOR_ID = "pedal-anchor"
NOTE_ID_PREFIX = "note-"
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
    attributes = [f'xml:id="{NOTE_ID_PREFIX}{spelled.midi}"', f'pname="{spelled.letter.lower()}"',
                  f'oct="{spelled.octave}"', f"color={quoteattr(note.color)}"]
    if spelled.alter != signature_alter:
        attributes.append(f'accid="{DISPLAYED_ACCIDENTALS[spelled.alter]}"')
    elif spelled.alter != 0:
        attributes.append(f'accid.ges="{GESTURAL_ACCIDENTALS[spelled.alter]}"')
    return f"<note {' '.join(attributes)}/>"


def _staff_markup(number: int, notes: Sequence[StaffNote], key: Key | None, reserved: tuple[str, int],
                  padding: int) -> str:
    anchor = f' xml:id="{PEDAL_ANCHOR_ID}"' if number == 2 else ""
    content = f"<mSpace{anchor}/>" if not notes else (
        f'<chord dur="1"{anchor}>' + "".join(_note_markup(note, key) for note in notes) + "</chord>")
    letter, octave = reserved
    spaces = '<space dur="32"/>' * padding  # fusas: pasos chicos (unas 7,5 unidades) para ubicar el acorde
    # La nota invisible que reserva el alto va en la misma columna que el acorde (tras los mismos espacios): si fuera
    # antes, la medida duraría más que el acorde y las líneas seguirían de largo después de él.
    reserve = (f'<layer n="2">{spaces}<note dur="1" pname="{letter}" oct="{octave}" accid="s" visible="false"/>'
               '</layer>')
    return f'<staff n="{number}"><layer n="1">{spaces}{content}</layer>{reserve}</staff>'


def build_staff_mei(notes: Sequence[StaffNote], key: Key | None, padding: int = 0) -> str:
    """MEI de una sola medida con el pentagrama de sol (arriba) y el de fa (abajo) unidos por una llave. `padding`
    espacios invisibles antes del acorde lo separan de la armadura; la marca de pedal va siempre (se vacía después)."""
    treble = [note for note in notes if is_treble_note(note.spelled.midi, note.hand)]
    bass = [note for note in notes if not is_treble_note(note.spelled.midi, note.hand)]
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<mei xmlns="http://www.music-encoding.org/ns/mei" meiversion="5.0"><meiHead><fileDesc><titleStmt><title/>'
        "</titleStmt><pubStmt/></fileDesc></meiHead><music><body><mdiv><score>"
        f'<scoreDef key.sig="{key_signature_text(key)}"><staffGrp symbol="brace" bar.thru="false">'
        '<staffDef n="1" lines="5" clef.shape="G" clef.line="2"/>'
        '<staffDef n="2" lines="5" clef.shape="F" clef.line="4"/></staffGrp></scoreDef>'
        f'<section><measure n="1" right="invis">{_staff_markup(1, treble, key, RESERVED_TREBLE_TOP, padding)}'
        f'{_staff_markup(2, bass, key, RESERVED_BASS_BOTTOM, padding)}'
        f'<pedal dir="down" startid="#{PEDAL_ANCHOR_ID}" staff="2" place="below"/>'
        "</measure></section></score></mdiv></body></music></mei>"
    )


@dataclass(frozen=True)
class StaffDrawing:
    """El SVG listo para QtSvg, su tamaño y, en sus mismas unidades, el centro izquierdo de cada cabeza de nota (por
    altura MIDI), el ancho de una cabeza y dónde terminan la clave y la armadura."""

    svg: bytes
    width: float
    height: float
    heads: dict[int, tuple[float, float]]
    head_width: float
    signature_right: float


_toolkit: verovio.toolkit | None = None
_cache: OrderedDict[tuple, StaffDrawing] = OrderedDict()
_HEAD = re.compile(rf'<g id="{NOTE_ID_PREFIX}(\d+)" class="note"[^>]*>\s*<g class="notehead">\s*<use [^>]*?'
                   r'transform="translate\((-?[\d.]+), (-?[\d.]+)\)')
_PAGE_MARGIN = re.compile(r'class="page-margin" transform="translate\((-?[\d.]+), (-?[\d.]+)\)"')
_PEDAL_GROUP = re.compile(r'(<g[^>]*class="pedal"[^>]*>).*?(</g>)', re.S)
_SIGNATURE_GLYPH = re.compile(r'class="(clef|keyAccid)"[^>]*>\s*<use [^>]*?transform="translate\((-?[\d.]+)')
_ROOT_SVG_VIEW_BOX = re.compile(rb'(<svg\b[^>]*?\bviewBox=")([^"]*)(")')


def _staff_toolkit() -> verovio.toolkit:
    global _toolkit
    if _toolkit is None:
        verovio.enableLog(verovio.LOG_OFF)
        verovio.setDefaultResourcePath(RESOURCE_PATH)
        _toolkit = verovio.toolkit()
        _toolkit.setOptions({
            "svgViewBox": True, "svgRemoveXlink": True, "footer": "none", "header": "none", "breaks": "none",
            "adjustPageHeight": True, "adjustPageWidth": True, "scale": STAFF_SCALE,
            "pageMarginLeft": PAGE_MARGIN_LEFT, "pageMarginRight": PAGE_MARGIN, "pageMarginTop": PAGE_MARGIN,
            "pageMarginBottom": PAGE_MARGIN, "spacingStaff": SPACING_STAFF,
        })
    return _toolkit


def find_note_heads(svg: str, factor: float) -> dict[int, tuple[float, float]]:
    """Centro izquierdo de cada cabeza de nota visible del SVG de Verovio, por altura MIDI, en unidades del SVG final
    (el desplazamiento del margen de la página y la escala `factor` ya aplicados)."""
    origin_x, origin_y = _page_origin(svg)
    return {int(midi): ((float(x) + origin_x) * factor, (float(y) + origin_y) * factor)
            for midi, x, y in _HEAD.findall(svg)}


def _page_origin(svg: str) -> tuple[float, float]:
    margin = _PAGE_MARGIN.search(svg)
    return (float(margin.group(1)), float(margin.group(2))) if margin else (0.0, 0.0)


def find_signature_right(svg: str, factor: float) -> float:
    """Dónde termina lo último de la clave y la armadura del SVG de Verovio, en unidades del SVG final."""
    origin_x, _origin_y = _page_origin(svg)
    ends = [float(x) + (CLEF_WIDTH_UNITS if kind == "clef" else KEY_ACCIDENTAL_WIDTH_UNITS)
            for kind, x in _SIGNATURE_GLYPH.findall(svg)]
    return (max(ends) + origin_x) * factor if ends else 0.0


def crop_svg_width(svg: bytes, width: float) -> bytes | None:
    """El SVG con el viewBox de la raíz recortado a `width` (las líneas terminan ahí); None si la raíz no tiene un
    viewBox de 4 números."""
    match = _ROOT_SVG_VIEW_BOX.search(svg)
    if match is None:
        return None
    try:
        min_x, min_y, _width, height = (float(value) for value in match.group(2).replace(b",", b" ").split())
    except ValueError:
        return None
    box = f"{min_x:g} {min_y:g} {width:g} {height:g}".encode()
    return svg[:match.start(2)] + box + svg[match.end(2):]


def render_staff(notes: Sequence[StaffNote], key: Key | None, ink: str, padding: int = 0,
                 is_pedal_down: bool = False) -> StaffDrawing:
    """Dibujo del acorde (o del pentagrama vacío) con `padding` espacios antes; la marca de pedal solo se ve con
    `is_pedal_down`, pero su lugar está siempre. Repetir el mismo conjunto sale de la caché."""
    cache_key = (tuple(sorted((note.spelled.midi, note.spelled.letter, note.spelled.alter, note.hand, note.color)
                              for note in notes)), key, ink, padding, is_pedal_down)
    cached = _cache.get(cache_key)
    if cached is not None:
        _cache.move_to_end(cache_key)
        return cached
    toolkit = _staff_toolkit()
    if not toolkit.loadData(build_staff_mei(notes, key, padding)):
        raise EngravingError("score-render-failed", name="static-staff")
    raw = toolkit.renderToSVG(1)
    if not is_pedal_down:
        raw = _PEDAL_GROUP.sub(r"\1\2", raw)
    svg, width, height, factor = convert_svg(raw, ink, "static-staff")
    heads = find_note_heads(raw, factor)
    head_width = NOTEHEAD_WIDTH_UNITS * factor
    if heads:
        trimmed = min(width, max(x for x, _y in heads.values()) + head_width + TRAILING_SPACE)
        cropped = crop_svg_width(svg, trimmed)
        if cropped is None:
            logger.warning("El SVG del pentagrama fijo no tiene un viewBox legible en la raíz; queda sin recortar "
                           "(notas %s, ancho %.1f)", sorted(heads), width)
        else:
            svg, width = cropped, trimmed
    drawing = StaffDrawing(svg, width, height, heads, head_width, find_signature_right(raw, factor))
    _cache[cache_key] = drawing
    if len(_cache) > MAX_CACHED_STAVES:
        _cache.popitem(last=False)
    return drawing
