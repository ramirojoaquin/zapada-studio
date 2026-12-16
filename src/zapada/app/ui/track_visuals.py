"""Name, color and icon of each separated track and catalog family, and the instrument catalog for Play along."""
from __future__ import annotations

from functools import cache

from PySide6.QtCore import QT_TRANSLATE_NOOP, QCoreApplication
from PySide6.QtGui import QColor, QIcon

from zapada.app.ui import theme
from zapada.app.ui.data_names import discarded_name, instrument_name, name_text, track_name
from zapada.app.ui.instrument_icons import instrument_icon
from zapada.app.ui.live_text import translate
from zapada.audio.track_tree import PERCUSSION, TRACK_INSTRUMENTS, CatalogInstrument, TrackNode, find_node, name_of
from zapada.instruments.catalog import load_catalog as load_instrument_catalog
from zapada.separation.curated_tracks import DiscardedHead, FoldedHead
from zapada.separation.stem_curation import stem_of_key
from zapada.works.parts import MIX_PART, Part, instrument_family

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
    return track_name(stem) if stem is not None else discarded_name(head)


@cache
def load_catalog() -> tuple[CatalogInstrument, ...]:
    """The catalog instruments, searched from Play along."""
    return tuple(CatalogInstrument(instrument.id, instrument.name, instrument.family)
                 for instrument in load_instrument_catalog().instruments)


def track_label(subject: TrackNode | Part) -> str:
    """The name of a track in the person's language: the one place every surface (mixer rows, lane captions, Part
    menu, viewer bar, View as, import dialog, Play along, exports) takes it from. A part carries its tree node; the
    mix and a stem outside the tree are named by their id."""
    if isinstance(subject, Part):
        if subject.track == MIX_PART:
            return translate("Viewers", "Full mix")
        node = subject.node if subject.node is not None else TrackNode(subject.track)
        return name_text(name_of(node))
    return name_text(name_of(subject))


def track_label_of(tree: tuple[TrackNode, ...], track: str) -> str:
    """Name of a tree track by its id (an I play part can be a curated unit); the mix is "Full mix"."""
    if track == MIX_PART:
        return translate("Viewers", "Full mix")
    node = find_node(tree, track)
    return track_label(node if node is not None else TrackNode(track))


def track_caption(subject: TrackNode | Part) -> str:
    """The instrument a lane caption adds to the track's name: only a real catalog sheet that differs from the name
    (never for a group, an unknown instrument, a sheet that is the name itself or a track the person renamed to an
    instrument, whose name is that instrument)."""
    node = subject.node if isinstance(subject, Part) else subject
    if node is None or node.children or node.chosen_instrument is not None:
        return ""
    instrument = subject.instrument if isinstance(subject, Part) else (node.unit.instrument if node.unit else None)
    if not instrument or instrument not in {sheet.id for sheet in load_catalog()}:
        return ""
    caption = instrument_name(instrument)
    return "" if caption == track_label(subject) else caption


# What a child goes in under its family in a combo, whose items are plain text: an em space per level.
COMBO_INDENT = "\u2003"


def indented_label(label: str, depth: int) -> str:
    """The name of a track in a combo that lists the tree of tracks, indented under its families."""
    return COMBO_INDENT * depth + label

def node_color(node: TrackNode) -> QColor:
    """Color of a track: a curated unit carries that of its catalog family."""
    unit = node.section_unit if node.line else node.unit
    if unit is not None:
        return theme.FAMILY_COLORS.get(unit.family, theme.TEXT_MUTED)
    return track_color(node.parent if node.line else node.id)


def node_icon(node: TrackNode) -> QIcon:
    """Icon of a track: the catalog instrument the person renamed it to; a curated unit uses the suggested
    instrument's sheet or, without a sheet, that of its family."""
    chosen = node.chosen_instrument
    if chosen is not None:
        return instrument_icon(chosen, instrument_family(chosen), node_color(node))
    unit = node.section_unit if node.line else node.unit
    if unit is not None:
        family = unit.family if unit.family in FAMILY_LABELS else "generic"
        return instrument_icon(unit.instrument or family, family, node_color(node))
    if node.is_percussion:
        return track_icon(PERCUSSION, node.id)
    return track_icon(node.parent if node.line else node.id)
