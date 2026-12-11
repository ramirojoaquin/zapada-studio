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


def test_catalog_has_the_75_profiles_with_their_3_generic_ones():
    assert len(CATALOG.instruments) == 75
    assert [instrument.id for instrument in CATALOG.by_family("generic")] == ["staff", "tablature", "roll"]


def test_each_family_has_profiles():
    for family in FAMILIES:
        assert CATALOG.by_family(family), family


@pytest.mark.parametrize("instrument", CATALOG.instruments, ids=lambda instrument: instrument.id)
def test_each_profile_has_range_transposition_source_and_license(instrument):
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


def test_the_profiles_with_fingering_are_left_for_a_musician_to_review():
    for instrument in CATALOG.instruments:
        if instrument.family in ("brass", "harmonica", "bowed", "fretted"):
            assert instrument.musician_review, instrument.id


def test_the_string_data_has_tuning_and_covers_the_profile():
    guitar = CATALOG.get("guitar")
    assert guitar.strings == (40, 45, 50, 55, 59, 64)
    assert [tuning.name for tuning in guitar.tunings] == ["Estándar", "Drop D"]
    assert CATALOG.get("fretless-bass").frets == 0


def test_the_bandoneon_has_the_range_of_its_layout():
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


def test_rejects_a_profile_without_a_source(tmp_path):
    data = _copy_data(tmp_path)
    text = (data / "keyboard.toml").read_text(encoding="utf-8")
    cut = text.index("[[instrument.source]]", text.index('id = "piano"'))
    end = text.index("[[instrument]]", cut)
    (data / "keyboard.toml").write_text(text[:cut] + text[end:], encoding="utf-8")
    with pytest.raises(InstrumentDataError, match="piano"):
        load_catalog.__wrapped__(data)


def test_rejects_a_transposition_that_does_not_exist(tmp_path):
    data = _copy_data(tmp_path)
    _replace_in_family(data, "woodwind", "transposition = -2", "transposition = -5")
    with pytest.raises(InstrumentDataError, match="transposición no reconocida"):
        load_catalog.__wrapped__(data)


def test_rejects_a_misspelled_note(tmp_path):
    data = _copy_data(tmp_path)
    _replace_in_family(data, "keyboard", 'range_low = "A0"', 'range_low = "H0"')
    with pytest.raises(InstrumentDataError, match="nota no válida"):
        load_catalog.__wrapped__(data)


def test_rejects_a_family_that_does_not_match_the_file(tmp_path):
    data = _copy_data(tmp_path)
    _replace_in_family(data, "keyboard", 'family = "keyboard"', 'family = "voice"')
    with pytest.raises(InstrumentDataError, match="no coincide con el archivo"):
        load_catalog.__wrapped__(data)


def test_rejects_repeated_ids(tmp_path):
    data = _copy_data(tmp_path)
    _replace_in_family(data, "keyboard", 'id = "organ"', 'id = "piano"')
    _replace_in_family(data, "keyboard", 'icon = "assets/instruments/organ.svg"',
                       'icon = "assets/instruments/piano.svg"')
    with pytest.raises(InstrumentDataError, match="repetidos"):
        load_catalog.__wrapped__(data)


def test_rejects_a_field_without_a_source_covering_it(tmp_path):
    data = _copy_data(tmp_path)
    _replace_in_family(data, "fretted", "frets = 19", "frets = 19\nharmonic_base = \"E2\"")
    with pytest.raises(InstrumentDataError, match="ningún fuente cubre"):
        load_catalog.__wrapped__(data)


def test_the_double_horn_trigger_only_goes_on_a_brass_with_valves(tmp_path):
    data = _copy_data(tmp_path)
    _replace_in_family(data, "brass", "slide_positions = 7", 'slide_positions = 7\ntrigger_base = "Bb3"')
    with pytest.raises(InstrumentDataError, match="trigger_base"):
        load_catalog.__wrapped__(data)


def test_the_double_horn_has_its_trigger_in_the_profile():
    horn = CATALOG.get("french-horn")
    assert horn.trigger_base is not None and horn.harmonic_base is not None


@pytest.mark.parametrize(("instrument_id", "lowest", "standard_lowest", "drawing"), [
    ("guitar", "D2", "E2", DRAWING_GUITAR), ("guitar-12-string", "D2", "E2", DRAWING_GUITAR),
    ("guitar-7-string", "A1", "B1", DRAWING_MELODIC), ("bass-4-string", "D1", "E1", DRAWING_MELODIC),
    ("fretless-bass", "D1", "E1", DRAWING_MELODIC), ("bass-5-string", "A0", "B0", DRAWING_MELODIC),
    ("bass-6-string", "A0", "B0", DRAWING_MELODIC),
])
def test_the_low_strings_allow_a_tone_down_without_changing_the_standard_tuning(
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
