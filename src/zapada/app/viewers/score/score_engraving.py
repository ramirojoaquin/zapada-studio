"""Score engraving with Verovio: MusicXML to SVG pages Qt can draw, with the position of each note.

It runs in a background thread (`engrave` is pure: it does not touch the interface). Verovio writes a nested `<svg>`
QtSvg does not support, so it is replaced by a scaled group; the ink color is set in the SVG itself.
"""
from __future__ import annotations

import re
import tempfile
from dataclasses import dataclass
from pathlib import Path

import verovio

from zapada.errors import CodedError
from zapada.score.part_selection import select_parts
from zapada.score.verovio_ids import XML_ID_SEED

# "notes" is the fixed staff of the sounding notes: it does not engrave the score, so Verovio does not draw it.
LAYOUT_NOTES = "notes"
LAYOUT_PAGES = "pages"
LAYOUT_STRIP = "strip"
LAYOUTS = (LAYOUT_NOTES, LAYOUT_PAGES, LAYOUT_STRIP)
PAGE_WIDTH = 1500
PAGE_HEIGHT = 2100
SCORE_SCALE = 34  # Verovio percentage: how many measures fit per system
STAFF_SPACE = 180.0  # gap between staff lines in Verovio internal units

# The fonts Verovio loads, set again on every toolkit by new_toolkit.
RESOURCE_PATH = str(Path(verovio.__file__).parent / "data")

_ROOT_VIEW_BOX = re.compile(r'<svg[^>]*viewBox="0 0 ([\d.]+) ([\d.]+)"[^>]*>')
_NESTED_SVG = re.compile(r'<svg class="definition-scale"[^>]*viewBox="0 0 ([\d.]+) ([\d.]+)"[^>]*>')
_ELEMENT = re.compile(r'<g id="([^"]+)" class="(system|measure|staff|note)(?: [^"]*)?"')
_TRANSLATE = re.compile(r"translate\(\s*(-?[\d.]+)[ ,]+(-?[\d.]+)\s*\)")
_PAGE_MARGIN = re.compile(r'class="page-margin" transform="translate\(\s*(-?[\d.]+)[ ,]+(-?[\d.]+)\s*\)"')
_TRANSLATE_REACH = 700
# A staff line: the first children of a `staff` group, each a horizontal path.
_STAFF_LINE = re.compile(r'\s*<path d="M(-?[\d.]+) (-?[\d.]+) L(-?[\d.]+) (-?[\d.]+)"[^>]*/>')
_BROKEN_SCALE = re.compile(r"scale\((\d+),(\d+),\s*(\d+),(\d+)\)")


class EngravingError(CodedError):
    """Verovio could not read or draw the score."""


@dataclass(frozen=True)
class NoteGlyph:
    """Where the head of a note is, in SVG units of its page; `staff` counts from the top staff."""

    x: float
    y: float
    staff: int
    system: int


@dataclass(frozen=True)
class SystemStaves:
    """The staves of a system as its first measure draws them, in page units: the x where their lines start and, from
    the top, the y of each staff's top and bottom lines (the same y for a 1-line staff)."""

    left: float
    lines: tuple[tuple[float, float], ...]


@dataclass(frozen=True)
class PageLayout:
    svg: bytes
    width: float
    height: float
    notes: dict[str, NoteGlyph]
    measure_ids: tuple[str, ...]
    system_ids: tuple[str, ...]
    staff_space: float
    unit_factor: float  # from Verovio internal units to SVG ones (for the QtSvg bounds)
    origin_x: float  # page margin in SVG units: the QtSvg bounds do not include it
    origin_y: float
    ink: str
    # The staves of each system, where a printed score writes the name of each one.
    system_staves: tuple[SystemStaves, ...] = ()


@dataclass(frozen=True)
class EngravedScore:
    pages: tuple[PageLayout, ...]
    timemap: tuple[dict, ...]
    layout: str
    transpose: int
    part_indices: tuple[int, ...] | None = None


def build_options(layout: str, transpose: int, header: str = "none") -> dict:
    options = {
        "pageWidth": PAGE_WIDTH, "pageHeight": PAGE_HEIGHT, "scale": SCORE_SCALE, "svgViewBox": True,
        "svgRemoveXlink": True, "footer": "none", "header": header, "breaks": "auto",
        "adjustPageHeight": False, "adjustPageWidth": False, "xmlIdSeed": XML_ID_SEED,
    }
    if layout == LAYOUT_STRIP:
        options.update({"breaks": "none", "adjustPageHeight": True, "adjustPageWidth": True})
    if transpose:
        options["transpose"] = f"{transpose:+d}"
    return options


def convert_svg(svg: str, ink: str, name: str) -> tuple[bytes, float, float, float]:
    """(SVG for QtSvg, width, height, factor from internal units to SVG ones)."""
    root = _ROOT_VIEW_BOX.search(svg)
    nested = _NESTED_SVG.search(svg)
    if root is None or nested is None:
        raise EngravingError("score-render-failed", "unexpected SVG structure", name=name)
    factor = float(root.group(1)) / float(nested.group(1))
    last_close = svg.rfind("</svg>")
    inner_close = svg.rfind("</svg>", 0, last_close)
    converted = (svg[:nested.start()] + f'<g transform="scale({factor})" fill="{ink}">' + svg[nested.end():inner_close]
                 + "</g>" + svg[last_close:]).replace("currentColor", ink)
    converted = _BROKEN_SCALE.sub(r"scale(\1.\2, \3.\4)", converted)
    return converted.encode("utf-8"), float(root.group(1)), float(root.group(2)), factor


def _parse_page(svg: str, ink: str, name: str) -> PageLayout:
    data, width, height, factor = convert_svg(svg, ink, name)
    margin = _PAGE_MARGIN.search(svg)
    origin_x, origin_y = (float(margin.group(1)) * factor, float(margin.group(2)) * factor) if margin else (0.0, 0.0)
    notes: dict[str, NoteGlyph] = {}
    measure_ids: list[str] = []
    system_ids: list[str] = []
    system_staves: list[SystemStaves] = []
    staff = system = -1
    is_first_measure = False
    for match in _ELEMENT.finditer(svg):
        element_id, kind = match.groups()
        if kind == "system":
            system_ids.append(element_id)
            system += 1
            system_staves.append(SystemStaves(0.0, ()))
            is_first_measure = True
        elif kind == "measure":
            if measure_ids and system_staves and system_staves[-1].lines:
                is_first_measure = False
            measure_ids.append(element_id)
            staff = -1
        elif kind == "staff":
            staff += 1
            lines = _staff_lines(svg, svg.index(">", match.end()) + 1) if is_first_measure else []
            if lines and system_staves:
                ys = [y * factor + origin_y for _, y in lines]
                system_staves[-1] = SystemStaves(min(x for x, _ in lines) * factor + origin_x,
                                                 (*system_staves[-1].lines, (min(ys), max(ys))))
        else:
            head = _TRANSLATE.search(svg, match.end(), match.end() + _TRANSLATE_REACH)
            if head is not None:
                notes[element_id] = NoteGlyph(float(head.group(1)) * factor + origin_x,
                                              float(head.group(2)) * factor + origin_y,
                                              max(staff, 0), max(system, 0))
    return PageLayout(data, width, height, notes, tuple(measure_ids), tuple(system_ids), STAFF_SPACE * factor, factor,
                      origin_x, origin_y, ink, tuple(system_staves))


def _staff_lines(svg: str, start: int) -> list[tuple[float, float]]:
    """(left x, y) of the lines that open a staff group, in Verovio units."""
    lines = []
    line = _STAFF_LINE.match(svg, start)
    while line is not None and line.group(2) == line.group(4):
        lines.append((float(line.group(1)), float(line.group(2))))
        line = _STAFF_LINE.match(svg, line.end())
    return lines


_GROUP_TAG = re.compile(r"<g\b[^>]*>|</g>")


def _group_end(markup: str, start: int) -> int:
    """Position right after the `</g>` closing the `<g` that starts at `start`."""
    depth = 0
    for tag in _GROUP_TAG.finditer(markup, start):
        text = tag.group()
        if text.endswith("/>"):
            continue
        depth += 1 if text.startswith("<g") else -1
        if depth == 0:
            return tag.end()
    raise EngravingError("score-render-failed", name="note group")


def tint_notes(page: PageLayout, colors_by_note: dict[str, str]) -> bytes:
    """An SVG with the same framing as the page but only with those notes (head, stem, accidental, dot, flag),
    painted in their color. It is overlaid on the page without engraving it again."""
    markup = page.svg.decode("utf-8")
    first_system = _ELEMENT.search(markup)
    head = markup[:first_system.start()]
    open_groups = sum(1 for tag in _GROUP_TAG.findall(head) if tag.startswith("<g") and not tag.endswith("/>")
                      ) - head.count("</g>")
    parts = [head]
    for note_id, color in colors_by_note.items():
        start = markup.find(f'<g id="{note_id}"')
        if start < 0:
            continue
        note = markup[start:_group_end(markup, start)]
        parts.append(f'<g fill="{color}">{note.replace(page.ink, color)}</g>')
    parts.append("</g>" * open_groups + "</svg>")
    return "".join(parts).encode("utf-8")


def new_toolkit(options: dict) -> verovio.toolkit:
    """A Verovio toolkit with those options. The log switch and the path of its fonts are set on every call: Verovio
    keeps them per thread, and the score engraves in a background thread while the fixed staff engraves in the
    interface one."""
    verovio.enableLog(verovio.LOG_OFF)
    verovio.setDefaultResourcePath(RESOURCE_PATH)
    toolkit = verovio.toolkit()
    toolkit.setOptions(options)
    return toolkit


def _load_toolkit(musicxml: Path, options: dict) -> tuple[verovio.toolkit, int]:
    """A Verovio toolkit with the score loaded and its page count."""
    toolkit = new_toolkit(options)
    if not toolkit.loadFile(str(musicxml)):
        raise EngravingError("score-render-failed", name=Path(musicxml).name)
    page_count = toolkit.getPageCount()
    if page_count < 1:
        raise EngravingError("score-render-failed", name=Path(musicxml).name)
    return toolkit, page_count


def engrave_cover(musicxml: Path, ink: str) -> PageLayout:
    """Only the first page, with the header (title and composer) the MusicXML carries: the library thumbnail. It
    computes neither the time map nor the other pages."""
    toolkit, _ = _load_toolkit(musicxml, build_options(LAYOUT_PAGES, 0, header="auto"))
    return _parse_page(toolkit.renderToSVG(1), ink, Path(musicxml).name)


def engrave(musicxml: Path, layout: str, transpose: int, ink: str, part_indices: tuple[int, ...] | None = None
            ) -> EngravedScore:
    """Loads the score and draws it whole: all the pages (or the strip) and the time map. With `part_indices` it
    draws only those parts."""
    if part_indices is None:
        toolkit, page_count = _load_toolkit(musicxml, build_options(layout, transpose))
    else:
        with tempfile.TemporaryDirectory() as folder:
            filtered = Path(folder) / Path(musicxml).name
            filtered.write_bytes(select_parts(musicxml, part_indices))
            toolkit, page_count = _load_toolkit(filtered, build_options(layout, transpose))
    pages = tuple(_parse_page(toolkit.renderToSVG(number), ink, Path(musicxml).name)
                  for number in range(1, page_count + 1))
    timemap = toolkit.renderToTimemap({"includeMeasures": True, "includeRests": False})
    return EngravedScore(pages, tuple(timemap), layout, transpose, part_indices)
