"""The curation doubt questions follow the interface language, with real clicks and live language
change: the question card, its buttons and the command palette entries, in English and in Spanish.

On a band work with a curation.json with two questions: the accordion (ambiguous head that the organ and the harpsichord
also heard) and the sax (the model does not tell it apart from other instruments). Each question is tested with
the data format and with the Spanish sentence that the earlier curation.json files saved."""
from __future__ import annotations

import json

import pytest
from curated_work import read_decisions, write_curation
from mix_work import make_mix_work
from PySide6.QtTest import QTest
from test_curation_palette_e2e import SECONDS, TONES, curated_root, open_work, window, with_open_palette  # noqa: F401
from test_mix_integration_e2e import open_tracks_panel
from test_mix_ui_e2e import click

from zapada.app.i18n import install_language
from zapada.separation.curation import AMBIGUOUS
from zapada.works.work import WorkPaths

pytestmark = pytest.mark.usefixtures("english", "process_pool")

LEGACY_ACCORDION = AMBIGUOUS["accordion"]["question"] + (
    " El mismo sonido lo detectaron cabezas de otras familias: Órgano, Clave.")
LEGACY_SAXOPHONE = ("El modelo no distingue saxo de otros instrumentos. ¿Cuál es? "
                    "El mismo sonido lo detectaron cabezas de otras familias: Órgano.")
QUESTION_FORMATS = {
    "data": ({"type": "ambiguous-head", "head": "accordion", "mixed_with": ["organ", "harpsichord"]},
             {"type": "indistinguishable-head", "head": "saxophone", "mixed_with": ["organ"]}),
    "legacy": (LEGACY_ACCORDION, LEGACY_SAXOPHONE),
}
# Per unit: title, question and buttons of the card.
EXPECTED = {
    "en": {
        "other/accordion": (
            "Accordion or bandoneon (doubtful)",
            "Is it a bandoneon, an accordion or a concertina? They sound alike with bandoneon voices. "
            "The same sound was detected by heads of other families: Organ, Harpsichord.",
            ["Bandoneon", "Button accordion", "Accordion, piano side", "Concertina", "Organ", "Harpsichord"]),
        "other/saxophone": (
            "Saxophone (doubtful)",
            "The model cannot tell saxophone from other instruments. Which one is it? "
            "The same sound was detected by heads of other families: Organ.", ["Saxophone", "Organ"]),
    },
    "es": {
        "other/accordion": ("Acordeón o bandoneón (dudoso)", LEGACY_ACCORDION,
                            ["Bandoneón", "Acordeón de botones", "Acordeón, lado piano", "Concertina", "Órgano",
                             "Clave"]),
        "other/saxophone": ("Saxo (dudoso)", LEGACY_SAXOPHONE, ["Saxo", "Órgano"]),
    },
}
PALETTE_ENTRY = {"en": "Saxophone (doubtful): it is Organ", "es": "Saxo (dudoso): es Órgano"}


def write_doubts(paths: WorkPaths, accordion_question, saxophone_question) -> None:
    """Leaves the accordion and the sax (child of Winds) as questions, with the candidates that the family
    merge added."""
    payload = json.loads(paths.curation_file.read_text(encoding="utf-8"))

    def make_doubtful(track: dict, question, name: str, candidates: list[str]) -> dict:
        track.update({"doubtful": True, "question": question, "name": name, "candidates": candidates})
        return track

    questions = []
    for unit in payload["units"]:
        if unit["track"]["head"] == "accordion":
            questions.append(make_doubtful(unit["track"], accordion_question, "Acordeón o bandoneón (dudoso)",
                                           [*AMBIGUOUS["accordion"]["candidates"], "Órgano", "Clave"]))
        questions.extend(make_doubtful(child, saxophone_question, "Saxo (dudoso)", ["Saxo", "Órgano"])
                         for child in unit.get("children", ()) if child["head"] == "saxophone")
    payload["questions"] = questions
    paths.curation_file.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")


def card_texts(section) -> dict[str, tuple[str, str, list[str]]]:
    return {key: (card.title_label.text(), card.question_label.text(),
                  [button.text() for button in card.buttons.values()])
            for key, card in section.cards.items()}


def palette_labels(window) -> list[str]:
    shown: list[str] = []
    # The palette that just closed gives activation back to the window asynchronously.
    QTest.qWait(300)
    with_open_palette(window, lambda palette: shown.extend(entry.label for entry in palette.model.entries))
    return shown


def check_language_follows(window, section) -> None:
    assert card_texts(section) == EXPECTED["en"]
    assert PALETTE_ENTRY["en"] in palette_labels(window)
    install_language("es")
    assert card_texts(section) == EXPECTED["es"]
    assert PALETTE_ENTRY["es"] in palette_labels(window)
    install_language("en")
    assert card_texts(section) == EXPECTED["en"]


@pytest.mark.parametrize("question_format", sorted(QUESTION_FORMATS))
def test_the_doubt_questions_follow_the_language_live(qtbot, window, tmp_path, question_format):
    paths = make_mix_work(tmp_path / "banda", seconds=SECONDS, tones=TONES, work_id="banda-curada")
    write_curation(paths, SECONDS)
    write_doubts(paths, *QUESTION_FORMATS[question_format])
    open_work(qtbot, window, paths.root)
    open_tracks_panel(window)
    section = window.work_view.mix.panel.curation_section
    assert set(section.cards) == {"other/accordion", "other/saxophone"}
    check_language_follows(window, section)

    # Answer with a real click on the button: it is saved with the Spanish name and the card goes away.
    click(section.cards["other/saxophone"].buttons["Órgano"])
    answer = next(item for item in read_decisions(paths.root) if item["action"] == "answer")
    assert (answer["key"], answer["choice"]) == ("other/saxophone", "Órgano")
    assert set(section.cards) == {"other/accordion"}
