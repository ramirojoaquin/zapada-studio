"""One name source: `track_label` gives the text of every `NodeName` kind, in the person's language, and every surface
that names a track returns that same text."""
from __future__ import annotations

import pytest

from zapada.app.i18n import install_language
from zapada.app.ui import data_names
from zapada.app.ui.track_visuals import track_caption, track_label, track_label_of
from zapada.audio.track_tree import (
    DRUM_KIT_NAME_KEY,
    PERCUSSION_NAME_KEY,
    UNIDENTIFIED_NAME,
    NameKind,
    NodeName,
    TrackNode,
)
from zapada.instruments.percussion_sounds import UNKNOWN_LANE_PREFIX
from zapada.works.parts import MIX_PART, Part


@pytest.fixture(autouse=True)
def english():
    install_language("en")
    yield
    install_language("en")


def node(name: NodeName, track: str = "x") -> TrackNode:
    return TrackNode(track, name=name)


KINDS = {
    "stem": (NodeName(NameKind.STEM, "vocals", "Vocals"), "Vocals"),
    "drum piece": (NodeName(NameKind.DRUM_PIECE, "kick", "Kick"), "Kick"),
    "head": (NodeName(NameKind.HEAD, "trumpet", "Trumpet"), "Trumpet"),
    "catalog": (NodeName(NameKind.CATALOG, "piano", "Piano"), "Piano"),
    "group kind": (NodeName(NameKind.GROUP_KIND, DRUM_KIT_NAME_KEY, "Drum kit"), "Drum kit"),
    "percussion group": (NodeName(NameKind.GROUP_KIND, PERCUSSION_NAME_KEY, "Percussion"), "Percussion"),
    "unidentified": (NodeName(NameKind.UNIDENTIFIED, "other", UNIDENTIFIED_NAME), "Unidentified instruments"),
}


@pytest.mark.parametrize("kind", KINDS)
def test_each_kind_of_name_has_its_label(kind):
    name, expected = KINDS[kind]
    assert track_label(node(name)) == expected
    assert data_names.name_text(name) == expected


def test_a_line_is_its_section_and_its_number():
    section = NodeName(NameKind.STEM, "vocals", "Vocals")
    assert track_label(node(NodeName(NameKind.LINE, "vocals~2", "", 2, section))) == "Vocals 2"


def test_an_unnamed_percussion_instrument_carries_its_number():
    assert track_label(node(NodeName(NameKind.PERCUSSION_LANE, f"{UNKNOWN_LANE_PREFIX}7", "", 2))) == "Percussion 2"


def test_the_names_are_translated():
    install_language("es")
    assert track_label(node(KINDS["stem"][0])) == "Voces"


def test_the_full_mix_is_named_like_a_part():
    assert track_label_of((), MIX_PART) == "Full mix"


def test_there_is_no_other_name_and_no_roll_name():
    assert "other" not in data_names.TRACK_NAMES
    assert track_label(node(KINDS["unidentified"][0], "other")) == "Unidentified instruments"


def test_every_surface_gives_the_label_of_the_same_key():
    from zapada.app.tasks.step_labels import job_track_label
    head = node(NodeName(NameKind.HEAD, "trumpet", "Trumpet"), "other/trumpet")
    part = Part(track="other/trumpet", suggested_instrument=None, instrument=None, notes_source="", has_notes=False,
                reason="", stage="", node=head)
    assert track_label(part) == track_label(head) == "Trumpet"
    assert track_label_of((head,), "other/trumpet") == "Trumpet"
    assert job_track_label("other/trumpet", {"unit": {"head": "trumpet", "name": "Trumpet"}}) == "Trumpet"


def test_a_caption_only_for_a_catalog_sheet_that_differs_from_the_label():
    plain = node(NodeName(NameKind.HEAD, "organ", "Organ"), "other/organ")
    assert track_caption(plain) == ""
    group = node(KINDS["group kind"][0], "drums")
    assert track_caption(group) == ""


def test_the_stem_and_drum_piece_names_have_one_source():
    """The exports write the tree's English names and the app translates those same texts: the extraction markers are
    exactly the tree's names, and a drum piece reads the same in English in the interface and in a MIDI file."""
    from zapada.audio.track_tree import DRUM_PIECE_NAMES, STEM_NAMES, name_of
    assert set(data_names.TRACK_NAME_STRINGS) == set(data_names.TRACK_NAMES.values())
    assert {**STEM_NAMES, **DRUM_PIECE_NAMES}.items() <= data_names.TRACK_NAMES.items()
    for piece in ("ride", "crash"):
        assert track_label(TrackNode(piece)) == name_of(TrackNode(piece)).english


def test_the_work_chips_name_the_lanes_and_the_notes_from_the_tree(qtbot):
    """The header chips list the lanes by their labels: a percussion instrument by its name, never its id, and the
    drums by the verdict."""
    from band_tree import band_tree

    from zapada.app.mixer.mix_view import WorkChips
    from zapada.audio.track_tree import walk
    tree = band_tree()
    chips = WorkChips()
    qtbot.addWidget(chips)
    chips.set_work(tree, ("drums",), False)
    chips.set_lanes(tuple(node.id for node in walk(tree)))
    assert chips.tracks_chip.toolTip() == ", ".join(track_label(node) for node in walk(tree))
    assert "/" not in chips.tracks_chip.toolTip() and "Shakers" in chips.tracks_chip.toolTip()
    assert chips.notes_chip.text() == "Notes: Percussion"
