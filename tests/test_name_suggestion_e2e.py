"""The suggested name of a family track, with real clicks: the card of the Tracks panel asks "Name it ...?" and Yes,
No and Choose another decide it. Yes goes by the same path as answering a doubt (the unit takes the name and the
catalog entry), so the sheet follows; nothing is renamed before the user answers."""
from __future__ import annotations

import json

import pytest
from curated_work import curation_payload, read_decisions
from mix_work import make_mix_work
from test_curation_palette_e2e import SECONDS, TONES, open_work, window, with_open_palette  # noqa: F401
from test_mix_integration_e2e import open_tracks_panel
from test_mix_ui_e2e import click

from zapada.separation.curated_tracks import read_curated_tracks
from zapada.works.parts import available_parts
from zapada.works.work import WorkPaths

pytestmark = pytest.mark.usefixtures("english", "process_pool")


def write_suggestion(paths: WorkPaths, head: str = "saxophone", confidence: float = 0.91) -> None:
    """The Winds of the band work stay as a whole track and EfficientAT heard a saxophone in it."""
    payload = curation_payload(with_question=False)
    payload["units"][0] = {"kind": "track", "track": {**payload["units"][0]["track"],
                                                      "suggestion": {"head": head, "confidence": confidence}}}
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
    card = section.cards["other/wind"]
    assert card.title_label.text() == "Winds"
    assert card.question_label.text() == "It sounds like: Saxophone. Name this track Saxophone?"
    assert [button.text() for button in (card.yes_button, card.no_button, card.other_button)] == [
        "Yes", "No", "Choose another"]
    assert not card.other_widget.isVisible()
    assert read_decisions(suggested.root) == []


def test_yes_names_the_track_and_the_sheet_follows(qtbot, window, suggested):
    section = open_section(qtbot, window, suggested)
    click(section.cards["other/wind"].yes_button)
    answer = next(item for item in read_decisions(suggested.root) if item["action"] == "answer")
    assert (answer["key"], answer["choice"], answer["instrument"]) == ("other/wind", "Saxophone", "alto-sax")
    unit = read_curated_tracks(suggested.curation_file).unit("other/wind")
    assert (unit.name, unit.instrument, unit.suggestion) == ("Saxophone", "alto-sax", None)
    assert "other/wind" not in section.cards
    assert window.work_view.mix.panel.rows["other/wind"].node.unit.name == "Saxophone"
    part = next(part for part in available_parts(suggested.root) if part.track == "other/wind")
    assert (part.instrument, part.suggested_instrument) == ("alto-sax", "alto-sax")


def test_no_keeps_the_family_name_and_does_not_ask_again(qtbot, window, suggested):
    section = open_section(qtbot, window, suggested)
    click(section.cards["other/wind"].no_button)
    assert [item["action"] for item in read_decisions(suggested.root)] == ["decline"]
    unit = read_curated_tracks(suggested.curation_file).unit("other/wind")
    assert (unit.name, unit.suggestion) == ("Winds", None)
    assert "other/wind" not in section.cards


def test_choose_another_lists_the_family_and_answers_with_the_pick(qtbot, window, suggested):
    section = open_section(qtbot, window, suggested)
    card = section.cards["other/wind"]
    click(card.other_button)
    assert card.other_widget.isVisible()
    assert {"flute", "saxophone", "trumpet"} <= set(card.other_buttons)
    click(card.other_buttons["trumpet"])
    answer = next(item for item in read_decisions(suggested.root) if item["action"] == "answer")
    assert (answer["choice"], answer["instrument"]) == ("Trumpet", "trumpet-bb")


def test_the_palette_offers_the_suggestion_too(qtbot, window, suggested):
    open_section(qtbot, window, suggested)
    shown: list[str] = []
    with_open_palette(window, lambda palette: shown.extend(entry.label for entry in palette.model.entries))
    assert "Winds: it is Saxophone" in shown and "Winds: it is not Saxophone" in shown
