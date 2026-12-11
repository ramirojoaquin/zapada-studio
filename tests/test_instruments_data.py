"""Las 75 fichas cargan y cumplen el formato: rango, transposición, fuente y licencia; y el validador rechaza lo
roto."""
import shutil
from pathlib import Path

import pytest

from zapada.instruments.catalog import DATA_DIRECTORY, load_catalog
from zapada.instruments.model import FAMILIES, TRANSPOSITION_VALUES, InstrumentDataError
from zapada.instruments.notes import parse_note
from zapada.transcription.track_transcription import filter_range
from zapada.works.multitrack import DRAWING_GUITAR, DRAWING_MELODIC, instrument_drawing

CATALOG = load_catalog()


def test_catalogo_tiene_las_75_fichas_con_sus_3_genericos():
    assert len(CATALOG.instruments) == 75
    assert [instrument.id for instrument in CATALOG.by_family("generic")] == ["staff", "tablature", "roll"]


def test_cada_familia_tiene_fichas():
    for family in FAMILIES:
        assert CATALOG.by_family(family), family


@pytest.mark.parametrize("instrument", CATALOG.instruments, ids=lambda instrument: instrument.id)
def test_cada_ficha_tiene_rango_transposicion_fuente_y_licencia(instrument):
    assert instrument.transposition in TRANSPOSITION_VALUES
    if instrument.is_pitched:
        assert 0 <= instrument.range_low <= instrument.range_high <= 127
        assert any("range" in source.covers for source in instrument.sources)
    assert instrument.sources
    for source in instrument.sources:
        assert source.name.strip()
        assert source.license.strip()
        assert source.url.strip()
    assert instrument.icon == f"assets/instruments/{instrument.id}.svg"


def test_las_fichas_con_digitacion_quedan_para_revision_de_un_musico():
    for instrument in CATALOG.instruments:
        if instrument.family in ("brass", "harmonica", "bowed", "fretted"):
            assert instrument.musician_review, instrument.id


def test_los_datos_de_cuerdas_tienen_afinacion_y_cubren_la_ficha():
    guitar = CATALOG.get("guitar")
    assert guitar.strings == (40, 45, 50, 55, 59, 64)
    assert [tuning.name for tuning in guitar.tunings] == ["Estándar", "Drop D"]
    assert CATALOG.get("fretless-bass").frets == 0


def test_el_bandoneon_tiene_rango_de_su_disposicion():
    bandoneon = CATALOG.get("bandoneon")
    assert bandoneon.layout == "bandoneon_142"
    assert (bandoneon.range_low, bandoneon.range_high) == (36, 95)


def _copy_data(tmp_path: Path) -> Path:
    target = tmp_path / "data"
    shutil.copytree(DATA_DIRECTORY, target)
    return target


def _replace_in_family(data: Path, family: str, old: str, new: str) -> None:
    path = data / f"{family}.toml"
    text = path.read_text(encoding="utf-8")
    assert old in text, old
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def test_rechaza_una_ficha_sin_fuente(tmp_path):
    data = _copy_data(tmp_path)
    text = (data / "keyboard.toml").read_text(encoding="utf-8")
    cut = text.index("[[instrument.source]]", text.index('id = "piano"'))
    end = text.index("[[instrument]]", cut)
    (data / "keyboard.toml").write_text(text[:cut] + text[end:], encoding="utf-8")
    with pytest.raises(InstrumentDataError, match="piano"):
        load_catalog.__wrapped__(data)


def test_rechaza_una_transposicion_que_no_existe(tmp_path):
    data = _copy_data(tmp_path)
    _replace_in_family(data, "woodwind", "transposition = -2", "transposition = -5")
    with pytest.raises(InstrumentDataError, match="transposición no reconocida"):
        load_catalog.__wrapped__(data)


def test_rechaza_una_nota_mal_escrita(tmp_path):
    data = _copy_data(tmp_path)
    _replace_in_family(data, "keyboard", 'range_low = "A0"', 'range_low = "H0"')
    with pytest.raises(InstrumentDataError, match="nota no válida"):
        load_catalog.__wrapped__(data)


def test_rechaza_una_familia_que_no_coincide_con_el_archivo(tmp_path):
    data = _copy_data(tmp_path)
    _replace_in_family(data, "keyboard", 'family = "keyboard"', 'family = "voice"')
    with pytest.raises(InstrumentDataError, match="no coincide con el archivo"):
        load_catalog.__wrapped__(data)


def test_rechaza_ids_repetidos(tmp_path):
    data = _copy_data(tmp_path)
    _replace_in_family(data, "keyboard", 'id = "organ"', 'id = "piano"')
    _replace_in_family(data, "keyboard", 'icon = "assets/instruments/organ.svg"',
                       'icon = "assets/instruments/piano.svg"')
    with pytest.raises(InstrumentDataError, match="repetidos"):
        load_catalog.__wrapped__(data)


def test_rechaza_un_campo_sin_fuente_que_lo_cubra(tmp_path):
    data = _copy_data(tmp_path)
    _replace_in_family(data, "fretted", "frets = 19", "frets = 19\nharmonic_base = \"E2\"")
    with pytest.raises(InstrumentDataError, match="ningún fuente cubre"):
        load_catalog.__wrapped__(data)


def test_el_gatillo_del_corno_doble_solo_va_en_un_metal_con_pistones(tmp_path):
    data = _copy_data(tmp_path)
    _replace_in_family(data, "brass", "slide_positions = 7", 'slide_positions = 7\ntrigger_base = "Bb3"')
    with pytest.raises(InstrumentDataError, match="trigger_base"):
        load_catalog.__wrapped__(data)


def test_el_corno_doble_tiene_su_gatillo_en_la_ficha():
    horn = CATALOG.get("french-horn")
    assert horn.trigger_base is not None and horn.harmonic_base is not None


@pytest.mark.parametrize(("instrument_id", "lowest", "standard_lowest", "drawing"), [
    ("guitar", "D2", "E2", DRAWING_GUITAR), ("guitar-12-string", "D2", "E2", DRAWING_GUITAR),
    ("guitar-7-string", "A1", "B1", DRAWING_MELODIC), ("bass-4-string", "D1", "E1", DRAWING_MELODIC),
    ("fretless-bass", "D1", "E1", DRAWING_MELODIC), ("bass-5-string", "A0", "B0", DRAWING_MELODIC),
    ("bass-6-string", "A0", "B0", DRAWING_MELODIC),
])
def test_las_cuerdas_graves_admiten_un_tono_abajo_sin_cambiar_la_afinacion_estandar(
        instrument_id, lowest, standard_lowest, drawing):
    """Una guitarra en Drop D o un bajo con el Re grave tocan un tono abajo de su cuerda más grave estándar: el rango
    lo admite (la transcripción no descarta esas notas), la primera afinación (la que muestran los visores) sigue
    siendo la estándar y el carril de la guitarra se sigue dibujando como guitarra."""
    instrument = CATALOG.get(instrument_id)
    assert instrument.range_low == parse_note(lowest)
    assert instrument.tunings[0].name == "Estándar" and min(instrument.strings) == parse_note(standard_lowest)
    assert all(min(tuning.strings) >= instrument.range_low for tuning in instrument.tunings)
    notes = [{"pitch": instrument.range_low, "start": 0.0, "end": 1.0, "velocity": 80},
             {"pitch": instrument.range_low - 1, "start": 1.0, "end": 2.0, "velocity": 80}]
    kept, dropped = filter_range(notes, instrument.range_low, instrument.range_high)
    assert [note["pitch"] for note in kept] == [instrument.range_low] and dropped == 1
    assert instrument_drawing(instrument_id) == drawing
