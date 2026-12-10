"""Name, color and icon of each separated track and catalog family, and the instrument catalog for Play along."""
from __future__ import annotations

from functools import cache

from PySide6.QtCore import QT_TRANSLATE_NOOP, QCoreApplication
from PySide6.QtGui import QColor, QIcon

from zapada.app.ui import theme
from zapada.app.ui.data_names import discarded_name, unit_name
from zapada.app.ui.instrument_icons import instrument_icon
from zapada.audio.track_tree import PERCUSSION, TRACK_INSTRUMENTS, CatalogInstrument, TrackNode, find_node
from zapada.instruments.catalog import load_catalog as load_instrument_catalog
from zapada.separation.curated_tracks import DiscardedHead, FoldedHead
from zapada.separation.stem_curation import stem_of_key

TRACK_LABELS = {
    "vocals": QT_TRANSLATE_NOOP("Tracks", "Vocals"),
    "lead_vocals": QT_TRANSLATE_NOOP("Tracks", "Lead vocals"),
    "backing_vocals": QT_TRANSLATE_NOOP("Tracks", "Backing vocals"),
    "drums": QT_TRANSLATE_NOOP("Tracks", "Drums"),
    "kick": QT_TRANSLATE_NOOP("Tracks", "Kick"),
    "snare": QT_TRANSLATE_NOOP("Tracks", "Snare"),
    "toms": QT_TRANSLATE_NOOP("Tracks", "Toms"),
    "hi_hat": QT_TRANSLATE_NOOP("Tracks", "Hi-hat"),
    "ride": QT_TRANSLATE_NOOP("Tracks", "Ride cymbal"),
    "crash": QT_TRANSLATE_NOOP("Tracks", "Crash cymbal"),
    "bass": QT_TRANSLATE_NOOP("Tracks", "Bass"),
    "guitar": QT_TRANSLATE_NOOP("Tracks", "Guitar"),
    "piano": QT_TRANSLATE_NOOP("Tracks", "Piano"),
    "other": QT_TRANSLATE_NOOP("Tracks", "Other"),
    "percussion": QT_TRANSLATE_NOOP("Tracks", "Percussion"),
}
FAMILY_LABELS = {
    "keyboard": QT_TRANSLATE_NOOP("Tracks", "Keyboards"),
    "fretted": QT_TRANSLATE_NOOP("Tracks", "Fretted strings"),
    "bowed": QT_TRANSLATE_NOOP("Tracks", "Bowed strings"),
    "woodwind": QT_TRANSLATE_NOOP("Tracks", "Woodwinds"),
    "brass": QT_TRANSLATE_NOOP("Tracks", "Brass"),
    "harmonica": QT_TRANSLATE_NOOP("Tracks", "Harmonicas"),
    "percussion": QT_TRANSLATE_NOOP("Tracks", "Percussion"),
    "voice": QT_TRANSLATE_NOOP("Tracks", "Voices"),
    "generic": QT_TRANSLATE_NOOP("Tracks", "For any part"),
}
# Las 9 familias del catálogo, en su orden (el de zapada.instruments.model.FAMILIES).
FAMILIES = tuple(FAMILY_LABELS)


def track_label(track: str) -> str:
    return QCoreApplication.translate("Tracks", TRACK_LABELS.get(track, track))


def family_label(family: str) -> str:
    return QCoreApplication.translate("Tracks", FAMILY_LABELS[family])


def track_color(track: str) -> QColor:
    return theme.TRACK_COLORS.get(track, theme.TEXT_MUTED)


def source_color(name: str, is_second: bool) -> QColor:
    """Color de una fuente de notas de la obra en el rollo: la de Comparar en su color fijo, la principal en el suyo."""
    return theme.COMPARE_SECOND_COLOR if is_second else theme.RIGHT_HAND


def track_icon(track: str, color_track: str | None = None) -> QIcon:
    """Ícono de una pista en su color (el de `color_track` si se da), con la ficha del catálogo que la representa."""
    instrument_id, family = TRACK_INSTRUMENTS.get(track, ("staff", "generic"))
    return instrument_icon(instrument_id, family, track_color(color_track or track))


def discarded_label(head: DiscardedHead | FoldedHead) -> str:
    """El nombre de algo en Descartadas: una pista de la mezcla ("mix/vocals") con el nombre de su fila, una cabeza
    de Otros con el de la curación."""
    stem = stem_of_key(head.key)
    return track_label(stem) if stem is not None else discarded_name(head)


@cache
def load_catalog() -> tuple[CatalogInstrument, ...]:
    """The catalog instruments, searched from Play along."""
    return tuple(CatalogInstrument(instrument.id, instrument.name, instrument.family)
                 for instrument in load_instrument_catalog().instruments)


def node_label(node: TrackNode) -> str:
    """Nombre de una pista del árbol: el de la unidad curada (dato de la curación o la respuesta del usuario) o el de
    la pista separada. Una línea lleva el de su sección y su número ("Coros 1")."""
    if node.line:
        section = unit_name(node.section_unit) if node.section_unit is not None else track_label(node.parent)
        return f"{section} {node.line}"
    if node.is_percussion:
        return track_label(PERCUSSION)
    return unit_name(node.unit) if node.unit is not None else track_label(node.id)


def node_color(node: TrackNode) -> QColor:
    """Color de una pista: una unidad curada lleva el de su familia del catálogo."""
    unit = node.section_unit if node.line else node.unit
    if unit is not None:
        return theme.FAMILY_COLORS.get(unit.family, theme.TEXT_MUTED)
    return track_color(node.parent if node.line else node.id)


def node_icon(node: TrackNode) -> QIcon:
    """Ícono de una pista: una unidad curada usa la ficha del instrumento sugerido o, sin ficha, el de su familia."""
    unit = node.section_unit if node.line else node.unit
    if unit is not None:
        family = unit.family if unit.family in FAMILY_LABELS else "generic"
        return instrument_icon(unit.instrument or family, family, node_color(node))
    if node.is_percussion:
        return track_icon(PERCUSSION, node.id)
    return track_icon(node.parent if node.line else node.id)


def part_label(tree: tuple[TrackNode, ...], track: str) -> str:
    """Nombre de una pista del árbol por su id (una parte de Yo toco puede ser una unidad curada)."""
    node = find_node(tree, track)
    return node_label(node) if node is not None else track_label(track)
