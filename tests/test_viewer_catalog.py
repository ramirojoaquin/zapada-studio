"""Viewer catalog: the native one of each part, "read on another instrument" with the reason for what does not
work, the user's part and the viewer that is added when splitting."""
from dataclasses import replace

from zapada.app.viewers.viewer_catalog import (
    REASON_ALREADY_SHOWN,
    REASON_NEEDS_HITS,
    REASON_NEEDS_PITCHES,
    default_slots,
    find_instrument,
    is_main_part,
    native_viewer,
    resolve_part,
    split_viewer,
    string_viewer_instrument,
    string_viewer_instruments,
    string_viewer_of,
    tablature_instrument,
    user_track,
    viewer_block_reason,
    viewer_choices,
)
from zapada.works.parts import Part
from zapada.works.view_state import DEFAULT_STAGE_SLOTS, StageSlot


def part(track: str, instrument: str, has_notes: bool = True) -> Part:
    return Part(track=track, suggested_instrument=instrument, instrument=instrument, notes_source=f"track-{track}",
                has_notes=has_notes, reason="", stage="transcribe-track")


PARTS = [part("piano", "piano"), part("bass", "bass-4-string"), part("drums", "drum-kit", has_notes=False),
         part("other", "alto-sax")]


def test_each_family_has_its_native_viewer():
    assert native_viewer("piano") == "piano"
    assert native_viewer("guitar") == "guitar" and native_viewer("bass-4-string") == "bass-4-string"
    assert native_viewer("tenor") == "voice" and native_viewer("choir") == "voice"
    assert native_viewer("drum-kit") == "drum-kit"
    # the mallets on the keyboard; unpitched percussion that is not the drums, on the roll.
    assert native_viewer("marimba") == "piano" and native_viewer("glockenspiel") == "piano"
    assert native_viewer("congas") == "roll" and native_viewer("cajon") == "roll"
    assert native_viewer("roll") == "roll" and native_viewer("instrument-that-does-not-exist") == "roll"
    assert native_viewer("synthesizer") == "piano"


def test_winds_and_bellows_have_their_fingering_viewer():
    """Fingering viewers: the woodwinds in Keys, the brass in Valves or Slide, the harmonica, the bandoneon and the
    accordions in their own (the Stradella bass in the piano accordion, which draws both hands)."""
    assert native_viewer("alto-sax") == "woodwind" and native_viewer("oboe") == "woodwind"
    assert native_viewer("trumpet-bb") == "valves" and native_viewer("tuba") == "valves"
    assert native_viewer("trombone-tenor") == "slide" and native_viewer("bass-trombone") == "slide"
    assert native_viewer("diatonic-harmonica") == "harmonica"
    assert native_viewer("bandoneon") == "bandoneon" and native_viewer("piano-accordion") == "piano-accordion"
    assert native_viewer("stradella-accordion") == "piano-accordion"
    assert native_viewer("button-accordion") == "button-accordion"


def test_the_sax_melody_reads_in_tablature_and_the_drums_do_not():
    """The acceptance: the sax on the guitar tablature; the drum viewer, grayed out with its reason; the
    drums, in their viewer and on the roll, and the pitched viewers grayed out for them."""
    sax = viewer_choices("alto-sax")
    assert sax[0].viewer == "woodwind" and sax[0].is_native
    assert [choice.viewer for choice in sax[1:]] == ["piano", "staff", "roll", "tablature", "guitar", "bass-4-string",
                                                      "ukulele", "violin", "valves", "slide", "harmonica", "bandoneon",
                                                      "button-accordion", "piano-accordion",
                                                      "drum-kit", "percussion", "voice", "karaoke"]
    assert {choice.viewer for choice in sax if not choice.is_available} == {"drum-kit", "percussion"}
    assert {choice.viewer: choice for choice in sax}["drum-kit"].reason == REASON_NEEDS_HITS
    drums = {choice.viewer: choice for choice in viewer_choices("drum-kit")}
    assert drums["drum-kit"].is_native and drums["drum-kit"].is_available
    assert drums["roll"].is_available and drums["karaoke"].is_available
    for viewer in ("piano", "staff", "tablature", "guitar", "bass-4-string", "ukulele", "violin", "woodwind", "valves",
                   "slide", "harmonica", "bandoneon", "piano-accordion", "voice"):
        assert drums[viewer].reason == REASON_NEEDS_PITCHES and not drums[viewer].is_available
    assert viewer_block_reason("roll", "drum-kit") == ""


def test_percussion_opens_in_its_lanes_and_a_drum_kit_can_switch_to_them():
    """The percussion that is not a kit opens in the percussion viewer; the kit keeps the drums one and can be shown
    in the percussion lanes too; neither reads on the pitched viewers."""
    percussion = {choice.viewer: choice for choice in viewer_choices("percussion")}
    assert native_viewer("percussion") == "percussion" and percussion["percussion"].is_native
    assert percussion["drum-kit"].is_available and percussion["roll"].is_available
    assert percussion["piano"].reason == REASON_NEEDS_PITCHES
    kit = {choice.viewer: choice for choice in viewer_choices("drum-kit")}
    assert native_viewer("drum-kit") == "drum-kit" and kit["percussion"].is_available


def test_a_viewer_already_in_the_other_slot_shows_disabled():
    choices = {choice.viewer: choice for choice in viewer_choices("piano", shown_elsewhere=("staff",))}
    assert choices["staff"].reason == REASON_ALREADY_SHOWN
    assert choices["piano"].is_available


def test_the_user_part_is_the_i_play_one_or_the_piano():
    assert user_track(PARTS, "bass") == "bass"
    assert user_track(PARTS, None) == "piano"
    assert user_track(PARTS, "vocals") == "piano"
    assert user_track([part("bass", "bass-4-string")], None) == "bass"
    assert resolve_part(PARTS, StageSlot("tablature"), "bass").track == "bass"
    assert resolve_part(PARTS, StageSlot("roll", "drums"), "bass").track == "drums"
    assert resolve_part(PARTS, StageSlot("roll", "vocals"), None) is None


def test_piano_and_mix_read_from_the_work_sources():
    assert is_main_part(PARTS[0]) and is_main_part(None)
    assert is_main_part(part("mix", "piano"))
    assert not is_main_part(PARTS[1])


def test_splitting_adds_the_staff_beside_the_piano():
    assert split_viewer((StageSlot("piano"),)) == "staff"
    assert split_viewer((StageSlot("staff"),)) == "piano"
    assert split_viewer(()) == "piano"
    assert split_viewer((StageSlot("piano"), StageSlot("staff"))) == "roll"


def test_the_tablature_reads_with_the_part_instrument_or_the_guitar():
    assert tablature_instrument("bass-4-string").id == "bass-4-string"
    assert tablature_instrument("ukulele").id == "ukulele"
    assert tablature_instrument("alto-sax").id == "guitar"
    assert tablature_instrument("violin").id == "guitar"


def test_each_string_instrument_goes_to_its_viewer():
    """the group comes from the profile, without a list of ids."""
    groups = {viewer: [instrument.id for instrument in string_viewer_instruments(viewer)]
              for viewer in ("guitar", "bass-4-string", "ukulele", "violin")}
    assert groups["guitar"] == ["guitar", "guitar-7-string", "guitar-12-string"]
    assert groups["bass-4-string"] == ["bass-4-string", "bass-5-string", "bass-6-string", "fretless-bass"]
    assert set(groups["ukulele"]) >= {"ukulele", "baritone-ukulele", "mandolin", "banjo-5-string", "charango",
                                      "cuatro", "irish-bouzouki", "cavaquinho"}
    assert groups["violin"] == ["violin", "viola", "cello", "double-bass"]
    for viewer, instruments in groups.items():
        assert all(native_viewer(instrument) == viewer for instrument in instruments)
    assert string_viewer_of(find_instrument("alto-sax")) == ""


def test_the_instrument_of_a_string_viewer():
    assert string_viewer_instrument("bass-4-string", "bass-5-string").id == "bass-5-string"
    assert string_viewer_instrument("bass-4-string", "alto-sax").id == "bass-4-string"
    assert string_viewer_instrument("violin", "violin", "cello").id == "cello"
    # One chosen from another group does not count: the part's own remains.
    assert string_viewer_instrument("ukulele", "charango", "guitar").id == "charango"


def test_a_solo_instrument_is_the_users_part_and_opens_on_its_own_viewer():
    guitar = replace(part("guitar", "guitar"), is_solo=True)
    bass = part("bass", "bass-4-string")
    assert user_track([bass, guitar], None) == "guitar"
    assert user_track([bass, guitar], "bass") == "bass"
    assert default_slots([bass, guitar]) == (StageSlot(native_viewer("guitar"), "guitar"),)
    assert default_slots([bass, part("guitar", "guitar")]) == DEFAULT_STAGE_SLOTS
    assert default_slots([replace(part("piano", "piano"), is_solo=True)]) == DEFAULT_STAGE_SLOTS
