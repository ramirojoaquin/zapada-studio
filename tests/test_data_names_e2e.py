"""The names that come from the data follow the interface language end to end: on a band work with
curation (tests/curated_work.py), the Part menu, the curated tracks, the question of the doubtful one and the discarded
ones are
labeled in English and switch to Spanish when the language changes, without reopening the work and without touching
curation.json."""
from __future__ import annotations

import pytest
from curated_work import write_curation
from mix_work import make_mix_work
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QLabel
from test_curated_tracks_e2e import SECONDS, WORK_ID, panel, rows
from test_mix_integration_e2e import TONES, open_band_work, open_tracks_panel
from test_mix_ui_e2e import click
from test_stage_e2e import open_lane_part, open_part_menu

from zapada.app import main_window
from zapada.app.i18n import install_language
from zapada.app.settings import AppSettings
from zapada.app.work import work_loader


@pytest.fixture(scope="module", autouse=True)
def process_pool():
    yield
    work_loader.shutdown_process_pool()


@pytest.fixture(autouse=True)
def english():
    install_language("en")
    yield
    install_language("en")


@pytest.fixture
def window(qtbot, tmp_path, monkeypatch):
    monkeypatch.setenv("ZAPADA_PROXY_ROOT", str(tmp_path / "proxies"))
    paths = make_mix_work(tmp_path / "banda", seconds=SECONDS, tones=TONES, work_id=WORK_ID, with_video=True)
    write_curation(paths, SECONDS)
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    window = main_window.MainWindow(settings)
    qtbot.addWidget(window)
    window.resize(1600, 1000)
    window.show()
    open_band_work(qtbot, window, paths.root)
    yield window
    window.work_view.mix.popover.hide()
    window.work_view.shutdown()


def card_text(card) -> str:
    return " ".join(label.text() for label in card.findChildren(QLabel))


def discarded_names(window) -> dict[str, str]:
    return {key: row.name_label.text() for key, row in panel(window).curation_section.discarded_rows.items()}


def test_the_curated_and_discarded_tracks_change_language_live(qtbot, window):
    open_tracks_panel(window)
    section = panel(window).curation_section
    click(section.discarded_toggle)
    assert rows(window)["other/wind"].name_label.text() == "Winds"
    assert rows(window)["other/trumpet"].name_label.text() == "Trumpet"
    assert rows(window)["other/accordion"].name_label.text() == "Accordion or bandoneon (doubtful)"
    english = discarded_names(window)
    assert english["other/viola"] == "Viola" and english["other/bells"] == "Bells"
    assert english["other/keys"] == "Keyboards" and english["other/harmonica"] == "Harmonica"
    question = section.cards["other/accordion"]
    assert "bandoneon" in card_text(question).lower()
    assert [button.text() for button in question.buttons.values()] == [
        "Bandoneon", "Button accordion", "Accordion, piano side", "Concertina"]

    assert install_language("es")
    assert rows(window)["other/wind"].name_label.text() == "Vientos"
    assert rows(window)["other/trumpet"].name_label.text() == "Trompeta"
    assert rows(window)["other/accordion"].name_label.text() == "Acordeón o bandoneón (dudoso)"
    spanish = discarded_names(window)
    assert spanish["other/viola"] == "Viola" and spanish["other/bells"] == "Campanas"
    assert spanish["other/keys"] == "Teclados" and spanish["other/harmonica"] == "Armónica"
    assert "¿Es un bandoneón" in card_text(question)
    assert [button.text() for button in question.buttons.values()] == [
        "Bandoneón", "Acordeón de botones", "Acordeón, lado piano", "Concertina"]

    assert install_language("en")
    assert discarded_names(window) == english
    assert rows(window)["other/wind"].name_label.text() == "Winds"


def test_the_part_menu_labels_the_tracks_in_the_current_language(qtbot, window):
    open_lane_part(qtbot, window, "piano")
    menu = open_part_menu(qtbot, window, "piano")
    english = {key: row.name_label.text() for key, row in menu.rows.items()}
    assert english["drums"] == "Drums" and english["bass"] == "Bass" and english["guitar"] == "Guitar"
    menu.hide()

    assert install_language("es")
    menu = open_part_menu(qtbot, window, "piano")
    spanish = {key: row.name_label.text() for key, row in menu.rows.items()}
    assert spanish["drums"] == "Batería" and spanish["bass"] == "Bajo" and spanish["guitar"] == "Guitarra"
    menu.hide()
