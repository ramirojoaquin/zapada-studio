"""Catálogo de visores (VIS-04): el nativo de cada parte, "leer en otro instrumento" con el motivo de lo que no
sirve, la parte del usuario y el visor que se suma al dividir."""
from zapada.app.viewers.viewer_catalog import (
    REASON_ALREADY_SHOWN,
    REASON_NEEDS_HITS,
    REASON_NEEDS_PITCHES,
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
from zapada.works.view_state import StageSlot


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
    # VIS-24: las láminas en el teclado; la percusión sin altura que no es la batería, en el rollo.
    assert native_viewer("marimba") == "piano" and native_viewer("glockenspiel") == "piano"
    assert native_viewer("congas") == "roll" and native_viewer("cajon") == "roll"
    assert native_viewer("roll") == "roll" and native_viewer("instrumento-que-no-existe") == "roll"
    assert native_viewer("synthesizer") == "piano"


def test_winds_and_bellows_have_their_fingering_viewer():
    """F9b: las maderas en Llaves, los metales en Pistones o Vara, la armónica y el bandoneón en el suyo."""
    assert native_viewer("alto-sax") == "woodwind" and native_viewer("oboe") == "woodwind"
    assert native_viewer("trumpet-bb") == "valves" and native_viewer("tuba") == "valves"
    assert native_viewer("trombone-tenor") == "slide" and native_viewer("bass-trombone") == "slide"
    assert native_viewer("diatonic-harmonica") == "harmonica"
    assert native_viewer("bandoneon") == "bandoneon" and native_viewer("piano-accordion") == "piano"


def test_the_sax_melody_reads_in_tablature_and_the_drums_do_not():
    """La aceptación de VIS-04: el saxo en la tablatura de guitarra; el visor de batería, gris con su motivo; la
    batería, en su visor y en el rollo, y los visores con altura grises para ella."""
    saxo = viewer_choices("alto-sax")
    assert saxo[0].viewer == "woodwind" and saxo[0].is_native
    assert [choice.viewer for choice in saxo[1:]] == ["piano", "staff", "roll", "tablature", "guitar", "bass-4-string",
                                                      "ukulele", "violin", "valves", "slide", "harmonica", "bandoneon",
                                                      "button-accordion",
                                                      "drum-kit", "voice", "karaoke"]
    assert {choice.viewer for choice in saxo if not choice.is_available} == {"drum-kit"}
    assert {choice.viewer: choice for choice in saxo}["drum-kit"].reason == REASON_NEEDS_HITS
    bateria = {choice.viewer: choice for choice in viewer_choices("drum-kit")}
    assert bateria["drum-kit"].is_native and bateria["drum-kit"].is_available
    assert bateria["roll"].is_available and bateria["karaoke"].is_available
    for viewer in ("piano", "staff", "tablature", "guitar", "bass-4-string", "ukulele", "violin", "woodwind", "valves",
                   "slide", "harmonica", "bandoneon", "voice"):
        assert bateria[viewer].reason == REASON_NEEDS_PITCHES and not bateria[viewer].is_available
    assert viewer_block_reason("roll", "drum-kit") == ""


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
    """VIS-10, VIS-13, VIS-19, VIS-21 y VIS-24: el grupo sale de la ficha, sin una lista de ids."""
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
    # Una elegida de otro grupo no vale: queda la de la parte.
    assert string_viewer_instrument("ukulele", "charango", "guitar").id == "charango"
