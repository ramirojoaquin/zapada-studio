"""The suggested name of a track, with real clicks: the card of the Tracks panel asks "Name it ...?" and Yes, No and
Choose another decide it, for a family track (Winds heard as a saxophone) and for an instrument track heard as another
instrument (an Organ heard as a synthesizer). Yes goes by the same path as answering a doubt (the unit takes the name
and the catalog entry), so the sheet follows; nothing is renamed before the user answers."""
from __future__ import annotations

import json

import pytest
from curated_work import as_leaf, curation_payload, read_decisions
from mix_work import make_mix_work
from test_curation_palette_e2e import SECONDS, TONES, open_work, window, with_open_palette  # noqa: F401
from test_grouping_settings_e2e import is_whole_card_in_view
from test_mix_integration_e2e import open_tracks_panel
from test_mix_ui_e2e import click

from zapada.separation.curated_tracks import read_curated_tracks
from zapada.works.parts import available_parts
from zapada.works.work import WorkPaths

pytestmark = pytest.mark.usefixtures("english", "process_pool")


def write_suggestion(paths: WorkPaths, head: str = "saxophone", confidence: float = 0.91) -> None:
    """The Woodwinds of the band work stay as a whole track and the track classifier heard a saxophone in it."""
    payload = curation_payload(with_question=False)
    payload["units"][0] = {**as_leaf(payload["units"][0]), "suggestion": {"head": head, "confidence": confidence}}
    paths.curation_file.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def write_organ_suggestion(paths: WorkPaths) -> None:
    """The Organ of the band work sounds like a synthesizer to the track classifier."""
    payload = curation_payload(with_question=False)
    organ = next(unit for unit in payload["units"] if unit["key"] == "other/organ")
    organ["suggestion"] = {"head": "synth", "confidence": 0.95}
    paths.curation_file.write_text(json.dumps(payload, indent=2), encoding="utf-8")


@pytest.fixture
def suggested(tmp_path) -> WorkPaths:
    paths = make_mix_work(tmp_path / "band", seconds=SECONDS, tones=TONES, work_id="band-suggested")
    from curated_work import write_curation

    write_curation(paths, SECONDS, with_question=False)
    write_suggestion(paths)
    return paths


def open_section(qtbot, window, paths):
    open_work(qtbot, window, paths.root)
    open_tracks_panel(window)
    return window.work_view.mix.panel.curation_section


def test_the_card_asks_before_renaming_anything(qtbot, window, suggested):
    section = open_section(qtbot, window, suggested)
    card = section.cards["other/woodwind"]
    assert card.title_label.text() == "Woodwinds"
    assert card.question_label.text() == "It sounds like: Saxophone. Name this track Saxophone?"
    assert [button.text() for button in (card.yes_button, card.no_button, card.other_button)] == [
        "Yes", "No", "Choose another"]
    assert not card.other_widget.isVisible()
    assert read_decisions(suggested.root) == []


def test_yes_names_the_track_and_the_sheet_follows(qtbot, window, suggested):
    section = open_section(qtbot, window, suggested)
    click(section.cards["other/woodwind"].yes_button)
    answer = next(item for item in read_decisions(suggested.root) if item["action"] == "answer")
    assert (answer["key"], answer["choice"], answer["instrument"]) == ("other/woodwind", "Saxophone", "alto-sax")
    unit = read_curated_tracks(suggested.curation_file).unit("other/woodwind")
    assert (unit.name, unit.instrument, unit.suggestion) == ("Saxophone", "alto-sax", None)
    assert "other/woodwind" not in section.cards
    assert window.work_view.mix.panel.rows["other/woodwind"].node.unit.name == "Saxophone"
    part = next(part for part in available_parts(suggested.root) if part.track == "other/woodwind")
    assert (part.instrument, part.suggested_instrument) == ("alto-sax", "alto-sax")


def test_no_keeps_the_family_name_and_does_not_ask_again(qtbot, window, suggested):
    section = open_section(qtbot, window, suggested)
    click(section.cards["other/woodwind"].no_button)
    assert [item["action"] for item in read_decisions(suggested.root)] == ["decline"]
    unit = read_curated_tracks(suggested.curation_file).unit("other/woodwind")
    assert (unit.name, unit.suggestion) == ("Woodwinds", None)
    assert "other/woodwind" not in section.cards


def test_choose_another_lists_the_family_and_answers_with_the_pick(qtbot, window, suggested):
    section = open_section(qtbot, window, suggested)
    card = section.cards["other/woodwind"]
    click(card.other_button)
    assert card.other_widget.isVisible()
    assert {"flute", "saxophone", "clarinet"} <= set(card.other_buttons)
    click(card.other_buttons["clarinet"])
    answer = next(item for item in read_decisions(suggested.root) if item["action"] == "answer")
    assert (answer["choice"], answer["instrument"]) == ("Clarinet", "clarinet-bb")


def test_the_palette_offers_the_suggestion_too(qtbot, window, suggested):
    open_section(qtbot, window, suggested)
    shown: list[str] = []
    with_open_palette(window, lambda palette: shown.extend(entry.label for entry in palette.model.entries))
    assert "Woodwinds: it is Saxophone" in shown and "Woodwinds: it is not Saxophone" in shown


@pytest.fixture
def organ_suggested(tmp_path) -> WorkPaths:
    paths = make_mix_work(tmp_path / "band", seconds=SECONDS, tones=TONES, work_id="band-organ-suggested")
    from curated_work import write_curation

    write_curation(paths, SECONDS, with_question=False)
    write_organ_suggestion(paths)
    return paths


def test_an_instrument_track_heard_as_another_is_asked_too(qtbot, window, organ_suggested):
    section = open_section(qtbot, window, organ_suggested)
    card = section.cards["other/organ"]
    assert card.title_label.text() == "Organ"
    assert card.question_label.text() == "It sounds like: Synthesizer. Name this track Synthesizer?"
    assert card.no_button.toolTip() == "Keep the current name"
    click(card.other_button)
    assert set(card.other_buttons) == {"piano", "digital-piano", "organ", "harpsichord", "synth"}
    click(card.no_button)
    unit = read_curated_tracks(organ_suggested.curation_file).unit("other/organ")
    assert (unit.name, unit.suggestion) == ("Organ", None)
    assert [item["action"] for item in read_decisions(organ_suggested.root)] == ["decline"]


def test_on_a_small_screen_the_list_scrolls_to_the_first_suggested_name(qtbot, window, organ_suggested):
    """With no split question, a suggested name is the first question: when it appears below the rows the list scrolls
    once so that its whole card, with its buttons, is in view (a short window: the rows fill the list)."""
    window.resize(1366, 560)
    section = open_section(qtbot, window, organ_suggested)
    card = section.cards["other/organ"]
    assert section.split_question_card is None and section.first_question_card() is card
    qtbot.waitUntil(lambda: is_whole_card_in_view(card), timeout=3000)
