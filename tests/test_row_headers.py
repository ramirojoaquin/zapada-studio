"""The rows of a viewer with one row per instrument: the saved order applied to a part's rows, a row moved by
dragging, the saved list merged so another part's order is kept, the track of each row from the track tree and the
fallback drawing of an instrument without one of its own."""
from __future__ import annotations

from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPixmap

from zapada.app.viewers.percussion.percussion_icons import has_drawing, paint_icon
from zapada.app.viewers.row_headers import merged_order, moved_order, ordered_rows
from zapada.app.viewers.song_viewers import drum_row_tracks, percussion_row_tracks
from zapada.audio.track_tree import GroupKind, TrackNode
from zapada.works.parts import Part


def test_the_saved_order_goes_first_and_the_unnamed_rows_keep_their_usual_place():
    rows = ("crash", "ride", "hihat", "toms", "snare", "kick")
    assert ordered_rows(rows, ()) == rows
    assert ordered_rows(rows, ("kick", "snare")) == ("kick", "snare", "crash", "ride", "hihat", "toms")
    # A saved row the part does not have is skipped, and a repeated one counts once.
    assert ordered_rows(("congas", "cowbell"), ("shaker", "cowbell", "cowbell")) == ("cowbell", "congas")


def test_a_row_moves_to_the_gap_it_is_dropped_on():
    rows = ("a", "b", "c", "d")
    assert moved_order(rows, "d", 0) == ("d", "a", "b", "c")
    assert moved_order(rows, "a", 4) == ("b", "c", "d", "a")
    assert moved_order(rows, "b", 3) == ("a", "c", "b", "d")
    assert moved_order(rows, "b", 1) == rows and moved_order(rows, "b", 2) == rows
    assert moved_order(rows, "x", 0) == rows


def test_the_saved_list_keeps_the_rows_another_part_named():
    assert merged_order(("shaker", "congas", "cowbell"), ("cowbell", "congas")) == ("cowbell", "congas", "shaker")


def part_of(node: TrackNode) -> Part:
    return Part(track=node.id, suggested_instrument=None, instrument=None, notes_source="", has_notes=True, reason="",
                stage="", node=node)


def test_each_lane_of_a_split_kit_takes_its_piece_track_and_a_percussion_set_its_instrument_track():
    pieces = tuple(TrackNode(piece, parent="drums") for piece in ("kick", "snare", "hi_hat"))
    kit = TrackNode("drums", children=pieces, group_kind=GroupKind.DRUM_KIT)
    tracks, names = drum_row_tracks(part_of(kit))
    assert tracks == {"kick": "kick", "snare": "snare", "hihat": "hi_hat"}
    assert set(names) == set(tracks) and all(names.values())
    assert drum_row_tracks(part_of(TrackNode("drums"))) == ({}, {})
    assert drum_row_tracks(None) == ({}, {})
    children = (TrackNode("drums/congas", parent="drums", lanes=("congas",)),
                TrackNode("drums-2", parent="drums", lanes=("cowbell", "claves")))
    percussion = TrackNode("drums", children=children, group_kind=GroupKind.PERCUSSION_SET)
    tracks, names = percussion_row_tracks(part_of(percussion))
    assert tracks == {"congas": "drums/congas", "cowbell": "drums-2", "claves": "drums-2"}
    # A track that holds 2 instruments keeps the instruments' own names on their rows.
    assert set(names) == {"congas"}


def test_an_instrument_without_a_drawing_takes_the_icon_of_its_track(qapp):
    assert has_drawing("congas") and not has_drawing("percussion-1")

    def painted(fallback: QIcon | None) -> QImage:
        image = QImage(48, 48, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(0)
        painter = QPainter(image)
        paint_icon(painter, 48.0, 48.0, "percussion-1", 0.0, QColor("#fa9b1d"), fallback)
        painter.end()
        return image

    pixmap = QPixmap(64, 64)
    pixmap.fill(QColor("#56b4e9"))
    with_icon, without = painted(QIcon(pixmap)), painted(None)
    assert with_icon != without
    assert with_icon.pixelColor(24, 24).blue() > with_icon.pixelColor(24, 24).red()
