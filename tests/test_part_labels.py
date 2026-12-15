"""The name of a part of transcribe-tracks in the progress rows: a curated unit with no catalog instrument carries an
empty instrument and reads by the name of its unit."""
from __future__ import annotations

import pytest

from zapada.app.tasks.step_labels import format_subject, group_label
from zapada.progress import ProgressReporter, parse_line

FAMILY = {"head": "woodwind", "name": "Woodwinds"}
DOUBTFUL = {"head": "keys", "name": "Keyboards (doubtful)"}


def subject(unit: dict | None, instrument: str = "") -> dict:
    return {"kind": "instrument", "items": [instrument], "engine": "basic-pitch", **({"unit": unit} if unit else {})}


@pytest.mark.parametrize(("key", "unit", "expected"), [
    ("other/woodwind", FAMILY, "Woodwinds"),
    ("other/keys", DOUBTFUL, "Keyboards (doubtful)"),
])
def test_a_unit_without_a_catalog_instrument_is_named_by_its_unit(qapp, key, unit, expected):
    assert group_label(f"track:{key}", subject(unit)) == expected
    assert format_subject(subject(unit)) != "Roll"
    assert "Roll" not in format_subject(subject(unit))


def test_two_units_never_share_a_row_name(qapp):
    names = {group_label(f"track:{key}", subject(unit)) for key, unit in
             (("other/woodwind", FAMILY), ("other/keys", DOUBTFUL))}
    assert len(names) == 2


def test_a_unit_with_a_catalog_instrument_keeps_the_instrument_name(qapp):
    assert group_label("track:other/saxophone", subject({"head": "saxophone", "name": "Saxophone"}, "alto-sax")) \
        == "Alto saxophone"


def test_the_subject_event_carries_the_unit_and_rejects_a_malformed_one(capsys):
    ProgressReporter().subject("other/woodwind:transcribe", "instrument", ["roll"], unit=FAMILY)
    line = capsys.readouterr().out.strip()
    assert parse_line(line)["unit"] == FAMILY
    with pytest.raises(Exception, match="subject unit"):
        parse_line(line.replace('"head": "woodwind"', '"head": 3').replace('"head":"woodwind"', '"head":3'))
