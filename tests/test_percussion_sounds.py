"""The percussion lanes and sounds table: each note names its lane, the General MIDI notes stay General MIDI and the
unnamed lanes have their own notes."""
import pytest

from zapada.instruments import percussion_sounds
from zapada.instruments.percussion_sounds import (
    UNKNOWN_FIRST_NOTE,
    UNKNOWN_LANE_COUNT,
    drum_count,
    family_of,
    lane_of_note,
    lane_order,
    load_families,
    load_lanes,
    load_sounds,
    playback_note,
    sound_classes,
    sound_for,
    unknown_lane,
    unknown_lane_note,
)


def test_the_table_loads_with_unique_lanes_and_notes():
    lanes = [lane.id for lane in load_lanes()]
    assert len(lanes) == len(set(lanes)) == 32
    notes = [sound.gm_note for sound in load_sounds()]
    assert len(notes) == len(set(notes))
    assert all(sound.lane in lanes for sound in load_sounds())


@pytest.mark.parametrize(("note", "lane"), [
    (36, "kick"), (38, "snare"), (42, "hihat"), (46, "hihat"), (56, "cowbell"), (60, "bongos"), (61, "bongos"),
    (62, "congas"), (63, "congas"), (64, "congas"), (65, "timbales"), (70, "shaker"), (73, "guiro"), (75, "claves"),
    (81, "triangle"), (88, "cajon"), (89, "hand-drum"), (90, "timpani"), (91, "gong"), (92, "mallets"),
    (93, "bells"), (94, "steelpan"),
])
def test_each_note_names_its_lane(note, lane):
    assert lane_of_note(note).id == lane


def test_a_family_of_alike_instruments_has_its_own_lane_note_and_sound():
    families = {family.id: family for family in load_families()}
    assert set(families) == {"shakers", "claves-wood-block", "cowbell-agogo", "hand-drums", "kick-low-tom"}
    assert family_of("agogo").id == family_of("cowbell").id == "cowbell-agogo" and family_of("snare") is None
    notes = {sound.gm_note for sound in load_sounds()}
    for family in families.values():
        assert lane_of_note(family.gm_note).id == family.id
        assert family.gm_note not in notes and family.gm_note >= UNKNOWN_FIRST_NOTE + UNKNOWN_LANE_COUNT
        assert playback_note(family.gm_note) == family.playback_note < 88
    assert lane_of_note(families["kick-low-tom"].gm_note).kit_lane == "kick"


def test_the_general_midi_sounds_keep_their_general_midi_note():
    """The sounds General MIDI has are written with its note (a DAW plays them right); the extension notes 88 to 94
    sound in the app as their stand-in."""
    assert sound_for("conga-open", 1).gm_note == 63 and sound_for("conga-open", 2).gm_note == 64
    assert sound_for("cowbell").gm_note == 56 and sound_for("kick").gm_note == 36
    for sound in load_sounds():
        if sound.gm_note >= 88:
            assert sound.playback_note < 88, sound.class_name
        else:
            assert sound.playback_note == sound.gm_note, sound.class_name
    assert playback_note(90) == 41 and playback_note(63) == 63


def test_the_unnamed_lanes_have_their_notes_and_go_last():
    assert unknown_lane_note(1) == UNKNOWN_FIRST_NOTE and unknown_lane_note(UNKNOWN_LANE_COUNT) == 107
    lane = lane_of_note(UNKNOWN_FIRST_NOTE + 2)
    assert (lane.id, lane.number, lane.is_unknown) == ("percussion-3", 3, True)
    assert lane_order(lane) > max(lane_order(known) for known in load_lanes())
    assert lane_order(unknown_lane(1)) < lane_order(unknown_lane(2))
    assert len({playback_note(UNKNOWN_FIRST_NOTE + index) for index in range(UNKNOWN_LANE_COUNT)}) == 12
    with pytest.raises(ValueError):
        unknown_lane_note(UNKNOWN_LANE_COUNT + 1)


def test_a_foreign_note_has_no_lane_and_an_unknown_class_fails():
    assert lane_of_note(20) is None
    with pytest.raises(KeyError):
        sound_for("didgeridoo")


def test_lanes_with_several_drums_count_them_and_the_nearest_drum_stands_in():
    assert drum_count("conga-open") == 2 and drum_count("tom") == 3 and drum_count("cowbell") == 1
    assert sound_for("tom", 7).gm_note == sound_for("tom", 3).gm_note


def test_the_classes_follow_the_table_without_repeats():
    classes = sound_classes()
    assert len(classes) == len(set(classes)) == 33
    assert classes[0] == load_sounds()[0].class_name


def test_notes_of_the_unnamed_lanes_are_refused_in_the_table(monkeypatch, tmp_path):
    table = {"lane": [{"id": "congas", "name": "Congas"}],
             "sound": [{"class": "conga-open", "lane": "congas", "gm_note": UNKNOWN_FIRST_NOTE}]}
    monkeypatch.setattr(percussion_sounds, "read_data_file", lambda _name: table)
    percussion_sounds.load_lanes.cache_clear()
    percussion_sounds.load_sounds.cache_clear()
    try:
        with pytest.raises(percussion_sounds.InstrumentDataError):
            load_sounds()
    finally:
        percussion_sounds.load_lanes.cache_clear()
        percussion_sounds.load_sounds.cache_clear()
