"""Catálogo de visores (VIS-04): el nativo de cada parte, "leer en otro instrumento" con el motivo de lo que no
sirve, la parte del usuario y el visor que se suma al dividir."""
from zapada.app.view_state import StageSlot
from zapada.app.viewer_catalog import (
    REASON_ALREADY_SHOWN, REASON_NEEDS_HITS, REASON_NEEDS_PITCHES, is_main_part, native_viewer, resolve_part,
    split_viewer, tablature_instrument, user_track, viewer_block_reason, viewer_choices,
)
from zapada.parts import Part


def part(track: str, instrument: str, has_notes: bool = True) -> Part:
    return Part(track, instrument, instrument, f"track-{track}", has_notes, True, "", "transcribe-track")


PARTS = [part("piano", "piano"), part("bass", "bass-4-string"), part("drums", "drum-kit", has_notes=False),
         part("other", "alto-sax")]


def test_cada_familia_tiene_su_visor_nativo():
    assert native_viewer("piano") == "piano"
    assert native_viewer("guitar") == "tablature" and native_viewer("bass-4-string") == "tablature"
    assert native_viewer("alto-sax") == "staff" and native_viewer("tenor") == "voice"
    assert native_viewer("drum-kit") == "drum-kit"
    assert native_viewer("roll") == "roll" and native_viewer("instrumento-que-no-existe") == "roll"
    assert native_viewer("synthesizer") == "piano"


def test_la_melodia_del_saxo_se_lee_en_tablatura_y_la_bateria_no():
    """La aceptación de VIS-04: el saxo en la tablatura de guitarra; el visor de batería, gris con su motivo; la
    batería, en su visor y en el rollo, y los visores con altura grises para ella."""
    saxo = viewer_choices("alto-sax")
    assert saxo[0].viewer == "staff" and saxo[0].is_native
    assert [choice.viewer for choice in saxo[1:]] == ["piano", "roll", "tablature", "drum-kit", "voice", "karaoke"]
    assert {choice.viewer for choice in saxo if not choice.is_available} == {"drum-kit"}
    assert {choice.viewer: choice for choice in saxo}["drum-kit"].reason == REASON_NEEDS_HITS
    bateria = {choice.viewer: choice for choice in viewer_choices("drum-kit")}
    assert bateria["drum-kit"].is_native and bateria["drum-kit"].is_available
    assert bateria["roll"].is_available and bateria["karaoke"].is_available
    for viewer in ("piano", "staff", "tablature", "voice"):
        assert bateria[viewer].reason == REASON_NEEDS_PITCHES and not bateria[viewer].is_available
    assert viewer_block_reason("roll", "drum-kit") == ""


def test_un_visor_que_ya_esta_en_el_otro_lugar_sale_apagado():
    choices = {choice.viewer: choice for choice in viewer_choices("piano", shown_elsewhere=("staff",))}
    assert choices["staff"].reason == REASON_ALREADY_SHOWN
    assert choices["piano"].is_available


def test_la_parte_del_usuario_es_la_de_yo_toco_o_el_piano():
    assert user_track(PARTS, "bass") == "bass"
    assert user_track(PARTS, None) == "piano"
    assert user_track(PARTS, "vocals") == "piano"
    assert user_track([part("bass", "bass-4-string")], None) == "bass"
    assert resolve_part(PARTS, StageSlot("tablature"), "bass").track == "bass"
    assert resolve_part(PARTS, StageSlot("roll", "drums"), "bass").track == "drums"
    assert resolve_part(PARTS, StageSlot("roll", "vocals"), None) is None


def test_piano_y_mezcla_se_leen_de_las_fuentes_de_la_obra():
    assert is_main_part(PARTS[0]) and is_main_part(None)
    assert is_main_part(part("mix", "piano"))
    assert not is_main_part(PARTS[1])


def test_dividir_suma_el_pentagrama_junto_al_piano():
    assert split_viewer((StageSlot("piano"),)) == "staff"
    assert split_viewer((StageSlot("staff"),)) == "piano"
    assert split_viewer(()) == "piano"
    assert split_viewer((StageSlot("piano"), StageSlot("staff"))) == "roll"


def test_la_tablatura_lee_con_la_ficha_de_la_parte_o_con_la_guitarra():
    assert tablature_instrument("bass-4-string").id == "bass-4-string"
    assert tablature_instrument("ukulele").id == "ukulele"
    assert tablature_instrument("alto-sax").id == "guitar"
    assert tablature_instrument("violin").id == "guitar"
