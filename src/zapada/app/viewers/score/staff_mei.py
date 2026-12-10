"""Fixed grand staff for the notes viewer: builds a minimal MEI with the sounding notes and engraves it with Verovio. No
time signature, bars, cursor or rhythm: each staff carries a chord of whole notes.

Invisible spaces before the chord separate it from the key signature (the widget chooses how many), the lines are cut
shortly after the chord and a "Ped." mark always goes below, emptied with the pedal up, so the height does not jump.
Where each note head ended up is read from the SVG, to annotate it beside.

It runs in the interface thread: engraving a chord costs about 3 ms and the result is cached per set of notes.
"""
from __future__ import annotations

import logging
import re
from collections import OrderedDict
from collections.abc import Sequence
from dataclasses import dataclass
from xml.sax.saxutils import quoteattr

import verovio

from zapada.app.viewers.note_index import HAND_LEFT, HAND_RIGHT
from zapada.app.viewers.score.score_engraving import EngravingError, convert_svg, new_toolkit
from zapada.score.harmony import Key, SpelledNote

logger = logging.getLogger(__name__)

# Middle C: from this pitch up, a note without a hand goes to the top staff.
TREBLE_LOWEST_PITCH = 60
# Invisible notes that reserve the height of each staff (A5 on top and E2 below, with their ledger lines): the staff
# does not jump in size every time the chord changes, unless it leaves that range.
RESERVED_TREBLE_TOP = ("a", 5)
RESERVED_BASS_BOTTOM = ("e", 2)
# How many drawings the cache keeps (one per set of notes, key and ink color).
MAX_CACHED_STAVES = 128
# Verovio size (percentage), page margin in its units (more on the left, so the brace fits) and distance between the two
# staves: with little room the staff takes more of the panel height.
STAFF_SCALE = 40
PAGE_MARGIN = 6
PAGE_MARGIN_LEFT = 24
SPACING_STAFF = 10
# Width of a whole note head in Verovio units (1.69 spaces of 180 units).
NOTEHEAD_WIDTH_UNITS = 1.69 * 180
# Width of a clef and of a key signature accidental, in the same units (2.75 and 1 space): with them it is known where
# the key signature ends.
CLEF_WIDTH_UNITS = 2.75 * 180
KEY_ACCIDENTAL_WIDTH_UNITS = 1.0 * 180
# How far the lines go on after the chord (SVG units): Verovio leaves the space of a whole note and the lines are cut
# here, close to where the ledger lines start.
TRAILING_SPACE = 12
# Id of the element the pedal mark anchors to and prefix of the id of each note (followed by its MIDI pitch).
PEDAL_ANCHOR_ID = "pedal-anchor"
NOTE_ID_PREFIX = "note-"
# MEI code of each accidental.
DISPLAYED_ACCIDENTALS = {2: "x", 1: "s", 0: "n", -1: "f", -2: "ff"}
GESTURAL_ACCIDENTALS = {2: "ss", 1: "s", -1: "f", -2: "ff"}


@dataclass(frozen=True)
class StaffNote:
    """A note already spelled (letter, accidental and octave) with its hand and the color it is painted with."""

    spelled: SpelledNote
    hand: int
    color: str


def is_treble_note(midi: int, hand: int) -> bool:
    """Right hand on top, left below; without a hand, by pitch."""
    if hand == HAND_RIGHT:
        return True
    if hand == HAND_LEFT:
        return False
    return midi >= TREBLE_LOWEST_PITCH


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
    spaces = '<space dur="32"/>' * padding  # thirty-second notes: small steps (about 7.5 units) to place the chord
    # The invisible note that reserves the height goes in the same column as the chord (after the same spaces): if it
    # went before, the measure would last longer than the chord and the lines would run on past it.
    reserve = (f'<layer n="2">{spaces}<note dur="1" pname="{letter}" oct="{octave}" accid="s" visible="false"/>'
               '</layer>')
    return f'<staff n="{number}"><layer n="1">{spaces}{content}</layer>{reserve}</staff>'


def build_staff_mei(notes: Sequence[StaffNote], key: Key | None, padding: int = 0) -> str:
    """MEI of a single measure with the treble staff (top) and the bass staff (bottom) joined by a brace. `padding`
    invisible spaces before the chord separate it from the key signature; the pedal mark is always there (it is
    emptied afterwards)."""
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
    """The SVG ready for QtSvg, its size and, in the same units, the left center of each note head (by MIDI pitch),
    the width of a head and where the clef and the key signature end."""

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
        _toolkit = new_toolkit({
            "svgViewBox": True, "svgRemoveXlink": True, "footer": "none", "header": "none", "breaks": "none",
            "adjustPageHeight": True, "adjustPageWidth": True, "scale": STAFF_SCALE,
            "pageMarginLeft": PAGE_MARGIN_LEFT, "pageMarginRight": PAGE_MARGIN, "pageMarginTop": PAGE_MARGIN,
            "pageMarginBottom": PAGE_MARGIN, "spacingStaff": SPACING_STAFF,
        })
    return _toolkit


def find_note_heads(svg: str, factor: float) -> dict[int, tuple[float, float]]:
    """Left center of each visible note head of the Verovio SVG, by MIDI pitch, in units of the final SVG (the page
    margin offset and the `factor` scale already applied)."""
    origin_x, origin_y = _page_origin(svg)
    return {int(midi): ((float(x) + origin_x) * factor, (float(y) + origin_y) * factor)
            for midi, x, y in _HEAD.findall(svg)}


def _page_origin(svg: str) -> tuple[float, float]:
    margin = _PAGE_MARGIN.search(svg)
    return (float(margin.group(1)), float(margin.group(2))) if margin else (0.0, 0.0)


def find_signature_right(svg: str, factor: float) -> float:
    """Where the last thing of the clef and key signature of the Verovio SVG ends, in units of the final SVG."""
    origin_x, _origin_y = _page_origin(svg)
    ends = [float(x) + (CLEF_WIDTH_UNITS if kind == "clef" else KEY_ACCIDENTAL_WIDTH_UNITS)
            for kind, x in _SIGNATURE_GLYPH.findall(svg)]
    return (max(ends) + origin_x) * factor if ends else 0.0


def crop_svg_width(svg: bytes, width: float) -> bytes | None:
    """The SVG with the root viewBox clipped to `width` (the lines end there); None if the root has no 4 number
    viewBox."""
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
    """Drawing of the chord (or the empty staff) with `padding` spaces before; the pedal mark only shows with
    `is_pedal_down`, but its place is always there. Repeating the same set comes from the cache."""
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
