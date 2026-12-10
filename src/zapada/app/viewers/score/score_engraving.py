"""Grabado de la partitura con Verovio: MusicXML a páginas SVG que Qt sabe dibujar, con la posición de cada nota.

Corre en un hilo de fondo (`engrave` es puro: no toca la interfaz). Verovio escribe un `<svg>` anidado que QtSvg no
admite, así que se lo reemplaza por un grupo escalado; el color de la tinta se fija en el propio SVG.
"""
from __future__ import annotations

import re
import tempfile
import xml.etree.ElementTree as ElementTree
from dataclasses import dataclass
from pathlib import Path

import verovio

from zapada.errors import CodedError
from zapada.score.verovio_ids import XML_ID_SEED

# "notes" es el pentagrama fijo de las notas que suenan: no graba la partitura, así que Verovio no la dibuja.
LAYOUT_NOTES = "notes"
LAYOUT_PAGES = "pages"
LAYOUT_STRIP = "strip"
LAYOUTS = (LAYOUT_NOTES, LAYOUT_PAGES, LAYOUT_STRIP)
PAGE_WIDTH = 1500
PAGE_HEIGHT = 2100
SCORE_SCALE = 34  # porcentaje de Verovio: cuántos compases entran por sistema
STAFF_SPACE = 180.0  # separación entre líneas del pentagrama en las unidades internas de Verovio

# Verovio fija su ruta de fuentes solo al importarse y en ese hilo: en uno de fondo hay que fijarla de nuevo.
RESOURCE_PATH = str(Path(verovio.__file__).parent / "data")

_ROOT_VIEW_BOX = re.compile(r'<svg[^>]*viewBox="0 0 ([\d.]+) ([\d.]+)"[^>]*>')
_NESTED_SVG = re.compile(r'<svg class="definition-scale"[^>]*viewBox="0 0 ([\d.]+) ([\d.]+)"[^>]*>')
_ELEMENT = re.compile(r'<g id="([^"]+)" class="(system|measure|staff|note)(?: [^"]*)?"')
_TRANSLATE = re.compile(r"translate\(\s*(-?[\d.]+)[ ,]+(-?[\d.]+)\s*\)")
_PAGE_MARGIN = re.compile(r'class="page-margin" transform="translate\(\s*(-?[\d.]+)[ ,]+(-?[\d.]+)\s*\)"')
_TRANSLATE_REACH = 700
_BROKEN_SCALE = re.compile(r"scale\((\d+),(\d+),\s*(\d+),(\d+)\)")


class EngravingError(CodedError):
    """Verovio no pudo leer o dibujar la partitura."""


@dataclass(frozen=True)
class NoteGlyph:
    """Dónde está la cabeza de una nota, en unidades del SVG de su página; `staff` cuenta desde el pentagrama de arriba."""

    x: float
    y: float
    staff: int
    system: int


@dataclass(frozen=True)
class PageLayout:
    svg: bytes
    width: float
    height: float
    notes: dict[str, NoteGlyph]
    measure_ids: tuple[str, ...]
    system_ids: tuple[str, ...]
    staff_space: float
    unit_factor: float  # de las unidades internas de Verovio a las del SVG (para los límites de QtSvg)
    origin_x: float  # margen de la página en unidades del SVG: los límites de QtSvg no lo incluyen
    origin_y: float
    ink: str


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
    """(SVG para QtSvg, ancho, alto, factor de las unidades internas a las del SVG)."""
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
    staff = system = -1
    for match in _ELEMENT.finditer(svg):
        element_id, kind = match.groups()
        if kind == "system":
            system_ids.append(element_id)
            system += 1
        elif kind == "measure":
            measure_ids.append(element_id)
            staff = -1
        elif kind == "staff":
            staff += 1
        else:
            head = _TRANSLATE.search(svg, match.end(), match.end() + _TRANSLATE_REACH)
            if head is not None:
                notes[element_id] = NoteGlyph(float(head.group(1)) * factor + origin_x, float(head.group(2)) * factor + origin_y,
                                              max(staff, 0), max(system, 0))
    return PageLayout(data, width, height, notes, tuple(measure_ids), tuple(system_ids), STAFF_SPACE * factor, factor,
                      origin_x, origin_y, ink)


_GROUP_TAG = re.compile(r"<g\b[^>]*>|</g>")


def _group_end(markup: str, start: int) -> int:
    """Posición justo después del `</g>` que cierra el `<g` que empieza en `start`."""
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
    """Un SVG con el mismo encuadre que la página pero solo con esas notas (cabeza, plica, alteración, puntillo,
    corchete), pintadas del color que les toca. Se superpone a la página sin volver a grabarla."""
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
    """Solo la primera página, con el encabezado (título y compositor) que traiga el MusicXML: la miniatura de la
    biblioteca. No calcula el mapa de tiempos ni las demás páginas."""
    toolkit, _ = _load_toolkit(musicxml, build_options(LAYOUT_PAGES, 0, header="auto"))
    return _parse_page(toolkit.renderToSVG(1), ink, Path(musicxml).name)


def select_parts(musicxml: Path, indices: tuple[int, ...]) -> bytes:
    """El MusicXML con solo las partes de esos índices (0 es la primera `<part>`). Una llave de piano se conserva
    solo si quedan sus dos pentagramas."""
    tree = ElementTree.parse(musicxml)
    root = tree.getroot()
    parts = root.findall("part")
    keep = {parts[index].get("id") for index in indices if index < len(parts)}
    part_list = root.find("part-list")
    for part in parts:
        if part.get("id") not in keep:
            root.remove(part)
    for entry in list(part_list):
        if (entry.tag == "score-part" and entry.get("id") not in keep) or (entry.tag == "part-group" and len(keep) < 2):
            part_list.remove(entry)
    return ElementTree.tostring(root, encoding="utf-8", xml_declaration=True)


def engrave(musicxml: Path, layout: str, transpose: int, ink: str, part_indices: tuple[int, ...] | None = None
            ) -> EngravedScore:
    """Carga la partitura y la dibuja entera: todas las páginas (o la tira) y el mapa de tiempos. Con
    `part_indices` dibuja solo esas partes."""
    if part_indices is None:
        toolkit, page_count = _load_toolkit(musicxml, build_options(layout, transpose))
    else:
        with tempfile.TemporaryDirectory() as folder:
            filtered = Path(folder) / Path(musicxml).name
            filtered.write_bytes(select_parts(musicxml, part_indices))
            toolkit, page_count = _load_toolkit(filtered, build_options(layout, transpose))
    pages = tuple(_parse_page(toolkit.renderToSVG(number), ink, Path(musicxml).name) for number in range(1, page_count + 1))
    timemap = toolkit.renderToTimemap({"includeMeasures": True, "includeRests": False})
    return EngravedScore(pages, tuple(timemap), layout, transpose, part_indices)
