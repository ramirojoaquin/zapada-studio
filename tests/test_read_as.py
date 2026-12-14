"""Logic of the "View as" picker and its field in view.json."""
from __future__ import annotations

import pytest

from zapada.app.viewers.viewer_catalog import READ_AS_GROUPS, is_read_as_instrument, read_as_groups, read_as_viewer
from zapada.works.view_state import ViewSettings, ViewStateError, build_view_document, parse_view_document


def test_the_groups_gather_the_pitched_instruments_by_family():
    groups = {group.group: {instrument.id for instrument in group.instruments} for group in read_as_groups()}
    assert tuple(groups) == tuple(group for group, _ in READ_AS_GROUPS)
    assert {"flute", "clarinet-bb", "alto-sax", "diatonic-harmonica"} <= groups["winds"]
    assert {"violin", "guitar", "ukulele"} <= groups["strings"]
    assert {"trumpet-bb", "trombone-tenor"} == {"trumpet-bb", "trombone-tenor"} & groups["brass"]
    assert "piano" in groups["keyboards"] and "marimba" in groups["keyboards"]
    assert "drum-kit" not in {instrument for ids in groups.values() for instrument in ids}
    assert all(is_read_as_instrument(instrument) for ids in groups.values() for instrument in ids)
    assert not is_read_as_instrument("drum-kit") and not is_read_as_instrument("nothing")


@pytest.mark.parametrize(("instrument_id", "viewer"), [
    ("flute", "woodwind"), ("alto-sax", "woodwind"), ("violin", "violin"), ("guitar", "guitar"),
    ("trumpet-bb", "valves"), ("piano", "piano"), ("soprano", "voice")])
def test_an_instrument_is_read_in_its_own_viewer(instrument_id, viewer):
    assert read_as_viewer(instrument_id) == viewer


def test_read_as_is_saved_and_read_back():
    document = build_view_document(ViewSettings(read_as={"other": "flute"}))
    assert document["stage"]["read_as"] == {"other": "flute"}
    assert parse_view_document(document).read_as == {"other": "flute"}
    assert parse_view_document({"version": document["version"]}).read_as == {}


@pytest.mark.parametrize("value", ["flute", {"other": 3}, {"": "flute"}, {"other": ""}])
def test_a_wrong_read_as_is_refused(value):
    document = build_view_document(ViewSettings())
    document["stage"]["read_as"] = value
    with pytest.raises(ViewStateError):
        parse_view_document(document)
