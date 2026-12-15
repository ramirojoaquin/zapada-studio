"""The name of a part of transcribe-tracks in the progress rows: a curated unit with no catalog instrument yet reads by
the name of its unit, never by the `roll` fallback instrument."""
from __future__ import annotations

import pytest

from zapada.app.tasks.step_labels import format_subject, group_label
from zapada.progress import ProgressReporter, parse_line

FAMILY = {"head": "wind", "name": "Winds"}
DOUBTFUL = {"head": "keys", "name": "Keyboards (doubtful)"}


def subject(unit: dict | None, instrument: str = "roll") -> dict:
    return {"kind": "instrument", "items": [instrument], "engine": "basic-pitch", **({"unit": unit} if unit else {})}


@pytest.mark.parametrize(("key", "unit", "expected"), [
    ("other/wind", FAMILY, "Winds"),
    ("other/keys", DOUBTFUL, "Keyboards (doubtful)"),
])
def test_a_unit_without_a_catalog_instrument_is_named_by_its_unit(qapp, key, unit, expected):
    assert group_label(f"track:{key}", subject(unit)) == expected
    assert format_subject(subject(unit)) != "Roll"
    assert "Roll" not in format_subject(subject(unit))


def test_two_units_never_share_a_row_name(qapp):
    names = {group_label(f"track:{key}", subject(unit)) for key, unit in
             (("other/wind", FAMILY), ("other/keys", DOUBTFUL))}
    assert len(names) == 2


def test_a_unit_with_a_catalog_instrument_keeps_the_instrument_name(qapp):
    assert group_label("track:other/saxophone", subject({"head": "saxophone", "name": "Saxophone"}, "alto-sax")) \
        == "Alto saxophone"


def test_the_subject_event_carries_the_unit_and_rejects_a_malformed_one(capsys):
    ProgressReporter().subject("other/wind:transcribe", "instrument", ["roll"], unit=FAMILY)
    line = capsys.readouterr().out.strip()
    assert parse_line(line)["unit"] == FAMILY
    with pytest.raises(Exception, match="subject unit"):
        parse_line(line.replace('"head": "wind"', '"head": 3').replace('"head":"wind"', '"head":3'))
