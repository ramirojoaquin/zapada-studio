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
# The 9 catalog families, in their order (that of zapada.instruments.model.FAMILIES).
FAMILIES = tuple(FAMILY_LABELS)


def track_label(track: str) -> str:
    return QCoreApplication.translate("Tracks", TRACK_LABELS.get(track, track))


def family_label(family: str) -> str:
    return QCoreApplication.translate("Tracks", FAMILY_LABELS[family])


def track_color(track: str) -> QColor:
    return theme.TRACK_COLORS.get(track, theme.TEXT_MUTED)


def source_color(name: str, is_second: bool) -> QColor:
    """Color of a work's note source in the roll: the Compare one in its fixed color, the main one in its own."""
    return theme.COMPARE_SECOND_COLOR if is_second else theme.RIGHT_HAND


def track_icon(track: str, color_track: str | None = None) -> QIcon:
    """Icon of a track in its color (that of `color_track` if given), with the catalog sheet that represents it."""
    instrument_id, family = TRACK_INSTRUMENTS.get(track, ("staff", "generic"))
    return instrument_icon(instrument_id, family, track_color(color_track or track))


def discarded_label(head: DiscardedHead | FoldedHead) -> str:
    """The name of something in Discarded: a mix track ("mix/vocals") with the name of its row, an Other head with
    the curation one."""
    stem = stem_of_key(head.key)
    return track_label(stem) if stem is not None else discarded_name(head)


@cache
def load_catalog() -> tuple[CatalogInstrument, ...]:
    """The catalog instruments, searched from Play along."""
    return tuple(CatalogInstrument(instrument.id, instrument.name, instrument.family)
                 for instrument in load_instrument_catalog().instruments)


def node_label(node: TrackNode) -> str:
    """Name of a tree track: that of the curated unit (curation data or the user's answer) or that of the separated
    track. A line carries its section's name and its number ("Choirs 1")."""
    if node.line:
        section = unit_name(node.section_unit) if node.section_unit is not None else track_label(node.parent)
        return f"{section} {node.line}"
    if node.is_percussion:
        return track_label(PERCUSSION)
    return unit_name(node.unit) if node.unit is not None else track_label(node.id)


def node_color(node: TrackNode) -> QColor:
    """Color of a track: a curated unit carries that of its catalog family."""
    unit = node.section_unit if node.line else node.unit
    if unit is not None:
        return theme.FAMILY_COLORS.get(unit.family, theme.TEXT_MUTED)
    return track_color(node.parent if node.line else node.id)


def node_icon(node: TrackNode) -> QIcon:
    """Icon of a track: a curated unit uses the suggested instrument's sheet or, without a sheet, that of its family."""
    unit = node.section_unit if node.line else node.unit
    if unit is not None:
        family = unit.family if unit.family in FAMILY_LABELS else "generic"
        return instrument_icon(unit.instrument or family, family, node_color(node))
    if node.is_percussion:
        return track_icon(PERCUSSION, node.id)
    return track_icon(node.parent if node.line else node.id)


def part_label(tree: tuple[TrackNode, ...], track: str) -> str:
    """Name of a tree track by its id (an I play part can be a curated unit)."""
    node = find_node(tree, track)
    return node_label(node) if node is not None else track_label(track)
