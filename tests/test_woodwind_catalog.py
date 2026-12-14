"""The woodwinds added to the catalog: each has its fingering table, a sound and a name, and its sounding range
matches the written range of the table through its transposition."""
import pytest

from zapada.app.ui import data_names
from zapada.audio.instrument_sounds import INSTRUMENT_SOUNDS
from zapada.instruments.catalog import load_catalog, load_fingering_table

NEW_WOODWINDS = {
    "alto-flute": ("flute", -5),
    "bass-flute": ("flute", -12),
    "clarinet-a": ("clarinet", -3),
    "clarinet-eb": ("clarinet", 3),
    "contrabassoon": ("bassoon", -12),
    "recorder-sopranino": ("recorder-alto", 12),
    "recorder-alto": ("recorder-alto", 0),
    "recorder-tenor": ("recorder-baroque", 0),
}


@pytest.mark.parametrize("instrument_id", NEW_WOODWINDS)
def test_new_woodwind_has_table_transposition_sound_and_name(instrument_id):
    table_id, transposition = NEW_WOODWINDS[instrument_id]
    instrument = next(item for item in load_catalog().by_family("woodwind") if item.id == instrument_id)
    assert (instrument.fingering_table, instrument.transposition) == (table_id, transposition)
    assert instrument_id in INSTRUMENT_SOUNDS
    assert instrument_id in data_names.INSTRUMENT_NAMES
    table = load_fingering_table(table_id)
    assert instrument.range_low - transposition <= table.low
    assert table.high <= instrument.range_high - transposition


def test_alto_recorder_table_is_the_soprano_one_five_semitones_up():
    soprano = load_fingering_table("recorder-baroque")
    alto = load_fingering_table("recorder-alto")
    assert (alto.low, alto.high) == (soprano.low + 5, soprano.high + 5)
    assert [item.keys for item in alto.fingerings] == [item.keys for item in soprano.fingerings]
