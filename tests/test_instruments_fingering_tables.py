"""Tablas de digitación de maderas: consistencia de cada tabla (sin huecos, llaves del diagrama, principales distintas
por registro, octava del saxo y duodécima del clarinete), búsqueda por altura real y rechazo de tablas rotas."""
import shutil
from pathlib import Path

import pytest

from zapada.instruments.catalog import DATA_DIRECTORY, load_catalog, load_fingering_table
from zapada.instruments.families import ALGORITHM_BY_FAMILY
from zapada.instruments.model import InstrumentDataError
from zapada.instruments.notes import format_note, parse_note
from zapada.instruments.woodwind import woodwind_fingerings

CATALOG = load_catalog()
WOODWINDS = CATALOG.by_family("woodwind")
TABLE_IDS = sorted({instrument.fingering_table for instrument in WOODWINDS})
SAXOPHONE_TABLES = ("saxophone", "baritone-saxophone")
CLARINET_TABLES = ("clarinet", "bass-clarinet")


def _key_set(fingering):
    return (fingering.keys, fingering.half)


@pytest.mark.parametrize("instrument", WOODWINDS, ids=lambda instrument: instrument.id)
def test_each_woodwind_has_its_own_zapada_table_and_is_left_for_review(instrument):
    assert instrument.fingering_table is not None
    assert instrument.musician_review
    sources = [source for source in instrument.sources if "fingering_table" in source.covers]
    assert [source.license for source in sources] == ["GPL-3.0-or-later"]
    assert "Zapada Studio, elaboración propia" in sources[0].name


@pytest.mark.parametrize("instrument", WOODWINDS, ids=lambda instrument: instrument.id)
def test_the_table_fits_in_the_written_range_of_the_instrument(instrument):
    table = load_fingering_table(instrument.fingering_table)
    written_low = instrument.range_low - instrument.transposition
    written_high = instrument.range_high - instrument.transposition
    assert written_low <= table.low <= table.high <= written_high


@pytest.mark.parametrize(
    ("instrument_id", "low", "high"),
    [
        ("soprano-sax", "Bb3", "F#6"), ("alto-sax", "Bb3", "F#6"), ("tenor-sax", "Bb3", "F#6"),
        ("baritone-sax", "A3", "F#6"), ("flute", "C4", "C7"), ("piccolo", "D4", "C7"), ("recorder-soprano", "C4", "D6"),
        ("clarinet-bb", "E3", "C6"), ("bass-clarinet", "Eb3", "C6"), ("quena", "G4", "A6"),
    ],
)
def test_written_range_that_each_table_covers(instrument_id, low, high):
    table = load_fingering_table(CATALOG.get(instrument_id).fingering_table)
    assert (format_note(table.low), format_note(table.high)) == (low, high)


@pytest.mark.parametrize("table_id", TABLE_IDS)
def test_covers_every_semitone_without_gaps_with_a_single_main_one(table_id):
    table = load_fingering_table(table_id)
    for written_midi in range(table.low, table.high + 1):
        options = table.fingerings_for(written_midi)
        assert options, format_note(written_midi)
        assert not options[0].is_alternate
        assert all(option.is_alternate for option in options[1:])
    assert all(table.low <= fingering.written_midi <= table.high for fingering in table.fingerings)


@pytest.mark.parametrize("table_id", TABLE_IDS)
def test_the_used_keys_exist_in_the_diagram(table_id):
    table = load_fingering_table(table_id)
    for fingering in table.fingerings:
        assert fingering.keys | fingering.half <= table.key_ids, format_note(fingering.written_midi)
        assert not fingering.keys & fingering.half
    assert set(table.register_keys) <= table.key_ids


@pytest.mark.parametrize("table_id", TABLE_IDS)
def test_the_diagram_repeats_no_ids_or_positions(table_id):
    table = load_fingering_table(table_id)
    assert len({key.id for key in table.keys}) == len(table.keys)
    assert len({(key.x, key.y) for key in table.keys}) == len(table.keys)
    assert all(key.name.strip() for key in table.keys)


@pytest.mark.parametrize("table_id", TABLE_IDS)
def test_no_main_one_repeats_that_of_another_note_of_the_same_register(table_id):
    table = load_fingering_table(table_id)
    seen = {}
    for written_midi in range(table.low, table.high + 1):
        primary = table.primary(written_midi)
        signature = (primary.register, _key_set(primary))
        assert signature not in seen, f"{format_note(written_midi)} repite a {format_note(seen.get(signature, 0))}"
        seen[signature] = written_midi


@pytest.mark.parametrize("table_id", SAXOPHONE_TABLES)
def test_sax_the_second_octave_repeats_the_first_with_the_octave_key(table_id):
    table = load_fingering_table(table_id)
    for written_midi in range(parse_note("D5"), parse_note("C#6") + 1):
        upper = table.primary(written_midi)
        lower = table.primary(written_midi - 12)
        assert "octave" not in lower.keys
        assert upper.keys == lower.keys | {"octave"}, format_note(written_midi)
        assert upper.half == lower.half
        assert (lower.register, upper.register) == (1, 2)


@pytest.mark.parametrize("table_id", SAXOPHONE_TABLES)
def test_sax_the_b_flat_and_c_alternates_also_go_to_the_octave(table_id):
    table = load_fingering_table(table_id)
    for note in ("Bb4", "C5"):
        lower = {fingering.keys for fingering in table.fingerings_for(parse_note(note))}
        upper = {fingering.keys for fingering in table.fingerings_for(parse_note(note) + 12)}
        assert upper == {keys | {"octave"} for keys in lower}


@pytest.mark.parametrize("table_id", SAXOPHONE_TABLES)
def test_sax_altissimo_by_palm_keys_and_f_sharp(table_id):
    table = load_fingering_table(table_id)
    assert table.primary(parse_note("D6")).keys == {"octave", "palm-d"}
    assert table.primary(parse_note("F6")).keys == {"octave", "palm-d", "palm-eb", "palm-f"}
    assert "high-f-sharp" in table.primary(parse_note("F#6")).keys


@pytest.mark.parametrize("table_id", CLARINET_TABLES)
def test_clarinet_the_clarion_is_the_chalumeau_with_register_at_the_twelfth(table_id):
    table = load_fingering_table(table_id)
    for written_midi in range(parse_note("B4"), parse_note("C6") + 1):
        upper = table.primary(written_midi)
        lower = table.primary(written_midi - 19)
        assert upper.keys == lower.keys | {"register"}, format_note(written_midi)
        assert upper.register == 2


def test_clarinet_has_side_key_alternates():
    table = load_fingering_table("clarinet")
    eb4 = table.fingerings_for(parse_note("Eb4"))
    bb5 = table.fingerings_for(parse_note("Bb5"))
    assert "side-eb-bb" in eb4[0].keys and "sliver" in eb4[1].keys
    assert "side-eb-bb" in bb5[0].keys and "register" in bb5[0].keys
    assert table.primary(parse_note("Bb4")).keys == {"a-key", "register"}


def test_flute_b_flat_with_its_three_common_fingerings():
    labels = [fingering.label for fingering in load_fingering_table("flute").fingerings_for(parse_note("Bb4"))]
    assert labels == ["", "Sib 1 y 1", "Sib de palanca"]


def test_flute_the_second_octave_from_e_to_c_sharp_is_played_by_overblowing():
    table = load_fingering_table("flute")
    for written_midi in range(parse_note("E5"), parse_note("C#6") + 1):
        assert _key_set(table.primary(written_midi)) == _key_set(table.primary(written_midi - 12))
        assert table.primary(written_midi).register == 2


def test_piccolo_inherits_the_flute_without_the_c_foot():
    piccolo = load_fingering_table("piccolo")
    assert {"low-c", "low-c-sharp"}.isdisjoint(piccolo.key_ids)
    assert piccolo.primary(parse_note("D4")).keys == load_fingering_table("flute").primary(parse_note("D4")).keys
    assert piccolo.primary(parse_note("B6")).is_doubtful


def test_baroque_recorder_uses_fork_and_half_thumb():
    table = load_fingering_table("recorder-baroque")
    assert table.primary(parse_note("F4")).keys == {"thumb", "lh1", "lh2", "lh3", "rh1", "rh3", "rh4"}
    assert table.primary(parse_note("C#4")).half == {"rh4"}
    assert table.primary(parse_note("E5")).half == {"thumb"}


def test_english_horn_inherits_the_oboe_without_the_low_b_flat():
    english_horn = load_fingering_table("english-horn")
    oboe = load_fingering_table("oboe")
    assert "low-b-flat" not in english_horn.key_ids
    for written_midi in range(english_horn.low, english_horn.high + 1):
        assert _key_set(english_horn.primary(written_midi)) == _key_set(oboe.primary(written_midi))


def test_oboe_d5_and_e_flat_5_with_half_hole():
    table = load_fingering_table("oboe")
    assert table.primary(parse_note("D5")).half == {"lh1"}
    assert table.primary(parse_note("Eb5")).half == {"lh1"}


def test_the_doubts_are_marked_and_have_text():
    doubtful = [
        fingering for table_id in TABLE_IDS for fingering in load_fingering_table(table_id).fingerings
        if fingering.is_doubtful
    ]
    assert doubtful
    assert all(len(fingering.doubt) > 10 for fingering in doubtful)


def test_alto_sax_looks_up_by_real_pitch():
    alto = CATALOG.get("alto-sax")
    lowest = woodwind_fingerings(alto, parse_note("Db3"))
    assert "low-b-flat" in lowest[0].keys
    assert woodwind_fingerings(alto, parse_note("C3")) == ()


def test_clarinet_in_b_flat_looks_up_the_written_note_a_tone_higher():
    clarinet = CATALOG.get("clarinet-bb")
    assert woodwind_fingerings(clarinet, parse_note("G4"))[0].keys == {"a-key"}
    assert woodwind_fingerings(clarinet, parse_note("F4"))[0].keys == frozenset()


def test_the_woodwind_dispatcher_returns_the_fingering_of_the_adjusted_note():
    tenor = CATALOG.get("tenor-sax")
    ((note,),) = ALGORITHM_BY_FAMILY[tenor.family](tenor, [[parse_note("C3")]])
    sounding, written, _fit, fingerings = note
    assert (sounding, written) == (parse_note("C3"), parse_note("D4"))
    assert fingerings[0].keys == {"lh1", "lh2", "lh3", "rh1", "rh2", "rh3"}


def _copy_data(tmp_path: Path) -> Path:
    target = tmp_path / "data"
    shutil.copytree(DATA_DIRECTORY, target)
    return target


def _replace(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    assert old in text, old
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def test_rejects_a_table_with_a_gap(tmp_path):
    data = _copy_data(tmp_path)
    _replace(data / "fingerings" / "quena.toml", 'note = "A4"', 'note = "Bb4"\nalternate = true')
    with pytest.raises(InstrumentDataError, match="A4 necesita una digitación principal"):
        load_fingering_table.__wrapped__("quena", data)


def test_rejects_a_key_that_is_not_in_the_diagram(tmp_path):
    data = _copy_data(tmp_path)
    _replace(data / "fingerings" / "quena.toml", 'keys = ["thumb"]', 'keys = ["thumb", "rh4"]')
    with pytest.raises(InstrumentDataError, match="no están en el diagrama"):
        load_fingering_table.__wrapped__("quena", data)


def test_rejects_a_child_table_that_uses_a_removed_key(tmp_path):
    data = _copy_data(tmp_path)
    _replace(data / "fingerings" / "english-horn.toml", 'low = "B3"', 'low = "Bb3"')
    with pytest.raises(InstrumentDataError, match="low-b-flat"):
        load_fingering_table.__wrapped__("english-horn", data)


def test_rejects_a_profile_whose_table_goes_out_of_range(tmp_path):
    data = _copy_data(tmp_path)
    _replace(data / "fingerings" / "quena.toml", 'low = "G4"', 'low = "F#4"')
    _replace(data / "fingerings" / "quena.toml", 'note = "G4"',
             'note = "F#4"\nregister = 1\nkeys = []\n\n[[fingering]]\nnote = "G4"')
    with pytest.raises(InstrumentDataError, match="se sale del rango escrito"):
        load_catalog.__wrapped__(data)


def test_rejects_fingering_table_outside_the_woodwinds(tmp_path):
    data = _copy_data(tmp_path)
    _replace(data / "brass.toml", "musician_review = true", 'fingering_table = "flute"\nmusician_review = true')
    with pytest.raises(InstrumentDataError, match="fingering_table solo va en una madera"):
        load_catalog.__wrapped__(data)
